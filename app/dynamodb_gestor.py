"""
ImpulsaData en AWS: gestión de DynamoDB

Modelo (equivalente a los datos de Redis y MySQL de ImpulsaData):

  ImpulsaData_Usuarios      sin índices        PK id_usuario
  ImpulsaData_Candidaturas  índice LOCAL       PK id_usuario + SK id_candidatura
                                               LSI fecha-index (id_usuario + fecha_candidatura)
  ImpulsaData_Ofertas       índice GLOBAL      PK id_oferta
                                               GSI estado-salario-index (estado + salario)

Cada funcionalidad es una función independiente que imprime qué hace, las
operaciones realizadas y el resultado. Se puede ejecutar sola:

    python dynamodb_gestor.py
"""
import time

from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from comun import (T_CANDIDATURAS, T_OFERTAS, T_USUARIOS, a_json, cabecera,
                   cliente, efecto, mostrar_items, operacion,
                   recurso_dynamodb, resultado, titulo)

LSI_CANDIDATURAS = "fecha-index"
GSI_OFERTAS = "estado-salario-index"

CLAVES = {
    T_USUARIOS: ["id_usuario"],
    T_CANDIDATURAS: ["id_usuario", "id_candidatura"],
    T_OFERTAS: ["id_oferta"],
}

# ----------------------------------------------------------------------------
# Datos (tomados de los datos de ImpulsaData en Redis y MySQL)
# ----------------------------------------------------------------------------
USUARIOS = [
    {"id_usuario": 1, "nombre": "Jorge Guerra", "email": "jorge.guerra@example.com",
     "edad": 38, "municipio": "Madrid", "competencia": "Python"},
    {"id_usuario": 2, "nombre": "Lucía Benítez", "email": "lucia.benitez@example.com",
     "edad": 24, "municipio": "Sevilla", "competencia": "Excel"},
    {"id_usuario": 3, "nombre": "Pepe García", "email": "pepe.garcia@example.com",
     "edad": 33, "municipio": "Madrid", "competencia": "SQL"},
]

CANDIDATURAS = [
    {"id_usuario": 1, "id_candidatura": 1, "fecha_candidatura": "2025-02-10",
     "estado": "pendiente", "id_oferta": 1},
    {"id_usuario": 1, "id_candidatura": 3, "fecha_candidatura": "2025-02-15",
     "estado": "contratado", "id_oferta": 3},
    {"id_usuario": 3, "id_candidatura": 4, "fecha_candidatura": "2025-02-16",
     "estado": "pendiente", "id_oferta": 3},
]

OFERTAS = [
    {"id_oferta": 1, "titulo": "Analista de datos junior", "empresa": "DataSur",
     "municipio": "Sevilla", "salario": 24000, "estado": "abierta",
     "fecha_publicacion": "2025-02-01"},
    {"id_oferta": 2, "titulo": "Técnico de soporte TI", "empresa": "TecnoVega",
     "municipio": "Madrid", "salario": 20000, "estado": "cerrada",
     "fecha_publicacion": "2025-01-20"},
    {"id_oferta": 3, "titulo": "Desarrollador Python", "empresa": "TecnoVega",
     "municipio": "Madrid", "salario": 30000, "estado": "abierta",
     "fecha_publicacion": "2025-02-05"},
]

DATOS = {T_USUARIOS: USUARIOS, T_CANDIDATURAS: CANDIDATURAS, T_OFERTAS: OFERTAS}


# ----------------------------------------------------------------------------
# Utilidades internas
# ----------------------------------------------------------------------------
def _tabla(db, nombre):
    return db.Table(nombre)


def _sub(nombre):
    print(f"\n  --- Tabla {nombre} ---")


def _clave(nombre, item):
    return {k: item[k] for k in CLAVES[nombre]}


def _ordenar(nombre, items):
    return sorted(items, key=lambda i: tuple(i[k] for k in CLAVES[nombre]))


