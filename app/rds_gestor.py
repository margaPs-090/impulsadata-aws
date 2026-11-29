"""
ImpulsaData en AWS: gestión de Amazon RDS (MySQL)

  1. Crea la instancia RDS MySQL (y su grupo de seguridad) o reutiliza una existente
  2. Crea la base de datos 'impulsadata'
  3. Crea las tablas (sql/01_schema.sql) y las rellena (sql/02_datos.sql)
  4. Ejecuta 3 consultas y muestra los resultados en JSON

Si ya tienes una instancia RDS, define RDS_ENDPOINT y se omite su creación.

    python rds_gestor.py
"""
import os
import time
import urllib.request

import mysql.connector
from botocore.exceptions import ClientError

from comun import (RDS_BASE_DATOS, RDS_CIDR_PERMITIDO, RDS_CLASE, RDS_ENDPOINT,
                   RDS_IDENTIFICADOR, RDS_PASSWORD, RDS_PUERTO, RDS_SG_NOMBRE,
                   RDS_USUARIO, RUTA_SQL, a_json, cabecera, cliente, efecto,
                   operacion, resultado, titulo)


# ----------------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------------
def leer_sentencias(ruta):
    """Divide un script SQL en sentencias respetando comillas y comentarios '--'."""
    with open(ruta, encoding="utf-8") as f:
        texto = f.read()
    sentencias, actual, comilla, i = [], [], None, 0
    while i < len(texto):
        c = texto[i]
        if comilla:
            actual.append(c)
            if c == "\\" and i + 1 < len(texto):
                actual.append(texto[i + 1])
                i += 1
            elif c == comilla:
                comilla = None
        elif c in ("'", '"', "`"):
            comilla = c
            actual.append(c)
        elif c == "-" and texto[i:i + 2] == "--":
            while i < len(texto) and texto[i] != "\n":
                i += 1
            continue
        elif c == ";":
            sentencia = "".join(actual).strip()
            if sentencia:
                sentencias.append(sentencia)
            actual = []
        else:
            actual.append(c)
        i += 1
    resto = "".join(actual).strip()
    if resto:
        sentencias.append(resto)
    return sentencias


def _vpc_por_defecto(ec2):
    vpcs = ec2.describe_vpcs(Filters=[{"Name": "isDefault", "Values": ["true"]}])["Vpcs"]
    if not vpcs:
        raise RuntimeError("No hay VPC por defecto en esta región: crea una o define RDS_ENDPOINT.")
    return vpcs[0]["VpcId"]


def _grupo_seguridad():
    """Crea (o reutiliza) un grupo de seguridad que permite el puerto 3306 de MySQL."""
    ec2 = cliente("ec2")
    vpc_id = _vpc_por_defecto(ec2)
    grupos = ec2.describe_security_groups(Filters=[
        {"Name": "group-name", "Values": [RDS_SG_NOMBRE]},
        {"Name": "vpc-id", "Values": [vpc_id]}])["SecurityGroups"]
    if grupos:
        sg_id = grupos[0]["GroupId"]
        operacion(f"Grupo de seguridad existente: {sg_id}")
    else:
        sg_id = ec2.create_security_group(
            GroupName=RDS_SG_NOMBRE, VpcId=vpc_id,
            Description="ImpulsaData - acceso MySQL a RDS")["GroupId"]
        operacion(f"Grupo de seguridad creado: {sg_id}")
    try:
        ec2.authorize_security_group_ingress(
            GroupId=sg_id,
            IpPermissions=[{"IpProtocol": "tcp", "FromPort": RDS_PUERTO, "ToPort": RDS_PUERTO,
                            "IpRanges": [{"CidrIp": RDS_CIDR_PERMITIDO,
                                          "Description": "MySQL ImpulsaData"}]}])
        operacion(f"Regla de entrada añadida: TCP {RDS_PUERTO} desde {RDS_CIDR_PERMITIDO}")
    except ClientError as e:
        if e.response["Error"]["Code"] != "InvalidPermission.Duplicate":
            raise
        operacion(f"La regla de entrada TCP {RDS_PUERTO} ya existía")
    return sg_id


def _describir_instancia(rds):
    try:
        return rds.describe_db_instances(DBInstanceIdentifier=RDS_IDENTIFICADOR)["DBInstances"][0]
    except ClientError as e:
        if e.response["Error"]["Code"] == "DBInstanceNotFound":
            return None
        raise


def obtener_endpoint():
    """Devuelve el endpoint de RDS: de RDS_ENDPOINT o consultando la instancia en AWS."""
    if RDS_ENDPOINT:
        return RDS_ENDPOINT
    instancia = _describir_instancia(cliente("rds"))
    if not instancia or "Endpoint" not in instancia:
        raise RuntimeError(f"La instancia RDS '{RDS_IDENTIFICADOR}' no existe o no está disponible. "
                           "Ejecuta antes ejecutar_todo.py (o rds_gestor.py).")
    return instancia["Endpoint"]["Address"]


