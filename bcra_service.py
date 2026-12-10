"""
Servicio de Integración Oficial con APIs del Banco Central de la República Argentina (BCRA).
Provee consultas en tiempo real de:
1. Cheques Denunciados (Robo, extravío, orden de no pagar)
2. Central de Deudores (Situación crediticia 1 a 6)
3. Cheques Rechazados (Sin fondos, defectos formales, cancelados o impagos)
4. Catálogo de Entidades Bancarias Oficiales
"""

import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple
import httpx

logger = logging.getLogger("bcra_service")

BCRA_BASE_URL = "https://api.bcra.gob.ar"
HEADERS = {
    "User-Agent": "ControlChequesPresea/1.0 (Palaversich; Barenbrug Argentina)",
    "Accept": "application/json",
}

# Caché en memoria para evitar saturar el BCRA en consultas masivas del mismo CUIT
_CACHE_CUIT: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_CACHE_ENTIDADES: Optional[Tuple[float, List[Dict[str, Any]]]] = None
CACHE_TTL_SECONDS = 3600  # 1 hora


def validar_cuit(cuit: str) -> Tuple[bool, str]:
    """
    Valida un número de CUIT/CUIL usando el algoritmo oficial de Módulo 11 de AFIP.
    """
    clean_cuit = re.sub(r"\D", "", str(cuit))
    if len(clean_cuit) != 11:
        return False, "El CUIT debe tener exactamente 11 dígitos numéricos."

    tipo = clean_cuit[:2]
    if tipo not in ["20", "23", "24", "27", "30", "33", "34"]:
        return False, f"Prefijo de CUIT '{tipo}' no válido en AFIP."

    multiplicadores = [5, 4, 3, 2, 7, 6, 5, 4, 3, 2]
    suma = sum(int(digito) * mult for digito, mult in zip(clean_cuit[:10], multiplicadores))
    resto = suma % 11
    
    if resto == 0:
        verificador = 0
    elif resto == 1:
        if tipo in ["20", "27"]:
            verificador = 9
        elif tipo == "23":
            verificador = 4
        else:
            verificador = 0
    else:
        verificador = 11 - resto

    if int(clean_cuit[10]) != verificador:
        return False, f"Dígito verificador inválido (esperado: {verificador}, recibido: {clean_cuit[10]})."

    return True, clean_cuit