def _scan_todo(tabla, **kwargs):
    """Scan paginado: sigue leyendo mientras DynamoDB devuelva LastEvaluatedKey."""
    items = []
    while True:
        resp = tabla.scan(**kwargs)
        items.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            return items
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def _query_todo(tabla, **kwargs):
    items = []
    while True:
        resp = tabla.query(**kwargs)
        items.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            return items
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def _con_reintentos(funcion, intentos=10, pausa=1.5):
    """Los índices globales son eventualmente consistentes: se repite la lectura
    hasta que el índice refleje los últimos cambios."""
    for _ in range(intentos):
        items = funcion()
        if items:
            return items
        time.sleep(pausa)
    return []


def _borrado_condicional(tabla, clave, condicion):
    """DeleteItem con ConditionExpression. Devuelve True si borra y False si la
    condición no se cumple (ConditionalCheckFailedException)."""
    try:
        tabla.delete_item(Key=clave, ConditionExpression=condicion)
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def _partiql(db, sentencia, parametros=None):
    """Ejecuta una sentencia PartiQL (paginando si hace falta) y devuelve los items."""
    cli = db.meta.client
    kwargs = {"Statement": sentencia}
    if parametros:
        kwargs["Parameters"] = parametros
    items = []
    while True:
        resp = cli.execute_statement(**kwargs)
        items.extend(resp.get("Items", []))
        if not resp.get("NextToken"):
            return items
        kwargs["NextToken"] = resp["NextToken"]


def _vaciar_tabla(db, nombre):
    tabla = _tabla(db, nombre)
    claves = CLAVES[nombre]
    nombres = {f"#k{i}": k for i, k in enumerate(claves)}
    proyeccion = ", ".join(nombres)
    items = _scan_todo(tabla, ProjectionExpression=proyeccion,
                       ExpressionAttributeNames=nombres)
    with tabla.batch_writer() as lote:
        for item in items:
            lote.delete_item(Key={k: item[k] for k in claves})
    return len(items)


def _esperar_tabla_activa(nombre):
    cli = cliente("dynamodb")
    cli.get_waiter("table_exists").wait(
        TableName=nombre, WaiterConfig={"Delay": 3, "MaxAttempts": 40})
    # Los índices globales tienen su propio estado: esperar a que estén ACTIVE
    for _ in range(60):
        desc = cli.describe_table(TableName=nombre)["Table"]
        gsis = desc.get("GlobalSecondaryIndexes", [])
        if desc["TableStatus"] == "ACTIVE" and all(
                g["IndexStatus"] == "ACTIVE" for g in gsis):
            return desc
        time.sleep(2)
    return cli.describe_table(TableName=nombre)["Table"]


# ----------------------------------------------------------------------------
# 1. Crear las tablas con sus índices
# ----------------------------------------------------------------------------
DEFINICIONES = {
    T_USUARIOS: dict(
        TableName=T_USUARIOS,
        KeySchema=[{"AttributeName": "id_usuario", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "id_usuario", "AttributeType": "N"}],
        BillingMode="PAY_PER_REQUEST",
    ),
    T_CANDIDATURAS: dict(
        TableName=T_CANDIDATURAS,
        KeySchema=[{"AttributeName": "id_usuario", "KeyType": "HASH"},
                   {"AttributeName": "id_candidatura", "KeyType": "RANGE"}],
        AttributeDefinitions=[
            {"AttributeName": "id_usuario", "AttributeType": "N"},
            {"AttributeName": "id_candidatura", "AttributeType": "N"},
            {"AttributeName": "fecha_candidatura", "AttributeType": "S"},
        ],
        LocalSecondaryIndexes=[{
            "IndexName": LSI_CANDIDATURAS,
            "KeySchema": [{"AttributeName": "id_usuario", "KeyType": "HASH"},
                          {"AttributeName": "fecha_candidatura", "KeyType": "RANGE"}],
            "Projection": {"ProjectionType": "ALL"},
        }],
        BillingMode="PAY_PER_REQUEST",
    ),
    T_OFERTAS: dict(
        TableName=T_OFERTAS,
        KeySchema=[{"AttributeName": "id_oferta", "KeyType": "HASH"}],
        AttributeDefinitions=[
            {"AttributeName": "id_oferta", "AttributeType": "N"},
            {"AttributeName": "estado", "AttributeType": "S"},
            {"AttributeName": "salario", "AttributeType": "N"},
        ],
        GlobalSecondaryIndexes=[{
            "IndexName": GSI_OFERTAS,
            "KeySchema": [{"AttributeName": "estado", "KeyType": "HASH"},
                          {"AttributeName": "salario", "KeyType": "RANGE"}],
            "Projection": {"ProjectionType": "ALL"},
        }],
        BillingMode="PAY_PER_REQUEST",
    ),
}


