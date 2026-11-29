"""
ImpulsaData en AWS: une DynamoDB y RDS en un único JSON.

  DynamoDB (con filtros):
    - Ofertas: índice global estado-salario-index -> estado = 'abierta' AND salario >= 24000
    - Usuarios: scan -> municipio = 'Madrid'
    - Candidaturas: índice local fecha-index -> de cada usuario, en febrero de 2025
  RDS (con filtros):
    - Ofertas: las de DynamoDB, con su empresa, competencias requeridas y nº de candidaturas
    - Usuarios: los de DynamoDB, que vivan en Madrid, con competencias de nivel
      Intermedio/Avanzado y sus candidaturas no rechazadas

  Los registros se unen por id_oferta / id_usuario (son los mismos en ambas bases de datos).
  Resultado: salida/impulsadata_unido.json

Uso:  python unir_bases_datos.py     (antes: python ejecutar_todo.py)
"""
import json
import os
from datetime import datetime

from boto3.dynamodb.conditions import Attr, Key

from comun import (REGION, RUTA_SALIDA, T_CANDIDATURAS, T_OFERTAS, T_USUARIOS,
                   a_json, _codificar, cabecera, comprobar_credenciales, efecto,
                   operacion, recurso_dynamodb, resultado, titulo)
from dynamodb_gestor import (GSI_OFERTAS, LSI_CANDIDATURAS, _con_reintentos,
                             _query_todo, _scan_todo)
from rds_gestor import conectar, consultar

SALARIO_MINIMO = 24000
MUNICIPIO = "Madrid"


def _marcadores(n):
    return ", ".join(["%s"] * n)


# ----------------------------------------------------------------------------
# DynamoDB con filtros
# ----------------------------------------------------------------------------
def obtener_de_dynamodb(db):
    cabecera("UNIR 1", "Obtener información de DynamoDB con filtros",
             "Lee ofertas abiertas (índice global), usuarios de Madrid (scan) y las "
             "candidaturas de febrero de 2025 de esos usuarios (índice local).")
    operacion(f"query({T_OFERTAS}.{GSI_OFERTAS}: estado = 'abierta' AND salario >= {SALARIO_MINIMO})")
    ofertas = _con_reintentos(lambda: _query_todo(
        db.Table(T_OFERTAS), IndexName=GSI_OFERTAS,
        KeyConditionExpression=Key("estado").eq("abierta") & Key("salario").gte(SALARIO_MINIMO)))
    ofertas.sort(key=lambda o: o["id_oferta"])
    resultado(f"{len(ofertas)} ofertas")

    operacion(f"scan({T_USUARIOS}: municipio = '{MUNICIPIO}')")
    usuarios = _scan_todo(db.Table(T_USUARIOS), ConsistentRead=True,
                          FilterExpression=Attr("municipio").eq(MUNICIPIO))
    usuarios.sort(key=lambda u: u["id_usuario"])
    resultado(f"{len(usuarios)} usuarios")

    candidaturas = {}
    for u in usuarios:
        filas = _query_todo(
            db.Table(T_CANDIDATURAS), IndexName=LSI_CANDIDATURAS, ConsistentRead=True,
            KeyConditionExpression=(Key("id_usuario").eq(u["id_usuario"])
                                    & Key("fecha_candidatura").between("2025-02-01", "2025-02-28")))
        candidaturas[int(u["id_usuario"])] = sorted(filas, key=lambda c: c["id_candidatura"])
    operacion(f"query({T_CANDIDATURAS}.{LSI_CANDIDATURAS}: id_usuario y fecha en febrero de 2025)")
    resultado(f"{sum(len(v) for v in candidaturas.values())} candidaturas")
    efecto("Información de DynamoDB filtrada.")
    return ofertas, usuarios, candidaturas


