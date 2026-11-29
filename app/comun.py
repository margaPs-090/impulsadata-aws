"""
Utilidades comunes de ImpulsaData en AWS: configuración, clientes de AWS e
impresión de la salida de cada funcionalidad.

Las credenciales de AWS Academy / Learner Lab (access key, secret y session
token) se leen del archivo .env (ACCESS_KEY, SECRET_KEY, SESSION_TOKEN, REGION) o,
si no existe, de ~/.aws/credentials; aquí no se escribe ninguna credencial.
"""
import inspect
import json
import os
import sys
from datetime import date, datetime
from decimal import Decimal

import boto3

try:  # variables de un archivo .env (opcional): ver .env.plantilla
    from dotenv import load_dotenv
    _RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    load_dotenv(os.path.join(_RAIZ, ".env"))
    load_dotenv()
except ImportError:
    pass

try:  # evita problemas de codificación en terminales Windows
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# ----------------------------------------------------------------------------
# Configuración (variables de entorno con valores por defecto)
# ----------------------------------------------------------------------------
REGION = (os.getenv("REGION") or os.getenv("AWS_REGION")
          or os.getenv("AWS_DEFAULT_REGION") or "us-east-1")
DYNAMODB_ENDPOINT = os.getenv("DYNAMODB_ENDPOINT")  # opcional (DynamoDB Local)

RDS_IDENTIFICADOR = os.getenv("RDS_IDENTIFICADOR", "impulsadata-mysql")
RDS_USUARIO = os.getenv("RDS_USUARIO", "admin")
RDS_PASSWORD = os.getenv("RDS_PASSWORD", "Impulsa_123456")
RDS_BASE_DATOS = os.getenv("RDS_BASE_DATOS", "impulsadata")
RDS_CLASE = os.getenv("RDS_CLASE", "db.t3.micro")
RDS_SG_NOMBRE = os.getenv("RDS_SG_NOMBRE", "impulsadata-rds-mysql")
RDS_CIDR_PERMITIDO = os.getenv("RDS_CIDR_PERMITIDO", "0.0.0.0/0")
RDS_ENDPOINT = os.getenv("RDS_ENDPOINT")  # si ya tienes una instancia, indícala aquí
RDS_PUERTO = int(os.getenv("RDS_PUERTO", "3306"))

# Tablas de DynamoDB
PREFIJO = "ImpulsaData_"
T_USUARIOS = PREFIJO + "Usuarios"          # sin índices
T_CANDIDATURAS = PREFIJO + "Candidaturas"  # con índice secundario local (LSI)
T_OFERTAS = PREFIJO + "Ofertas"            # con índice secundario global (GSI)

RUTA_RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUTA_SQL = os.path.join(RUTA_RAIZ, "sql")
RUTA_SALIDA = os.path.join(RUTA_RAIZ, "salida")

ANCHO = 80


# ----------------------------------------------------------------------------
# Clientes de AWS
# ----------------------------------------------------------------------------
def _sesion():
    """Sesión de boto3. Usa ACCESS_KEY, SECRET_KEY y SESSION_TOKEN del .env si están
    definidas; si no, las credenciales habituales de AWS (~/.aws/credentials, variables AWS_*)."""
    acceso, secreto = os.getenv("ACCESS_KEY"), os.getenv("SECRET_KEY")
    if acceso and secreto:
        return boto3.session.Session(
            aws_access_key_id=acceso, aws_secret_access_key=secreto,
            aws_session_token=os.getenv("SESSION_TOKEN") or None, region_name=REGION)
    return boto3.session.Session(region_name=REGION)


def cliente(servicio):
    kwargs = {}
    if servicio == "dynamodb" and DYNAMODB_ENDPOINT:
        kwargs["endpoint_url"] = DYNAMODB_ENDPOINT
    return _sesion().client(servicio, **kwargs)


def recurso_dynamodb():
    kwargs = {}
    if DYNAMODB_ENDPOINT:
        kwargs["endpoint_url"] = DYNAMODB_ENDPOINT
    return _sesion().resource("dynamodb", **kwargs)


# ----------------------------------------------------------------------------
# JSON y formato
# ----------------------------------------------------------------------------
def _codificar(o):
    """DynamoDB devuelve Decimal y MySQL devuelve Decimal/date: los pasa a tipos JSON."""
    if isinstance(o, Decimal):
        return int(o) if o == o.to_integral_value() else float(o)
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    if isinstance(o, (bytes, bytearray)):
        return bytes(o).decode("utf-8")
    if isinstance(o, (set, frozenset)):
        return sorted(o)
    raise TypeError(f"No serializable: {type(o)}")


def a_json(objeto, indentar=None):
    return json.dumps(objeto, ensure_ascii=False, default=_codificar, indent=indentar)


# ----------------------------------------------------------------------------
# Impresión
# ----------------------------------------------------------------------------
def titulo(texto):
    print("\n" + "=" * ANCHO)
    print(texto)
    print("=" * ANCHO)


def cabecera(num, nombre, que_hace):
    """Imprime el encabezado de una funcionalidad con el nombre de la función que se ejecuta."""
    funcion = inspect.stack()[1].function
    print("\n" + "#" * ANCHO)
    print(f"# {num}: {nombre}")
    print("#" * ANCHO)
    print(f"FUNCIÓN QUE SE EJECUTA : {funcion}()")
    print(f"QUÉ HACE               : {que_hace}")
    print("-" * ANCHO)


def operacion(texto):
    print(f"  [OPERACIÓN] {texto}")


def resultado(texto):
    print(f"  [RESULTADO] {texto}")


def efecto(texto):
    print(f"  >> EFECTO: {texto}")


def mostrar_items(items, prefijo="  [RESULTADO] "):
    if not items:
        print(prefijo + "(sin registros)")
    for item in items:
        print(prefijo + a_json(item))


# ----------------------------------------------------------------------------
# Credenciales
# ----------------------------------------------------------------------------
def comprobar_credenciales():
    """Comprueba que hay credenciales válidas (el Learner Lab las renueva cada sesión)."""
    from botocore.exceptions import BotoCoreError, ClientError
    try:
        identidad = cliente("sts").get_caller_identity()
    except (BotoCoreError, ClientError) as e:
        print("ERROR: no se pueden usar las credenciales de AWS.")
        print(f"       {e}")
        print("       En AWS Academy: Start Lab -> AWS Details -> Show y copia las 3 claves en el")
        print("       archivo .env (ACCESS_KEY, SECRET_KEY, SESSION_TOKEN). Cambian en cada sesión.")
        sys.exit(1)
    print(f"Cuenta AWS: {identidad['Account']} | Identidad: {identidad['Arn']} | Región: {REGION}")