def d01_crear_tablas(db):
    cabecera("DynamoDB 1", "Crear las tablas con sus índices",
             "Crea 3 tablas: Usuarios (sin índices), Candidaturas (índice secundario "
             "local) y Ofertas (índice secundario global). Si ya existen, las reutiliza.")
    cli = cliente("dynamodb")
    existentes = set()
    for pagina in cli.get_paginator("list_tables").paginate():
        existentes.update(pagina["TableNames"])

    for nombre, definicion in DEFINICIONES.items():
        _sub(nombre)
        if nombre in existentes:
            operacion(f"La tabla {nombre} ya existe: se reutiliza")
        else:
            operacion(f"create_table({nombre})")
            cli.create_table(**definicion)
        desc = _esperar_tabla_activa(nombre)
        claves = ", ".join(f"{k['AttributeName']} ({k['KeyType']})" for k in desc["KeySchema"])
        resultado(f"Estado: {desc['TableStatus']} | Clave primaria: {claves}")
        lsis = desc.get("LocalSecondaryIndexes", [])
        gsis = desc.get("GlobalSecondaryIndexes", [])
        for i in lsis:
            k = ", ".join(f"{x['AttributeName']} ({x['KeyType']})" for x in i["KeySchema"])
            resultado(f"Índice LOCAL  '{i['IndexName']}': {k}")
        for i in gsis:
            k = ", ".join(f"{x['AttributeName']} ({x['KeyType']})" for x in i["KeySchema"])
            resultado(f"Índice GLOBAL '{i['IndexName']}': {k} | estado {i['IndexStatus']}")
        if not lsis and not gsis:
            resultado("Sin índices secundarios (ni local ni global)")
    efecto("Las 3 tablas existen y están ACTIVE (con sus índices ya activos).")


# ----------------------------------------------------------------------------
# 2. Crear tres registros en cada tabla
# ----------------------------------------------------------------------------
def d02_crear_registros(db):
    cabecera("DynamoDB 2", "Crear tres registros en cada tabla",
             "Deja cada tabla vacía y escribe 3 registros con put_item (batch_writer).")
    for nombre, items in DATOS.items():
        _sub(nombre)
        borrados = _vaciar_tabla(db, nombre)
        if borrados:
            operacion(f"Se vaciaron {borrados} registros de ejecuciones anteriores")
        tabla = _tabla(db, nombre)
        with tabla.batch_writer() as lote:
            for item in items:
                lote.put_item(Item=item)
                operacion(f"put_item {a_json(_clave(nombre, item))}")
        total = tabla.scan(Select="COUNT", ConsistentRead=True)["Count"]
        resultado(f"Registros en la tabla: {total}")
    efecto("Cada tabla tiene ahora 3 registros.")


# ----------------------------------------------------------------------------
# 3. Obtener un registro de cada tabla
# ----------------------------------------------------------------------------
def d03_obtener_un_registro(db):
    cabecera("DynamoDB 3", "Obtener un registro de cada tabla",
             "Lee un registro por su clave primaria con get_item (lectura consistente).")
    peticiones = [
        (T_USUARIOS, {"id_usuario": 1}),
        (T_CANDIDATURAS, {"id_usuario": 1, "id_candidatura": 1}),
        (T_OFERTAS, {"id_oferta": 3}),
    ]
    for nombre, clave in peticiones:
        _sub(nombre)
        operacion(f"get_item(Key={a_json(clave)})")
        item = _tabla(db, nombre).get_item(Key=clave, ConsistentRead=True).get("Item")
        resultado(a_json(item))
    efecto("Solo lectura: las tablas no cambian.")


