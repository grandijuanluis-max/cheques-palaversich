"""
Importador Inteligente de Archivos Bancarios (Excel .xlsx/.xls y .csv/.txt).
Soporta exportaciones de:
- Banco Santander Argentina (Online Banking Empresas / ECHEQs)
- Banco de la Nación Argentina (BNA Empresas)
- Banco Galicia (Office Banking / Galicia Empresas)
- Interbanking / Macro / Nuevo Banco de Santa Fe / Credicoop / BBVA / Genérico

Detecta automáticamente:
- Fila de encabezados (salta títulos y resúmenes de cabecera del banco)
- Columnas por sinónimos (CUIT Librador, CUIT Endosante, Banco Emisor, Nro Cheque, Monto, Fecha Pago, CMC7)
- Formato de montos argentinos ($ 1.250.000,50) y fechas (DD/MM/YYYY o fechas nativas Excel)
- Resolución del código de entidad bancaria BCRA por nombre, alias o CMC7
"""

import csv
import datetime
import io
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

import openpyxl

from bcra_service import validar_cuit

# Alias comunes de bancos en Argentina -> código oficial BCRA
BANCO_ALIASES: Dict[str, int] = {
    "galicia": 7,
    "banco galicia": 7,
    "galicia y buenos aires": 7,
    "nacion": 11,
    "bna": 11,
    "banco nacion": 11,
    "banco de la nacion": 11,
    "provincia": 14,
    "bapro": 14,
    "banco provincia": 14,
    "provincia de buenos aires": 14,
    "icbc": 15,
    "industrial and commercial": 15,
    "citibank": 16,
    "citi": 16,
    "bbva": 17,
    "frances": 17,
    "banco frances": 17,
    "bbva frances": 17,
    "cordoba": 20,
    "bancor": 20,
    "provincia de cordoba": 20,
    "supervielle": 27,
    "ciudad": 29,
    "banco ciudad": 29,
    "patagonia": 34,
    "hipotecario": 44,
    "san juan": 45,
    "tucuman": 60,
    "municipal": 65,
    "municipal de rosario": 65,
    "santander": 72,
    "santander rio": 72,
    "banco santander": 72,
    "chubut": 83,
    "santa cruz": 86,
    "la pampa": 93,
    "corrientes": 94,
    "neuquen": 97,
    "hsbc": 150,
    "ggal": 150,
    "credicoop": 191,
    "valores": 198,
    "roela": 247,
    "mariva": 254,
    "itaú": 259,
    "itau": 259,
    "bma": 259,
    "tierra del fuego": 268,
    "saenz": 277,
    "meridian": 281,
    "macro": 285,
    "banco macro": 285,
    "comafi": 299,
    "piano": 301,
    "julio": 305,
    "rioja": 309,
    "del sol": 310,
    "chaco": 311,
    "formosa": 315,
    "cmf": 319,
    "santiago del estero": 321,
    "industrial": 322,
    "bind": 322,
    "santa fe": 330,
    "nuevo banco de santa fe": 330,
    "nbsf": 330,
    "bradesco": 336,
    "bst": 338,
    "servicios y transacciones": 338,
    "masventas": 341,
    "entre rios": 386,
    "bersa": 386,
    "columbia": 389,
    "bica": 426,
    "coinag": 431,
    "comercio": 432,
    "sucredito": 435,
    "dino": 448,
}


