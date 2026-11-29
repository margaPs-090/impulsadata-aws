"""
ImpulsaData en AWS: SOLO RDS MySQL (no toca DynamoDB).

Ejecuta las funcionalidades r01 a r04 de rds_gestor.py: crea la instancia, la base
de datos, las tablas y muestra 3 consultas en JSON. La primera vez tarda 5-10 minutos.

Uso:  python ejecutar_rds.py
"""
from comun import comprobar_credenciales, efecto
from rds_gestor import ejecutar_rds

if __name__ == "__main__":
    comprobar_credenciales()
    ejecutar_rds()
    efecto("RDS terminado.")