# ----------------------------------------------------------------------------
# 4. Actualizar un registro de cada tabla
# ----------------------------------------------------------------------------
def d04_actualizar_un_registro(db):
    cabecera("DynamoDB 4", "Actualizar un registro de cada tabla",
             "Modifica atributos de un registro con update_item y UpdateExpression "
             "(ReturnValues=ALL_NEW devuelve el registro ya actualizado).")
    _sub(T_USUARIOS)
    operacion("update_item usuario 1: SET nombre = 'Jorge Guerra Fuentes', edad = 39")
    r = _tabla(db, T_USUARIOS).update_item(
        Key={"id_usuario": 1},
        UpdateExpression="SET nombre = :n, edad = :e",
        ExpressionAttributeValues={":n": "Jorge Guerra Fuentes", ":e": 39},
        ReturnValues="ALL_NEW")
    resultado(a_json(r["Attributes"]))

    _sub(T_CANDIDATURAS)
    operacion("update_item candidatura (1, 1): SET estado = 'entrevista'")
    r = _tabla(db, T_CANDIDATURAS).update_item(
        Key={"id_usuario": 1, "id_candidatura": 1},
        UpdateExpression="SET estado = :e",
        ExpressionAttributeValues={":e": "entrevista"},
        ReturnValues="ALL_NEW")
    resultado(a_json(r["Attributes"]))

    _sub(T_OFERTAS)
    operacion("update_item oferta 1: SET salario = 26000 (atributo clave del índice global)")
    r = _tabla(db, T_OFERTAS).update_item(
        Key={"id_oferta": 1},
        UpdateExpression="SET salario = :s",
        ExpressionAttributeValues={":s": 26000},
        ReturnValues="ALL_NEW")
    resultado(a_json(r["Attributes"]))
    efecto("Se ha modificado un registro en cada tabla; DynamoDB actualiza también los índices.")


# ----------------------------------------------------------------------------
# 5. Eliminar un registro de cada tabla
# ----------------------------------------------------------------------------
def d05_eliminar_un_registro(db):
    cabecera("DynamoDB 5", "Eliminar un registro de cada tabla",
             "Borra un registro por clave con delete_item (ReturnValues=ALL_OLD muestra "
             "qué registro se ha eliminado).")
    peticiones = [
        (T_USUARIOS, {"id_usuario": 3}),
        (T_CANDIDATURAS, {"id_usuario": 3, "id_candidatura": 4}),
        (T_OFERTAS, {"id_oferta": 3}),
    ]
    for nombre, clave in peticiones:
        _sub(nombre)
        operacion(f"delete_item(Key={a_json(clave)})")
        r = _tabla(db, nombre).delete_item(Key=clave, ReturnValues="ALL_OLD")
        resultado(f"Registro eliminado: {a_json(r.get('Attributes'))}")
    efecto("Cada tabla pasa a tener 2 registros.")


# ----------------------------------------------------------------------------
# 6. Obtener todos los registros de cada tabla
# ----------------------------------------------------------------------------
def d06_obtener_todos(db):
    cabecera("DynamoDB 6", "Obtener todos los registros de cada tabla",
             "Recorre cada tabla completa con scan (paginado, lectura consistente).")
    for nombre in DATOS:
        _sub(nombre)
        operacion("scan() sin filtros")
        items = _ordenar(nombre, _scan_todo(_tabla(db, nombre), ConsistentRead=True))
        mostrar_items(items)
        resultado(f"Total: {len(items)} registros")
    efecto("Solo lectura: scan lee la tabla entera, útil solo con tablas pequeñas.")


