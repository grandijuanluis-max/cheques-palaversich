"""
Motor de Reglas y Decisión para Aprobación de Cheques previo a Recibos en Presea ERP.
Genera un diagnóstico explícito, directo y en lenguaje humano:
"Este cheque de Juan Pérez: tiene 3 embargos/juicios, tiene 500 cheques rechazados (por $XX.XXX.XXX) y deuda irregular en Banco Galicia. NO HACER RECIBO POR PRESEA."
"""

from typing import Any, Dict, List


class RulesEngine:
    @staticmethod
    def evaluar_cheque(
        cuit: str,
        codigo_entidad: int,
        numero_cheque: int,
        monto: float,
        denuncia_data: Dict[str, Any],
        perfil_cuit: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Evalúa integralmente un cheque cruzando BCRA Denuncias, Central de Deudores y Cheques Rechazados.
        Produce un diagnóstico ejecutivo contundente y directo.
        """
        motivos_rechazo: List[str] = []
        motivos_observacion: List[str] = []
        puntos_favorables: List[str] = []

        denominacion = perfil_cuit.get("denominacion") or "Librador no identificado"

        # 1. EVALUAR DENUNCIA DEL CHEQUE ESPECÍFICO (cruzado por sucursal y cuenta)
        esta_denunciado = bool(denuncia_data.get("denunciado", False))
        estado_denuncia = denuncia_data.get("estado_denuncia") or (
            "CONFIRMADA" if esta_denunciado else "SIN_DENUNCIAS"
        )
        detalles_texto = denuncia_data.get("detalles_texto", "")

        if estado_denuncia == "CONFIRMADA" or esta_denunciado:
            esta_denunciado = True
            detalles_denuncia = denuncia_data.get("detalles_coincidentes") or denuncia_data.get("detalles", [])
            if detalles_texto:
                causales_txt = detalles_texto
            elif detalles_denuncia:
                causales_txt = ", ".join([d.get("causal", "") for d in detalles_denuncia if d.get("causal")])
            else:
                causales_txt = "Robo / Extravío / Orden de no pagar"
            motivos_rechazo.append(
                f"⛔ CHEQUE DENUNCIADO CONFIRMADO: Coincide con denuncia policial/bancaria vigente en BCRA ({causales_txt})."
            )
        elif estado_denuncia == "VERIFICAR_SUCURSAL":
            motivos_observacion.append(
                f"⚠️ VERIFICAR SUCURSAL/CUENTA: El N° {numero_cheque} figura denunciado en este banco SOLO para: {detalles_texto}. "
                f"Si el cheque es de OTRA sucursal o cuenta (o ECHEQ de otra cuenta), NO está denunciado. Ingresá Sucursal/Cuenta o CMC7 para confirmar."
            )
        elif estado_denuncia == "OTRA_CUENTA":
            puntos_favorables.append(
                f"✅ Sin denuncias para esta sucursal/cuenta (el N° {numero_cheque} solo figura denunciado en otras cuentas del banco: {detalles_texto})."
            )
        else:
            puntos_favorables.append("✅ Cheque sin denuncias por robo, extravío o adulteración en el BCRA.")

        # 2. EVALUAR CHEQUES RECHAZADOS DEL CUIT
        rechazados_info = perfil_cuit.get("rechazados", {})
        total_rechazados = rechazados_info.get("total_rechazados", 0)
        total_impagos = rechazados_info.get("total_impagos", 0)
        total_impagos_sin_fondos = rechazados_info.get("total_impagos_sin_fondos", 0)
        monto_rechazos_total = rechazados_info.get("monto_total_historico", 0.0)
        monto_impagos = rechazados_info.get("monto_total_impago", 0.0)
        total_pagados = rechazados_info.get("total_pagados", 0)
        multas_impagas = rechazados_info.get("multas_impagas", 0)
        cant_rechazos_con_juicio = rechazados_info.get("cant_rechazos_con_juicio", 0)

        if total_rechazados > 0:
            if total_impagos_sin_fondos > 0:
                motivos_rechazo.append(
                    f"⛔ CHEQUES RECHAZADOS SIN FONDOS: Tiene {total_rechazados} cheques rechazados en su historial (por ${monto_rechazos_total:,.2f}), con {total_impagos_sin_fondos} cheques impagos sin fondos (deuda impaga: ${monto_impagos:,.2f})."
                )
            elif total_impagos > 0:
                motivos_rechazo.append(
                    f"⛔ CHEQUES IMPAGOS: Tiene {total_rechazados} cheques rechazados en su historial, con {total_impagos} aún sin pagar."
                )
            else:
                motivos_observacion.append(
                    f"⚠️ HISTORIAL DE REBOTES: Registra {total_rechazados} cheques rechazados en el pasado (por ${monto_rechazos_total:,.2f}), aunque figuran pagados con posterioridad."
                )
        else:
            puntos_favorables.append("✅ Excelente: 0 cheques rechazados en el Banco Central.")

        if multas_impagas > 0:
            motivos_observacion.append(f"⚠️ Registra {multas_impagas} multas bancarias impagas en el BCRA.")

        # 3. EVALUAR CENTRAL DE DEUDORES (SITUACIÓN FINANCIERA & EMBARGOS/JUICIOS)
        deudores_info = perfil_cuit.get("deudores", {})
        max_situacion = deudores_info.get("max_situacion", 1)
        total_deuda_miles = deudores_info.get("total_deuda_miles", 0.0)
        con_proceso_jud = deudores_info.get("con_proceso_judicial", False)
        cant_embargos_deudores = deudores_info.get("cant_embargos_juicios", 0)
        entidades_con_juicio = deudores_info.get("entidades_con_juicio", [])
        dias_atraso_max = deudores_info.get("dias_atraso_max", 0)
        peores_entidades = deudores_info.get("peores_entidades", [])

        # Total consolidado de juicios / embargos bancarios
        total_embargos_juicios = cant_embargos_deudores + cant_rechazos_con_juicio
        if con_proceso_jud and total_embargos_juicios == 0:
            total_embargos_juicios = 1

        situaciones_desc = {
            1: "Situación 1 (Normal / Al día)",
            2: "Situación 2 (Seguimiento especial / Atraso hasta 90 días)",
            3: "Situación 3 (Con problemas / Atraso 90 a 180 días)",
            4: "Situación 4 (Alto riesgo de insolvencia / Atraso 180 a 360 días)",
            5: "Situación 5 (Irrecuperable / Atraso mayor a 360 días)",
            6: "Situación 6 (Irrecuperable por disposición técnica)"
        }

        if total_embargos_juicios > 0:
            bancos_juicio_str = ", ".join(entidades_con_juicio[:3]) if entidades_con_juicio else "entidades financieras"
            motivos_rechazo.append(
                f"⛔ EMBARGOS / PROCESOS JUDICIALES: Registra {total_embargos_juicios} juicio(s) o embargo(s) bancarios en trámite ({bancos_juicio_str})."
            )

        if max_situacion >= 3:
            entidades_str = ", ".join([f"{e.get('entidad')} (Sit. {e.get('situacion')})" for e in peores_entidades[:3]])
            motivos_rechazo.append(
                f"⛔ CALIFICACIÓN BANCARIA CRÍTICA: Calificado en {situaciones_desc.get(max_situacion, f'Situación {max_situacion}')} en {entidades_str}."
            )
        elif max_situacion == 2:
            motivos_observacion.append(
                f"⚠️ MORA BANCARIA: Calificado en Situación 2 (atraso máximo de {dias_atraso_max} días)."
            )
        else:
            puntos_favorables.append("✅ Calificación crediticia en Situación 1 (Normal en todos los bancos).")

        # 4. DETERMINAR RESULTADO Y NIVEL DE RIESGO
        if motivos_rechazo:
            resultado = "RECHAZADO"
            color = "rojo"
            badge = "bg-rose-500/20 text-rose-400 border-rose-500/30"
            icono = "ban"
            recomendacion = "PROHIBIDO RECIBIR: No generar Recibo en Presea ERP. Riesgo inminente de rechazo o falta de pago. Devolver el cheque al cliente o solicitar medio de pago alternativo (transferencia inmediata acreditada)."
            nivel_riesgo = "CRÍTICO"
        elif motivos_observacion:
            resultado = "OBSERVADO"
            color = "amarillo"
            badge = "bg-amber-500/20 text-amber-400 border-amber-500/30"
            icono = "alert-triangle"
            recomendacion = "PRECAUCIÓN / AUTORIZACIÓN: No emitir recibo automáticamente. Requiere aprobación expresa del Gerente Financiero o Responsable de Tesorería antes de ingresar en Presea ERP."
            nivel_riesgo = "MEDIO"
        else:
            resultado = "APROBADO"
            color = "verde"
            badge = "bg-emerald-500/20 text-emerald-400 border-emerald-500/30"
            icono = "check-circle"
            recomendacion = "APROBADO PARA RECIBO: Cheque y librador 100% conformes con las normas del BCRA. Habilitado para confeccionar Recibo de Cobranza en Presea ERP."
            nivel_riesgo = "BAJO"

        # 5. CONSTRUCCIÓN DE LA FRASE DIRECTA / DIAGNÓSTICO EJECUTIVO
        # Ejemplo solicitado por el usuario:
        # "este cheque juan perez tiene 3 embargos, tiene 500 cheques rechazados y demas"
        frase_directa = RulesEngine._construir_frase_directa(
            denominacion=denominacion,
            numero_cheque=numero_cheque,
            resultado=resultado,
            esta_denunciado=esta_denunciado,
            estado_denuncia=estado_denuncia,
            denuncia_detalles_texto=detalles_texto,
            total_embargos_juicios=total_embargos_juicios,
            total_rechazados=total_rechazados,
            total_impagos=total_impagos,
            total_impagos_sin_fondos=total_impagos_sin_fondos,
            monto_rechazos_total=monto_rechazos_total,
            monto_impagos=monto_impagos,
            max_situacion=max_situacion,
            peores_entidades=peores_entidades,
            dias_atraso_max=dias_atraso_max
        )

        return {
            "resultado": resultado,
            "nivel_riesgo": nivel_riesgo,
            "color": color,
            "badge": badge,
            "icono": icono,
            "recomendacion": recomendacion,
            "frase_diagnostico_directa": frase_directa,
            "esta_denunciado": esta_denunciado,
            "estado_denuncia": estado_denuncia,
            "denuncia_detalles_texto": detalles_texto,
            "max_situacion": max_situacion,
            "total_embargos_juicios": total_embargos_juicios,
            "total_rechazados": total_rechazados,
            "total_impagos": total_impagos,
            "total_impagos_sin_fondos": total_impagos_sin_fondos,
            "monto_rechazos_total": monto_rechazos_total,
            "monto_impagos": monto_impagos,
            "motivos_rechazo": motivos_rechazo,
            "motivos_observacion": motivos_observacion,
            "puntos_favorables": puntos_favorables,
            "deuda_bancaria_total_miles": total_deuda_miles
        }

    @staticmethod
    def _construir_frase_directa(
        denominacion: str,
        numero_cheque: int,
        resultado: str,
        esta_denunciado: bool,
        estado_denuncia: str,
        denuncia_detalles_texto: str,
        total_embargos_juicios: int,
        total_rechazados: int,
        total_impagos: int,
        total_impagos_sin_fondos: int,
        monto_rechazos_total: float,
        monto_impagos: float,
        max_situacion: int,
        peores_entidades: List[Dict[str, Any]],
        dias_atraso_max: int
    ) -> str:
        partes = []

        # Sujeto
        partes.append(f"Este cheque #{numero_cheque} de {denominacion.upper()}:")

        if esta_denunciado:
            extra_den = f" ({denuncia_detalles_texto})" if denuncia_detalles_texto else ""
            partes.append(f"FIGURA DENUNCIADO POR ROBO O EXTRAVÍO EN EL BANCO CENTRAL{extra_den}")
        elif estado_denuncia == "VERIFICAR_SUCURSAL":
            partes.append(
                f"su situación crediticia está bien, pero el N° {numero_cheque} tiene denuncias en otras sucursales/cuentas de este banco ({denuncia_detalles_texto}) — verificar sucursal/cuenta del cheque"
            )

        # Embargos / Juicios
        if total_embargos_juicios > 0:
            partes.append(f"tiene {total_embargos_juicios} embargo(s) / juicio(s) bancarios")
        else:
            if resultado == "APROBADO":
                partes.append("no tiene embargos ni juicios")

        # Cheques rechazados
        if total_rechazados > 0:
            if total_impagos_sin_fondos > 0:
                partes.append(
                    f"tiene {total_rechazados} cheques rechazados (${monto_rechazos_total:,.0f}), con {total_impagos_sin_fondos} todavía IMPAGOS SIN FONDOS (${monto_impagos:,.0f})"
                )
            elif total_impagos > 0:
                partes.append(f"tiene {total_rechazados} cheques rechazados ({total_impagos} impagos)")
            else:
                partes.append(f"tiene {total_rechazados} cheques rechazados en su historial (ya levantados)")
        else:
            if resultado == "APROBADO":
                partes.append("tiene 0 cheques rechazados")

        # Situación bancaria
        if max_situacion >= 3:
            banco_ej = peores_entidades[0]["entidad"] if peores_entidades else "entidades financieras"
            partes.append(f"está en Situación {max_situacion} (irregular/irrecuperable) en {banco_ej}")
        elif max_situacion == 2:
            partes.append(f"está en Situación 2 (con atraso de {dias_atraso_max} días)")
        else:
            if resultado == "APROBADO":
                partes.append("su calificación bancaria es impecable (Situación 1)")

        # Dictamen final claro
        cuerpo = ", ".join(partes[1:])
        if resultado == "RECHAZADO":
            return f"⛔ ALERTA: {partes[0]} {cuerpo}. DICTAMEN: NO HACER RECIBO POR PRESEA (Devolver el cheque o pedir transferencia)."
        elif resultado == "OBSERVADO":
            return f"⚠️ OBSERVACIÓN: {partes[0]} {cuerpo}. DICTAMEN: REQUIERE AUTORIZACIÓN DE TESORERÍA antes de emitir recibo en Presea."
        else:
            return f"✅ APTO: {partes[0]} {cuerpo}. DICTAMEN: HABILITADO PARA EMITIR RECIBO EN PRESEA."
