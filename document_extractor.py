"""
Extractor Inteligente de Cheques Físicos (CMC7), Comprobantes PDF de ECHEQ e Imágenes (OCR Apple Vision).
Permite que el operador:
1. Escanee o pegue el código CMC7 de 29 dígitos de un cheque físico -> extrae Banco + N° Cheque al instante.
2. Suba el PDF de un ECHEQ (Santander, Galicia, Nación, Macro, Interbanking) -> extrae CUIT, Banco, N° Cheque, Monto y Vto.
3. Suba una foto o captura de pantalla de un cheque -> aplica OCR local macOS Vision y completa los campos.
"""

import io
import os
import re
import subprocess
import tempfile
from typing import Any, Dict, List, Optional

from pypdf import PdfReader

from bank_importer import (
    BANCO_ALIASES,
    normalizar_texto,
    parsear_cmc7,
    parsear_fecha,
    parsear_monto,
    resolver_codigo_banco,
)
from bcra_service import validar_cuit

OCR_BIN_PATH = os.path.join(os.path.dirname(__file__), "ocr_vision")
_RAPID_OCR_ENGINE = None


def _get_rapid_ocr():
    global _RAPID_OCR_ENGINE
    if _RAPID_OCR_ENGINE is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
            _RAPID_OCR_ENGINE = RapidOCR()
        except Exception:
            _RAPID_OCR_ENGINE = False
    return _RAPID_OCR_ENGINE if _RAPID_OCR_ENGINE is not False else None


def _ejecutar_ocr_local(file_bytes: bytes, extension: str) -> str:
    """
    Ejecuta OCR local en CPU pura usando RapidOCR (ONNX) sobre una imagen.
    """
    engine = _get_rapid_ocr()
    if engine is not None:
        try:
            from PIL import Image
            img = Image.open(io.BytesIO(file_bytes)).convert("RGB")
            result, _ = engine(img)
            if result:
                return "\n".join(str(item[1]) for item in result if len(item) >= 2).strip()
        except Exception:
            pass
    return ""


def _extraer_texto_pdf(file_bytes: bytes) -> str:
    """
    Extrae texto de un PDF de ECHEQ usando pypdf. Si el PDF es una imagen escaneada,
    extrae las imágenes embebidas y aplica RapidOCR local automáticamente.
    """
    texto_pypdf = ""
    imagenes_pdf: List[bytes] = []
    try:
        reader = PdfReader(io.BytesIO(file_bytes))
        partes = []
        for page in reader.pages[:4]:
            t = page.extract_text() or ""
            if t.strip():
                partes.append(t)
            try:
                for img_obj in page.images:
                    if img_obj.data:
                        imagenes_pdf.append(img_obj.data)
            except Exception:
                pass
        texto_pypdf = "\n".join(partes).strip()
    except Exception:
        texto_pypdf = ""

    # Si pypdf extrajo texto útil (>= 40 chars), usarlo; si no, pasar imágenes a OCR local
    if len(texto_pypdf) >= 40:
        return texto_pypdf

    if imagenes_pdf:
        textos_ocr = []
        for img_bytes in imagenes_pdf[:3]:
            t_ocr = _ejecutar_ocr_local(img_bytes, "png")
            if t_ocr:
                textos_ocr.append(t_ocr)
        texto_ocr = "\n".join(textos_ocr).strip()
        if len(texto_ocr) > len(texto_pypdf):
            return texto_ocr

    return texto_pypdf


