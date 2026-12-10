"""
Gestor de Base de Datos dual (SQLite local / PostgreSQL Supabase) para Control de Cheques Pre-Recibo Presea.
Maneja persistencia de cheques auditados, vinculación con recibos de Presea,
lotes bancarios y catálogo de clientes importados.
"""

import csv
import json
import os
import time
import uuid
from typing import Any, Dict, List, Optional

from db_compat import DB_PATH, get_connection, get_table_columns, is_postgres

_BASE_DIR = os.path.dirname(__file__)
_FLAT_CSV = os.path.join(_BASE_DIR, "clientes_presea.csv")
_BUNDLED_CSV = os.path.join(_BASE_DIR, "data", "clientes_presea.csv")
_LEGACY_CSV = os.path.join(os.path.dirname(_BASE_DIR), "palaversich", "data", "clientes_emails.csv")
CLIENTES_CSV_PATH = (
    _FLAT_CSV if os.path.exists(_FLAT_CSV)
    else (_BUNDLED_CSV if os.path.exists(_BUNDLED_CSV) else _LEGACY_CSV)
)


def init_db():
    conn = get_connection()
    cursor = conn.cursor()

    # Fast-path en PostgreSQL/Supabase si las tablas y columnas ya existen
    if is_postgres():
        try:
            chk = cursor.execute("""
                SELECT
                    (SELECT COUNT(*) FROM information_schema.tables
                     WHERE table_schema = current_schema()
                       AND table_name IN ('cheques_auditados', 'lotes_bancarios', 'clientes_presea')) AS tbls,
                    (SELECT COUNT(*) FROM information_schema.columns
                     WHERE table_schema = current_schema()
                       AND table_name = 'cheques_auditados'
                       AND column_name IN ('lote_id', 'raw_row_json', 'cuit_endosante', 'estado_investigacion', 'notas_investigacion', 'fecha_resolucion')) AS cols
            """).fetchone()
            if chk and int(chk["tbls"]) >= 3 and int(chk["cols"]) >= 6:
                cnt_cli = cursor.execute("SELECT COUNT(*) AS cnt FROM clientes_presea").fetchone()
                if cnt_cli and int(cnt_cli["cnt"]) > 0:
                    conn.close()
                    return
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS cheques_auditados (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uuid TEXT UNIQUE NOT NULL,
        fecha_auditoria TEXT NOT NULL,
        cuit TEXT NOT NULL,
        denominacion TEXT,
        codigo_entidad INTEGER,
        nombre_banco TEXT,
        numero_cheque TEXT NOT NULL,
        monto REAL DEFAULT 0.0,
        fecha_vto TEXT,
        cliente_presea TEXT,
        resultado TEXT NOT NULL,
        nivel_riesgo TEXT NOT NULL,
        esta_denunciado INTEGER DEFAULT 0,
        max_situacion INTEGER DEFAULT 1,
        total_impagos INTEGER DEFAULT 0,
        monto_impagos REAL DEFAULT 0.0,
        total_embargos_juicios INTEGER DEFAULT 0,
        total_rechazados INTEGER DEFAULT 0,
        frase_diagnostico TEXT,
        lote_id INTEGER,
        raw_row_json TEXT,
        cuit_endosante TEXT,
        estado_investigacion TEXT DEFAULT 'NONE',
        notas_investigacion TEXT,
        fecha_resolucion TEXT,
        detalle_json TEXT,
        estado_presea TEXT DEFAULT 'PENDIENTE',
        nro_recibo_presea TEXT,
        fecha_recibo_presea TEXT,
        usuario_auditor TEXT DEFAULT 'Operador Tesorería',
        observaciones TEXT
    );
    """)

    # Migración defensiva compatible con SQLite y PostgreSQL (sin lanzar errores en transacción)
    existing_cols = get_table_columns(conn, "cheques_auditados")
    for col, col_type in [
        ("total_embargos_juicios", "INTEGER DEFAULT 0"),
        ("total_rechazados", "INTEGER DEFAULT 0"),
        ("frase_diagnostico", "TEXT"),
        ("lote_id", "INTEGER"),
        ("raw_row_json", "TEXT"),
        ("cuit_endosante", "TEXT"),
        ("estado_investigacion", "TEXT DEFAULT 'NONE'"),
        ("notas_investigacion", "TEXT"),
        ("fecha_resolucion", "TEXT"),
    ]:
        if col not in existing_cols:
            cursor.execute(f"ALTER TABLE cheques_auditados ADD COLUMN {col} {col_type};")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS lotes_bancarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        lote_uuid TEXT UNIQUE NOT NULL,
        fecha_creacion TEXT NOT NULL,
        filename TEXT NOT NULL,
        banco_origen TEXT,
        delimiter TEXT DEFAULT ';',
        header_rows_json TEXT
    );
    """)

    # Migrar cheques viejos no aprobados que tenían estado_investigacion nulo o NONE
    cursor.execute("""
        UPDATE cheques_auditados
        SET estado_investigacion = 'EN_INVESTIGACION'
        WHERE resultado IN ('OBSERVADO', 'RECHAZADO')
          AND (estado_investigacion IS NULL OR estado_investigacion = 'NONE')
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS clientes_presea (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        codigo TEXT,
        nombre TEXT NOT NULL,
        cuit TEXT,
        telefono TEXT,
        email TEXT,
        condicion TEXT,
        localidad TEXT
    );
    """)

    conn.commit()

    # Si clientes_presea está vacía, importar el padrón oficial de clientes de Palaversich
    cursor.execute("SELECT COUNT(*) as cnt FROM clientes_presea")
    count = cursor.fetchone()["cnt"]
    if count == 0 and os.path.exists(CLIENTES_CSV_PATH):
        try:
            with open(CLIENTES_CSV_PATH, mode="r", encoding="utf-8-sig", errors="ignore") as f:
                reader = csv.DictReader(f, delimiter=",")
                batch = []
                for row in reader:
                    nombre = (row.get("razon_social") or "").strip().strip("*")
                    cuit = (row.get("cuit") or "").strip()
                    codigo = (row.get("codigo_cliente") or "").strip()
                    telefono = (row.get("telefono") or "").strip()
                    email = (row.get("email") or "").strip()
                    if "sgmontajes" in email.lower():
                        email = ""
                    if nombre:
                        batch.append((codigo, nombre, cuit, telefono, email, "", ""))
                if batch:
                    cursor.executemany("""
                        INSERT INTO clientes_presea (codigo, nombre, cuit, telefono, email, condicion, localidad)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                    """, batch)
            conn.commit()
        except Exception as e:
            print(f"Aviso al importar padrón Palaversich: {e}")

    conn.close()


