# ImpulsaData en AWS (DynamoDB + RDS)

* **DynamoDB**: 3 tablas (sin índices, con índice local y con índice global) y todas las operaciones pedidas.
* **RDS (MySQL)**: instancia, base de datos, 10 tablas y 3 consultas con resultado en JSON.
* Un script que **une DynamoDB y RDS en un único JSON**.

## Requisitos

* Python 3.10+ y las dependencias: `pip install -r requirements.txt`
* Credenciales del Learner Lab: copia `.env.plantilla` como `.env` (en la raíz del proyecto) y rellena
  `ACCESS_KEY`, `SECRET_KEY`, `SESSION_TOKEN` y `REGION` con lo que aparece en *Start Lab* → *AWS Details* →
  *Show*. Cambian en cada sesión del laboratorio. El `.env` no se sube a Git. Si no existe, se usan las
  credenciales habituales de AWS (`~/.aws/credentials`).

## Ejecución

```bash
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cd app
```

DynamoDB y RDS son independientes: ejecutarlos por separado.

```bash
python ejecutar_dynamodb.py      # SOLO DynamoDB (rápido, 1-2 min)
python ejecutar_rds.py           # SOLO RDS (la instancia tarda 5-10 min la primera vez)
python ejecutar_todo.py          # TODO el flujo: DynamoDB + RDS + JSON unido
python unir_bases_datos.py       # solo la unión (necesita los dos ya creados): salida/impulsadata_unido.json
python limpiar_aws.py --si       # al terminar: elimina todo (o --si --dynamodb / --si --rds)
```

`ejecutar_todo.py` es repetible: reutiliza lo que ya existe y deja las tablas con los 3 registros iniciales.
Cada funcionalidad imprime **qué función se ejecuta, qué hace, las operaciones y el resultado**.

## Estructura

| Archivo | Contenido |
|---|---|
| `app/ejecutar_dynamodb.py` | Ejecuta solo las funcionalidades de DynamoDB |
| `app/ejecutar_rds.py` | Ejecuta solo las funcionalidades de RDS |
| `app/ejecutar_todo.py` | Ejecuta todo el flujo: DynamoDB, RDS y el JSON unido |
| `app/dynamodb_gestor.py` | Gestión de DynamoDB (funciones `d01` a `d11`) |
| `app/rds_gestor.py` | Gestión de RDS (funciones `r01` a `r04`) |
| `app/unir_bases_datos.py` | Filtra DynamoDB y RDS y crea el JSON único |
| `app/limpiar_aws.py` | Elimina los recursos creados |
| `app/comun.py` | Configuración, clientes de AWS e impresión |
| `.env.plantilla` | Plantilla del `.env` con las credenciales de AWS |
| `sql/01_schema.sql`, `sql/02_datos.sql` | Esquema y datos de MySQL (los del proyecto de Redis) |
| `salida/impulsadata_unido.json` | JSON generado por `unir_bases_datos.py` |

## DynamoDB

| Tabla | Clave | Índice | Origen |
|---|---|---|---|
| `ImpulsaData_Usuarios` | `id_usuario` | ninguno | candidatos de Redis / `usuarios` de MySQL |
| `ImpulsaData_Candidaturas` | `id_usuario` + `id_candidatura` | **local** `fecha-index` (`id_usuario` + `fecha_candidatura`) | `candidaturas` de MySQL |
| `ImpulsaData_Ofertas` | `id_oferta` | **global** `estado-salario-index` (`estado` + `salario`) | ofertas de Redis / `ofertas_empleo` de MySQL |

| Función | Qué hace |
|---|---|
| `d01_crear_tablas` | Crea las 3 tablas con sus índices y espera a que estén activas |
| `d02_crear_registros` | 3 registros en cada tabla (`put_item`) |
| `d03_obtener_un_registro` | `get_item` en cada tabla |
| `d04_actualizar_un_registro` | `update_item` en cada tabla |
| `d05_eliminar_un_registro` | `delete_item` en cada tabla |
| `d06_obtener_todos` | `scan` completo de cada tabla |
| `d07_scan_filtrado` | `scan` con filtro; en Ofertas, sobre el índice global |
| `d08_eliminacion_condicional` | `delete_item` con `ConditionExpression`; en Ofertas, el registro se localiza con el índice global |
| `d09_filtros_multiples` | Varios filtros: `scan` (Usuarios), `query` por índice local (Candidaturas) y por índice global (Ofertas) |
| `d10_partiql` | `INSERT`, `SELECT`, `UPDATE` y `DELETE` con PartiQL en cada tabla (el `SELECT` usa el índice en las tablas que lo tienen) |
| `d11_restaurar_datos_iniciales` | Deja de nuevo los 3 registros originales |

## RDS

| Función | Qué hace |
|---|---|
| `r01_crear_instancia_rds` | Crea grupo de seguridad (puerto 3306) e instancia MySQL `db.t3.micro`, y espera a que esté disponible |
| `r02_crear_base_de_datos` | `CREATE DATABASE impulsadata` |
| `r03_crear_tablas_y_datos` | Ejecuta `sql/01_schema.sql` y `sql/02_datos.sql` |
| `r04_consultas_json` | 3 consultas (JOIN, GROUP BY, HAVING) con el resultado en JSON |

Si ya tienes una instancia RDS creada en la consola, define `RDS_ENDPOINT` y no se creará otra.

## Variables de entorno (opcionales)

`REGION` (us-east-1), `RDS_IDENTIFICADOR` (impulsadata-mysql), `RDS_USUARIO` (admin),
`RDS_PASSWORD` (Impulsa_123456), `RDS_BASE_DATOS` (impulsadata), `RDS_CLASE` (db.t3.micro),
`RDS_CIDR_PERMITIDO` (0.0.0.0/0), `RDS_ENDPOINT`, `RDS_PUERTO` (3306).

> La contraseña y el acceso `0.0.0.0/0` por defecto son solo para el laboratorio. Para algo real,
> cambia `RDS_PASSWORD` y restringe `RDS_CIDR_PERMITIDO` a tu IP (`x.x.x.x/32`).

## JSON unido (`unir_bases_datos.py`)

* **DynamoDB**: ofertas abiertas con salario ≥ 24000 (índice global), usuarios de Madrid (`scan`) y
  sus candidaturas de febrero de 2025 (índice local).
* **RDS**: para esas ofertas y usuarios, empresa y competencias requeridas, teléfono, competencias de nivel
  Intermedio/Avanzado y candidaturas no rechazadas.
* Se unen por `id_oferta` e `id_usuario`: cada elemento tiene una parte `dynamodb` y otra `rds`.
