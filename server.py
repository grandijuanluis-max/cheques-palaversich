"""
Backend FastAPI para Control de Cheques Pre-Recibo Presea (BCRA en Tiempo Real).
"""

import asyncio
import csv
import io
import json
import logging
import os
from typing import Any, Dict, List, Optional
from fastapi import FastAPI, Form, HTTPException, Query, Request, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from auth import (
    COOKIE_NAME,
    SESSION_TTL_SECONDS,
    TABS_CATALOG,
    actualizar_permisos_usuario,
    autenticar_usuario,
    cambiar_password,
    cambiar_password_propia,
    cerrar_sesion,
    crear_usuario,
    init_auth_db,
    listar_usuarios,
    obtener_usuario_por_token,
    toggle_activo_usuario,
)
from bank_importer import (
    parsear_archivo_bancario,
    parsear_cmc7,
    resolver_codigo_banco,
)
from bcra_service import BCRAService, validar_cuit
from database import (
    actualizar_recibo_presea,
    borrar_cheque_por_id,
    borrar_cheques,
    buscar_clientes,
    crear_lote_bancario,
    guardar_auditoria,
    init_db,
    listar_cheques,
    listar_cheques_en_investigacion,
    listar_lotes_bancarios,
    obtener_cheque_por_id,
    obtener_cheque_por_uuid,
    obtener_datos_exportacion_lote,
    obtener_metricas_dashboard,
    resolver_investigacion_cheque,
)
from db_compat import is_postgres
from document_extractor import analizar_documento_cheque
from rules_engine import RulesEngine

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("server")

app = FastAPI(
    title="Control de Cheques BCRA — Pre-Recibo Presea",
    description="Auditoría antifraude y solvencia crediticia de cheques antes de emitir recibos en Presea ERP.",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=800)


PUBLIC_API_PATHS = {"/api/health", "/api/auth/login", "/api/auth/me", "/api/auth/logout"}


def _extraer_token(request: Request) -> Optional[str]:
    token = request.cookies.get(COOKIE_NAME)
    if token:
        return token
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:].strip()
    return None


def _verificar_permiso_ruta(path: str, user: Dict[str, Any]) -> bool:
    """
    Valida que el usuario tenga habilitada al menos una pestaña que autorice la ruta solicitada.
    Los administradores siempre tienen acceso a la gestión de usuarios, y respetan sus pestañas configuradas.
    """
    permisos = set(user.get("permisos") or [])

    # Rutas transversales (sesión propia, métricas header, catálogo bancos/clientes, gestión admin)
    if (
        path.startswith("/api/auth/")
        or path.startswith("/api/usuarios")
        or path in ("/api/bancos", "/api/metricas", "/api/clientes")
        or path.startswith("/api/validar-cuit/")
    ):
        return True

    if path.startswith("/api/investigacion"):
        return "investigacion" in permisos

    if path.startswith("/api/bancos-api-status"):
        return "api-bancos" in permisos

    if path.startswith("/api/consultar-cuit/"):
        return bool(permisos.intersection({"cuit", "investigacion", "banco"}))

    if path.startswith("/api/lotes"):
        return bool(permisos.intersection({"banco", "investigacion"}))

    if (
        path.startswith("/api/importar-banco")
        or path.startswith("/api/auditar-cheque")
        or path.startswith("/api/auditar-masivo")
        or path.startswith("/api/parsear-cmc7")
        or path.startswith("/api/extraer-documento")
    ):
        return "banco" in permisos

    if path.startswith("/api/cheques") or path.startswith("/api/exportar-csv") or path.startswith("/api/certificado"):
        return bool(permisos.intersection({"bandeja", "banco", "investigacion"}))

    return True


@app.middleware("http")
async def auth_and_cache_middleware(request: Request, call_next):
    path = request.url.path

    # Proteger todos los endpoints /api/* excepto login/me/logout
    if path.startswith("/api/") and path not in PUBLIC_API_PATHS:
        token = _extraer_token(request)
        user = obtener_usuario_por_token(token)
        if not user:
            return JSONResponse(
                {"detail": "Sesión no iniciada o expirada. Iniciá sesión con tu usuario y contraseña."},
                status_code=401,
            )
        if not _verificar_permiso_ruta(path, user):
            return JSONResponse(
                {"detail": "No tenés permiso para acceder a esta sección."},
                status_code=403,
            )
        request.state.user = user
    else:
        request.state.user = None

    response = await call_next(request)
    if path == "/" or path.endswith((".js", ".css", ".html")):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response

bcra = BCRAService(timeout=12.0)


# ==============================================================================
#  MODELOS PYDANTIC
# ==============================================================================

class ChequeAuditRequest(BaseModel):
    cuit: str = Field(..., description="CUIT del librador/firmante (11 dígitos)")
    codigo_entidad: int = Field(..., description="Código de banco oficial del BCRA (ej: 11 para Nación)")
    nombre_banco: Optional[str] = Field(None, description="Nombre de la entidad bancaria")
    numero_cheque: str = Field(..., description="Número del cheque físico o ECHEQ")
    sucursal: Optional[str] = Field("", description="Sucursal del banco (para cruzar denuncias BCRA)")
    numero_cuenta: Optional[str] = Field("", description="N° de cuenta corriente del cheque (para cruzar denuncias BCRA)")
    cmc7: Optional[str] = Field("", description="Código CMC7 de 29 dígitos (opcional)")
    monto: float = Field(0.0, description="Monto en pesos del cheque")
    fecha_vto: Optional[str] = Field("", description="Fecha de pago / vencimiento (YYYY-MM-DD)")
    cliente_presea: Optional[str] = Field("", description="Razón Social o Código de Cliente en Presea ERP")
    cuit_endosante: Optional[str] = Field("", description="CUIT del cliente endosante/asociado (opcional, cheque de terceros)")
    usuario_auditor: Optional[str] = Field("Operador Tesorería", description="Usuario que realiza el control")
    observaciones: Optional[str] = Field("", description="Notas u observaciones internas")


class ReciboPreseaRequest(BaseModel):
    nro_recibo: str = Field(..., description="Número de recibo emitido en Presea (ej: REC-A-0001-00012345)")
    usuario: Optional[str] = Field("Tesorería", description="Operador que confeccionó el recibo")


class LoteMeta(BaseModel):
    filename: str
    banco_origen: Optional[str] = "Archivo Bancario"
    delimiter: Optional[str] = ";"
    header_rows: List[List[str]] = []


class ItemLote(BaseModel):
    cuit: str
    codigo_entidad: int
    nombre_banco: Optional[str] = ""
    numero_cheque: str
    sucursal: Optional[str] = ""
    numero_cuenta: Optional[str] = ""
    cmc7: Optional[str] = ""
    monto: float = 0.0
    fecha_vto: Optional[str] = ""
    cliente_presea: Optional[str] = ""
    cuit_endosante: Optional[str] = ""
    nombre_endosante: Optional[str] = ""
    razon_social_librador: Optional[str] = ""
    raw_row: Optional[List[str]] = None


def _resolver_sucursal_cuenta(
    sucursal: Optional[str],
    numero_cuenta: Optional[str],
    cmc7: Optional[str],
):
    suc = (sucursal or "").strip()
    cta = (numero_cuenta or "").strip()
    if cmc7 and (not suc or not cta):
        parsed = parsear_cmc7(cmc7)
        if parsed and parsed.get("valido"):
            if not suc:
                suc = str(parsed.get("sucursal") or "")
            if not cta:
                cta = str(parsed.get("cuenta") or "")
    return suc, cta


class AuditoriaMasivaRequest(BaseModel):
    cheques: List[ItemLote]
    usuario_auditor: Optional[str] = "Operador Tesorería"
    lote_meta: Optional[LoteMeta] = None


class ResolverInvestigacionRequest(BaseModel):
    decision: str = Field(..., description="EN_INVESTIGACION | APROBADO_MANUAL | RECHAZADO_DEFINITIVO")
    notas: Optional[str] = ""
    usuario: Optional[str] = "Tesorería"


class LoginRequest(BaseModel):
    username: str
    password: str


class CrearUsuarioRequest(BaseModel):
    username: str
    nombre_completo: str
    password: str
    rol: Optional[str] = "OPERADOR"
    permisos: Optional[List[str]] = None


class ActualizarPermisosRequest(BaseModel):
    permisos: List[str]


class CambiarPasswordPropiaRequest(BaseModel):
    password_actual: str
    nueva_password: str


class ResetPasswordRequest(BaseModel):
    nueva_password: str


class ToggleEstadoUsuarioRequest(BaseModel):
    activo: bool