def extraer_datos_desde_texto(
    texto: str,
    bancos_bcra: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Aplica heurísticas y regex financieros argentinos sobre texto de comprobantes ECHEQ o fotos OCR.
    """
    texto = texto or ""
    lineas = [l.strip() for l in texto.splitlines() if l.strip()]

    # 1. Buscar línea CMC7 (29 dígitos juntos o separados por espacios/guiones)
    cmc7_info = None
    # Patrón típico CMC7 impreso: 072 045 0000 07812903 00012345678 o 29 dígitos continuos
    patrones_cmc7 = [
        r"(?:CMC7|C\.M\.C\.7)[\s:]*([0-9\s\-]{29,40})",
        r"\b(\d{3}[\s\-]?\d{3}[\s\-]?\d{4}[\s\-]?\d{8}[\s\-]?\d{11})\b",
        r"\b(\d{29})\b",
    ]
    for pat in patrones_cmc7:
        m = re.search(pat, texto, re.IGNORECASE)
        if m:
            parsed = parsear_cmc7(m.group(1))
            if parsed:
                cmc7_info = parsed
                break

    # 2. Buscar todos los CUITs válidos (Módulo 11) en el documento
    cuits_encontrados: List[Dict[str, str]] = []
    vistos = set()
    # Match formatos 30-50679216-5, 30 50679216 5, 30506792165 (incluso si OCR pega CUIT30-...)
    for m in re.finditer(r"(?<!\d)((?:20|23|24|27|30|33|34)[\-\s]?\d{8}[\-\s]?\d)(?!\d)", texto):
        raw = re.sub(r"\D", "", m.group(1))
        if raw in vistos:
            continue
        ok, clean = validar_cuit(raw)
        if ok:
            vistos.add(clean)
            # Capturar contexto cercano para saber si es librador o beneficiario
            start = max(0, m.start() - 60)
            end = min(len(texto), m.end() + 40)
            ctx = normalizar_texto(texto[start:end])
            rol = "desconocido"
            if clean == "30523522961":
                rol = "beneficiario"
            elif any(k in ctx for k in ["librador", "emisor", "firmante", "cuenta", "pagador"]):
                rol = "librador"
            elif any(k in ctx for k in ["beneficiario", "palaversich", "orden de", "tenedor", "favor"]):
                rol = "beneficiario"
            elif any(k in ctx for k in ["endosante"]):
                rol = "endosante"
            cuits_encontrados.append({"cuit": clean, "rol": rol})

    # Elegir el CUIT más probable como librador
    cuit_elegido = ""
    for item in cuits_encontrados:
        if item["rol"] == "librador":
            cuit_elegido = item["cuit"]
            break
    if not cuit_elegido:
        # Descartar el que sea beneficiario si hay otro
        no_benef = [c["cuit"] for c in cuits_encontrados if c["rol"] != "beneficiario"]
        if no_benef:
            cuit_elegido = no_benef[0]
        elif cuits_encontrados:
            cuit_elegido = cuits_encontrados[0]["cuit"]

    # 3. Banco Emisor (primero CMC7, luego mención explícita en texto)
    codigo_entidad = 0
    nombre_banco = ""
    if cmc7_info:
        cod_b, nom_b = resolver_codigo_banco(cmc7_info["codigo_entidad"], bancos_bcra)
        if cod_b:
            codigo_entidad = cod_b
            nombre_banco = nom_b

    if not codigo_entidad:
        # Buscar en líneas que mencionen "banco" o "entidad" primero
        for l in lineas:
            ln = normalizar_texto(l)
            if any(k in ln for k in ["banco", "entidad", "santander", "galicia", "nacion", "macro", "bbva", "credicoop", "patagonia", "supervielle", "santa fe", "provincia", "icbc", "hsbc"]):
                cod_b, nom_b = resolver_codigo_banco(l, bancos_bcra)
                if cod_b:
                    codigo_entidad = cod_b
                    nombre_banco = nom_b
                    break

    # 4. Número de Cheque (primero CMC7, luego regex explícitos)
    numero_cheque = cmc7_info["numero_cheque"] if cmc7_info else ""
    if not numero_cheque:
        patrones_nro = [
            r"(?:cheque\s*n[°ºo.]*|nro\.?\s*(?:de\s*)?cheque|n[°ºo.]\s*(?:de\s*)?cheque|echeq\s*n[°ºo.]*|n[úu]mero\s*(?:de\s*)?cheque)[\s:#\-]*0*(\d{5,10})",
            r"\bN[°º]\s*0*(\d{6,9})\b",
        ]
        for pat in patrones_nro:
            m = re.search(pat, texto, re.IGNORECASE)
            if m:
                numero_cheque = m.group(1)
                break

    # 5. Importe / Monto ($)
    monto = 0.0
    patrones_monto = [
        r"(?:importe|monto|valor|pesos|paguese\s+la\s+suma\s+de)[\s:]*\$?\s*([\d]{1,3}(?:\.[\d]{3})*(?:,[\d]{2})|\d+(?:[.,]\d{2})?)",
        r"\$\s*([\d]{1,3}(?:\.[\d]{3})+(?:,[\d]{2})?|\d+(?:,\d{2}))",
        r"ARS\s*([\d]{1,3}(?:\.[\d]{3})*(?:,[\d]{2})?)",
    ]
    montos_candidatos = []
    for pat in patrones_monto:
        for m in re.finditer(pat, texto, re.IGNORECASE):
            val = parsear_monto(m.group(1))
            if val >= 100.0:
                montos_candidatos.append(val)
    if montos_candidatos:
        monto = montos_candidatos[0]

    # 6. Fecha de Pago / Vencimiento
    fecha_vto = ""
    patrones_fecha = [
        r"(?:fecha\s*(?:de\s*)?pago|fecha\s*(?:de\s*)?vencimiento|vencimiento|vto\.?|p[áa]guese\s+el)[\s:]*(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4}|\d{4}-\d{2}-\d{2})",
    ]
    for pat in patrones_fecha:
        m = re.search(pat, texto, re.IGNORECASE)
        if m:
            fecha_vto = parsear_fecha(m.group(1))
            break
    if not fecha_vto:
        # Tomar última fecha encontrada (en cheques suele haber fecha emisión y fecha pago posterior)
        fechas = re.findall(r"\b(\d{2}/\d{2}/\d{4})\b", texto)
        if fechas:
            fecha_vto = parsear_fecha(fechas[-1])

    # 7. Razón Social / Librador
    razon_social = ""
    m_razon = re.search(
        r"(?:librador|emisor|raz[óo]n\s*social|firmante)[\s:]+([A-ZÁÉÍÓÚÑ0-9][A-Za-zÁÉÍÓÚáéíóúÑñ0-9\s\.\,&\-]{2,60})",
        texto,
        re.IGNORECASE,
    )
    if m_razon:
        cand = m_razon.group(1).splitlines()[0].strip()
        # Quitar palabra CUIT si quedó pegada
        cand = re.split(r"\bCUIT\b", cand, flags=re.IGNORECASE)[0].strip(" -:,.")
        if len(cand) >= 3 and not cand.isdigit():
            razon_social = cand

    campos_ok = sum(1 for v in [cuit_elegido, codigo_entidad, numero_cheque, monto > 0] if v)

    return {
        "cuit": cuit_elegido,
        "cuits_encontrados": cuits_encontrados,
        "codigo_entidad": codigo_entidad,
        "nombre_banco": nombre_banco,
        "numero_cheque": numero_cheque,
        "monto": monto,
        "fecha_vto": fecha_vto,
        "razon_social": razon_social,
        "cmc7": cmc7_info,
        "campos_detectados": campos_ok,
    }


def analizar_documento_cheque(
    filename: str,
    content: bytes,
    bancos_bcra: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Analiza un comprobante PDF de ECHEQ o una foto/imagen de cheque (JPG/PNG/HEIC/WebP)
    y extrae todos los campos listos para auditar en el BCRA.
    """
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""

    if ext == "pdf":
        texto = _extraer_texto_pdf(content)
        metodo = "PDF Texto + RapidOCR Local"
    elif ext in ("jpg", "jpeg", "png", "webp", "heic", "bmp", "tif", "tiff"):
        texto = _ejecutar_ocr_local(content, ext)
        metodo = "RapidOCR Local"
    else:
        return {
            "exito": False,
            "error": f"Formato '.{ext}' no soportado. Subí un PDF de ECHEQ o una imagen (JPG, PNG, HEIC).",
        }

    if not texto or len(texto.strip()) < 5:
        return {
            "exito": False,
            "error": "No se pudo leer texto legible del archivo. Probá con una foto más nítida o el PDF original del banco.",
            "metodo": metodo,
        }

    extraido = extraer_datos_desde_texto(texto, bancos_bcra)
    return {
        "exito": True,
        "archivo": filename,
        "metodo": metodo,
        "texto_reconocido": texto[:3000],
        **extraido,
    }