def normalizar_texto(txt: Any) -> str:
    if txt is None:
        return ""
    s = str(txt).strip().lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def parsear_cmc7(cmc7_raw: str) -> Optional[Dict[str, Any]]:
    """
    Parsea una línea CMC7 estándar argentina (29 dígitos):
    BBB (3): Código de Banco BCRA
    SSS (3): Sucursal
    PPPP (4): Código Postal
    NNNNNNNN (8): Número de Cheque
    CCCCCCCCCCC (11): Cuenta Corriente
    """
    digits = re.sub(r"\D", "", str(cmc7_raw or ""))
    if len(digits) == 29:
        return {
            "valido": True,
            "cmc7": digits,
            "codigo_entidad": int(digits[0:3]),
            "sucursal": digits[3:6],
            "codigo_postal": digits[6:10],
            "numero_cheque": str(int(digits[10:18])),
            "numero_cheque_raw": digits[10:18],
            "cuenta": digits[18:29],
        }
    # Algunos bancos exportan CMC7 con espacios o dígitos de control (30-31 dígitos)
    if 28 <= len(digits) <= 32:
        # Intentar extraer banco (primeros 3) y cheque (posiciones 10..18)
        return {
            "valido": True,
            "cmc7": digits,
            "codigo_entidad": int(digits[0:3]),
            "sucursal": digits[3:6],
            "codigo_postal": digits[6:10],
            "numero_cheque": str(int(digits[10:18])),
            "numero_cheque_raw": digits[10:18],
            "cuenta": digits[18:],
        }
    return None


def resolver_codigo_banco(
    valor: Any,
    bancos_bcra: Optional[List[Dict[str, Any]]] = None,
    banco_default: Optional[int] = None,
) -> Tuple[Optional[int], str]:
    """
    Resuelve el código numérico de entidad bancaria del BCRA a partir de un código o nombre de banco.
    """
    if valor is None or str(valor).strip() == "":
        if banco_default:
            return banco_default, _nombre_por_codigo(banco_default, bancos_bcra)
        return None, ""

    s_raw = str(valor).strip()

    # 1. ¿Es un código numérico directo (ej: "072", "72", "011 - BANCO NACION")?
    m_num = re.match(r"^0*(\d{1,3})(?:\s*[-–|].*)?$", s_raw)
    if m_num:
        cod = int(m_num.group(1))
        if 1 <= cod <= 999:
            return cod, _nombre_por_codigo(cod, bancos_bcra) or s_raw

    # 2. Normalizar y buscar en alias
    norm = normalizar_texto(s_raw)
    if norm in BANCO_ALIASES:
        cod = BANCO_ALIASES[norm]
        return cod, _nombre_por_codigo(cod, bancos_bcra)

    # Buscar coincidencia parcial en alias (priorizando claves más largas)
    for alias in sorted(BANCO_ALIASES.keys(), key=len, reverse=True):
        if alias in norm:
            cod = BANCO_ALIASES[alias]
            return cod, _nombre_por_codigo(cod, bancos_bcra)

    # 3. Buscar contra el catálogo oficial del BCRA
    if bancos_bcra:
        for b in bancos_bcra:
            denom_norm = normalizar_texto(b.get("denominacion", ""))
            if norm and (norm in denom_norm or denom_norm in norm):
                return int(b["codigoEntidad"]), b.get("denominacion", s_raw)

    if banco_default:
        return banco_default, _nombre_por_codigo(banco_default, bancos_bcra)

    return None, s_raw


def _nombre_por_codigo(cod: int, bancos_bcra: Optional[List[Dict[str, Any]]] = None) -> str:
    if bancos_bcra:
        for b in bancos_bcra:
            if int(b.get("codigoEntidad", -1)) == int(cod):
                return b.get("denominacion", f"Entidad #{cod}")
    nombres_rapidos = {
        7: "BANCO DE GALICIA Y BUENOS AIRES S.A.",
        11: "BANCO DE LA NACION ARGENTINA",
        14: "BANCO DE LA PROVINCIA DE BUENOS AIRES",
        17: "BANCO BBVA ARGENTINA S.A.",
        27: "BANCO SUPERVIELLE S.A.",
        29: "BANCO DE LA CIUDAD DE BUENOS AIRES",
        34: "BANCO PATAGONIA S.A.",
        72: "BANCO SANTANDER ARGENTINA S.A.",
        191: "BANCO CREDICOOP COOPERATIVO LIMITADO",
        285: "BANCO MACRO S.A.",
        330: "NUEVO BANCO DE SANTA FE SOCIEDAD ANONIMA",
    }
    return nombres_rapidos.get(int(cod), f"Entidad #{cod}")