def conectar(base_datos=None, intentos=30, pausa=10):
    """Conexión a MySQL con reintentos (la instancia puede tardar en aceptar conexiones)."""
    host = obtener_endpoint()
    ultimo = None
    for i in range(intentos):
        try:
            return mysql.connector.connect(
                host=host, port=RDS_PUERTO, user=RDS_USUARIO, password=RDS_PASSWORD,
                database=base_datos, charset="utf8mb4", connection_timeout=15)
        except mysql.connector.Error as e:
            ultimo = e
            print(f"  ... esperando a MySQL en {host} ({i + 1}/{intentos}): {e}")
            time.sleep(pausa)
    raise RuntimeError(f"No se pudo conectar con RDS: {ultimo}")


def consultar(conexion, sql, parametros=None):
    cursor = conexion.cursor(dictionary=True)
    cursor.execute(sql, parametros or ())
    filas = cursor.fetchall()
    cursor.close()
    # GROUP_CONCAT puede llegar como bytes según la versión del conector
    return [{k: (bytes(v).decode("utf-8") if isinstance(v, (bytes, bytearray)) else v)
             for k, v in fila.items()} for fila in filas]


# ----------------------------------------------------------------------------
# 1. Crear la instancia RDS
# ----------------------------------------------------------------------------
def r01_crear_instancia_rds():
    cabecera("RDS 1", "Crear la instancia de RDS (MySQL)",
             "Crea un grupo de seguridad y una instancia RDS MySQL accesible desde internet, "
             "y espera a que esté disponible (puede tardar entre 5 y 10 minutos).")
    if RDS_ENDPOINT:
        resultado(f"Se usa la instancia indicada en RDS_ENDPOINT: {RDS_ENDPOINT}")
        efecto("No se crea nada en AWS.")
        return RDS_ENDPOINT

    rds = cliente("rds")
    instancia = _describir_instancia(rds)
    if instancia:
        operacion(f"La instancia '{RDS_IDENTIFICADOR}' ya existe (estado: "
                  f"{instancia['DBInstanceStatus']}): se reutiliza")
    else:
        sg_id = _grupo_seguridad()
        operacion(f"create_db_instance({RDS_IDENTIFICADOR}, mysql, {RDS_CLASE}, 20 GB)")
        rds.create_db_instance(
            DBInstanceIdentifier=RDS_IDENTIFICADOR,
            DBInstanceClass=RDS_CLASE,
            Engine="mysql",
            MasterUsername=RDS_USUARIO,
            MasterUserPassword=RDS_PASSWORD,
            AllocatedStorage=20,
            StorageType="gp2",
            VpcSecurityGroupIds=[sg_id],
            PubliclyAccessible=True,
            BackupRetentionPeriod=0,
            MultiAZ=False,
            DeletionProtection=False,
            Tags=[{"Key": "proyecto", "Value": "ImpulsaData"}])

    inicio = time.time()
    while True:
        instancia = _describir_instancia(rds)
        estado = instancia["DBInstanceStatus"]
        if estado == "available" and "Endpoint" in instancia:
            break
        if estado in ("failed", "incompatible-parameters", "incompatible-network",
                      "storage-full", "inaccessible-encryption-credentials"):
            raise RuntimeError(f"La instancia RDS ha entrado en estado '{estado}'")
        print(f"  ... estado de la instancia: {estado} ({int(time.time() - inicio)} s)")
        time.sleep(30)
    endpoint = instancia["Endpoint"]["Address"]
    resultado(f"Instancia disponible | motor: {instancia['Engine']} {instancia['EngineVersion']} "
              f"| clase: {instancia['DBInstanceClass']}")
    resultado(f"Endpoint: {endpoint}:{instancia['Endpoint']['Port']}")
    efecto("La instancia RDS MySQL está lista para recibir conexiones.")
    return endpoint