# ==============================================================================
#  EVENTOS DE CICLO DE VIDA
# ==============================================================================

@app.on_event("startup")
async def startup_event():
    init_db()
    init_auth_db()
    # Precargar bancos en segundo plano
    asyncio.create_task(bcra.get_entidades())
    logger.info("Sistema Control de Cheques Presea iniciado correctamente.")


# ==============================================================================
#  ENDPOINTS DE AUTENTICACIÓN Y GESTIÓN DE USUARIOS
# ==============================================================================

@app.api_route("/api/health", methods=["GET", "HEAD"])
async def api_health():
    """Endpoint liviano para health checks de Render y monitoreo 24/7 (UptimeRobot / Cron-job.org)."""
    return {
        "status": "ok",
        "service": "control-cheques-bcra",
        "db": "postgres" if is_postgres() else "sqlite",
    }


@app.post("/api/auth/login")
async def api_login(req: LoginRequest, request: Request):
    res = autenticar_usuario(req.username, req.password)
    if not res:
        raise HTTPException(status_code=401, detail="Usuario o contraseña incorrectos (o cuenta desactivada).")

    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https"
    )
    resp = JSONResponse({"autenticado": True, "usuario": res["usuario"]})
    resp.set_cookie(
        key=COOKIE_NAME,
        value=res["token"],
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    return resp


@app.post("/api/auth/logout")
async def api_logout(request: Request):
    token = _extraer_token(request)
    cerrar_sesion(token)
    resp = JSONResponse({"exito": True})
    resp.delete_cookie(key=COOKIE_NAME, path="/")
    return resp


@app.get("/api/auth/me")
async def api_me(request: Request):
    token = _extraer_token(request)
    user = obtener_usuario_por_token(token)
    if not user:
        return {"autenticado": False, "usuario": None}
    return {"autenticado": True, "usuario": user}


@app.post("/api/auth/cambiar-password")
async def api_cambiar_password_propia(req: CambiarPasswordPropiaRequest, request: Request):
    user = request.state.user
    try:
        cambiar_password_propia(user["id"], req.password_actual, req.nueva_password)
        return {"exito": True, "mensaje": "Contraseña actualizada correctamente."}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _require_admin(request: Request):
    user = request.state.user
    if not user or user.get("rol") != "ADMIN":
        raise HTTPException(status_code=403, detail="Solo los administradores pueden gestionar usuarios.")
    return user


@app.get("/api/usuarios")
async def api_listar_usuarios(request: Request):
    _require_admin(request)
    return {"usuarios": listar_usuarios(), "tabs_catalog": TABS_CATALOG}


@app.post("/api/usuarios")
async def api_crear_usuario(req: CrearUsuarioRequest, request: Request):
    _require_admin(request)
    try:
        u = crear_usuario(
            req.username,
            req.nombre_completo,
            req.password,
            req.rol or "OPERADOR",
            permisos=req.permisos,
        )
        return {"exito": True, "usuario": u}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/usuarios/{user_id}/permisos")
async def api_actualizar_permisos_usuario(user_id: int, req: ActualizarPermisosRequest, request: Request):
    _require_admin(request)
    try:
        permisos_nuevos = actualizar_permisos_usuario(user_id, req.permisos)
        if permisos_nuevos is None:
            raise HTTPException(status_code=404, detail="Usuario no encontrado.")
        return {"exito": True, "permisos": permisos_nuevos}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/usuarios/{user_id}/reset-password")
async def api_reset_password_usuario(user_id: int, req: ResetPasswordRequest, request: Request):
    _require_admin(request)
    try:
        ok = cambiar_password(user_id, req.nueva_password)
        if not ok:
            raise HTTPException(status_code=404, detail="Usuario no encontrado.")
        return {"exito": True, "mensaje": "Contraseña restablecida correctamente."}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/usuarios/{user_id}/estado")
async def api_toggle_estado_usuario(user_id: int, req: ToggleEstadoUsuarioRequest, request: Request):
    admin = _require_admin(request)
    if admin["id"] == user_id and not req.activo:
        raise HTTPException(status_code=400, detail="No podés desactivar tu propia cuenta.")
    ok = toggle_activo_usuario(user_id, req.activo)
    if not ok:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    return {"exito": True}


# ==============================================================================
#  ENDPOINTS DE LA API
# ==============================================================================

@app.get("/api/bancos")
async def get_bancos():
    """Retorna el catálogo oficial de entidades bancarias del BCRA."""
    entidades = await bcra.get_entidades()
    return {"bancos": entidades}


@app.get("/api/validar-cuit/{cuit}")
async def check_cuit(cuit: str):
    """Valida la estructura y dígito verificador Módulo 11 de un CUIT."""
    valido, detalle = validar_cuit(cuit)
    return {"valido": valido, "resultado": detalle}


@app.get("/api/consultar-cuit/{cuit}")
async def consultar_cuit_directo(cuit: str):
    """
    Consulta consolidada en vivo al Banco Central (BCRA):
    - Central de Deudores actual (entidades, situación 1 a 6, atrasos, procesos judiciales/embargos)
    - Evolución Histórica de los últimos 24 meses
    - Registro completo de Cheques Rechazados (sin fondos, impagos, multas)
    """
    valido, res = validar_cuit(cuit)
    if not valido:
        raise HTTPException(status_code=400, detail=res)
    datos, historicas = await asyncio.gather(
        bcra.consultar_perfil_cuit_completo(res),
        bcra.consultar_deudas_historicas(res),
    )
    deud = datos.get("deudores", {})
    rech = datos.get("rechazados", {})
    max_sit = int(deud.get("max_situacion", 1) or 1)
    juicios = int(deud.get("cant_embargos_juicios", 0) or 0) + int(rech.get("cant_rechazos_con_juicio", 0) or 0)
    tot_rech = int(rech.get("total_rechazados", 0) or 0)
    tot_imp = int(rech.get("total_impagos", 0) or 0)
    monto_imp = float(rech.get("monto_total_impago", 0.0) or 0.0)

    if max_sit >= 3 or juicios > 0 or tot_imp > 0:
        veredicto = "ALTO_RIESGO"
    elif max_sit == 2 or tot_rech > 0 or int(historicas.get("peor_situacion_24m", 1) or 1) >= 3:
        veredicto = "PRECAUCION"
    else:
        veredicto = "APTO"

    return {
        **datos,
        "historicas": historicas,
        "resumen_ejecutivo": {
            "veredicto": veredicto,
            "max_situacion": max_sit,
            "peor_situacion_24m": int(historicas.get("peor_situacion_24m", max_sit) or max_sit),
            "total_embargos_juicios": juicios,
            "total_rechazados": tot_rech,
            "total_impagos": tot_imp,
            "monto_impagos": monto_imp,
            "multas_impagas": int(rech.get("multas_impagas", 0) or 0),
            "deuda_total_miles": float(deud.get("total_deuda_miles", 0.0) or 0.0),
        },
    }


@app.post("/api/auditar-cheque")
async def auditar_cheque(req: ChequeAuditRequest, request: Request):
    """
    Audita un cheque en tiempo real contra las 3 fuentes del BCRA:
    1. Cheque Denunciado (por banco y número)
    2. Central de Deudores (situación crediticia del librador)
    3. Cheques Rechazados (historial y cheques impagos)
    Aplica el motor de reglas de Presea y guarda la auditoría para respaldo.
    """
    if getattr(request.state, "user", None):
        req.usuario_auditor = request.state.user["nombre_completo"]
    valido, clean_cuit = validar_cuit(req.cuit)
    if not valido:
        raise HTTPException(status_code=400, detail=f"CUIT inválido: {clean_cuit}")

    try:
        nro_ch_int = int("".join(filter(str.isdigit, req.numero_cheque)))
    except Exception:
        raise HTTPException(status_code=400, detail="El número de cheque debe contener dígitos válidos.")

    suc_res, cta_res = _resolver_sucursal_cuenta(req.sucursal, req.numero_cuenta, req.cmc7)

    # Resolver CUIT del cliente / endosante (explícito o buscado en catálogo clientes_presea)
    clean_end = ""
    cuit_end_raw = (req.cuit_endosante or "").strip()
    if not cuit_end_raw and req.cliente_presea:
        try:
            cands = buscar_clientes(req.cliente_presea.strip(), limit=5)
            nom_norm = req.cliente_presea.strip().upper()
            for c in cands:
                if (c.get("nombre") or "").strip().upper() == nom_norm and c.get("cuit"):
                    cuit_end_raw = str(c["cuit"])
                    break
            if not cuit_end_raw and len(cands) == 1 and cands[0].get("cuit"):
                cuit_end_raw = str(cands[0]["cuit"])
        except Exception:
            pass

    if cuit_end_raw:
        ok_end, res_end = validar_cuit(cuit_end_raw)
        if ok_end and res_end != clean_cuit:
            clean_end = res_end

    # Consultas paralelas al BCRA (Denuncia + Librador + Cliente/Endosante si aplica)
    task_denuncia = bcra.consultar_cheque_denunciado(
        req.codigo_entidad, nro_ch_int, sucursal=suc_res, numero_cuenta=cta_res
    )
    task_perfil = bcra.consultar_perfil_cuit_completo(clean_cuit)

    if clean_end:
        task_endosante = bcra.consultar_perfil_cuit_completo(clean_end)
        denuncia_data, perfil_cuit, perfil_endosante = await asyncio.gather(
            task_denuncia, task_perfil, task_endosante
        )
    else:
        denuncia_data, perfil_cuit = await asyncio.gather(task_denuncia, task_perfil)
        perfil_endosante = None

    # Evaluación de reglas de negocio Presea (Librador + Denuncia)
    dictamen = RulesEngine.evaluar_cheque(
        cuit=clean_cuit,
        codigo_entidad=req.codigo_entidad,
        numero_cheque=nro_ch_int,
        monto=req.monto,
        denuncia_data=denuncia_data,
        perfil_cuit=perfil_cuit
    )

    # Doble control BCRA sobre el Cliente / Endosante (cheque de terceros)
    endosante_resumen = None
    if perfil_endosante:
        e_deud = perfil_endosante.get("deudores", {})
        e_rech = perfil_endosante.get("rechazados", {})
        e_sit = int(e_deud.get("max_situacion", 1) or 1)
        e_juicios = int(e_deud.get("cant_embargos_juicios", 0) or 0) + int(e_rech.get("cant_rechazos_con_juicio", 0) or 0)
        e_rech_tot = int(e_rech.get("total_rechazados", 0) or 0)
        e_impagos = int(e_rech.get("total_impagos", 0) or 0)
        e_monto_imp = float(e_rech.get("monto_total_impago", 0.0) or 0.0)
        e_denom = (
            perfil_endosante.get("denominacion")
            if perfil_endosante.get("denominacion") and perfil_endosante.get("denominacion") != "Razón Social No Especificada"
            else (req.cliente_presea or clean_end)
        )
        e_alerta = (e_sit >= 3) or (e_juicios > 0) or (e_impagos > 0)
        endosante_resumen = {
            "cuit": clean_end,
            "denominacion": e_denom,
            "max_situacion": e_sit,
            "total_embargos_juicios": e_juicios,
            "total_rechazados": e_rech_tot,
            "total_impagos": e_impagos,
            "monto_impagos": e_monto_imp,
            "alerta": e_alerta,
        }
        if e_alerta:
            dictamen["motivos_observacion"].append(
                f"⚠️ CLIENTE / ENDOSANTE EN ALERTA ({e_denom} — CUIT {clean_end}): "
                f"Sit. {e_sit}, {e_juicios} juicio(s)/embargo(s) y {e_rech_tot} cheques rechazados ({e_impagos} impagos)."
            )
            if dictamen["resultado"] == "APROBADO":
                dictamen["resultado"] = "OBSERVADO"
                dictamen["nivel_riesgo"] = "MEDIO"
                dictamen["color"] = "amarillo"
                dictamen["recomendacion"] = (
                    "PRECAUCIÓN / AUTORIZACIÓN: El librador está conforme, pero el Cliente / Endosante presenta alertas en el BCRA. "
                    "Requiere aprobación de Tesorería antes de emitir recibo en Presea ERP."
                )
                dictamen["frase_diagnostico_directa"] = (
                    f"⚠️ ATENCIÓN CLIENTE/ENDOSANTE: El librador ({perfil_cuit.get('denominacion')}) está OK, "
                    f"pero el cliente {e_denom} (CUIT {clean_end}) registra Sit. {e_sit}, "
                    f"{e_juicios} embargos/juicios y {e_rech_tot} cheques rechazados ({e_impagos} impagos). "
                    f"REVISAR CON TESORERÍA antes de emitir recibo en Presea."
                )
        else:
            dictamen["puntos_favorables"].append(
                f"✅ Cliente / Endosante verificado en BCRA ({e_denom} — CUIT {clean_end}): Situación {e_sit}, 0 juicios, 0 impagos."
            )

    # Resolver nombre del banco si no vino
    nombre_banco = req.nombre_banco
    if not nombre_banco:
        bancos = await bcra.get_entidades()
        for b in bancos:
            if b.get("codigoEntidad") == req.codigo_entidad:
                nombre_banco = b.get("denominacion", f"Banco {req.codigo_entidad}")
                break
        if not nombre_banco:
            nombre_banco = f"Entidad #{req.codigo_entidad}"

    denominacion = perfil_cuit.get("denominacion") or req.cliente_presea or "Razón Social No Especificada"

    # Persistir auditoría en base de datos
    datos_guardar = {
        "cuit": clean_cuit,
        "denominacion": denominacion,
        "codigo_entidad": req.codigo_entidad,
        "nombre_banco": nombre_banco,
        "numero_cheque": str(nro_ch_int),
        "monto": req.monto,
        "fecha_vto": req.fecha_vto,
        "cliente_presea": req.cliente_presea,
        "cuit_endosante": clean_end or req.cuit_endosante or "",
        "resultado": dictamen["resultado"],
        "nivel_riesgo": dictamen["nivel_riesgo"],
        "esta_denunciado": dictamen["esta_denunciado"],
        "max_situacion": dictamen["max_situacion"],
        "total_impagos": dictamen["total_impagos"],
        "monto_impagos": dictamen["monto_impagos"],
        "total_embargos_juicios": dictamen.get("total_embargos_juicios", 0),
        "total_rechazados": dictamen.get("total_rechazados", 0),
        "frase_diagnostico": dictamen.get("frase_diagnostico_directa", ""),
        "detalle_json": {
            "dictamen": dictamen,
            "denuncia_data": denuncia_data,
            "perfil_cuit": perfil_cuit,
            "endosante_bcra": endosante_resumen,
        },
        "usuario_auditor": req.usuario_auditor,
        "observaciones": req.observaciones
    }

    registro = guardar_auditoria(datos_guardar)

    return {
        "id": registro["id"],
        "uuid": registro["uuid"],
        "fecha_auditoria": registro["fecha_auditoria"],
        "cuit": clean_cuit,
        "denominacion": denominacion,
        "codigo_entidad": req.codigo_entidad,
        "nombre_banco": nombre_banco,
        "numero_cheque": str(nro_ch_int),
        "monto": req.monto,
        "fecha_vto": req.fecha_vto,
        "cliente_presea": req.cliente_presea,
        "cuit_endosante": clean_end or "",
        "dictamen": dictamen,
        "denuncia": denuncia_data,
        "perfil_cuit": perfil_cuit,
        "endosante_bcra": endosante_resumen,
    }


@app.post("/api/auditar-masivo")
async def auditar_masivo(req: AuditoriaMasivaRequest, request: Request):
    """
    Auditoría masiva de cartera de cheques en lote.
    Ejecuta las consultas concurrentemente y devuelve un resumen consolidado.
    """
    if getattr(request.state, "user", None):
        req.usuario_auditor = request.state.user["nombre_completo"]
    if not req.cheques:
        raise HTTPException(status_code=400, detail="La lista de cheques está vacía.")

    lote_info = None
    lote_id = None
    if req.lote_meta:
        lote_info = crear_lote_bancario(
            filename=req.lote_meta.filename,
            banco_origen=req.lote_meta.banco_origen or "Archivo Bancario",
            delimiter=req.lote_meta.delimiter or ";",
            header_rows=req.lote_meta.header_rows or [],
        )
        lote_id = lote_info["id"]

    bancos = await bcra.get_entidades()
    bancos_map = {b["codigoEntidad"]: b.get("denominacion", "") for b in bancos}

    async def procesar_uno(ch: ItemLote):
        valido, clean_cuit = validar_cuit(ch.cuit)
        if not valido:
            return {
                "valido": False,
                "error": f"CUIT inválido ({ch.cuit}): {clean_cuit}",
                "original": ch.dict()
            }
        try:
            nro_ch_int = int("".join(filter(str.isdigit, ch.numero_cheque)))
        except Exception:
            return {
                "valido": False,
                "error": f"Nro de cheque inválido: {ch.numero_cheque}",
                "original": ch.dict()
            }

        nombre_banco = ch.nombre_banco or bancos_map.get(ch.codigo_entidad, f"Banco {ch.codigo_entidad}")

        suc_res, cta_res = _resolver_sucursal_cuenta(ch.sucursal, ch.numero_cuenta, ch.cmc7)
        task_denuncia = bcra.consultar_cheque_denunciado(
            ch.codigo_entidad, nro_ch_int, sucursal=suc_res, numero_cuenta=cta_res
        )
        task_perfil = bcra.consultar_perfil_cuit_completo(clean_cuit)

        # Doble control si es un cheque de terceros endosado por un cliente distinto al librador
        clean_end = ""
        if ch.cuit_endosante:
            ok_end, res_end = validar_cuit(ch.cuit_endosante)
            if ok_end and res_end != clean_cuit:
                clean_end = res_end

        if clean_end:
            task_endosante = bcra.consultar_perfil_cuit_completo(clean_end)
            denuncia_data, perfil_cuit, perfil_endosante = await asyncio.gather(
                task_denuncia, task_perfil, task_endosante
            )
        else:
            denuncia_data, perfil_cuit = await asyncio.gather(task_denuncia, task_perfil)
            perfil_endosante = None

        # Si el BCRA no devolvió denominación del librador, usar la que trajo el banco (ej. Galicia)
        if ch.razon_social_librador and (
            not perfil_cuit.get("denominacion")
            or perfil_cuit.get("denominacion") == "Razón Social No Especificada"
        ):
            perfil_cuit["denominacion"] = ch.razon_social_librador

        dictamen = RulesEngine.evaluar_cheque(
            cuit=clean_cuit,
            codigo_entidad=ch.codigo_entidad,
            numero_cheque=nro_ch_int,
            monto=ch.monto,
            denuncia_data=denuncia_data,
            perfil_cuit=perfil_cuit
        )

        # Evaluar resumen del Endosante/Cliente si es cheque de terceros
        endosante_resumen = None
        if perfil_endosante:
            e_deud = perfil_endosante.get("deudores", {})
            e_rech = perfil_endosante.get("rechazados", {})
            e_sit = int(e_deud.get("max_situacion", 1) or 1)
            e_juicios = int(e_deud.get("cant_embargos_juicios", 0) or 0) + int(e_rech.get("cant_rechazos_con_juicio", 0) or 0)
            e_rech_tot = int(e_rech.get("total_rechazados", 0) or 0)
            e_impagos = int(e_rech.get("total_impagos", 0) or 0)
            e_denom = (
                perfil_endosante.get("denominacion")
                if perfil_endosante.get("denominacion") and perfil_endosante.get("denominacion") != "Razón Social No Especificada"
                else (ch.nombre_endosante or ch.cliente_presea or clean_end)
            )
            e_alerta = (e_sit >= 3) or (e_juicios > 0) or (e_impagos > 0)
            endosante_resumen = {
                "cuit": clean_end,
                "denominacion": e_denom,
                "max_situacion": e_sit,
                "total_embargos_juicios": e_juicios,
                "total_rechazados": e_rech_tot,
                "total_impagos": e_impagos,
                "alerta": e_alerta,
            }
            # Si el librador dio APROBADO pero el endosante tiene alertas graves, elevar a OBSERVADO
            if dictamen["resultado"] == "APROBADO" and e_alerta:
                dictamen["resultado"] = "OBSERVADO"
                dictamen["nivel_riesgo"] = "MEDIO"
                dictamen["frase_diagnostico_directa"] = (
                    f"⚠️ ATENCIÓN ENDOSANTE: El librador ({perfil_cuit.get('denominacion')}) está OK, "
                    f"pero el cliente endosante {e_denom} (CUIT {clean_end}) registra Sit. {e_sit}, "
                    f"{e_juicios} embargos/juicios y {e_rech_tot} cheques rechazados ({e_impagos} impagos). "
                    f"REVISAR CON TESORERÍA antes de aceptar."
                )

        denominacion = (
            perfil_cuit.get("denominacion")
            if perfil_cuit.get("denominacion") and perfil_cuit.get("denominacion") != "Razón Social No Especificada"
            else (ch.razon_social_librador or ch.cliente_presea or "S/D")
        )
        cliente_presea_final = ch.nombre_endosante or ch.cliente_presea or denominacion

        reg = guardar_auditoria({
            "cuit": clean_cuit,
            "denominacion": denominacion,
            "codigo_entidad": ch.codigo_entidad,
            "nombre_banco": nombre_banco,
            "numero_cheque": str(nro_ch_int),
            "monto": ch.monto,
            "fecha_vto": ch.fecha_vto,
            "cliente_presea": cliente_presea_final,
            "resultado": dictamen["resultado"],
            "nivel_riesgo": dictamen["nivel_riesgo"],
            "esta_denunciado": dictamen["esta_denunciado"],
            "max_situacion": dictamen["max_situacion"],
            "total_impagos": dictamen["total_impagos"],
            "monto_impagos": dictamen["monto_impagos"],
            "total_embargos_juicios": dictamen.get("total_embargos_juicios", 0),
            "total_rechazados": dictamen.get("total_rechazados", 0),
            "frase_diagnostico": dictamen.get("frase_diagnostico_directa", ""),
            "lote_id": lote_id,
            "raw_row": ch.raw_row,
            "cuit_endosante": clean_end or ch.cuit_endosante or "",
            "detalle_json": {
                "dictamen": dictamen,
                "denuncia_data": denuncia_data,
                "perfil_cuit": perfil_cuit,
                "endosante_bcra": endosante_resumen,
            },
            "usuario_auditor": req.usuario_auditor,
            "observaciones": f"Cheque de terceros endosado por {cliente_presea_final}" if endosante_resumen else "Auditoría en lote masivo"
        })

        return {
            "valido": True,
            "id": reg["id"],
            "uuid": reg["uuid"],
            "fecha_auditoria": reg["fecha_auditoria"],
            "cuit": clean_cuit,
            "denominacion": denominacion,
            "codigo_entidad": ch.codigo_entidad,
            "nombre_banco": nombre_banco,
            "numero_cheque": str(nro_ch_int),
            "monto": ch.monto,
            "fecha_vto": ch.fecha_vto,
            "cliente_presea": cliente_presea_final,
            "endosante_bcra": endosante_resumen,
            "resultado": dictamen["resultado"],
            "nivel_riesgo": dictamen["nivel_riesgo"],
            "frase_diagnostico": dictamen.get("frase_diagnostico_directa", ""),
            "total_embargos_juicios": dictamen.get("total_embargos_juicios", 0),
            "total_rechazados": dictamen.get("total_rechazados", 0),
            "monto_rechazos_total": dictamen.get("monto_rechazos_total", 0.0),
            "monto_impagos": dictamen.get("monto_impagos", 0.0),
            "total_pagados": perfil_cuit.get("rechazados", {}).get("total_pagados", 0),
            "cantidad_entidades": perfil_cuit.get("deudores", {}).get("cantidad_entidades", 0),
            "total_deuda_miles": perfil_cuit.get("deudores", {}).get("total_deuda_miles", 0.0),
            "dias_atraso_max": perfil_cuit.get("deudores", {}).get("dias_atraso_max", 0),
            "recomendacion": dictamen["recomendacion"],
            "esta_denunciado": dictamen["esta_denunciado"],
            "max_situacion": dictamen["max_situacion"],
            "total_impagos": dictamen["total_impagos"]
        }

    # Procesar con semáforo de concurrencia para cuidar la conexión
    semaphore = asyncio.Semaphore(5)

    async def worker(item):
        async with semaphore:
            return await procesar_uno(item)

    resultados = await asyncio.gather(*(worker(ch) for ch in req.cheques))

    tot_aprobados = sum(1 for r in resultados if r.get("resultado") == "APROBADO")
    tot_observados = sum(1 for r in resultados if r.get("resultado") == "OBSERVADO")
    tot_rechazados = sum(1 for r in resultados if r.get("resultado") == "RECHAZADO")
    tot_errores = sum(1 for r in resultados if not r.get("valido"))

    monto_total = sum(r.get("monto", 0.0) for r in resultados if r.get("valido"))
    monto_aprobado = sum(r.get("monto", 0.0) for r in resultados if r.get("resultado") == "APROBADO")
    monto_riesgo = sum(r.get("monto", 0.0) for r in resultados if r.get("resultado") in ["OBSERVADO", "RECHAZADO"])

    return {
        "lote_id": lote_id,
        "lote_uuid": lote_info["lote_uuid"] if lote_info else None,
        "total_procesados": len(resultados),
        "aprobados": tot_aprobados,
        "observados": tot_observados,
        "rechazados": tot_rechazados,
        "errores": tot_errores,
        "monto_total": monto_total,
        "monto_aprobado": monto_aprobado,
        "monto_riesgo": monto_riesgo,
        "items": resultados
    }


# ==============================================================================
#  LOTES BANCARIOS: EXPORTAR CSV IDÉNTICO AL BANCO SOLO CON APROBADOS
# ==============================================================================

@app.get("/api/lotes")
async def get_lotes_bancarios(limite: int = Query(20)):
    """Lista los archivos bancarios procesados para volver a descargar el CSV de aprobados."""
    return {"lotes": listar_lotes_bancarios(limite=limite)}


@app.get("/api/lotes/{lote_id}/exportar-aprobados")
async def exportar_csv_aprobados_lote(lote_id: int):
    """
    Genera y descarga un archivo CSV EXACTAMENTE IGUAL al que dio el banco
    (mismas filas de encabezado, mismo delimitador y mismas columnas originales),
    pero conteniendo ÚNICAMENTE los cheques APROBADOS (automáticos + aprobados manualmente).
    """
    datos = obtener_datos_exportacion_lote(lote_id)
    if not datos:
        raise HTTPException(status_code=404, detail="Lote bancario no encontrado.")

    delim = datos["delimiter"] or ";"
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, delimiter=delim, lineterminator="\r\n")

    for h_row in datos["header_rows"]:
        writer.writerow(h_row)

    for row in datos["filas_aprobadas"]:
        writer.writerow(row)

    orig_name = datos["filename"] or "cheques.csv"
    base_name = os.path.splitext(orig_name)[0]
    safe_base = "".join(c if c.isalnum() or c in ("-", "_", " ", ".") else "_" for c in base_name).strip()
    out_filename = f"{safe_base}_APROBADOS.csv"

    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{out_filename}"'},
    )


