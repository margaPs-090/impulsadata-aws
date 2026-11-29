"""
Elimina los recursos de AWS creados (para no gastar crédito del laboratorio):
tablas de DynamoDB, instancia RDS y su grupo de seguridad.

Uso:  python limpiar_aws.py --si                (todo)
      python limpiar_aws.py --si --dynamodb     (solo las tablas de DynamoDB)
      python limpiar_aws.py --si --rds          (solo la instancia RDS)
"""
import sys
import time

from botocore.exceptions import ClientError

from comun import (RDS_ENDPOINT, RDS_IDENTIFICADOR, RDS_SG_NOMBRE, T_CANDIDATURAS,
                   T_OFERTAS, T_USUARIOS, cliente, comprobar_credenciales, titulo)


def main():
    if "--si" not in sys.argv:
        print("Esto elimina las tablas de DynamoDB y la instancia RDS. Repite con:  python limpiar_aws.py --si")
        return
    titulo("LIMPIEZA DE RECURSOS EN AWS")
    comprobar_credenciales()
    solo_dynamodb = "--dynamodb" in sys.argv
    solo_rds = "--rds" in sys.argv

    if not solo_rds:
        dynamodb = cliente("dynamodb")
        for tabla in (T_USUARIOS, T_CANDIDATURAS, T_OFERTAS):
            try:
                dynamodb.delete_table(TableName=tabla)
                print(f"Tabla {tabla}: eliminada")
            except ClientError as e:
                if e.response["Error"]["Code"] != "ResourceNotFoundException":
                    raise
                print(f"Tabla {tabla}: no existía")
    if solo_dynamodb:
        return

    if RDS_ENDPOINT:
        print("RDS_ENDPOINT definido: la instancia RDS no se toca.")
        return
    rds = cliente("rds")
    try:
        rds.delete_db_instance(DBInstanceIdentifier=RDS_IDENTIFICADOR, SkipFinalSnapshot=True,
                               DeleteAutomatedBackups=True)
        print(f"Instancia {RDS_IDENTIFICADOR}: eliminando (tarda unos minutos)...")
        rds.get_waiter("db_instance_deleted").wait(
            DBInstanceIdentifier=RDS_IDENTIFICADOR, WaiterConfig={"Delay": 30, "MaxAttempts": 60})
        print("Instancia eliminada")
    except ClientError as e:
        if e.response["Error"]["Code"] != "DBInstanceNotFound":
            raise
        print("La instancia RDS no existía")

    ec2 = cliente("ec2")
    grupos = ec2.describe_security_groups(
        Filters=[{"Name": "group-name", "Values": [RDS_SG_NOMBRE]}])["SecurityGroups"]
    for g in grupos:
        for _ in range(10):
            try:
                ec2.delete_security_group(GroupId=g["GroupId"])
                print(f"Grupo de seguridad {g['GroupId']}: eliminado")
                break
            except ClientError:
                time.sleep(15)


if __name__ == "__main__":
    main()