def parsear_monto(valor: Any) -> float:
    """
    Convierte importes en formato argentino ($ 1.250.000,50) o inglés (1250000.50) a float.
    """
    if valor is None or valor == "":
        return 0.0
    if isinstance(valor, (int, float)):
        return float(valor)

    s = str(valor).strip()
    s = re.sub(r"[^\d.,\-]", "", s)
    if not s:
        return 0.0

    # Si tiene punto y coma: determinar cuál es el separador decimal
    if "." in s and "," in s:
        if s.rfind(",") > s.rfind("."):
            # Formato argentino: 1.250.000,50
            s = s.replace(".", "").replace(",", ".")
        else:
            # Formato inglés: 1,250,000.50
            s = s.replace(",", "")
    elif "," in s:
        # Si hay una sola coma con 1 o 2 decimales al final -> decimal
        partes = s.split(",")
        if len(partes) == 2 and len(partes[1]) <= 2:
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "." in s:
        # Si hay varios puntos (1.250.000) -> miles
        if s.count(".") > 1:
            s = s.replace(".", "")
        else:
            partes = s.split(".")
            if len(partes) == 2 and len(partes[1]) == 3 and len(partes[0]) <= 3:
                # Probable separador de miles (ej: 450.000)
                s = s.replace(".", "")

    try:
        return float(s)
    except ValueError:
        return 0.0


def parsear_fecha(valor: Any) -> str:
    """
    Normaliza fechas a formato YYYY-MM-DD.
    """
    if valor is None or valor == "":
        return ""
    if isinstance(valor, (datetime.datetime, datetime.date)):
        return valor.strftime("%Y-%m-%d")

    s = str(valor).strip().split(" ")[0]
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%Y/%m/%d", "%d/%m/%y", "%d.%m.%Y"):
        try:
            return datetime.datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return s


# Reglas de mapeo de encabezados de columnas
COLUMN_SYNONYMS: Dict[str, List[str]] = {
    "cuit_librador": [
        "cuit librador", "cuit emisor", "cuit del emisor", "cuit firmante",
        "cuit cuil librador", "cuit cuil emisor", "doc librador", "documento librador",
        "cuit pagador", "cuit cuenta", "cuit titular", "cuit"
    ],
    "cuit_endosante": [
        "cuit endosante", "cuit tenedor", "cuit remitente", "cuit depositante", "cuit cliente"
    ],
    "razon_social": [
        "razon social", "librador", "emisor", "nombre del emisor", "nombre emisor",
        "denominacion", "firmante", "titular", "nombre librador", "cliente", "endosante"
    ],
    "banco": [
        "banco emisor", "banco girado", "entidad girada", "entidad bancaria",
        "entidad emisora", "banco", "entidad", "cod banco", "codigo banco", "codigo entidad"
    ],
    "numero_cheque": [
        "nro cheque", "numero de cheque", "numero cheque", "n cheque", "nro de cheque",
        "cheque nro", "cheque", "nro echeq", "numero echeq", "comprobante", "nro valor"
    ],
    "monto": [
        "importe", "monto", "valor", "importe cheque", "monto cheque", "total", "pesos"
    ],
    "fecha_vto": [
        "fecha de pago", "fecha pago", "f pago", "fecha vencimiento", "fecha de vencimiento",
        "vencimiento", "vto", "fecha vto", "fecha cobro", "fecha de cobro", "f vencimiento"
    ],
    "cmc7": [
        "cmc7", "codigo cmc7", "banda magnetica", "linea cmc7"
    ],
    "estado_banco": [
        "estado", "estado echeq", "estado cheque", "situacion cheque"
    ],
    "id_echeq": [
        "id echeq", "id cheque", "identificador", "cheque id"
    ],
}