# ==============================================================================
#  BANDEJA DE INVESTIGACIÓN (CHEQUES NO APROBADOS / OBSERVADOS / RECHAZADOS)
# ==============================================================================

@app.get("/api/investigacion")
async def get_cheques_investigacion(
    estado: str = Query("EN_INVESTIGACION", description="EN_INVESTIGACION | APROBADO_MANUAL | RECHAZADO_DEFINITIVO | TODOS"),
    fecha: Optional[str] = Query(None, description="Fecha del día YYYY-MM-DD o TODAS"),
    fecha_desde: Optional[str] = Query(None, description="Inicio de rango YYYY-MM-DD"),
    fecha_hasta: Optional[str] = Query(None, description="Fin de rango YYYY-MM-DD"),
):
    """Lista los cheques frenados (No Aprobados) filtrados por fecha o rango."""
    return {
        "cheques": listar_cheques_en_investigacion(
            estado_filtro=estado,
            limite=300,
            fecha=fecha,
            fecha_desde=fecha_desde,
            fecha_hasta=fecha_hasta,
        )
    }


@app.post("/api/investigacion/{cheque_id}/resolver")
async def resolver_cheque_investigacion(cheque_id: int, req: ResolverInvestigacionRequest, request: Request):
    """
    Permite guardar notas de investigación, aprobar manualmente un cheque frenado
    (para que pase a incluirse en el CSV de Aprobados del banco) o confirmar su rechazo/devolución.
    """
    actor = request.state.user["nombre_completo"] if getattr(request.state, "user", None) else (req.usuario or "Tesorería")
    res = resolver_investigacion_cheque(
        cheque_id=cheque_id,
        decision=req.decision,
        notas=req.notas or "",
        usuario=actor,
    )
    if not res:
        raise HTTPException(status_code=404, detail="Cheque no encontrado o decisión inválida.")
    return {"exito": True, "cheque": res}


