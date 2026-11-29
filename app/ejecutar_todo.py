"""
ImpulsaData en AWS: ejecuta TODO el flujo con un único archivo.

  Parte 1: DynamoDB (tablas con índices, CRUD, scan, filtros, borrado condicional, PartiQL)
  Parte 2: RDS MySQL (instancia, base de datos, tablas, 3 consultas en JSON)
  Parte 3: unión de DynamoDB y RDS en un único JSON (salida/impulsadata_unido.json)

Cada funcionalidad imprime qué función se ejecuta, qué hace y el resultado.

Uso:  python ejecutar_todo.py
"""
from comun import comprobar_credenciales, efecto, titulo
from dynamodb_gestor import ejecutar_dynamodb
from rds_gestor import ejecutar_rds
from unir_bases_datos import main as unir_bases_datos


def main():
    titulo("IMPULSADATA EN AWS: DYNAMODB + RDS")
    comprobar_credenciales()
    ejecutar_dynamodb()
    ejecutar_rds()
    unir_bases_datos(comprobar=False)
    titulo("FIN")
    efecto("Flujo completo ejecutado: DynamoDB, RDS y JSON unido en salida/impulsadata_unido.json")


if __name__ == "__main__":
    main()