def _clasificar_columna(header_norm: str) -> Optional[str]:
    if not header_norm:
        return None
    # Búsqueda exacta primero
    for campo, sinonimos in COLUMN_SYNONYMS.items():
        if header_norm in sinonimos:
            return campo
    # Búsqueda por contención (evitando confundir "fecha emision" con "emisor")
    if "fecha" in header_norm:
        if any(k in header_norm for k in ["pago", "venc", "vto", "cobro"]):
            return "fecha_vto"
        return None
    if "cuit" in header_norm or "cuil" in header_norm:
        if any(k in header_norm for k in ["endos", "tened", "remit", "benef", "client"]):
            return "cuit_endosante"
        return "cuit_librador"
    if "cmc7" in header_norm:
        return "cmc7"
    if any(k in header_norm for k in ["importe", "monto"]):
        return "monto"
    if any(k in header_norm for k in ["banco", "entidad", "girad"]):
        return "banco"
    if any(k in header_norm for k in ["cheque", "echeq", "valor"]):
        if "estado" in header_norm:
            return "estado_banco"
        if "id" in header_norm:
            return "id_echeq"
        return "numero_cheque"
    if any(k in header_norm for k in ["librador", "emisor", "firmante", "razon", "denominacion", "cliente"]):
        return "razon_social"
    if "estado" in header_norm:
        return "estado_banco"
    return None


def _celda_a_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, (datetime.datetime, datetime.date)):
        return val.strftime("%d/%m/%Y")
    return str(val)


def _leer_filas_archivo(filename: str, content: bytes) -> Tuple[List[List[Any]], str, str]:
    """
    Lee cualquier archivo .xlsx, .xls, .csv o .txt y retorna (filas, tipo_archivo, delimitador).
    """
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""

    if ext == "xlsx":
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
        ws = wb.active
        filas = [list(row) for row in ws.iter_rows(values_only=True)]
        return filas, "xlsx", ";"

    if ext == "xls":
        import xlrd
        wb = xlrd.open_workbook(file_contents=content)
        ws = wb.sheet_by_index(0)
        filas = []
        for r in range(ws.nrows):
            fila = []
            for c in range(ws.ncols):
                cell = ws.cell(r, c)
                val = cell.value
                if cell.ctype == xlrd.XL_CELL_DATE:
                    dt_tuple = xlrd.xldate_as_tuple(val, wb.datemode)
                    val = f"{dt_tuple[0]:04d}-{dt_tuple[1]:02d}-{dt_tuple[2]:02d}"
                fila.append(val)
            filas.append(fila)
        return filas, "xls", ";"

    # CSV / TXT
    texto = None
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            texto = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if texto is None:
        texto = content.decode("latin-1", errors="ignore")

    # Detectar delimitador en las primeras líneas no vacías
    muestra = "\n".join([l for l in texto.splitlines()[:20] if l.strip()])
    delim = ";"
    counts = {d: muestra.count(d) for d in (";", "\t", ",", "|")}
    best = max(counts, key=counts.get)
    if counts[best] > 0:
        delim = best

    reader = csv.reader(io.StringIO(texto), delimiter=delim)
    return [row for row in reader], "csv", delim


def detectar_origen_banco(filas: List[List[Any]], filename: str) -> str:
    """
    Intenta identificar desde qué Home Banking fue exportado el archivo.
    Revisa únicamente el nombre del archivo y las primeras 3 filas de título (antes de los cheques).
    """
    texto_cabecera = normalizar_texto(filename) + " "
    for fila in filas[:2]:
        texto_cabecera += " ".join(normalizar_texto(c) for c in fila if c is not None) + " "

    if "santander" in texto_cabecera:
        return "Banco Santander Empresas"
    if (
        "galicia" in texto_cabecera
        or "office banking" in texto_cabecera
        or "listadochequesrecibidos" in texto_cabecera
        or ("datos del cheque" in texto_cabecera and "datos del librador" in texto_cabecera)
    ):
        return "Banco Galicia (Office Banking)"
    if "nacion" in texto_cabecera or "bna" in texto_cabecera:
        return "Banco de la Nación Argentina"
    if "interbanking" in texto_cabecera:
        return "Interbanking"
    if "macro" in texto_cabecera:
        return "Banco Macro Empresas"
    if "santa fe" in texto_cabecera:
        return "Nuevo Banco de Santa Fe"
    if "credicoop" in texto_cabecera:
        return "Banco Credicoop"
    return "Archivo Bancario Estándar"