@app.get("/api/cheques")
async def get_cheques(
    estado: Optional[str] = Query("TODOS", description="Filtro por resultado o estado presea"),
    busqueda: Optional[str] = Query(None, description="Término de búsqueda"),
    fecha: Optional[str] = Query(None, description="Fecha del día YYYY-MM-DD o TODAS"),
    fecha_desde: Optional[str] = Query(None, description="Inicio de rango YYYY-MM-DD"),
    fecha_hasta: Optional[str] = Query(None, description="Fin de rango YYYY-MM-DD"),
    limite: int = Query(200, description="Cantidad máxima")
):
    """Lista los cheques auditados filtrados por fecha o rango para la bandeja Presea."""
    return {
        "cheques": listar_cheques(
            filtro_estado=estado,
            busqueda=busqueda,
            limite=limite,
            fecha=fecha,
            fecha_desde=fecha_desde,
            fecha_hasta=fecha_hasta,
        )
    }


@app.delete("/api/cheques")
async def delete_cheques(
    fecha: Optional[str] = Query(None, description="Fecha YYYY-MM-DD o TODAS"),
    fecha_desde: Optional[str] = Query(None, description="Inicio de rango YYYY-MM-DD"),
    fecha_hasta: Optional[str] = Query(None, description="Fin de rango YYYY-MM-DD"),
    todos: bool = Query(False, description="Si true, borra TODO el historial de cheques y lotes"),
):
    """Elimina todos los cheques (o los del período seleccionado) para evitar duplicados al re-auditar lotes."""
    eliminados = borrar_cheques(
        fecha=fecha,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        todos=todos,
    )
    return {"exito": True, "eliminados": eliminados}