# ----------------------------------------------------------------------------
# RDS con filtros
# ----------------------------------------------------------------------------
def obtener_de_rds(ids_ofertas, ids_usuarios):
    cabecera("UNIR 2", "Obtener información de RDS con filtros",
             "Consulta MySQL filtrando por los ids de oferta y usuario obtenidos de DynamoDB, "
             "por municipio, nivel de competencia y estado de candidatura.")
    conexion = conectar("impulsadata")
    ofertas, usuarios, candidaturas = {}, {}, {}

    if ids_ofertas:
        sql = f"""
            SELECT o.id_oferta, e.nombre AS empresa, e.cif, e.email AS email_empresa,
                   m.nombre AS municipio_empresa,
                   (SELECT GROUP_CONCAT(c.nombre ORDER BY c.nombre SEPARATOR ',')
                      FROM oferta_competencia oc
                      JOIN competencias c ON c.id_competencia = oc.id_competencia
                     WHERE oc.id_oferta = o.id_oferta) AS competencias_requeridas,
                   (SELECT COUNT(*) FROM candidaturas ca
                     WHERE ca.id_oferta = o.id_oferta) AS num_candidaturas
            FROM ofertas_empleo o
            JOIN empresas e ON e.id_empresa = o.id_empresa
            JOIN municipios m ON m.id_municipio = e.id_municipio
            WHERE o.estado = 'abierta' AND o.id_oferta IN ({_marcadores(len(ids_ofertas))})
            ORDER BY o.id_oferta"""
        operacion(" ".join(sql.split()))
        for f in consultar(conexion, sql, ids_ofertas):
            f["competencias_requeridas"] = (f["competencias_requeridas"] or "").split(",") \
                if f["competencias_requeridas"] else []
            ofertas[int(f.pop("id_oferta"))] = f
    resultado(f"{len(ofertas)} ofertas")

    if ids_usuarios:
        marc = _marcadores(len(ids_usuarios))
        sql = f"""
            SELECT u.id_usuario, u.telefono, u.fecha_registro,
                   c.nombre AS competencia, uc.nivel
            FROM usuarios u
            JOIN municipios m ON m.id_municipio = u.id_municipio
            LEFT JOIN usuario_competencia uc
                   ON uc.id_usuario = u.id_usuario AND uc.nivel IN ('Intermedio', 'Avanzado')
            LEFT JOIN competencias c ON c.id_competencia = uc.id_competencia
            WHERE m.nombre = %s AND u.id_usuario IN ({marc})
            ORDER BY u.id_usuario, c.nombre"""
        operacion(" ".join(sql.split()))
        for f in consultar(conexion, sql, [MUNICIPIO] + ids_usuarios):
            u = usuarios.setdefault(int(f["id_usuario"]), {
                "telefono": f["telefono"], "fecha_registro": f["fecha_registro"],
                "competencias": []})
            if f["competencia"]:
                u["competencias"].append({"competencia": f["competencia"], "nivel": f["nivel"]})
        resultado(f"{len(usuarios)} usuarios")

        sql = f"""
            SELECT ca.id_usuario, ca.id_candidatura, ca.id_oferta, o.titulo AS oferta,
                   ca.estado, ca.fecha_candidatura
            FROM candidaturas ca
            JOIN ofertas_empleo o ON o.id_oferta = ca.id_oferta
            WHERE ca.estado <> 'rechazada' AND ca.id_usuario IN ({marc})
            ORDER BY ca.id_usuario, ca.id_candidatura"""
        operacion(" ".join(sql.split()))
        for f in consultar(conexion, sql, ids_usuarios):
            candidaturas.setdefault(int(f.pop("id_usuario")), []).append(f)
        resultado(f"{sum(len(v) for v in candidaturas.values())} candidaturas")
    conexion.close()
    efecto("Información de RDS filtrada.")
    return ofertas, usuarios, candidaturas


# ----------------------------------------------------------------------------
# Unión
# ----------------------------------------------------------------------------
def unir(dyn_ofertas, dyn_usuarios, dyn_cands, rds_ofertas, rds_usuarios, rds_cands):
    ofertas = []
    for o in dyn_ofertas:
        id_oferta = int(o["id_oferta"])
        ofertas.append({"id_oferta": id_oferta, "dynamodb": o, "rds": rds_ofertas.get(id_oferta)})
    usuarios = []
    for u in dyn_usuarios:
        id_usuario = int(u["id_usuario"])
        usuarios.append({
            "id_usuario": id_usuario,
            "dynamodb": {**u, "candidaturas": dyn_cands.get(id_usuario, [])},
            "rds": {**(rds_usuarios.get(id_usuario) or {}),
                    "candidaturas": rds_cands.get(id_usuario, [])},
        })
    return {
        "generado_en": datetime.now().isoformat(timespec="seconds"),
        "region_aws": REGION,
        "filtros": {
            "dynamodb": {
                "ofertas": f"indice estado-salario-index: estado = 'abierta' AND salario >= {SALARIO_MINIMO}",
                "usuarios": f"scan: municipio = '{MUNICIPIO}'",
                "candidaturas": "indice fecha-index: fecha_candidatura entre 2025-02-01 y 2025-02-28",
            },
            "rds": {
                "ofertas": "estado = 'abierta' y id_oferta en las ofertas de DynamoDB",
                "usuarios": f"municipio = '{MUNICIPIO}', competencias de nivel Intermedio/Avanzado",
                "candidaturas": "estado distinto de 'rechazada'",
            },
        },
        "ofertas_abiertas": ofertas,
        "usuarios": usuarios,
        "resumen": {"ofertas": len(ofertas), "usuarios": len(usuarios)},
    }


def guardar_json(datos):
    cabecera("UNIR 3", "Crear el archivo JSON único",
             "Une por id_oferta e id_usuario la información de DynamoDB y de RDS y la guarda en un archivo.")
    os.makedirs(RUTA_SALIDA, exist_ok=True)
    ruta = os.path.join(RUTA_SALIDA, "impulsadata_unido.json")
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2, default=_codificar)
    resultado(f"Archivo creado: {ruta}")
    print(a_json(datos, indentar=2))
    efecto(f"JSON con {datos['resumen']['ofertas']} ofertas y {datos['resumen']['usuarios']} "
           "usuarios, cada uno con su parte de DynamoDB y su parte de RDS.")


def main(comprobar=True):
    titulo("PARTE 3: UNIR DYNAMODB + RDS EN UN ÚNICO JSON")
    if comprobar:
        comprobar_credenciales()
    d_ofertas, d_usuarios, d_cands = obtener_de_dynamodb(recurso_dynamodb())
    r_ofertas, r_usuarios, r_cands = obtener_de_rds(
        [int(o["id_oferta"]) for o in d_ofertas], [int(u["id_usuario"]) for u in d_usuarios])
    guardar_json(unir(d_ofertas, d_usuarios, d_cands, r_ofertas, r_usuarios, r_cands))


if __name__ == "__main__":
    main()