def _detectar_mapa_doble_encabezado(filas: List[List[Any]]) -> Tuple[int, Dict[str, int]]:
    """
    Detecta el formato oficial de doble encabezado de Banco Galicia (Office Banking):
    Fila 0: 'Datos del cheque', ..., 'Datos del librador', ..., 'Datos del beneficiario actual', ..., 'Historial de endosos'
    Fila 1: 'Nº de cheque', 'Cláusula', 'Recibido de', 'CUIT/CUIL/CDI', ..., 'Razón social', 'CUIT/CUIL/CDI', ...
    Retorna (header_idx, col_map) si coincide, o (-1, {}) si no aplica.
    """
    for idx in range(min(5, len(filas) - 1)):
        row_sec = [normalizar_texto(c) for c in filas[idx]]
        row_sub = [normalizar_texto(c) for c in filas[idx + 1]]

        joined_sec = " ".join(row_sec)
        if "datos del cheque" in joined_sec and "datos del librador" in joined_sec:
            # Propagar nombre de sección hacia la derecha (fill-forward)
            secciones: List[str] = []
            sec_actual = ""
            for i in range(max(len(row_sec), len(row_sub))):
                val = row_sec[i] if i < len(row_sec) else ""
                if val:
                    sec_actual = val
                secciones.append(sec_actual)

            col_map: Dict[str, int] = {}
            for col_i, sub in enumerate(row_sub):
                sec = secciones[col_i] if col_i < len(secciones) else ""
                if sec == "datos del librador":
                    if "razon social" in sub or "denominacion" in sub:
                        col_map["razon_social"] = col_i
                    elif "cuit" in sub or "cuil" in sub:
                        col_map["cuit_librador"] = col_i
                elif sec == "datos del cheque":
                    if "de cheque" in sub or "nro cheque" in sub or sub == "n de cheque":
                        col_map["numero_cheque"] = col_i
                    elif "clausula" in sub:
                        col_map["clausula"] = col_i
                    elif "recibido de" in sub:
                        col_map["nombre_endosante"] = col_i
                    elif ("cuit" in sub or "cuil" in sub) and "cuit_endosante" not in col_map:
                        # La primera columna CUIT pegada a "Recibido de" es el cliente que entregó el cheque
                        col_map["cuit_endosante"] = col_i
                    elif "fecha de pago" in sub or "fecha pago" in sub:
                        col_map["fecha_vto"] = col_i
                    elif "importe" in sub or "monto" in sub:
                        col_map["monto"] = col_i
                    elif "estado" in sub:
                        col_map["estado_banco"] = col_i
                    elif "banco emisor" in sub or "banco" in sub:
                        col_map["banco"] = col_i
                    elif "id del cheque" in sub:
                        col_map["id_echeq"] = col_i
                    elif "cmc7" in sub:
                        col_map["cmc7"] = col_i
                elif sec == "cantidad":
                    if "endosos" in sub:
                        col_map["cant_endosos"] = col_i
                elif sec == "historial de endosos":
                    if "estado del endoso" in sub:
                        col_map["estado_endoso"] = col_i
                    elif "endosante" in sub and "nombre_endosante" not in col_map:
                        col_map["nombre_endosante"] = col_i

            if "cuit_librador" in col_map or "numero_cheque" in col_map:
                return idx + 1, col_map
    return -1, {}