def guardar_auditoria(datos: Dict[str, Any]) -> Dict[str, Any]:
    conn = get_connection()
    cursor = conn.cursor()
    audit_uuid = str(uuid.uuid4())[:8].upper()
    fecha_ahora = time.strftime("%Y-%m-%d %H:%M:%S")

    resultado_val = datos.get("resultado", "PENDIENTE")
    estado_inv = datos.get("estado_investigacion")
    if not estado_inv:
        estado_inv = "EN_INVESTIGACION" if resultado_val in ("OBSERVADO", "RECHAZADO") else "NONE"

    raw_row_val = datos.get("raw_row")
    raw_row_str = json.dumps(raw_row_val, ensure_ascii=False) if raw_row_val is not None else None

    cursor.execute("""
        INSERT INTO cheques_auditados (
            uuid, fecha_auditoria, cuit, denominacion, codigo_entidad, nombre_banco,
            numero_cheque, monto, fecha_vto, cliente_presea, resultado, nivel_riesgo,
            esta_denunciado, max_situacion, total_impagos, monto_impagos,
            total_embargos_juicios, total_rechazados, frase_diagnostico,
            lote_id, raw_row_json, cuit_endosante, estado_investigacion, notas_investigacion,
            detalle_json, estado_presea, usuario_auditor, observaciones
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDIENTE', ?, ?)
    """, (
        audit_uuid,
        fecha_ahora,
        datos.get("cuit", ""),
        datos.get("denominacion", ""),
        datos.get("codigo_entidad", 0),
        datos.get("nombre_banco", ""),
        str(datos.get("numero_cheque", "")),
        float(datos.get("monto", 0.0) or 0.0),
        datos.get("fecha_vto", ""),
        datos.get("cliente_presea", ""),
        resultado_val,
        datos.get("nivel_riesgo", "MEDIO"),
        1 if datos.get("esta_denunciado") else 0,
        int(datos.get("max_situacion", 1) or 1),
        int(datos.get("total_impagos", 0) or 0),
        float(datos.get("monto_impagos", 0.0) or 0.0),
        int(datos.get("total_embargos_juicios", 0) or 0),
        int(datos.get("total_rechazados", 0) or 0),
        datos.get("frase_diagnostico", ""),
        datos.get("lote_id"),
        raw_row_str,
        datos.get("cuit_endosante", ""),
        estado_inv,
        datos.get("notas_investigacion", ""),
        json.dumps(datos.get("detalle_json", {}), ensure_ascii=False),
        datos.get("usuario_auditor", "Operador Tesorería"),
        datos.get("observaciones", "")
    ))
    new_id = cursor.lastrowid
    conn.commit()
    conn.close()

    return {
        "id": new_id,
        "uuid": audit_uuid,
        "fecha_auditoria": fecha_ahora
    }