# ----------------------------------------------------------------------------
# 7. Scan con filtro (en la global, usando el índice global)
# ----------------------------------------------------------------------------
def d07_scan_filtrado(db):
    cabecera("DynamoDB 7", "Obtener un conjunto de registros con scan y filtro",
             "Usa scan con FilterExpression. En la tabla de Ofertas el scan se hace "
             "sobre el ÍNDICE GLOBAL (IndexName).")
    _sub(T_USUARIOS)
    operacion("scan(FilterExpression = municipio = 'Madrid')")
    items = _scan_todo(_tabla(db, T_USUARIOS), ConsistentRead=True,
                       FilterExpression=Attr("municipio").eq("Madrid"))
    mostrar_items(_ordenar(T_USUARIOS, items))

    _sub(T_CANDIDATURAS)
    operacion("scan(FilterExpression = estado = 'contratado')")
    items = _scan_todo(_tabla(db, T_CANDIDATURAS), ConsistentRead=True,
                       FilterExpression=Attr("estado").eq("contratado"))
    mostrar_items(_ordenar(T_CANDIDATURAS, items))

    _sub(T_OFERTAS)
    operacion(f"scan(IndexName='{GSI_OFERTAS}', "
              "FilterExpression = estado = 'abierta' AND salario >= 25000)")
    tabla = _tabla(db, T_OFERTAS)
    items = _con_reintentos(lambda: _scan_todo(
        tabla, IndexName=GSI_OFERTAS,
        FilterExpression=Attr("estado").eq("abierta") & Attr("salario").gte(25000)))
    mostrar_items(_ordenar(T_OFERTAS, items))
    efecto("El filtro se aplica después de leer: scan consume lectura de todo lo recorrido, "
           "aunque devuelva menos registros.")


# ----------------------------------------------------------------------------
# 8. Eliminación condicional (en la global, usando el índice global)
# ----------------------------------------------------------------------------
def d08_eliminacion_condicional(db):
    cabecera("DynamoDB 8", "Eliminación condicional en cada tabla",
             "Borra con delete_item + ConditionExpression: solo se elimina si se cumple "
             "la condición. En Ofertas, el registro se localiza con el ÍNDICE GLOBAL.")
    _sub(T_USUARIOS)
    clave = {"id_usuario": 2}
    operacion("delete_item(id_usuario=2) si edad < 30")
    ok = _borrado_condicional(_tabla(db, T_USUARIOS), clave, Attr("edad").lt(30))
    resultado("Condición cumplida: registro eliminado" if ok else "Condición NO cumplida: no se elimina")

    _sub(T_CANDIDATURAS)
    tabla = _tabla(db, T_CANDIDATURAS)
    clave = {"id_usuario": 1, "id_candidatura": 3}
    operacion("delete_item(1, 3) si estado = 'rechazada'  (condición que NO se cumple)")
    ok = _borrado_condicional(tabla, clave, Attr("estado").eq("rechazada"))
    resultado("Condición cumplida: registro eliminado" if ok else
              "Condición NO cumplida (ConditionalCheckFailedException controlada): el registro se conserva")
    clave = {"id_usuario": 1, "id_candidatura": 1}
    operacion("delete_item(1, 1) si estado = 'entrevista'  (condición que SÍ se cumple)")
    ok = _borrado_condicional(tabla, clave, Attr("estado").eq("entrevista"))
    resultado("Condición cumplida: registro eliminado" if ok else "Condición NO cumplida: no se elimina")

    _sub(T_OFERTAS)
    tabla = _tabla(db, T_OFERTAS)
    operacion(f"query(IndexName='{GSI_OFERTAS}', estado = 'cerrada' AND salario <= 22000) "
              "para localizar las ofertas candidatas")
    candidatas = _con_reintentos(lambda: _query_todo(
        tabla, IndexName=GSI_OFERTAS,
        KeyConditionExpression=Key("estado").eq("cerrada") & Key("salario").lte(22000)))
    mostrar_items(candidatas)
    for oferta in candidatas:
        clave = {"id_oferta": oferta["id_oferta"]}
        operacion(f"delete_item(id_oferta={oferta['id_oferta']}) si estado = 'cerrada' AND salario < 22000")
        ok = _borrado_condicional(
            tabla, clave, Attr("estado").eq("cerrada") & Attr("salario").lt(22000))
        resultado("Condición cumplida: registro eliminado" if ok else "Condición NO cumplida: no se elimina")
    efecto("Las eliminaciones solo ocurren si la condición es cierta en el momento del borrado "
           "(operación atómica, sin leer antes).")


