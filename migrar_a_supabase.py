"""
Migrador SQLite local (control_cheques.db) -> Supabase PostgreSQL para Control de Cheques BCRA.

Uso:
  1. Configurar DATABASE_URL en .env o variable de entorno:
     export DATABASE_URL="postgresql://postgres.<ref>:<password>@aws-0-sa-east-1.pooler.supabase.com:6543/postgres"
  2. Ejecutar:
     python migrar_a_supabase.py
"""

import os
import sqlite3
import sys

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))
except Exception:
    pass

import psycopg2
import psycopg2.extras

from auth import init_auth_db
from database import init_db
from db_compat import DB_PATH, get_database_url, is_postgres

TABLES_ORDER = [
    ("usuarios", ["id", "username", "nombre_completo", "rol", "password_hash", "permisos_json", "activo", "creado_el", "ultimo_acceso"], "id"),
    ("lotes_bancarios", ["id", "lote_uuid", "fecha_creacion", "filename", "banco_origen", "delimiter", "header_rows_json"], "id"),
    (
        "cheques_auditados",
        [
            "id", "uuid", "fecha_auditoria", "cuit", "denominacion", "codigo_entidad", "nombre_banco",
            "numero_cheque", "monto", "fecha_vto", "cliente_presea", "resultado", "nivel_riesgo",
            "esta_denunciado", "max_situacion", "total_impagos", "monto_impagos",
            "total_embargos_juicios", "total_rechazados", "frase_diagnostico", "lote_id",
            "raw_row_json", "cuit_endosante", "estado_investigacion", "notas_investigacion",
            "fecha_resolucion", "detalle_json", "estado_presea", "nro_recibo_presea",
            "fecha_recibo_presea", "usuario_auditor", "observaciones",
        ],
        "id",
    ),
    ("clientes_presea", ["id", "codigo", "nombre", "cuit", "telefono", "email", "condicion", "localidad"], "id"),
]


def main():
    if not is_postgres():
        print("ERROR: Configurá DATABASE_URL=postgresql://... en .env o en el entorno antes de ejecutar.")
        sys.exit(1)

    if not os.path.exists(DB_PATH):
        print(f"ERROR: No se encontró la base SQLite local en {DB_PATH}")
        sys.exit(1)

    print("1/3 Creando tablas en Supabase (si no existen)...")
    init_db()
    init_auth_db()

    sq = sqlite3.connect(DB_PATH)
    sq.row_factory = sqlite3.Row

    url = get_database_url()
    kwargs = {"sslmode": "require"} if ("sslmode=" not in url and "localhost" not in url) else {}
    pg = psycopg2.connect(url, **kwargs)

    print("2/3 Migrando datos desde SQLite local a Supabase...")
    with pg.cursor() as cur:
        for tbl, cols, conflict_col in TABLES_ORDER:
            sq_cols = {r[1] for r in sq.execute(f"PRAGMA table_info({tbl})").fetchall()}
            use_cols = [c for c in cols if c in sq_cols]
            rows = sq.execute(f"SELECT {', '.join(use_cols)} FROM {tbl}").fetchall()
            if not rows:
                print(f"  - {tbl}: 0 filas (vacía)")
                continue

            col_list = ", ".join(use_cols)
            placeholders = ", ".join(["%s"] * len(use_cols))
            conflict_clause = f"ON CONFLICT ({conflict_col}) DO NOTHING"
            if tbl == "usuarios":
                conflict_clause = "ON CONFLICT (username) DO NOTHING"
            elif tbl == "cheques_auditados":
                conflict_clause = "ON CONFLICT (uuid) DO NOTHING"
            elif tbl == "lotes_bancarios":
                conflict_clause = "ON CONFLICT (lote_uuid) DO NOTHING"

            sql = f"INSERT INTO {tbl} ({col_list}) VALUES ({placeholders}) {conflict_clause}"
            data = [tuple(r[c] for c in use_cols) for r in rows]
            psycopg2.extras.execute_batch(cur, sql, data, page_size=500)
            pg.commit()

            # Sincronizar secuencia SERIAL de PostgreSQL
            cur.execute(
                f"SELECT setval(pg_get_serial_sequence('{tbl}', 'id'), COALESCE((SELECT MAX(id) FROM {tbl}), 1), true);"
            )
            pg.commit()
            cur.execute(f"SELECT COUNT(*) FROM {tbl}")
            total_pg = cur.fetchone()[0]
            print(f"  ✓ {tbl}: {len(rows)} en SQLite -> {total_pg} totales en Supabase")

    pg.close()
    sq.close()
    print("3/3 ¡Migración a Supabase finalizada con éxito!")


if __name__ == "__main__":
    main()