def listar_cheques(filtro_estado: Optional[str] = None, busqueda: Optional[str] = None, limite: int = 100) -> List[Dict[str, Any]]:
    conn = get_connection()
    cursor = conn.cursor()

    query = "SELECT * FROM cheques_auditados WHERE 1=1"
    params = []

    if filtro_estado and filtro_estado != "TODOS":
        if filtro_estado in ["APROBADO", "OBSERVADO", "RECHAZADO"]:
            query += " AND resultado = ?"
            params.append(filtro_estado)
        elif filtro_estado in ["PENDIENTE", "RECIBO_GENERADO", "DEVUELTO"]:
            query += " AND estado_presea = ?"
            params.append(filtro_estado)

    if busqueda:
        query += """ AND (
            LOWER(COALESCE(cuit, '')) LIKE LOWER(?)
            OR LOWER(COALESCE(numero_cheque, '')) LIKE LOWER(?)
            OR LOWER(COALESCE(denominacion, '')) LIKE LOWER(?)
            OR LOWER(COALESCE(cliente_presea, '')) LIKE LOWER(?)
            OR LOWER(COALESCE(nro_recibo_presea, '')) LIKE LOWER(?)
            OR LOWER(COALESCE(uuid, '')) LIKE LOWER(?)
        )"""
        b = f"%{busqueda}%"
        params.extend([b, b, b, b, b, b])

    query += " ORDER BY id DESC LIMIT ?"
    params.append(limite)

    cursor.execute(query, params)
    rows = cursor.fetchall()
    result = []
    for r in rows:
        d = dict(r)
        if d.get("detalle_json"):
            try:
                d["detalle_json"] = json.loads(d["detalle_json"])
            except Exception:
                pass
        result.append(d)

    conn.close()
    return result


def obtener_cheque_por_id(cheque_id: int) -> Optional[Dict[str, Any]]:
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM cheques_auditados WHERE id = ?", (cheque_id,))
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    if d.get("detalle_json"):
        try:
            d["detalle_json"] = json.loads(d["detalle_json"])
        except Exception:
            pass
    return d


def obtener_cheque_por_uuid(uuid_code: str) -> Optional[Dict[str, Any]]:
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM cheques_auditados WHERE uuid = ?", (uuid_code,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def actualizar_recibo_presea(cheque_id: int, nro_recibo: str, usuario: str = "Tesorería") -> bool:
    conn = get_connection()
    cursor = conn.cursor()
    fecha_ahora = time.strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute("""
        UPDATE cheques_auditados 
        SET estado_presea = 'RECIBO_GENERADO',
            nro_recibo_presea = ?,
            fecha_recibo_presea = ?,
            usuario_auditor = ?
        WHERE id = ?
    """, (nro_recibo.strip(), fecha_ahora, usuario, cheque_id))
    affected = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return affected