def parsear_archivo_bancario(
    filename: str,
    content: bytes,
    bancos_bcra: Optional[List[Dict[str, Any]]] = None,
    banco_origen_forzado: Optional[str] = None,
    codigo_banco_default: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Procesa un Excel/CSV exportado desde el banco de Palaversich y devuelve
    la lista estructurada de cheques lista para auditar en masa contra el BCRA.
    """
    filas, tipo_archivo, delimiter = _leer_filas_archivo(filename, content)
    if not filas:
        return {"exito": False, "error": "El archivo está vacío o no pudo leerse."}

    origen_detectado = banco_origen_forzado if (banco_origen_forzado and banco_origen_forzado != "AUTO") else detectar_origen_banco(filas, filename)

    # 1. Intentar primero el formato real de doble encabezado (Banco Galicia - ListadoChequesRecibidos)
    header_idx, col_map = _detectar_mapa_doble_encabezado(filas)

    # 2. Si no es doble encabezado, buscar la fila de encabezados simple (hasta las primeras 25 filas)
    if header_idx == -1:
        best_score = 0
        for idx, fila in enumerate(filas[:25]):
            temp_map: Dict[str, int] = {}
            for col_i, cell in enumerate(fila):
                h_norm = normalizar_texto(cell)
                campo = _clasificar_columna(h_norm)
                if campo and campo not in temp_map:
                    temp_map[campo] = col_i
            score = len(temp_map)
            tiene_clave = ("cuit_librador" in temp_map) or ("numero_cheque" in temp_map) or ("cmc7" in temp_map)
            if tiene_clave and score > best_score and score >= 2:
                best_score = score
                header_idx = idx
                col_map = temp_map

    cheques_extraidos: List[Dict[str, Any]] = []
    advertencias: List[str] = []

    if header_idx == -1:
        # Fallback: intentar parsear filas sin encabezado (orden clásico: CUIT;Banco;Nro;Monto;Vto;Cliente)
        advertencias.append("No se detectaron títulos de columnas explícitos; se intentó lectura por orden estándar (CUIT, Banco, N° Cheque, Monto, Vto, Cliente).")
        for r_idx, fila in enumerate(filas, start=1):
            non_empty = [c for c in fila if c is not None and str(c).strip() != ""]
            if len(non_empty) < 3:
                continue
            cuit_raw = re.sub(r"\D", "", str(fila[0] or ""))
            if len(cuit_raw) != 11:
                continue
            cod_b, nom_b = resolver_codigo_banco(fila[1] if len(fila) > 1 else None, bancos_bcra, codigo_banco_default)
            nro_ch = re.sub(r"\D", "", str(fila[2] if len(fila) > 2 else ""))
            monto = parsear_monto(fila[3] if len(fila) > 3 else 0)
            vto = parsear_fecha(fila[4] if len(fila) > 4 else "")
            cliente = str(fila[5] if len(fila) > 5 else "").strip()
            valido_cuit, msg_cuit = validar_cuit(cuit_raw)
            cheques_extraidos.append({
                "fila": r_idx,
                "cuit": cuit_raw,
                "cuit_valido": valido_cuit,
                "cuit_error": "" if valido_cuit else msg_cuit,
                "cuit_endosante": "",
                "razon_social": cliente,
                "codigo_entidad": cod_b or 0,
                "nombre_banco": nom_b,
                "numero_cheque": nro_ch,
                "monto": monto,
                "fecha_vto": vto,
                "estado_banco": "Pendiente",
                "cmc7": "",
                "raw_row": [_celda_a_str(c) for c in fila],
            })
    else:
        for r_idx, fila in enumerate(filas[header_idx + 1 :], start=header_idx + 2):
            if not any(c is not None and str(c).strip() != "" for c in fila):
                continue

            def get_val(campo: str) -> Any:
                idx_c = col_map.get(campo)
                if idx_c is None or idx_c >= len(fila):
                    return None
                return fila[idx_c]

            cmc7_val = str(get_val("cmc7") or "").strip()
            cmc7_parsed = parsear_cmc7(cmc7_val) if cmc7_val else None

            cuit_raw = re.sub(r"\D", "", str(get_val("cuit_librador") or ""))
            cuit_endosante = re.sub(r"\D", "", str(get_val("cuit_endosante") or ""))
            # Si falta el CUIT librador pero vino endosante, avisar y usar el disponible
            if not cuit_raw and len(cuit_endosante) == 11:
                cuit_raw = cuit_endosante

            nro_raw = str(get_val("numero_cheque") or "").strip()
            nro_digits = re.sub(r"\D", "", nro_raw)
            if not nro_digits and cmc7_parsed:
                nro_digits = cmc7_parsed["numero_cheque"]

            # Saltar filas de totales o pies de página del banco
            if not cuit_raw and not nro_digits:
                continue
            fila_txt = normalizar_texto(" ".join(str(x or "") for x in fila[:4]))
            if any(k in fila_txt for k in ["total general", "subtotal", "cantidad de cheques", "totales"]):
                continue

            banco_val = get_val("banco")
            cod_banco, nom_banco = resolver_codigo_banco(banco_val, bancos_bcra, codigo_banco_default)
            if (not cod_banco) and cmc7_parsed:
                cod_banco = cmc7_parsed["codigo_entidad"]
                nom_banco = _nombre_por_codigo(cod_banco, bancos_bcra)
            if not cod_banco:
                # Si el banco del archivo es conocido y no trajo columna banco, fallback opcional
                if codigo_banco_default:
                    cod_banco = codigo_banco_default
                    nom_banco = _nombre_por_codigo(cod_banco, bancos_bcra)
                else:
                    cod_banco = 0
                    nom_banco = str(banco_val or "Sin especificar").strip()

            monto = parsear_monto(get_val("monto"))
            fecha_vto = parsear_fecha(get_val("fecha_vto"))
            razon = str(get_val("razon_social") or "").strip()
            nombre_endosante = str(get_val("nombre_endosante") or "").strip()
            estado_banco = str(get_val("estado_banco") or "Pendiente Aceptación").strip()
            estado_endoso = str(get_val("estado_endoso") or "").strip()
            if estado_endoso and estado_endoso.lower() not in estado_banco.lower():
                estado_banco = f"{estado_banco} ({estado_endoso})"
            clausula = str(get_val("clausula") or "").strip()
            id_echeq = str(get_val("id_echeq") or "").strip()
            cant_endosos_raw = str(get_val("cant_endosos") or "").strip()
            cant_endosos = int(cant_endosos_raw) if cant_endosos_raw.isdigit() else 0

            es_tercero = bool(cuit_endosante and len(cuit_endosante) == 11 and cuit_endosante != cuit_raw)

            valido_cuit, msg_cuit = validar_cuit(cuit_raw)

            cheques_extraidos.append({
                "fila": r_idx,
                "cuit": cuit_raw,
                "cuit_valido": valido_cuit,
                "cuit_error": "" if valido_cuit else msg_cuit,
                "cuit_endosante": cuit_endosante if len(cuit_endosante) == 11 else "",
                "nombre_endosante": nombre_endosante,
                "es_tercero": es_tercero,
                "razon_social": razon,
                "codigo_entidad": cod_banco,
                "nombre_banco": nom_banco,
                "numero_cheque": nro_digits or nro_raw,
                "monto": monto,
                "fecha_vto": fecha_vto,
                "estado_banco": estado_banco,
                "clausula": clausula,
                "id_echeq": id_echeq,
                "cant_endosos": cant_endosos,
                "cmc7": cmc7_parsed["cmc7"] if cmc7_parsed else cmc7_val,
                "sucursal": cmc7_parsed["sucursal"] if cmc7_parsed else "",
                "numero_cuenta": cmc7_parsed["cuenta"] if cmc7_parsed else "",
                "raw_row": [_celda_a_str(c) for c in fila],
            })

    if not cheques_extraidos:
        return {
            "exito": False,
            "error": "No se encontraron filas de cheques válidas en el archivo. Verificá que incluya CUIT y N° de Cheque.",
            "columnas_detectadas": col_map,
        }

    # Guardar exactamente las filas de encabezado originales del banco para poder re-exportar idéntico
    header_rows = []
    if header_idx >= 0:
        header_rows = [[_celda_a_str(c) for c in r] for r in filas[: header_idx + 1]]

    return {
        "exito": True,
        "archivo": filename,
        "tipo_archivo": tipo_archivo,
        "delimiter": delimiter,
        "header_rows": header_rows,
        "banco_origen_detectado": origen_detectado,
        "fila_encabezado": header_idx + 1 if header_idx >= 0 else None,
        "columnas_detectadas": list(col_map.keys()),
        "total_cheques": len(cheques_extraidos),
        "monto_total": sum(c["monto"] for c in cheques_extraidos),
        "advertencias": advertencias,
        "cheques": cheques_extraidos,
    }


def generar_excel_plantilla(banco: str = "SANTANDER") -> bytes:
    """
    Genera un archivo Excel (.xlsx) realista con formato de exportación bancaria
    (Santander, Galicia o Nación) listo para descargar y probar o usar como plantilla.
    """
    wb = openpyxl.Workbook()
    ws = wb.active

    banco_up = (banco or "SANTANDER").upper()
    if banco_up == "GALICIA":
        ws.title = "ECHEQs_Galicia"
        ws.append(["BANCO GALICIA - OFFICE BANKING - ECHEQS RECIBIDOS PENDIENTES DE ACEPTACION"])
        ws.append(["Cuenta: PALAVERSICH Y CIA S.A.C. - CUIT 30-52352296-1"])
        ws.append([])
        ws.append(["Número de cheque", "CUIT del emisor", "Nombre del emisor", "Banco emisor", "Monto", "Fecha de pago", "Estado", "CMC7"])
        ws.append(["41276272", "30-50001091-2", "CLIENTE EJEMPLO 1 S.A.", "BANCO NACION", 1500000.00, "30/01/2027", "Pendiente de Aceptación", "01100000004127627200012345678"])
        ws.append(["4829102", "30-50000173-5", "CLIENTE EJEMPLO 2 S.R.L.", "BANCO GALICIA", 980000.50, "28/12/2026", "Pendiente de Aceptación", "00703100000482910212345678901"])
    elif banco_up == "NACION":
        ws.title = "ECHEQs_BNA"
        ws.append(["BANCO DE LA NACION ARGENTINA - BNA EMPRESAS - CONSULTA DE ECHEQS"])
        ws.append(["Beneficiario: PALAVERSICH Y CIA S.A.C. - CUIT 30-52352296-1"])
        ws.append([])
        ws.append(["N° Cheque", "CUIT Librador", "Denominación", "Entidad Girada", "Importe ($)", "F. Pago", "Estado ECHEQ"])
        ws.append(["41276272", "30500010912", "CLIENTE EJEMPLO 1 S.A.", "011 - BANCO DE LA NACION ARGENTINA", "$ 1.500.000,00", "30/01/2027", "EMITIDO-PENDIENTE"])
        ws.append(["6638291", "30500001735", "CLIENTE EJEMPLO 2 S.R.L.", "007 - BANCO DE GALICIA Y BUENOS AIRES S.A.", "$ 980.000,00", "05/01/2027", "EMITIDO-PENDIENTE"])
    else:
        ws.title = "ECHEQs_Santander"
        ws.append(["BANCO SANTANDER ARGENTINA - ONLINE BANKING EMPRESAS"])
        ws.append(["Reporte: Cheques Electrónicos (ECHEQ) Recibidos - PALAVERSICH Y CIA S.A.C. (CUIT 30-52352296-1)"])
        ws.append([])
        ws.append(["Nro. Cheque", "CUIT Emisor", "Razón Social Emisor", "Banco Girado", "Importe", "Fecha de Pago", "Estado", "CMC7"])
        ws.append(["41276272", "30-50001091-2", "CLIENTE EJEMPLO 1 S.A.", "Banco Nación", "$ 1.500.000,00", "30/01/2027", "Pendiente de Aceptación", "01100000004127627200012345678"])
        ws.append(["1928374", "30-50000173-5", "CLIENTE EJEMPLO 2 S.R.L.", "Banco Galicia", "$ 980.000,00", "10/12/2026", "Pendiente de Aceptación", "00702200000192837400012345678"])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()