@app.delete("/api/cheques/{cheque_id}")
async def delete_cheque_individual(cheque_id: int):
    """Elimina un cheque auditado puntual por ID."""
    ok = borrar_cheque_por_id(cheque_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Cheque no encontrado.")
    return {"exito": True, "id": cheque_id}


@app.get("/api/cheques/{cheque_id}")
async def get_cheque_detalle(cheque_id: int):
    """Obtiene el detalle completo de una auditoría por ID."""
    ch = obtener_cheque_por_id(cheque_id)
    if not ch:
        raise HTTPException(status_code=404, detail="Cheque auditado no encontrado.")
    return ch


@app.post("/api/cheques/{cheque_id}/marcar-recibo")
async def marcar_recibo(cheque_id: int, req: ReciboPreseaRequest, request: Request):
    """
    Registra que el cheque ya fue imputado en un recibo oficial de Presea ERP.
    """
    actor = request.state.user["nombre_completo"] if getattr(request.state, "user", None) else (req.usuario or "Tesorería")
    ok = actualizar_recibo_presea(cheque_id, req.nro_recibo, actor)
    if not ok:
        raise HTTPException(status_code=404, detail="No se pudo actualizar el cheque.")
    return {"exito": True, "mensaje": f"Cheque vinculado exitosamente al recibo de Presea {req.nro_recibo}"}


@app.get("/api/metricas")
async def get_metricas(
    fecha: Optional[str] = Query(None, description="Fecha del día YYYY-MM-DD o TODAS (default: hoy AR)"),
    fecha_desde: Optional[str] = Query(None, description="Inicio de rango YYYY-MM-DD"),
    fecha_hasta: Optional[str] = Query(None, description="Fin de rango YYYY-MM-DD"),
):
    """Métricas diarias o por período elegido para el panel de control de tesorería."""
    return obtener_metricas_dashboard(fecha=fecha, fecha_desde=fecha_desde, fecha_hasta=fecha_hasta)


@app.get("/api/clientes")
async def get_clientes(q: str = Query("", description="Búsqueda de clientes Presea")):
    """Búsqueda rápida en el padrón de clientes de Presea."""
    if not q or len(q) < 2:
        return {"clientes": []}
    return {"clientes": buscar_clientes(q, limite=15)}


@app.get("/api/exportar-csv")
async def exportar_csv(
    estado: Optional[str] = "TODOS",
    fecha: Optional[str] = None,
    fecha_desde: Optional[str] = None,
    fecha_hasta: Optional[str] = None,
):
    """Exporta los cheques auditados del día o período a CSV compatible con Microsoft Excel (UTF-8 con BOM)."""
    cheques = listar_cheques(
        filtro_estado=estado,
        limite=5000,
        fecha=fecha,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
    )

    output = io.StringIO()
    # Escribir BOM para que Excel en Windows y Mac reconozca acentos automáticamente
    output.write("\ufeff")
    writer = csv.writer(output, delimiter=";")

    writer.writerow([
        "ID_Auditoria", "UUID", "Fecha_Auditoria", "CUIT_Librador", "Razon_Social",
        "Banco", "Nro_Cheque", "Monto", "Fecha_Vto", "Cliente_Presea",
        "Dictamen_BCRA", "Nivel_Riesgo", "Denunciado_BCRA", "Max_Situacion_BCRA",
        "Juicios_Embargos", "Cheques_Rechazados_Total", "Cheques_Impagos",
        "Diagnostico_Directo", "Estado_Presea", "Nro_Recibo_Presea", "Fecha_Recibo_Presea"
    ])

    for ch in cheques:
        writer.writerow([
            ch.get("id"),
            ch.get("uuid"),
            ch.get("fecha_auditoria"),
            ch.get("cuit"),
            ch.get("denominacion"),
            ch.get("nombre_banco"),
            ch.get("numero_cheque"),
            f"{ch.get('monto', 0.0):.2f}".replace(".", ","),
            ch.get("fecha_vto") or "",
            ch.get("cliente_presea") or "",
            ch.get("resultado"),
            ch.get("nivel_riesgo"),
            "SI" if ch.get("esta_denunciado") else "NO",
            ch.get("max_situacion"),
            ch.get("total_embargos_juicios") or 0,
            ch.get("total_rechazados") or 0,
            ch.get("total_impagos"),
            ch.get("frase_diagnostico") or "",
            ch.get("estado_presea"),
            ch.get("nro_recibo_presea") or "",
            ch.get("fecha_recibo_presea") or ""
        ])

    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=Auditoria_Cheques_Presea_{estado}.csv"}
    )