def buscar_clientes(termino: str, limite: int = 15) -> List[Dict[str, Any]]:
    conn = get_connection()
    cursor = conn.cursor()
    b = f"%{termino}%"
    cursor.execute("""
        SELECT * FROM clientes_presea
        WHERE LOWER(COALESCE(nombre, '')) LIKE LOWER(?)
           OR LOWER(COALESCE(cuit, '')) LIKE LOWER(?)
           OR LOWER(COALESCE(codigo, '')) LIKE LOWER(?)
        ORDER BY nombre ASC
        LIMIT ?
    """, (b, b, b, limite))
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def obtener_metricas_dashboard() -> Dict[str, Any]:
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT COUNT(*) as total, COALESCE(SUM(monto), 0.0) as monto_total FROM cheques_auditados")
    row_total = cursor.fetchone()
    total_cheques = row_total["total"] or 0
    monto_total = float(row_total["monto_total"] or 0.0)

    cursor.execute("SELECT COUNT(*) as cant, COALESCE(SUM(monto), 0.0) as monto FROM cheques_auditados WHERE resultado = 'APROBADO'")
    row_apr = cursor.fetchone()
    aprobados = row_apr["cant"] or 0
    monto_aprobados = float(row_apr["monto"] or 0.0)

    cursor.execute("SELECT COUNT(*) as cant, COALESCE(SUM(monto), 0.0) as monto FROM cheques_auditados WHERE resultado = 'OBSERVADO'")
    row_obs = cursor.fetchone()
    observados = row_obs["cant"] or 0
    monto_observados = float(row_obs["monto"] or 0.0)

    cursor.execute("SELECT COUNT(*) as cant, COALESCE(SUM(monto), 0.0) as monto FROM cheques_auditados WHERE resultado = 'RECHAZADO'")
    row_rec = cursor.fetchone()
    rechazados = row_rec["cant"] or 0
    monto_rechazados = float(row_rec["monto"] or 0.0)

    cursor.execute("SELECT COUNT(*) as cant FROM cheques_auditados WHERE estado_presea = 'RECIBO_GENERADO'")
    row_recibos = cursor.fetchone()
    con_recibo_presea = row_recibos["cant"] or 0

    cursor.execute("SELECT COUNT(*) as cant FROM cheques_auditados WHERE estado_presea = 'PENDIENTE' AND resultado = 'APROBADO'")
    row_pendientes = cursor.fetchone()
    pendientes_recibo = row_pendientes["cant"] or 0

    cursor.execute("SELECT COUNT(*) as cant, COALESCE(SUM(monto), 0.0) as monto FROM cheques_auditados WHERE estado_investigacion = 'EN_INVESTIGACION'")
    row_inv = cursor.fetchone()
    en_investigacion = row_inv["cant"] or 0
    monto_en_investigacion = float(row_inv["monto"] or 0.0)

    conn.close()

    return {
        "total_cheques": total_cheques,
        "monto_total": monto_total,
        "aprobados": aprobados,
        "monto_aprobados": monto_aprobados,
        "observados": observados,
        "monto_observados": monto_observados,
        "rechazados": rechazados,
        "monto_rechazados": monto_rechazados,
        "con_recibo_presea": con_recibo_presea,
        "pendientes_recibo": pendientes_recibo,
        "en_investigacion": en_investigacion,
        "monto_en_investigacion": monto_en_investigacion,
    }


def crear_lote_bancario(
    filename: str,
    banco_origen: str,
    delimiter: str,
    header_rows: List[List[str]],
) -> Dict[str, Any]:
    conn = get_connection()
    cursor = conn.cursor()
    lote_uuid = str(uuid.uuid4())[:8].upper()
    fecha_ahora = time.strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute("""
        INSERT INTO lotes_bancarios (lote_uuid, fecha_creacion, filename, banco_origen, delimiter, header_rows_json)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (
        lote_uuid,
        fecha_ahora,
        filename,
        banco_origen,
        delimiter or ";",
        json.dumps(header_rows or [], ensure_ascii=False),
    ))
    lote_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return {"id": lote_id, "lote_uuid": lote_uuid, "fecha_creacion": fecha_ahora}


def listar_lotes_bancarios(limite: int = 20) -> List[Dict[str, Any]]:
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT l.*,
               COUNT(c.id) as total_cheques,
               COALESCE(SUM(CASE WHEN c.resultado = 'APROBADO' OR c.estado_investigacion = 'APROBADO_MANUAL' THEN 1 ELSE 0 END), 0) as aprobados,
               COALESCE(SUM(CASE WHEN c.estado_investigacion = 'EN_INVESTIGACION' THEN 1 ELSE 0 END), 0) as en_investigacion
        FROM lotes_bancarios l
        LEFT JOIN cheques_auditados c ON c.lote_id = l.id
        GROUP BY l.id
        ORDER BY l.id DESC
        LIMIT ?
    """, (limite,))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def obtener_datos_exportacion_lote(lote_id: int) -> Optional[Dict[str, Any]]:
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM lotes_bancarios WHERE id = ?", (lote_id,))
    lote_row = cursor.fetchone()
    if not lote_row:
        conn.close()
        return None
    lote = dict(lote_row)
    header_rows = json.loads(lote.get("header_rows_json") or "[]")

    cursor.execute("""
        SELECT id, uuid, numero_cheque, resultado, estado_investigacion, raw_row_json
        FROM cheques_auditados
        WHERE lote_id = ?
          AND (resultado = 'APROBADO' OR estado_investigacion = 'APROBADO_MANUAL')
        ORDER BY id ASC
    """, (lote_id,))
    filas_aprobadas = []
    for r in cursor.fetchall():
        raw = r["raw_row_json"]
        if raw:
            try:
                filas_aprobadas.append(json.loads(raw))
            except Exception:
                pass
    conn.close()
    return {
        "lote_id": lote["id"],
        "lote_uuid": lote["lote_uuid"],
        "filename": lote["filename"],
        "banco_origen": lote["banco_origen"],
        "delimiter": lote.get("delimiter") or ";",
        "header_rows": header_rows,
        "filas_aprobadas": filas_aprobadas,
    }


