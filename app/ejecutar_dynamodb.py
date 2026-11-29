"""
ImpulsaData en AWS: SOLO DynamoDB (no toca RDS).

Ejecuta las funcionalidades d01 a d11 de dynamodb_gestor.py: tablas con índices,
registros, get, update, delete, scan, filtros, borrado condicional y PartiQL.

Uso:  python ejecutar_dynamodb.py
"""
from comun import comprobar_credenciales, efecto
from dynamodb_gestor import ejecutar_dynamodb

if __name__ == "__main__":
    comprobar_credenciales()
    ejecutar_dynamodb()
    efecto("DynamoDB terminado.")