# ----------------------------------------------------------------------------
# 2. Crear la base de datos
# ----------------------------------------------------------------------------
def r02_crear_base_de_datos():
    cabecera("RDS 2", "Crear la base de datos",
             f"Se conecta a la instancia y ejecuta CREATE DATABASE {RDS_BASE_DATOS}.")
    conexion = conectar()
    cursor = conexion.cursor()
    sql = (f"CREATE DATABASE IF NOT EXISTS `{RDS_BASE_DATOS}` "
           "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
    operacion(sql)
    cursor.execute(sql)
    cursor.execute("SHOW DATABASES")
    bases = [f[0] for f in cursor.fetchall()]
    resultado(f"Bases de datos en el servidor: {a_json(bases)}")
    cursor.close()
    conexion.close()
    efecto(f"La base de datos '{RDS_BASE_DATOS}' existe.")


# ----------------------------------------------------------------------------
# 3. Crear tablas y cargar datos
# ----------------------------------------------------------------------------
TABLAS = ["municipios", "usuarios", "competencias", "usuario_competencia", "empresas",
          "ofertas_empleo", "oferta_competencia", "cursos", "curso_competencia",
          "candidaturas"]


def r03_crear_tablas_y_datos():
    cabecera("RDS 3", "Crear las tablas y cargar los datos",
             "Borra las tablas de ejecuciones anteriores, ejecuta sql/01_schema.sql "
             "(10 tablas) y sql/02_datos.sql (datos de ImpulsaData).")
    conexion = conectar(RDS_BASE_DATOS)
    cursor = conexion.cursor()
    cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
    for tabla in reversed(TABLAS):
        cursor.execute(f"DROP TABLE IF EXISTS `{tabla}`")
    cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
    operacion("DROP TABLE IF EXISTS de las 10 tablas")

    for fichero in ("01_schema.sql", "02_datos.sql"):
        sentencias = leer_sentencias(os.path.join(RUTA_SQL, fichero))
        ejecutadas = 0
        for sentencia in sentencias:
            if sentencia.upper().startswith(("CREATE DATABASE", "USE ", "SET NAMES")):
                continue  # la base de datos ya está creada y seleccionada
            cursor.execute(sentencia)
            ejecutadas += 1
        conexion.commit()
        operacion(f"{fichero}: {ejecutadas} sentencias ejecutadas")

    cursor.execute("SHOW TABLES")
    tablas = [f[0] for f in cursor.fetchall()]
    resultado(f"Tablas creadas ({len(tablas)}): {a_json(tablas)}")
    for tabla in TABLAS:
        cursor.execute(f"SELECT COUNT(*) FROM `{tabla}`")
        resultado(f"{tabla}: {cursor.fetchone()[0]} filas")
    cursor.close()
    conexion.close()
    efecto("La base de datos tiene el mismo esquema y los mismos datos que la de MySQL del proyecto de Redis.")


# ----------------------------------------------------------------------------
# 4. Tres consultas con resultado en JSON
# ----------------------------------------------------------------------------
CONSULTA_1 = """
SELECT o.id_oferta, o.titulo, o.salario, e.nombre AS empresa, m.nombre AS municipio
FROM ofertas_empleo o
JOIN empresas e ON e.id_empresa = o.id_empresa
JOIN municipios m ON m.id_municipio = e.id_municipio
WHERE o.estado = 'abierta'
ORDER BY o.salario DESC
"""

CONSULTA_2 = """
SELECT u.id_usuario, u.nombre, m.nombre AS municipio,
       GROUP_CONCAT(c.nombre ORDER BY c.nombre SEPARATOR ', ') AS competencias
FROM usuarios u
JOIN municipios m ON m.id_municipio = u.id_municipio
LEFT JOIN usuario_competencia uc ON uc.id_usuario = u.id_usuario
LEFT JOIN competencias c ON c.id_competencia = uc.id_competencia
GROUP BY u.id_usuario, u.nombre, m.nombre
ORDER BY u.id_usuario
"""

CONSULTA_3 = """
SELECT o.id_oferta, o.titulo, COUNT(ca.id_candidatura) AS num_candidaturas,
       SUM(ca.estado = 'contratado') AS contratados
FROM ofertas_empleo o
LEFT JOIN candidaturas ca ON ca.id_oferta = o.id_oferta
GROUP BY o.id_oferta, o.titulo
HAVING COUNT(ca.id_candidatura) > 0
ORDER BY num_candidaturas DESC, o.id_oferta
"""


def r04_consultas_json():
    cabecera("RDS 4", "Realizar 3 consultas y mostrar los resultados en JSON",
             "Ejecuta 3 consultas SQL con JOIN, GROUP BY y HAVING y muestra cada resultado como JSON.")
    conexion = conectar(RDS_BASE_DATOS)
    consultas = [
        ("Consulta 1: ofertas abiertas con su empresa y municipio, de mayor a menor salario", CONSULTA_1),
        ("Consulta 2: usuarios con su municipio y competencias", CONSULTA_2),
        ("Consulta 3: ofertas con candidaturas y cuántas han acabado en contratación", CONSULTA_3),
    ]
    for descripcion, sql in consultas:
        print(f"\n  --- {descripcion} ---")
        operacion(" ".join(sql.split()))
        filas = consultar(conexion, sql)
        print(a_json(filas, indentar=2))
        resultado(f"{len(filas)} filas")
    conexion.close()
    efecto("Solo lectura: las tablas no cambian.")


# ----------------------------------------------------------------------------
# Ejecución conjunta
# ----------------------------------------------------------------------------
def ejecutar_rds():
    titulo("PARTE 2: AMAZON RDS (MySQL)")
    r01_crear_instancia_rds()
    r02_crear_base_de_datos()
    r03_crear_tablas_y_datos()
    r04_consultas_json()


if __name__ == "__main__":
    ejecutar_rds()