def listar_cheques_en_investigacion(estado_filtro: str = "EN_INVESTIGACION", limite: int = 200) -> List[Dict[str, Any]]:
    conn = get_connection()
    cursor = conn.cursor()
    if estado_filtro == "TODOS":
        cursor.execute("""
            SELECT c.*, l.filename as lote_filename, l.banco_origen as lote_banco
            FROM cheques_auditados c
            LEFT JOIN lotes_bancarios l ON l.id = c.lote_id
            WHERE c.estado_investigacion IN ('EN_INVESTIGACION', 'APROBADO_MANUAL', 'RECHAZADO_DEFINITIVO')
            ORDER BY CASE WHEN c.estado_investigacion = 'EN_INVESTIGACION' THEN 0 ELSE 1 END, c.id DESC
            LIMIT ?
        """, (limite,))
    else:
        cursor.execute("""
            SELECT c.*, l.filename as lote_filename, l.banco_origen as lote_banco
            FROM cheques_auditados c
            LEFT JOIN lotes_bancarios l ON l.id = c.lote_id
            WHERE c.estado_investigacion = ?
            ORDER BY c.id DESC
            LIMIT ?
        """, (estado_filtro, limite))
    rows = []
    for r in cursor.fetchall():
        d = dict(r)
        if d.get("detalle_json"):
            try:
                d["detalle_json"] = json.loads(d["detalle_json"])
            except Exception:
                pass
        rows.append(d)
    conn.close()
    return rows


def resolver_investigacion_cheque(
    cheque_id: int,
    decision: str,
    notas: str = "",
    usuario: str = "Tesorería",
) -> Optional[Dict[str, Any]]:
    """
    decision:
      - 'EN_INVESTIGACION': guarda notas y lo mantiene en investigación
      - 'APROBADO_MANUAL': lo libera como aprobado (pasa a incluirse en el CSV de aprobados del banco!)
      - 'RECHAZADO_DEFINITIVO': confirma el rechazo / devolución al cliente
    """
    if decision not in ("EN_INVESTIGACION", "APROBADO_MANUAL", "RECHAZADO_DEFINITIVO"):
        return None

    conn = get_connection()
    cursor = conn.cursor()
    fecha_ahora = time.strftime("%Y-%m-%d %H:%M:%S")

    if decision == "APROBADO_MANUAL":
        cursor.execute("""
            UPDATE cheques_auditados
            SET estado_investigacion = 'APROBADO_MANUAL',
                resultado = 'APROBADO',
                notas_investigacion = ?,
                fecha_resolucion = ?,
                usuario_auditor = ?
            WHERE id = ?
        """, (notas, fecha_ahora, usuario, cheque_id))
    elif decision == "RECHAZADO_DEFINITIVO":
        cursor.execute("""
            UPDATE cheques_auditados
            SET estado_investigacion = 'RECHAZADO_DEFINITIVO',
                estado_presea = 'DEVUELTO',
                notas_investigacion = ?,
                fecha_resolucion = ?,
                usuario_auditor = ?
            WHERE id = ?
        """, (notas, fecha_ahora, usuario, cheque_id))
    else:
        cursor.execute("""
            UPDATE cheques_auditados
            SET estado_investigacion = 'EN_INVESTIGACION',
                notas_investigacion = ?,
                usuario_auditor = ?
            WHERE id = ?
        """, (notas, usuario, cheque_id))

    affected = cursor.rowcount > 0
    conn.commit()
    if not affected:
        conn.close()
        return None

    cursor.execute("SELECT id, uuid, lote_id, resultado, estado_investigacion, notas_investigacion FROM cheques_auditados WHERE id = ?", (cheque_id,))
    updated = dict(cursor.fetchone())
    conn.close()
    return updated