# ----------------------------------------------------------------------------
# 9. Varios filtros en cada tabla
# ----------------------------------------------------------------------------
def d09_filtros_multiples(db):
    cabecera("DynamoDB 9", "Obtener datos aplicando varios filtros en cada tabla",
             "Combina condiciones con AND: scan en Usuarios, query sobre el ÍNDICE LOCAL en "
             "Candidaturas y query sobre el ÍNDICE GLOBAL en Ofertas.")
    _sub(T_USUARIOS)
    operacion("scan(municipio = 'Madrid' AND edad >= 30 AND competencia = 'Python' "
              "AND contains(email, 'example.com'))")
    filtro = (Attr("municipio").eq("Madrid") & Attr("edad").gte(30)
              & Attr("competencia").eq("Python") & Attr("email").contains("example.com"))
    items = _scan_todo(_tabla(db, T_USUARIOS), ConsistentRead=True, FilterExpression=filtro)
    mostrar_items(items)

    _sub(T_CANDIDATURAS)
    operacion(f"query(IndexName='{LSI_CANDIDATURAS}', id_usuario = 1 AND fecha_candidatura "
              "BETWEEN '2025-02-01' AND '2025-02-28', filtro: estado = 'contratado' AND id_oferta = 3)")
    items = _query_todo(
        _tabla(db, T_CANDIDATURAS), IndexName=LSI_CANDIDATURAS, ConsistentRead=True,
        KeyConditionExpression=(Key("id_usuario").eq(1)
                                & Key("fecha_candidatura").between("2025-02-01", "2025-02-28")),
        FilterExpression=Attr("estado").eq("contratado") & Attr("id_oferta").eq(3))
    mostrar_items(items)

    _sub(T_OFERTAS)
    operacion(f"query(IndexName='{GSI_OFERTAS}', estado = 'abierta' AND salario BETWEEN 20000 AND 40000, "
              "filtro: municipio = 'Sevilla' AND contains(titulo, 'datos'))")
    tabla = _tabla(db, T_OFERTAS)
    items = _con_reintentos(lambda: _query_todo(
        tabla, IndexName=GSI_OFERTAS,
        KeyConditionExpression=Key("estado").eq("abierta") & Key("salario").between(20000, 40000),
        FilterExpression=Attr("municipio").eq("Sevilla") & Attr("titulo").contains("datos")))
    mostrar_items(items)
    efecto("Las condiciones de clave limitan lo que se lee; el resto se filtra en el servidor.")