@app.get("/api/certificado/{uuid_code}", response_class=HTMLResponse)
async def ver_certificado(uuid_code: str):
    """
    Genera un Certificado Oficial de Validación BCRA imprimible en PDF/A4
    con el detalle real por entidad bancaria, cheques rechazados y cliente endosante.
    """
    import html as html_lib

    ch = obtener_cheque_por_uuid(uuid_code)
    if not ch:
        return HTMLResponse("<h2>Certificado no encontrado</h2>", status_code=404)

    def _esc(v: Any) -> str:
        return html_lib.escape(str(v if v is not None else ""))

    def _fmt_pesos(val: float) -> str:
        return f"${val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

    def _fmt_miles_a_pesos(miles: float) -> str:
        return f"${(miles * 1000.0):,.0f}".replace(",", ".")

    def _fmt_periodo(per: str) -> str:
        s = str(per or "").strip()
        if len(s) == 6 and s.isdigit():
            return f"{s[4:6]}/{s[:4]}"
        return s or "S/D"

    color_banner = "#10b981" if ch["resultado"] == "APROBADO" else ("#f59e0b" if ch["resultado"] == "OBSERVADO" else "#ef4444")

    det_dict = ch.get("detalle_json") or {}
    if isinstance(det_dict, str):
        try:
            det_dict = json.loads(det_dict)
        except Exception:
            det_dict = {}

    den_info = det_dict.get("denuncia_data") or {}
    perfil = det_dict.get("perfil_cuit") or {}
    deud_info = perfil.get("deudores") or {}
    rech_info = perfil.get("rechazados") or {}

    est_den = den_info.get("estado_denuncia") or ("CONFIRMADA" if ch.get("esta_denunciado") else "SIN_DENUNCIAS")
    det_den_txt = den_info.get("detalles_texto") or ""
    if est_den == "CONFIRMADA" or ch.get("esta_denunciado"):
        linea_denuncia = f"⛔ DENUNCIADO POR EXTRAVÍO/ROBO ({_esc(det_den_txt)})" if det_den_txt else "⛔ DENUNCIADO POR EXTRAVÍO/ROBO"
    elif est_den == "VERIFICAR_SUCURSAL":
        linea_denuncia = f"✅ Sin denuncia confirmada (nota informativa: en BCRA el N° {_esc(ch['numero_cheque'])} tiene homónimos en otras cuentas: {_esc(det_den_txt)})."
    elif est_den == "OTRA_CUENTA":
        linea_denuncia = f"✅ Sin denuncias para esta sucursal/cuenta (homónimos solo en otras cuentas: {_esc(det_den_txt)})."
    else:
        linea_denuncia = "✅ Sin denuncia de robo ni extravío en BCRA."

    # Datos de sucursal / cuenta si se informaron
    suc_cons = den_info.get("sucursal_consultada")
    cta_cons = den_info.get("cuenta_consultada")
    extra_banco_sub = ""
    if suc_cons is not None or cta_cons:
        partes_sc = []
        if suc_cons is not None:
            partes_sc.append(f"Suc. {suc_cons}")
        if cta_cons:
            partes_sc.append(f"Cta. {cta_cons}")
        extra_banco_sub = f" • {' / '.join(partes_sc)}"

    # Resumen Central de Deudores con período y deuda real
    periodo_bcra = _fmt_periodo(deud_info.get("periodo", ""))
    entidades_bcra = deud_info.get("entidades") or []
    deuda_miles = float(deud_info.get("total_deuda_miles", 0.0) or 0.0)
    dias_atraso = int(deud_info.get("dias_atraso_max", 0) or 0)
    resumen_deudores_extra = (
        f" · Período BCRA: <strong>{_esc(periodo_bcra)}</strong>"
        f" · {len(entidades_bcra)} entidad(es)"
        f" · Deuda informada: <strong>{_fmt_miles_a_pesos(deuda_miles)}</strong>"
        + (f" · Atraso máx.: {dias_atraso} días" if dias_atraso > 0 else "")
    )

    # Tabla real de entidades en Central de Deudores BCRA
    tabla_deudores_html = ""
    if entidades_bcra:
        ents_ord = sorted(entidades_bcra, key=lambda x: (int(x.get("situacion") or 1), float(x.get("monto") or 0.0)), reverse=True)
        filas_ent = []
        for e in ents_ord[:15]:
            sit_e = int(e.get("situacion") or 1)
            sit_color = "#16a34a" if sit_e == 1 else ("#d97706" if sit_e == 2 else "#dc2626")
            m_pesos = _fmt_miles_a_pesos(float(e.get("monto") or 0.0))
            dias_e = int(e.get("diasAtrasoPago") or 0)
            jud_txt = "SÍ" if e.get("procesoJud") else "No"
            filas_ent.append(
                f"<tr>"
                f"<td style='padding:6px 8px; border-bottom:1px solid #e2e8f0;'>{_esc(e.get('entidad', 'S/D'))}</td>"
                f"<td style='padding:6px 8px; border-bottom:1px solid #e2e8f0; text-align:center; font-weight:700; color:{sit_color};'>Sit. {sit_e}</td>"
                f"<td style='padding:6px 8px; border-bottom:1px solid #e2e8f0; text-align:right; font-family:monospace;'>{m_pesos}</td>"
                f"<td style='padding:6px 8px; border-bottom:1px solid #e2e8f0; text-align:center;'>{dias_e} d</td>"
                f"<td style='padding:6px 8px; border-bottom:1px solid #e2e8f0; text-align:center;'>{jud_txt}</td>"
                f"</tr>"
            )
        mas_ents = f"<div style='font-size:11px; color:#64748b; margin-top:4px;'>Mostrando 15 de {len(ents_ord)} entidades informadas por el BCRA.</div>" if len(ents_ord) > 15 else ""
        tabla_deudores_html = f"""
        <div style="margin-bottom: 18px;">
            <h4 style="margin:0 0 8px 0; font-size:13px; text-transform:uppercase; color:#0f172a; letter-spacing:0.4px;">
                Detalle Central de Deudores BCRA — Período {_esc(periodo_bcra)} (Total: {_fmt_miles_a_pesos(deuda_miles)})
            </h4>
            <table style="width:100%; border-collapse:collapse; font-size:12px; border:1px solid #e2e8f0;">
                <thead>
                    <tr style="background:#f8fafc; color:#475569; text-align:left;">
                        <th style="padding:6px 8px; border-bottom:1px solid #cbd5e1;">Entidad Financiera</th>
                        <th style="padding:6px 8px; border-bottom:1px solid #cbd5e1; text-align:center;">Situación</th>
                        <th style="padding:6px 8px; border-bottom:1px solid #cbd5e1; text-align:right;">Deuda Informada</th>
                        <th style="padding:6px 8px; border-bottom:1px solid #cbd5e1; text-align:center;">Atraso</th>
                        <th style="padding:6px 8px; border-bottom:1px solid #cbd5e1; text-align:center;">Proc. Jud.</th>
                    </tr>
                </thead>
                <tbody>{''.join(filas_ent)}</tbody>
            </table>
            {mas_ents}
        </div>
        """

    # Tabla real de Cheques Rechazados en BCRA (solo si tiene)
    cheques_rech_lista = rech_info.get("cheques") or []
    tabla_rechazados_html = ""
    if cheques_rech_lista:
        filas_r = []
        for r in cheques_rech_lista[:12]:
            est_pago = f"Pagado ({_esc(r.get('fechaPago'))})" if r.get("pagado") else "<strong style='color:#dc2626;'>IMPAGO</strong>"
            filas_r.append(
                f"<tr>"
                f"<td style='padding:5px 8px; border-bottom:1px solid #e2e8f0; font-family:monospace;'>{_esc(r.get('nroCheque', '—'))}</td>"
                f"<td style='padding:5px 8px; border-bottom:1px solid #e2e8f0;'>{_esc(r.get('fechaRechazo', '—'))}</td>"
                f"<td style='padding:5px 8px; border-bottom:1px solid #e2e8f0;'>{_esc(r.get('causal', '—'))}</td>"
                f"<td style='padding:5px 8px; border-bottom:1px solid #e2e8f0; text-align:right; font-family:monospace;'>{_fmt_pesos(float(r.get('monto') or 0.0))}</td>"
                f"<td style='padding:5px 8px; border-bottom:1px solid #e2e8f0; text-align:center;'>{est_pago}</td>"
                f"</tr>"
            )
        mas_r = f"<div style='font-size:11px; color:#64748b; margin-top:4px;'>Mostrando 12 de {len(cheques_rech_lista)} cheques rechazados en el historial BCRA.</div>" if len(cheques_rech_lista) > 12 else ""
        tabla_rechazados_html = f"""
        <div style="margin-bottom: 18px;">
            <h4 style="margin:0 0 8px 0; font-size:13px; text-transform:uppercase; color:#b91c1c; letter-spacing:0.4px;">
                Detalle Cheques Rechazados en BCRA ({len(cheques_rech_lista)} registro/s)
            </h4>
            <table style="width:100%; border-collapse:collapse; font-size:12px; border:1px solid #fecaca;">
                <thead>
                    <tr style="background:#fef2f2; color:#991b1b; text-align:left;">
                        <th style="padding:5px 8px; border-bottom:1px solid #fecaca;">N° Cheque</th>
                        <th style="padding:5px 8px; border-bottom:1px solid #fecaca;">Fecha Rechazo</th>
                        <th style="padding:5px 8px; border-bottom:1px solid #fecaca;">Causal</th>
                        <th style="padding:5px 8px; border-bottom:1px solid #fecaca; text-align:right;">Monto</th>
                        <th style="padding:5px 8px; border-bottom:1px solid #fecaca; text-align:center;">Estado</th>
                    </tr>
                </thead>
                <tbody>{''.join(filas_r)}</tbody>
            </table>
            {mas_r}
        </div>
        """

    # Cliente / Endosante (BCRA)
    end_info = det_dict.get("endosante_bcra") or None
    linea_endosante_html = ""
    cuit_cli_sub = f"CUIT: {_esc(end_info['cuit'])} • " if end_info else (f"CUIT: {_esc(ch['cuit_endosante'])} • " if ch.get("cuit_endosante") else "")
    if end_info:
        e_ico = "⚠️" if end_info.get("alerta") else "✅"
        linea_endosante_html = (
            f"<li><strong>Cliente / Endosante (BCRA — {_esc(end_info.get('denominacion', ''))} / CUIT {_esc(end_info.get('cuit', ''))}):</strong> "
            f"{e_ico} Situación {end_info.get('max_situacion', 1)} • "
            f"{end_info.get('total_embargos_juicios', 0)} juicio(s)/embargo(s) • "
            f"{end_info.get('total_rechazados', 0)} cheques rechazados ({end_info.get('total_impagos', 0)} impagos).</li>"
        )

    obs_txt = (ch.get("observaciones") or "").strip()
    obs_html = (
        f"<div style='margin-bottom:16px; padding:10px 14px; background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; font-size:12.5px;'>"
        f"<strong>Observaciones / Comprobante:</strong> {_esc(obs_txt)}</div>"
        if obs_txt and obs_txt != "Auditoría en lote masivo"
        else ""
    )

    html = f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
        <meta charset="UTF-8">
        <title>Certificado de Control BCRA — Cheque #{_esc(ch['numero_cheque'])}</title>
        <style>
            body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; margin: 28px; color: #1e293b; background: #fff; }}
            .cert-box {{ border: 2px solid #cbd5e1; border-radius: 12px; padding: 26px; max-width: 820px; margin: 0 auto; box-shadow: 0 4px 6px rgba(0,0,0,0.05); }}
            .header {{ display: flex; justify-content: space-between; border-bottom: 2px solid #e2e8f0; padding-bottom: 16px; }}
            .banner {{ background: {color_banner}; color: white; padding: 11px 18px; border-radius: 8px; text-align: center; font-size: 19px; font-weight: bold; margin: 18px 0; }}
            .grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-bottom: 18px; }}
            .item {{ background: #f8fafc; border: 1px solid #e2e8f0; padding: 12px 14px; border-radius: 8px; }}
            .label {{ font-size: 10.5px; text-transform: uppercase; color: #64748b; font-weight: 600; letter-spacing: 0.5px; }}
            .value {{ font-size: 15px; font-weight: 600; color: #0f172a; margin-top: 4px; }}
            .footer {{ border-top: 1px solid #e2e8f0; padding-top: 16px; font-size: 12px; color: #64748b; display: flex; justify-content: space-between; align-items: center; }}
            .print-btn {{ background: #0f172a; color: white; border: none; padding: 10px 20px; border-radius: 6px; cursor: pointer; font-weight: 600; }}
            @media print {{ .no-print {{ display: none; }} body {{ margin: 0; }} .cert-box {{ border: 1px solid #000; box-shadow: none; padding: 18px; }} }}
        </style>
    </head>
    <body>
        <div class="cert-box">
            <div class="header">
                <div>
                    <h2 style="margin:0; color:#0f172a;">CERTIFICADO DE AUDITORÍA BCRA</h2>
                    <p style="margin:4px 0 0 0; color:#64748b; font-size:13px;">Validación Pre-Recibo para Presea ERP • <strong>Palaversich y Cía. S.A.C.</strong></p>
                    <p style="margin:2px 0 0 0; color:#64748b; font-size:11.5px;">CUIT 30-52352296-1 • Álvarez Condarco 612, Pergamino, Buenos Aires</p>
                </div>
                <div style="text-align: right;">
                    <div style="font-family: monospace; font-size: 16px; font-weight: bold; color: #0f172a;">ID: {_esc(ch['uuid'])}</div>
                    <div style="font-size: 12px; color: #64748b;">Fecha (AR): {_esc(ch['fecha_auditoria'])}</div>
                </div>
            </div>

            <div class="banner">
                DICTAMEN BCRA: {_esc(ch['resultado'])} (RIESGO {_esc(ch['nivel_riesgo'])})
            </div>

            <div style="background: {'#fef2f2' if ch['resultado'] == 'RECHAZADO' else ('#fffbeb' if ch['resultado'] == 'OBSERVADO' else '#f0fdf4')}; border: 2px solid {color_banner}; padding: 14px; border-radius: 8px; margin-bottom: 16px;">
                <div style="font-size: 11px; font-weight: bold; color: {color_banner}; text-transform: uppercase; margin-bottom: 4px;">DIAGNÓSTICO EJECUTIVO PARA PRESEA:</div>
                <div style="font-size: 14.5px; font-weight: bold; color: #0f172a; line-height: 1.4;">
                    {_esc(ch.get('frase_diagnostico') or 'Cheque verificado contra el Banco Central.')}
                </div>
            </div>

            <div class="grid">
                <div class="item">
                    <div class="label">Librador / Firmante (BCRA)</div>
                    <div class="value">{_esc(ch['denominacion'])}</div>
                    <div style="font-size: 12.5px; color: #475569; margin-top:2px;">CUIT: {_esc(ch['cuit'])}</div>
                </div>
                <div class="item">
                    <div class="label">Cliente Asociado en Presea</div>
                    <div class="value">{_esc(ch['cliente_presea'] or 'Venta / Cobranza General')}</div>
                    <div style="font-size: 12.5px; color: #475569; margin-top:2px;">{cuit_cli_sub}Recibo Presea: {_esc(ch['nro_recibo_presea'] or 'Pendiente de emisión')}</div>
                </div>
                <div class="item">
                    <div class="label">Entidad Bancaria</div>
                    <div class="value">{_esc(ch['nombre_banco'])}</div>
                    <div style="font-size: 12.5px; color: #475569; margin-top:2px;">Código Entidad: {_esc(ch['codigo_entidad'])}{_esc(extra_banco_sub)}</div>
                </div>
                <div class="item">
                    <div class="label">Cheque &amp; Importe</div>
                    <div class="value">N° {_esc(ch['numero_cheque'])} — {_fmt_pesos(float(ch['monto'] or 0.0))}</div>
                    <div style="font-size: 12.5px; color: #475569; margin-top:2px;">Vto / Pago: {_esc(ch['fecha_vto'] or 'Cheque al día')}</div>
                </div>
            </div>

            <div style="background: #f1f5f9; border-left: 4px solid {color_banner}; padding: 13px 15px; border-radius: 0 8px 8px 0; margin-bottom: 18px;">
                <h4 style="margin:0 0 8px 0; color:#0f172a; font-size:14px;">Resumen de Consulta Oficial Banco Central:</h4>
                <ul style="margin:0; padding-left: 18px; font-size: 13px; line-height: 1.6; color:#334155;">
                    <li><strong>Denuncia de Cheque:</strong> {linea_denuncia}</li>
                    <li><strong>Juicios y Embargos:</strong> {ch.get('total_embargos_juicios') or 0} embargo(s) o cobro(s) judiciales bancarios.</li>
                    <li><strong>Central de Deudores BCRA:</strong> Calificación máxima: <strong>Situación {ch['max_situacion']}</strong>{resumen_deudores_extra}.</li>
                    <li><strong>Registro de Cheques Rechazados:</strong> {ch.get('total_rechazados') or 0} cheques rechazados en total ({ch['total_impagos']} impagos por {_fmt_pesos(float(ch['monto_impagos'] or 0.0))}).</li>
                    {linea_endosante_html}
                </ul>
            </div>

            {tabla_deudores_html}
            {tabla_rechazados_html}
            {obs_html}

            <div class="footer">
                <div>
                    <div>Auditor: <strong>{_esc(ch['usuario_auditor'])}</strong></div>
                    <div style="font-size: 11px; margin-top:2px;">Validado en tiempo real con api.bcra.gob.ar • Período BCRA {_esc(periodo_bcra)}</div>
                </div>
                <div class="no-print">
                    <button class="print-btn" onclick="window.print()">🖨️ Imprimir / Guardar PDF</button>
                </div>
            </div>
        </div>
    </body>
    </html>
    """
    return HTMLResponse(content=html)


class CMC7Request(BaseModel):
    cmc7: str = Field(..., description="Línea CMC7 de 29 dígitos del cheque físico")


# ==============================================================================
#  OPCIÓN 1: IMPORTACIÓN DE EXCEL / CSV DE BANCOS (SANTANDER, NACIÓN, GALICIA...)
# ==============================================================================

@app.post("/api/importar-banco")
async def importar_archivo_banco(
    file: UploadFile = File(...),
    banco_origen: Optional[str] = Form("AUTO"),
    codigo_banco_default: Optional[int] = Form(None),
):
    """
    Recibe un archivo .xlsx, .xls o .csv exportado desde el Home Banking Empresa
    de Palaversich (Santander, Banco Nación, Banco Galicia, Interbanking, etc.)
    y extrae todos los ECHEQs/cheques listos para auditar en masa contra el BCRA.
    """
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="El archivo recibido está vacío.")

    bancos_bcra = await bcra.get_entidades()
    resultado = parsear_archivo_bancario(
        filename=file.filename or "cheques.xlsx",
        content=content,
        bancos_bcra=bancos_bcra,
        banco_origen_forzado=banco_origen,
        codigo_banco_default=codigo_banco_default,
    )
    if not resultado.get("exito"):
        raise HTTPException(status_code=400, detail=resultado.get("error", "No se pudo procesar el archivo."))

    return resultado


# ==============================================================================
#  OPCIÓN 3: LECTURA DE CHEQUE FÍSICO (CMC7) Y COMPROBANTE PDF / IMAGEN (OCR)
# ==============================================================================

@app.post("/api/parsear-cmc7")
async def endpoint_parsear_cmc7(req: CMC7Request):
    """
    Decodifica la banda magnética CMC7 (29 dígitos) de un cheque físico argentino
    para extraer automáticamente Banco Emisor (código BCRA) y Número de Cheque.
    """
    parsed = parsear_cmc7(req.cmc7)
    if not parsed:
        raise HTTPException(
            status_code=400,
            detail="El código CMC7 debe tener 29 dígitos numéricos (ej: 07200450000781290300012345678).",
        )

    bancos_bcra = await bcra.get_entidades()
    cod, nombre = resolver_codigo_banco(parsed["codigo_entidad"], bancos_bcra)
    parsed["codigo_entidad"] = cod or parsed["codigo_entidad"]
    parsed["nombre_banco"] = nombre
    return parsed


@app.post("/api/extraer-documento")
async def endpoint_extraer_documento(file: UploadFile = File(...)):
    """
    Extrae automáticamente CUIT, Banco, N° de Cheque, Importe, Fecha de Pago y CMC7
    desde un comprobante PDF de ECHEQ o una foto/captura de cheque (JPG/PNG/HEIC)
    usando pypdf + Apple Vision OCR local.
    """
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="El archivo está vacío.")

    bancos_bcra = await bcra.get_entidades()
    resultado = analizar_documento_cheque(
        filename=file.filename or "documento.pdf",
        content=content,
        bancos_bcra=bancos_bcra,
    )
    if not resultado.get("exito"):
        raise HTTPException(status_code=400, detail=resultado.get("error", "No se pudo leer el documento."))

    return resultado


# ==============================================================================
#  OPCIÓN 2 (STANDBY): CONEXIÓN API CORPORATIVA DE BANCOS
# ==============================================================================

@app.get("/api/bancos-api-status")
async def get_bancos_api_status():
    """
    Estado de preparación de conectores API directos para las cuentas bancarias de Palaversich.
    En standby hasta recibir credenciales oficiales del banco.
    """
    return {
        "modo": "STANDBY",
        "mensaje": "Arquitectura lista. Pendiente de credenciales OAuth2/Certificado del banco cuando Palaversich decida activarlo.",
        "bancos": [
            {
                "id": "santander",
                "codigo_bcra": 72,
                "nombre": "Banco Santander Argentina — Online Banking Empresas",
                "estado": "STANDBY",
                "soporta_echeq_api": True,
                "requisito": "Solicitar acceso a Santander APIs Empresas (ECHEQs / Cash Management) al ejecutivo de cuenta."
            },
            {
                "id": "nacion",
                "codigo_bcra": 11,
                "nombre": "Banco de la Nación Argentina — BNA Empresas",
                "estado": "STANDBY",
                "soporta_echeq_api": True,
                "requisito": "Habilitar servicio de archivos / API corporativa BNA Empresas o vínculo vía Interbanking."
            },
            {
                "id": "galicia",
                "codigo_bcra": 7,
                "nombre": "Banco Galicia — Office Banking APIs",
                "estado": "STANDBY",
                "soporta_echeq_api": True,
                "requisito": "Solicitar alta en Galicia APIs Empresas (módulo ECHEQs Recibidos y Cartera)."
            },
            {
                "id": "interbanking",
                "codigo_bcra": 0,
                "nombre": "Interbanking — Hub Multi-Banco",
                "estado": "STANDBY",
                "soporta_echeq_api": True,
                "requisito": "Credenciales API Interbanking (unifica Santander, Nación, Galicia y demás bancos en una sola conexión)."
            },
        ],
    }


# Servir archivos estáticos del frontend (soporta carpeta static/ o archivos en raíz)
BASE_DIR = os.path.dirname(__file__)
STATIC_DIR = os.path.join(BASE_DIR, "static")

if os.path.exists(os.path.join(STATIC_DIR, "index.html")):
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
else:
    ALLOWED_FRONTEND_FILES = {
        "index.html": "text/html; charset=utf-8",
        "app.js": "application/javascript; charset=utf-8",
        "styles.css": "text/css; charset=utf-8",
    }

    @app.api_route("/", methods=["GET", "HEAD"])
    def serve_root_index():
        return FileResponse(os.path.join(BASE_DIR, "index.html"), media_type="text/html; charset=utf-8")

    @app.get("/{filename}")
    def serve_flat_frontend_file(filename: str):
        if filename not in ALLOWED_FRONTEND_FILES:
            raise HTTPException(status_code=404, detail="No encontrado")
        fpath = os.path.join(BASE_DIR, filename)
        if not os.path.exists(fpath):
            raise HTTPException(status_code=404, detail="No encontrado")
        return FileResponse(fpath, media_type=ALLOWED_FRONTEND_FILES[filename])
