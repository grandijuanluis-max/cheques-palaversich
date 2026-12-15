"""
Módulo de Autenticación y Gestión de Usuarios para Control de Cheques BCRA (Palaversich).
- Contraseñas hasheadas con PBKDF2-HMAC-SHA256 + salt aleatorio (stdlib Python, cero dependencias).
- Sesiones persistentes en SQLite con tokens criptográficos de 256 bits y expiración configurable.
- Roles: ADMIN (puede crear/editar/desactivar usuarios y asignar pestañas) y OPERADOR.
- Permisos granulares por pestaña para cada usuario.
"""

import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from db_compat import get_connection, get_table_columns, is_postgres

TZ_AR = timezone(timedelta(hours=-3))


def _ahora_ar() -> str:
    return datetime.now(TZ_AR).strftime("%Y-%m-%d %H:%M:%S")

SESSION_TTL_SECONDS = 12 * 3600  # 12 horas
COOKIE_NAME = "cheques_session"
PBKDF2_ITERATIONS = 150_000

ALL_TABS: List[str] = ["banco", "investigacion", "cuit", "bandeja", "api-bancos"]

TABS_CATALOG: List[Dict[str, str]] = [
    {"id": "banco", "nombre": "Control de Cheques (CSV/Manual/PDF)"},
    {"id": "investigacion", "nombre": "En Investigación (No Aprobados)"},
    {"id": "cuit", "nombre": "Consultar CUIT (BCRA)"},
    {"id": "bandeja", "nombre": "Bandeja Presea"},
    {"id": "api-bancos", "nombre": "API Bancos (Standby)"},
]


def _sanear_permisos(permisos: Optional[List[str]]) -> List[str]:
    if not permisos:
        return list(ALL_TABS)
    limpios = [p for p in ALL_TABS if p in permisos]
    return limpios if limpios else list(ALL_TABS)


def _parsear_permisos_json(raw: Optional[str]) -> List[str]:
    if not raw:
        return list(ALL_TABS)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            limpios = [p for p in ALL_TABS if p in parsed]
            if limpios:
                return limpios
    except Exception:
        pass
    return list(ALL_TABS)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, iters_s, salt, hex_hash = stored_hash.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), int(iters_s))
        return hmac.compare_digest(dk.hex(), hex_hash)
    except Exception:
        return False


def init_auth_db():
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS usuarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        nombre_completo TEXT NOT NULL,
        rol TEXT NOT NULL DEFAULT 'OPERADOR',
        password_hash TEXT NOT NULL,
        permisos_json TEXT,
        activo INTEGER NOT NULL DEFAULT 1,
        creado_el TEXT NOT NULL,
        ultimo_acceso TEXT
    );
    """)

    # Migración defensiva compatible con SQLite y PostgreSQL
    usr_cols = get_table_columns(conn, "usuarios")
    if "permisos_json" not in usr_cols:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN permisos_json TEXT;")

    default_permisos_str = json.dumps(ALL_TABS)
    cursor.execute(
        "UPDATE usuarios SET permisos_json = ? WHERE permisos_json IS NULL OR permisos_json = ''",
        (default_permisos_str,),
    )

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS sesiones (
        token TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        creado_el REAL NOT NULL,
        expira_el REAL NOT NULL,
        FOREIGN KEY (user_id) REFERENCES usuarios(id) ON DELETE CASCADE
    );
    """)

    conn.commit()

    # Crear usuarios iniciales si la tabla está vacía
    cursor.execute("SELECT COUNT(*) as cnt FROM usuarios")
    if cursor.fetchone()["cnt"] == 0:
        ahora = _ahora_ar()
        admin_pw = (os.getenv("ADMIN_INITIAL_PASSWORD") or "Palaversich2026").strip()
        tes_pw = (os.getenv("TESORERIA_INITIAL_PASSWORD") or "Cheques2026").strip()
        cursor.execute("""
            INSERT INTO usuarios (username, nombre_completo, rol, password_hash, permisos_json, activo, creado_el)
            VALUES (?, ?, ?, ?, ?, 1, ?)
        """, ("admin", "Administrador Tesorería", "ADMIN", hash_password(admin_pw), default_permisos_str, ahora))
        cursor.execute("""
            INSERT INTO usuarios (username, nombre_completo, rol, password_hash, permisos_json, activo, creado_el)
            VALUES (?, ?, ?, ?, ?, 1, ?)
        """, ("tesoreria", "Operador Tesorería", "OPERADOR", hash_password(tes_pw), default_permisos_str, ahora))
        conn.commit()

    conn.close()


def autenticar_usuario(username: str, password: str) -> Optional[Dict[str, Any]]:
    uname = (username or "").strip().lower()
    if not uname or not password:
        return None

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM usuarios WHERE lower(username) = ?", (uname,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        return None

    user = dict(row)
    if not user.get("activo"):
        conn.close()
        return None

    if not verify_password(password, user["password_hash"]):
        conn.close()
        return None

    token = secrets.token_urlsafe(32)
    ahora_ts = time.time()
    expira_ts = ahora_ts + SESSION_TTL_SECONDS
    ahora_str = _ahora_ar()

    cursor.execute("DELETE FROM sesiones WHERE expira_el < ?", (ahora_ts,))
    cursor.execute(
        "INSERT INTO sesiones (token, user_id, creado_el, expira_el) VALUES (?, ?, ?, ?)",
        (token, user["id"], ahora_ts, expira_ts),
    )
    cursor.execute("UPDATE usuarios SET ultimo_acceso = ? WHERE id = ?", (ahora_str, user["id"]))
    conn.commit()
    conn.close()

    return {
        "token": token,
        "usuario": {
            "id": user["id"],
            "username": user["username"],
            "nombre_completo": user["nombre_completo"],
            "rol": user["rol"],
            "permisos": _parsear_permisos_json(user.get("permisos_json")),
        },
    }