# ----------------------------------------------------------------------------
# 10. PartiQL en cada tabla
# ----------------------------------------------------------------------------
def d10_partiql(db):
    cabecera("DynamoDB 10", "Sentencias PartiQL en cada tabla",
             "Ejecuta con execute_statement sentencias estilo SQL (INSERT, SELECT, UPDATE "
             "y DELETE) sobre cada tabla; en las tablas con índice, el SELECT usa el índice.")

    def ejecutar(sentencia, parametros=None, ignorar_error=False):
        operacion(sentencia + (f"   | parámetros: {a_json(parametros)}" if parametros else ""))
        try:
            return _partiql(db, sentencia, parametros)
        except ClientError:
            if ignorar_error:
                return []
            raise

    # --- Usuarios
    _sub(T_USUARIOS)
    t = f'"{T_USUARIOS}"'
    ejecutar(f"DELETE FROM {t} WHERE id_usuario = ?", [3], ignorar_error=True)  # restos de otra ejecución
    ejecutar(f"INSERT INTO {t} VALUE {{'id_usuario': ?, 'nombre': ?, 'email': ?, 'edad': ?, "
             f"'municipio': ?, 'competencia': ?}}",
             [3, "Pepe García", "pepe.garcia@example.com", 33, "Madrid", "SQL"])
    mostrar_items(ejecutar(f"SELECT * FROM {t} WHERE municipio = ?", ["Madrid"]))
    ejecutar(f"UPDATE {t} SET edad = ? WHERE id_usuario = ?", [34, 3])
    mostrar_items(ejecutar(f"SELECT nombre, edad FROM {t} WHERE id_usuario = ?", [3]))
    ejecutar(f"DELETE FROM {t} WHERE id_usuario = ?", [3])

    # --- Candidaturas (SELECT por el índice local)
    _sub(T_CANDIDATURAS)
    t = f'"{T_CANDIDATURAS}"'
    ejecutar(f"DELETE FROM {t} WHERE id_usuario = ? AND id_candidatura = ?", [3, 4],
             ignorar_error=True)
    ejecutar(f"INSERT INTO {t} VALUE {{'id_usuario': ?, 'id_candidatura': ?, "
             f"'fecha_candidatura': ?, 'estado': ?, 'id_oferta': ?}}",
             [3, 4, "2025-02-16", "pendiente", 3])
    mostrar_items(ejecutar(
        f'SELECT * FROM {t}."{LSI_CANDIDATURAS}" WHERE id_usuario = ? AND fecha_candidatura >= ?',
        [3, "2025-02-01"]))
    ejecutar(f"UPDATE {t} SET estado = ? WHERE id_usuario = ? AND id_candidatura = ?",
             ["rechazada", 3, 4])
    mostrar_items(ejecutar(
        f"SELECT * FROM {t} WHERE id_usuario = ? AND id_candidatura = ?", [3, 4]))
    ejecutar(f"DELETE FROM {t} WHERE id_usuario = ? AND id_candidatura = ?", [3, 4])

    # --- Ofertas (SELECT por el índice global)
    _sub(T_OFERTAS)
    t = f'"{T_OFERTAS}"'
    ejecutar(f"DELETE FROM {t} WHERE id_oferta = ?", [4], ignorar_error=True)
    ejecutar(f"INSERT INTO {t} VALUE {{'id_oferta': ?, 'titulo': ?, 'empresa': ?, 'municipio': ?, "
             f"'salario': ?, 'estado': ?, 'fecha_publicacion': ?}}",
             [4, "Administrativo/a", "Logística Norte", "Zaragoza", 18500, "abierta", "2025-02-08"])
    mostrar_items(ejecutar(
        f'SELECT * FROM {t}."{GSI_OFERTAS}" WHERE estado = ? AND salario >= ?', ["abierta", 18000]))
    ejecutar(f"UPDATE {t} SET salario = ? WHERE id_oferta = ?", [19000, 4])
    mostrar_items(ejecutar(f"SELECT titulo, salario FROM {t} WHERE id_oferta = ?", [4]))
    ejecutar(f"DELETE FROM {t} WHERE id_oferta = ?", [4])
    efecto("PartiQL permite usar sintaxis SQL sobre DynamoDB; los registros de prueba "
           "insertados se eliminan al final de cada tabla.")


# ----------------------------------------------------------------------------
# 11. Dejar las tablas con los datos iniciales
# ----------------------------------------------------------------------------
def d11_restaurar_datos_iniciales(db):
    cabecera("DynamoDB 11", "Restaurar los 3 registros iniciales",
             "Vuelve a dejar los 3 registros originales en cada tabla, para que el script "
             "pueda repetirse y para que unir_bases_datos.py parta de datos conocidos.")
    for nombre, items in DATOS.items():
        _sub(nombre)
        _vaciar_tabla(db, nombre)
        tabla = _tabla(db, nombre)
        with tabla.batch_writer() as lote:
            for item in items:
                lote.put_item(Item=item)
        total = tabla.scan(Select="COUNT", ConsistentRead=True)["Count"]
        resultado(f"Registros en la tabla: {total}")
    efecto("Tablas restauradas.")


# ----------------------------------------------------------------------------
# Ejecución conjunta
# ----------------------------------------------------------------------------
def ejecutar_dynamodb():
    titulo("PARTE 1: AMAZON DYNAMODB")
    db = recurso_dynamodb()
    d01_crear_tablas(db)
    d02_crear_registros(db)
    d03_obtener_un_registro(db)
    d04_actualizar_un_registro(db)
    d05_eliminar_un_registro(db)
    d06_obtener_todos(db)
    d07_scan_filtrado(db)
    d08_eliminacion_condicional(db)
    d09_filtros_multiples(db)
    d10_partiql(db)
    d11_restaurar_datos_iniciales(db)


if __name__ == "__main__":
    ejecutar_dynamodb()