class BCRAService:
    def __init__(self, timeout: float = 12.0):
        self.timeout = timeout

    async def get_entidades(self) -> List[Dict[str, Any]]:
        """
        Obtiene el listado oficial de entidades financieras desde el BCRA.
        """
        global _CACHE_ENTIDADES
        ahora = time.time()
        if _CACHE_ENTIDADES and (ahora - _CACHE_ENTIDADES[0] < CACHE_TTL_SECONDS * 4):
            return _CACHE_ENTIDADES[1]

        url = f"{BCRA_BASE_URL}/cheques/v1.0/entidades"
        try:
            async with httpx.AsyncClient(timeout=self.timeout, headers=HEADERS) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    results = data.get("results", [])
                    # Ordenar alfabéticamente
                    results.sort(key=lambda x: x.get("denominacion", "").strip())
                    _CACHE_ENTIDADES = (ahora, results)
                    return results
        except Exception as e:
            logger.warning(f"No se pudo consultar entidades del BCRA en vivo: {e}. Usando catálogo fallback.")

        # Catálogo de fallback con los bancos más comunes de Argentina
        fallback = [
            {"codigoEntidad": 7, "denominacion": "BANCO DE GALICIA Y BUENOS AIRES S.A."},
            {"codigoEntidad": 11, "denominacion": "BANCO DE LA NACION ARGENTINA"},
            {"codigoEntidad": 14, "denominacion": "BANCO DE LA PROVINCIA DE BUENOS AIRES"},
            {"codigoEntidad": 17, "denominacion": "BANCO BBVA ARGENTINA S.A."},
            {"codigoEntidad": 20, "denominacion": "BANCO DE LA PROVINCIA DE CORDOBA S.A."},
            {"codigoEntidad": 27, "denominacion": "BANCO SUPERVIELLE S.A."},
            {"codigoEntidad": 29, "denominacion": "BANCO DE LA CIUDAD DE BUENOS AIRES"},
            {"codigoEntidad": 34, "denominacion": "BANCO PATAGONIA S.A."},
            {"codigoEntidad": 44, "denominacion": "BANCO HIPOTECARIO S.A."},
            {"codigoEntidad": 45, "denominacion": "BANCO DE SAN JUAN S.A."},
            {"codigoEntidad": 65, "denominacion": "BANCO MUNICIPAL DE ROSARIO"},
            {"codigoEntidad": 72, "denominacion": "BANCO SANTANDER ARGENTINA S.A."},
            {"codigoEntidad": 150, "denominacion": "BANCO GGAL SA"},
            {"codigoEntidad": 191, "denominacion": "BANCO CREDICOOP COOPERATIVO LIMITADO"},
            {"codigoEntidad": 198, "denominacion": "BANCO DE VALORES S.A."},
            {"codigoEntidad": 259, "denominacion": "BANCO BMA S.A.U."},
            {"codigoEntidad": 285, "denominacion": "BANCO MACRO S.A."},
            {"codigoEntidad": 299, "denominacion": "BANCO COMAFI SOCIEDAD ANONIMA"},
            {"codigoEntidad": 319, "denominacion": "BANCO CMF S.A."},
            {"codigoEntidad": 322, "denominacion": "BANCO INDUSTRIAL"},
            {"codigoEntidad": 330, "denominacion": "NUEVO BANCO DE SANTA FE SOCIEDAD ANONIMA"},
            {"codigoEntidad": 386, "denominacion": "NUEVO BANCO DE ENTRE RÍOS S.A."},
            {"codigoEntidad": 426, "denominacion": "BANCO BICA S.A."},
            {"codigoEntidad": 431, "denominacion": "BANCO COINAG S.A."}
        ]
        fallback.sort(key=lambda x: x["denominacion"])
        return fallback

    async def consultar_cheque_denunciado(self, codigo_entidad: int, nro_cheque: int) -> Dict[str, Any]:
        """
        Consulta en tiempo real si un cheque específico se encuentra denunciado en el BCRA.
        """
        url = f"{BCRA_BASE_URL}/cheques/v1.0/denunciados/{codigo_entidad}/{nro_cheque}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout, headers=HEADERS) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    results = data.get("results", {})
                    denunciado = results.get("denunciado", False)
                    return {
                        "exito": True,
                        "denunciado": bool(denunciado),
                        "numeroCheque": results.get("numeroCheque", nro_cheque),
                        "denominacionEntidad": results.get("denominacionEntidad", ""),
                        "fechaProcesamiento": results.get("fechaProcesamiento", ""),
                        "detalles": results.get("detalles", []),
                        "mensaje": "Cheque denunciado por extravío/robo/orden de no pagar" if denunciado else "Cheque sin denuncias vigentes en BCRA"
                    }
                elif resp.status_code == 404:
                    return {
                        "exito": True,
                        "denunciado": False,
                        "numeroCheque": nro_cheque,
                        "detalles": [],
                        "mensaje": "Sin denuncias registradas en BCRA"
                    }
                else:
                    return {
                        "exito": False,
                        "denunciado": False,
                        "error": f"Respuesta BCRA HTTP {resp.status_code}: {resp.text[:200]}"
                    }
        except Exception as e:
            logger.error(f"Error consultando cheques denunciados BCRA: {e}")
            return {
                "exito": False,
                "denunciado": False,
                "error": f"Error de conexión con el BCRA: {str(e)}"
            }

    async def consultar_central_deudores(self, cuit: str) -> Dict[str, Any]:
        """
        Consulta la Central de Deudores del Sistema Financiero del BCRA para un CUIT.
        """
        url = f"{BCRA_BASE_URL}/centraldedeudores/v1.0/Deudas/{cuit}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout, headers=HEADERS) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    results = data.get("results", {})
                    denominacion = results.get("denominacion", "").strip()
                    periodos = results.get("periodos", [])
                    
                    ultimo_periodo = periodos[0] if periodos else {}
                    periodo_nombre = ultimo_periodo.get("periodo", "S/D")
                    entidades = ultimo_periodo.get("entidades", [])

                    max_situacion = 1
                    peores_entidades = []
                    total_deuda_miles = 0.0
                    dias_atraso_max = 0
                    con_proceso_judicial = False
                    cant_embargos_juicios = 0
                    entidades_con_juicio = []

                    entidades_resumen = []
                    for ent in entidades:
                        sit = ent.get("situacion", 1)
                        monto = float(ent.get("monto", 0.0) or 0.0)
                        dias = int(ent.get("diasAtrasoPago", 0) or 0)
                        proc_jud = bool(ent.get("procesoJud", False)) or bool(ent.get("situacionJuridica", False))

                        total_deuda_miles += monto
                        if dias > dias_atraso_max:
                            dias_atraso_max = dias
                        if proc_jud:
                            con_proceso_judicial = True
                            cant_embargos_juicios += 1
                            entidades_con_juicio.append(ent.get("entidad", ""))

                        if sit > max_situacion:
                            max_situacion = sit

                        if sit >= 2:
                            peores_entidades.append({
                                "entidad": ent.get("entidad", ""),
                                "situacion": sit,
                                "monto": monto,
                                "diasAtrasoPago": dias,
                                "procesoJud": proc_jud
                            })

                        entidades_resumen.append({
                            "entidad": ent.get("entidad", ""),
                            "situacion": sit,
                            "monto": monto,
                            "diasAtrasoPago": dias,
                            "procesoJud": proc_jud,
                            "enRevision": bool(ent.get("enRevision", False))
                        })

                    return {
                        "exito": True,
                        "registra_deuda": True,
                        "denominacion": denominacion,
                        "periodo": periodo_nombre,
                        "max_situacion": max_situacion,
                        "total_deuda_miles": total_deuda_miles,
                        "dias_atraso_max": dias_atraso_max,
                        "con_proceso_judicial": con_proceso_judicial,
                        "cant_embargos_juicios": cant_embargos_juicios,
                        "entidades_con_juicio": entidades_con_juicio,
                        "cantidad_entidades": len(entidades),
                        "peores_entidades": peores_entidades,
                        "entidades": entidades_resumen,
                        "mensaje": f"Situación {max_situacion} en {len(entidades)} entidades financieras"
                    }
                elif resp.status_code == 404:
                    return {
                        "exito": True,
                        "registra_deuda": False,
                        "denominacion": "",
                        "periodo": "Sin registro",
                        "max_situacion": 1,
                        "total_deuda_miles": 0.0,
                        "dias_atraso_max": 0,
                        "con_proceso_judicial": False,
                        "cant_embargos_juicios": 0,
                        "entidades_con_juicio": [],
                        "cantidad_entidades": 0,
                        "peores_entidades": [],
                        "entidades": [],
                        "mensaje": "Sin antecedentes crediticios desfavorables informados en el BCRA (Situación 1)"
                    }
                else:
                    return {
                        "exito": False,
                        "error": f"HTTP {resp.status_code}: {resp.text[:200]}"
                    }
        except Exception as e:
            logger.error(f"Error consultando Central de Deudores BCRA: {e}")
            return {
                "exito": False,
                "error": f"Error al conectar con Central de Deudores BCRA: {str(e)}"
            }

    async def consultar_cheques_rechazados(self, cuit: str) -> Dict[str, Any]:
        """
        Consulta el registro histórico y vigente de cheques rechazados en el BCRA.
        """
        url = f"{BCRA_BASE_URL}/centraldedeudores/v1.0/Deudas/ChequesRechazados/{cuit}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout, headers=HEADERS) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    results = data.get("results", {})
                    denominacion = results.get("denominacion", "").strip()
                    causales = results.get("causales", [])

                    total_rechazados = 0
                    total_impagos = 0
                    total_impagos_sin_fondos = 0
                    total_pagados = 0
                    monto_total_impago = 0.0
                    monto_total_historico = 0.0
                    multas_impagas = 0
                    cant_rechazos_con_juicio = 0

                    cheques_detalle = []

                    for causal_item in causales:
                        causal_nombre = causal_item.get("causal", "SIN ESPECIFICAR")
                        for ent_item in causal_item.get("entidades", []):
                            entidad_cod = ent_item.get("entidad", "")
                            for ch in ent_item.get("detalle", []):
                                total_rechazados += 1
                                monto = float(ch.get("monto", 0.0) or 0.0)
                                monto_total_historico += monto
                                fecha_pago = ch.get("fechaPago")
                                fecha_pago_multa = ch.get("fechaPagoMulta")
                                estado_multa = ch.get("estadoMulta")
                                proc_jud = bool(ch.get("procesoJud", False))

                                if proc_jud:
                                    cant_rechazos_con_juicio += 1

                                pagado = bool(fecha_pago)
                                if pagado:
                                    total_pagados += 1
                                else:
                                    total_impagos += 1
                                    monto_total_impago += monto
                                    if "FONDOS" in causal_nombre.upper():
                                        total_impagos_sin_fondos += 1

                                if estado_multa and "IMPAGA" in str(estado_multa).upper():
                                    multas_impagas += 1

                                cheques_detalle.append({
                                    "nroCheque": ch.get("nroCheque"),
                                    "fechaRechazo": ch.get("fechaRechazo"),
                                    "monto": monto,
                                    "causal": causal_nombre,
                                    "pagado": pagado,
                                    "fechaPago": fecha_pago,
                                    "estadoMulta": estado_multa,
                                    "entidad": entidad_cod,
                                    "procesoJud": proc_jud,
                                    "ctaPersonal": ch.get("ctaPersonal", False)
                                })

                    return {
                        "exito": True,
                        "tiene_rechazos": total_rechazados > 0,
                        "denominacion": denominacion,
                        "total_rechazados": total_rechazados,
                        "total_impagos": total_impagos,
                        "total_impagos_sin_fondos": total_impagos_sin_fondos,
                        "total_pagados": total_pagados,
                        "monto_total_impago": monto_total_impago,
                        "monto_total_historico": monto_total_historico,
                        "multas_impagas": multas_impagas,
                        "cant_rechazos_con_juicio": cant_rechazos_con_juicio,
                        "cheques": cheques_detalle,
                        "mensaje": f"{total_impagos} cheques impagos de {total_rechazados} rechazados" if total_rechazados > 0 else "0 cheques rechazados en BCRA"
                    }
                elif resp.status_code == 404:
                    return {
                        "exito": True,
                        "tiene_rechazos": False,
                        "denominacion": "",
                        "total_rechazados": 0,
                        "total_impagos": 0,
                        "total_impagos_sin_fondos": 0,
                        "total_pagados": 0,
                        "monto_total_impago": 0.0,
                        "monto_total_historico": 0.0,
                        "multas_impagas": 0,
                        "cant_rechazos_con_juicio": 0,
                        "cheques": [],
                        "mensaje": "Excelente: Sin historial de cheques rechazados en el Banco Central"
                    }
                else:
                    return {
                        "exito": False,
                        "error": f"HTTP {resp.status_code}: {resp.text[:200]}"
                    }
        except Exception as e:
            logger.error(f"Error consultando cheques rechazados BCRA: {e}")
            return {
                "exito": False,
                "error": f"Error al conectar con Cheques Rechazados BCRA: {str(e)}"
            }

    async def consultar_deudas_historicas(self, cuit: str) -> Dict[str, Any]:
        """
        Consulta la evolución histórica de deudas de los últimos 24 meses en el BCRA.
        """
        url = f"{BCRA_BASE_URL}/centraldedeudores/v1.0/Deudas/Historicas/{cuit}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout, headers=HEADERS) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    results = data.get("results", {})
                    periodos = results.get("periodos", [])
                    resumen_periodos = []
                    peor_situacion_24m = 1
                    for p in periodos[:24]:
                        per_str = str(p.get("periodo", ""))
                        ents = p.get("entidades", [])
                        max_sit = 1
                        deuda_tot = 0.0
                        con_juicio = False
                        entidades_activas = 0
                        for e in ents:
                            sit = int(e.get("situacion", 0) or 0)
                            monto = float(e.get("monto", 0.0) or 0.0)
                            if sit > 0 or monto > 0:
                                entidades_activas += 1
                            if sit > max_sit:
                                max_sit = sit
                            deuda_tot += monto
                            if e.get("procesoJud"):
                                con_juicio = True
                        if max_sit > peor_situacion_24m:
                            peor_situacion_24m = max_sit
                        resumen_periodos.append({
                            "periodo": per_str,
                            "periodo_fmt": f"{per_str[:4]}-{per_str[4:]}" if len(per_str) == 6 else per_str,
                            "max_situacion": max_sit,
                            "deuda_miles": deuda_tot,
                            "entidades_activas": entidades_activas,
                            "con_juicio": con_juicio,
                        })
                    return {
                        "exito": True,
                        "peor_situacion_24m": peor_situacion_24m,
                        "cantidad_periodos": len(resumen_periodos),
                        "periodos": resumen_periodos,
                    }
                elif resp.status_code == 404:
                    return {
                        "exito": True,
                        "peor_situacion_24m": 1,
                        "cantidad_periodos": 0,
                        "periodos": [],
                    }
                else:
                    return {"exito": False, "periodos": [], "error": f"HTTP {resp.status_code}"}
        except Exception as e:
            logger.error(f"Error consultando históricas BCRA: {e}")
            return {"exito": False, "periodos": [], "error": str(e)}

    async def consultar_perfil_cuit_completo(self, cuit: str) -> Dict[str, Any]:
        """
        Consulta consolidada de Deudores + Cheques Rechazados con caché inteligente.
        """
        valido, res = validar_cuit(cuit)
        if not valido:
            return {"exito": False, "error": res}
        cuit_clean = res

        global _CACHE_CUIT
        ahora = time.time()
        if cuit_clean in _CACHE_CUIT:
            ts, cached_data = _CACHE_CUIT[cuit_clean]
            if ahora - ts < CACHE_TTL_SECONDS:
                return cached_data

        deudores = await self.consultar_central_deudores(cuit_clean)
        rechazados = await self.consultar_cheques_rechazados(cuit_clean)

        denominacion = deudores.get("denominacion") or rechazados.get("denominacion") or "Razón Social No Especificada"

        consolidado = {
            "exito": deudores.get("exito", False) or rechazados.get("exito", False),
            "cuit": cuit_clean,
            "denominacion": denominacion,
            "deudores": deudores,
            "rechazados": rechazados,
            "consultado_el": time.strftime("%Y-%m-%d %H:%M:%S")
        }

        _CACHE_CUIT[cuit_clean] = (ahora, consolidado)
        return consolidado