def obtener_usuario_por_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token:
        return None

    conn = get_connection()
    cursor = conn.cursor()
    ahora_ts = time.time()
    cursor.execute("""
        SELECT u.id, u.username, u.nombre_completo, u.rol, u.permisos_json, u.activo, s.expira_el
        FROM sesiones s
        JOIN usuarios u ON u.id = s.user_id
        WHERE s.token = ?
    """, (token,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        return None

    data = dict(row)
    if not data["activo"] or data["expira_el"] < ahora_ts:
        cursor.execute("DELETE FROM sesiones WHERE token = ?", (token,))
        conn.commit()
        conn.close()
        return None

    conn.close()
    return {
        "id": data["id"],
        "username": data["username"],
        "nombre_completo": data["nombre_completo"],
        "rol": data["rol"],
        "permisos": _parsear_permisos_json(data.get("permisos_json")),
    }


def cerrar_sesion(token: Optional[str]) -> None:
    if not token:
        return
    conn = get_connection()
    conn.execute("DELETE FROM sesiones WHERE token = ?", (token,))
    conn.commit()
    conn.close()


def listar_usuarios() -> List[Dict[str, Any]]:
    conn = get_connection()
    rows = conn.execute("""
        SELECT id, username, nombre_completo, rol, permisos_json, activo, creado_el, ultimo_acceso
        FROM usuarios
        ORDER BY id ASC
    """).fetchall()
    conn.close()
    result = []
    for r in rows:
        d = dict(r)
        d["permisos"] = _parsear_permisos_json(d.pop("permisos_json", None))
        result.append(d)
    return result


def crear_usuario(
    username: str,
    nombre_completo: str,
    password: str,
    rol: str = "OPERADOR",
    permisos: Optional[List[str]] = None,
) -> Dict[str, Any]:
    uname = (username or "").strip().lower()
    if len(uname) < 3 or " " in uname:
        raise ValueError("El nombre de usuario debe tener al menos 3 caracteres sin espacios.")
    if len(password or "") < 4:
        raise ValueError("La contraseña debe tener al menos 4 caracteres.")
    rol_clean = "ADMIN" if (rol or "").upper() == "ADMIN" else "OPERADOR"

    if permisos is not None:
        permisos_limpios = [p for p in ALL_TABS if p in permisos]
        if not permisos_limpios:
            raise ValueError("Tenés que seleccionar al menos una pestaña permitida para el usuario.")
    else:
        permisos_limpios = list(ALL_TABS)

    conn = get_connection()
    cursor = conn.cursor()
    existe = cursor.execute("SELECT id FROM usuarios WHERE lower(username) = ?", (uname,)).fetchone()
    if existe:
        conn.close()
        raise ValueError(f"El usuario '{uname}' ya existe.")

    ahora = _ahora_ar()
    cursor.execute("""
        INSERT INTO usuarios (username, nombre_completo, rol, password_hash, permisos_json, activo, creado_el)
        VALUES (?, ?, ?, ?, ?, 1, ?)
    """, (
        uname,
        (nombre_completo or uname).strip(),
        rol_clean,
        hash_password(password),
        json.dumps(permisos_limpios),
        ahora,
    ))
    new_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return {
        "id": new_id,
        "username": uname,
        "nombre_completo": (nombre_completo or uname).strip(),
        "rol": rol_clean,
        "permisos": permisos_limpios,
        "activo": 1,
    }


def actualizar_permisos_usuario(user_id: int, permisos: List[str]) -> Optional[List[str]]:
    permisos_limpios = [p for p in ALL_TABS if p in (permisos or [])]
    if not permisos_limpios:
        raise ValueError("El usuario debe tener al menos una pestaña habilitada.")
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE usuarios SET permisos_json = ? WHERE id = ?",
        (json.dumps(permisos_limpios), user_id),
    )
    ok = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return permisos_limpios if ok else None


def cambiar_password(user_id: int, nueva_password: str) -> bool:
    if len(nueva_password or "") < 4:
        raise ValueError("La contraseña debe tener al menos 4 caracteres.")
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE usuarios SET password_hash = ? WHERE id = ?", (hash_password(nueva_password), user_id))
    ok = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return ok


def cambiar_password_propia(user_id: int, password_actual: str, nueva_password: str) -> bool:
    if len(nueva_password or "") < 4:
        raise ValueError("La nueva contraseña debe tener al menos 4 caracteres.")
    conn = get_connection()
    cursor = conn.cursor()
    row = cursor.execute("SELECT password_hash FROM usuarios WHERE id = ?", (user_id,)).fetchone()
    if not row or not verify_password(password_actual, row["password_hash"]):
        conn.close()
        raise ValueError("La contraseña actual es incorrecta.")
    cursor.execute("UPDATE usuarios SET password_hash = ? WHERE id = ?", (hash_password(nueva_password), user_id))
    conn.commit()
    conn.close()
    return True


def toggle_activo_usuario(user_id: int, activo: bool) -> bool:
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE usuarios SET activo = ? WHERE id = ?", (1 if activo else 0, user_id))
    if not activo:
        cursor.execute("DELETE FROM sesiones WHERE user_id = ?", (user_id,))
    ok = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return ok
