import json
import os
import re
from datetime import datetime, timezone, timedelta

import requests

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"


def notificar_admin(mensaje: str) -> bool:
    """Envía una alerta privada al administrador por Telegram si está configurado."""
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    admin_id = os.environ.get("TELEGRAM_ADMIN_CHAT_ID", "").strip()
    if not token or not admin_id or not mensaje:
        return False

    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": admin_id,
                "text": mensaje[:3900],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
        return bool(r.ok and r.json().get("ok"))
    except Exception as e:
        print(f"[ALERTA] Aviso enviando notificación admin: {type(e).__name__}")
        return False


def _obtener_cliente_sheets():
    """Inicializa cliente gspread desde secreto JSON sin imprimir credenciales."""
    creds_raw = os.environ.get("GOOGLE_SHEETS_CREDENTIALS", "").strip()
    sheet_id = os.environ.get("GOOGLE_SHEET_ID", "").strip()
    if not creds_raw or not sheet_id:
        return None

    try:
        import gspread
        from google.oauth2.service_account import Credentials

        info = json.loads(creds_raw)
        scopes = ["https://www.googleapis.com/auth/spreadsheets"]
        creds = Credentials.from_service_account_info(info, scopes=scopes)
        gc = gspread.authorize(creds)
        return gc.open_by_key(sheet_id)
    except Exception as e:
        print(f"[SHEETS] Aviso conectando a Google Sheets: {type(e).__name__}")
        return None


def _asegurar_hoja(spreadsheet, nombre: str, encabezados: list):
    try:
        ws = spreadsheet.worksheet(nombre)
    except Exception:
        ws = spreadsheet.add_worksheet(title=nombre, rows=2000, cols=len(encabezados) + 2)
        ws.append_row(encabezados, value_input_option="USER_ENTERED")
    return ws


def evaluar_historial_precio_ml(mlm_id: str, titulo: str, precio_actual: int, dias_ventana: int = 30) -> dict:
    """
    Historial de precios tipo Camel para Mercado Libre:
    - Registra la observación de precio del MLM_ID.
    - Si en los últimos N días estuvo más barato o igual, marca 'es_minimo_reciente': False.
    """
    resultado = {"es_minimo_reciente": True, "minimo_previo": 0, "motivo": "", "referencia_historial": 0}
    if not mlm_id or precio_actual <= 0:
        return resultado

    sh = _obtener_cliente_sheets()
    if not sh:
        return resultado

    try:
        ws = _asegurar_hoja(sh, "Historial_Precios", ["fecha_utc", "mlm_id", "precio_mxn", "titulo"])
        registros = ws.get_all_records()
        limite_fecha = datetime.now(timezone.utc) - timedelta(days=dias_ventana)

        precios_previos = []
        for fila in registros[-1500:]:
            if str(fila.get("mlm_id", "")).strip().upper() != mlm_id.upper():
                continue
            fecha_str = str(fila.get("fecha_utc", "")).strip()
            try:
                fecha_dt = datetime.strptime(fecha_str, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
                if fecha_dt < limite_fecha:
                    continue
            except ValueError:
                pass

            try:
                p_prev = int(float(str(fila.get("precio_mxn", 0)).replace("$", "").replace(",", "").strip()))
                if p_prev > 0:
                    precios_previos.append(p_prev)
            except ValueError:
                continue

        ahora_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
        ws.append_row([ahora_str, mlm_id.upper(), precio_actual, titulo[:120]], value_input_option="USER_ENTERED")

        if precios_previos:
            # Referencia habitual: mediana de 30 días (no el máximo ni el tachado).
            ordenados = sorted(precios_previos)
            n = len(ordenados)
            resultado["referencia_historial"] = (
                ordenados[n // 2] if n % 2 else (ordenados[n // 2 - 1] + ordenados[n // 2]) // 2)
            min_prev = min(precios_previos)
            resultado["minimo_previo"] = min_prev
            if precio_actual >= min_prev:
                resultado["es_minimo_reciente"] = False
                resultado["motivo"] = f"precio ${precio_actual:,} no mejora el mínimo reciente de ${min_prev:,}"
    except Exception as e:
        print(f"[SHEETS] Aviso consultando historial de precios: {type(e).__name__}")

    return resultado


def registrar_publicacion_sheet(oferta: dict, publico_reel: bool = False):
    """Guarda cada oferta publicada en la pestaña Publicaciones de Google Sheets."""
    sh = _obtener_cliente_sheets()
    if not sh:
        return

    try:
        ws = _asegurar_hoja(
            sh,
            "Publicaciones",
            ["fecha_utc", "tier", "nicho", "mlm_id", "titulo", "precio", "precio_anterior", "descuento", "reel", "url"],
        )
        ahora_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
        ws.append_row(
            [
                ahora_str,
                oferta.get("tier", ""),
                oferta.get("nicho", ""),
                oferta.get("mlm_id", ""),
                (oferta.get("titulo") or "")[:150],
                oferta.get("precio", ""),
                oferta.get("precio_anterior", ""),
                oferta.get("descuento", ""),
                "SI" if publico_reel else "NO",
                oferta.get("url", ""),
            ],
            value_input_option="USER_ENTERED",
        )
    except Exception as e:
        print(f"[SHEETS] Aviso registrando publicación: {type(e).__name__}")


def _parsear_respuesta_grounding(texto_crudo: str) -> dict:
    limpio = re.sub(r"^```(?:json)?|```$", "", (texto_crudo or "").strip(), flags=re.MULTILINE).strip()
    match = re.search(r"\{.*\}", limpio, flags=re.DOTALL)
    if not match:
        return {"es_oferta_real": False, "precio_referencia_web": None, "tienda": "", "motivo": "sin referencia verificable"}
    data = json.loads(match.group(0))
    return {
        "es_oferta_real": bool(data.get("es_oferta_real", False)),
        "precio_referencia_web": data.get("precio_referencia_web"),
        "tienda": str(data.get("tienda_comparada") or "")[:40],
        "motivo": str(data.get("motivo") or "")[:100],
    }


def validar_oferta_con_grounding(titulo: str, precio_ml: int) -> dict:
    """
    Usa Google Search Grounding en Gemini para comprobar si el precio de Mercado Libre
    es competitivo frente a otras tiendas en México. En duda o error NO hay referencia: el filtro real rechaza.
    """
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    defecto = {"es_oferta_real": False, "precio_referencia_web": None, "tienda": "", "motivo": "sin referencia verificable"}
    if not api_key or not titulo or precio_ml <= 0:
        return defecto

    prompt = (
        f"Busca el precio actual en México (en pesos mexicanos MXN) de este producto:\n"
        f"\"{titulo}\"\n"
        f"Mercado Libre lo anuncia en ${precio_ml:,} MXN.\n"
        f"Compara con Amazon México, Walmart, Liverpool, Coppel, Elektra, Costco, Sam's Club, Home Depot, Sears, Sanborns o tienda oficial de la marca en México. "
        f"precio_referencia_web debe ser el precio habitual actual del mismo producto y variante en otra tienda, no un precio de lista.\n"
        f"Si en otras tiendas cuesta igual o más barato que ${precio_ml:,} MXN, entonces NO es oferta real (es precio inflado).\n"
        f"Responde ÚNICAMENTE con un objeto JSON válido con estas claves:\n"
        f'{{"es_oferta_real": true, "precio_referencia_web": 0, "tienda_comparada": "nombre", "motivo": "máximo 12 palabras"}}'
    )

    try:
        res = requests.post(
            GEMINI_URL,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "tools": [{"google_search": {}}],
                "generationConfig": {"temperature": 0.1, "maxOutputTokens": 300},
            },
            timeout=25,
        )
        if not res.ok:
            print(f"[GROUNDING] Aviso Gemini HTTP {res.status_code} (sin referencia)")
            return defecto

        candidatos = res.json().get("candidates") or []
        partes = (candidatos[0].get("content", {}).get("parts") or []) if candidatos else []
        texto = "".join(p.get("text", "") for p in partes).strip()
        return _parsear_respuesta_grounding(texto)
    except Exception as e:
        print(f"[GROUNDING] Aviso validando precio web (sin referencia): {type(e).__name__}")
        return defecto


# ==============================================================================
# FASE 2: /avisame + Lista de Deseos en Google Sheets
# ==============================================================================

ENCABEZADOS_DESEOS = [
    "chat_id",
    "usuario",
    "url_original",
    "url_afiliado",
    "mlm_id",
    "titulo",
    "precio_objetivo",
    "ultimo_precio",
    "estado",
    "fecha_creacion",
    "fecha_notificacion",
]
ENCABEZADOS_CONFIG = ["clave", "valor"]
MAX_DESEOS_POR_USUARIO = 15
MAX_EVALUACIONES_DESEOS = 40

_CHARS_INVISIBLES = re.compile(r"[\u200b\u200c\u200d\ufeff\xa0]")
_PATRON_AVISAME = re.compile(r"^/avisame(?:@[A-Za-z0-9_]+)?(?:\s+|$)", re.IGNORECASE)
_PATRON_URL = re.compile(r"(https?://\S+)", re.IGNORECASE)
_PATRON_PRECIO = re.compile(r"\$?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?")


def _limpiar_texto_entrada(texto: str) -> str:
    limpio = _CHARS_INVISIBLES.sub(" ", texto or "")
    return re.sub(r"\s+", " ", limpio).strip()


def _es_url_mercadolibre_mx(url: str) -> bool:
    try:
        from urllib.parse import urlparse

        host = (urlparse(url).netloc or "").lower().split(":")[0]
        return (
            host == "mercadolibre.com.mx"
            or host.endswith(".mercadolibre.com.mx")
            or host == "meli.la"
        )
    except Exception:
        return False


def parsear_comando_avisame(texto: str):
    """Parsea `/avisame <url> <precio_objetivo>` tolerando menciones, comas y `$`."""
    limpio = _limpiar_texto_entrada(texto)
    if not _PATRON_AVISAME.match(limpio):
        return None

    resto = _PATRON_AVISAME.sub("", limpio, count=1).strip()
    m_url = _PATRON_URL.search(resto)
    if not m_url:
        return None

    url = m_url.group(1).strip()
    if not _es_url_mercadolibre_mx(url):
        return None

    texto_precio = (resto[:m_url.start()] + " " + resto[m_url.end():]).strip()
    m_precio = _PATRON_PRECIO.search(texto_precio)
    if not m_precio:
        return None

    try:
        precio_num = float(m_precio.group(0).replace("$", "").replace(",", "").strip())
    except ValueError:
        return None

    if precio_num <= 0:
        return None

    precio_objetivo = int(round(precio_num)) if precio_num.is_integer() else round(precio_num, 2)
    return {"url": url, "precio_objetivo": precio_objetivo}


def enviar_mensaje_telegram(chat_id: str, texto: str, disable_preview: bool = False) -> bool:
    """Envía un mensaje directo por Telegram al chat_id indicado."""
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    if not token or not chat_id or not texto:
        return False

    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": str(chat_id),
                "text": texto[:3900],
                "parse_mode": "HTML",
                "disable_web_page_preview": disable_preview,
            },
            timeout=15,
        )
        return bool(r.ok and r.json().get("ok"))
    except Exception as e:
        print(f"[DESEOS] Aviso enviando mensaje Telegram: {type(e).__name__}")
        return False


def _leer_config_valor(sh, clave: str, defecto: str = "") -> str:
    ws = _asegurar_hoja(sh, "Config", ENCABEZADOS_CONFIG)
    filas = ws.get_all_values()
    for fila in filas[1:]:
        if len(fila) >= 2 and fila[0].strip() == clave:
            return fila[1].strip()
    return defecto


def _guardar_config_valor(sh, clave: str, valor: str) -> None:
    ws = _asegurar_hoja(sh, "Config", ENCABEZADOS_CONFIG)
    filas = ws.get_all_values()
    for idx, fila in enumerate(filas[1:], start=2):
        if len(fila) >= 1 and fila[0].strip() == clave:
            ws.update_cell(idx, 2, str(valor))
            return
    ws.append_row([clave, str(valor)], value_input_option="USER_ENTERED")


def _idx_columna(encabezados: list) -> dict:
    return {col.strip(): i for i, col in enumerate(encabezados)}


def procesar_comandos_avisame(sh, extraer_datos_fn, blindar_url_fn, extraer_mlm_fn) -> int:
    """Lee nuevos comandos `/avisame` de Telegram y actualiza la pestaña `Deseos`."""
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    if not token or not sh:
        return 0

    offset_str = _leer_config_valor(sh, "telegram_offset", "0")
    params = {"timeout": 5, "allowed_updates": json.dumps(["message"])}
    if offset_str.isdigit() and int(offset_str) > 0:
        params["offset"] = int(offset_str) + 1

    try:
        resp = requests.get(
            f"https://api.telegram.org/bot{token}/getUpdates",
            params=params,
            timeout=12,
        )
        if not resp.ok:
            print(f"[DESEOS] Aviso getUpdates HTTP {resp.status_code}")
            return 0
        data = resp.json()
        if not data.get("ok"):
            return 0
    except Exception as e:
        print(f"[DESEOS] Aviso consultando getUpdates: {type(e).__name__}")
        return 0

    updates = data.get("result") or []
    if not updates:
        return 0

    ws_deseos = _asegurar_hoja(sh, "Deseos", ENCABEZADOS_DESEOS)
    filas = ws_deseos.get_all_values()
    enc = filas[0] if filas else ENCABEZADOS_DESEOS
    col = _idx_columna(enc)

    max_update_id = int(offset_str) if offset_str.isdigit() else 0
    procesados = 0
    ahora_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    for upd in updates:
        upd_id = upd.get("update_id")
        if isinstance(upd_id, int) and upd_id > max_update_id:
            max_update_id = upd_id

        msg = upd.get("message") or {}
        texto = msg.get("text") or ""
        chat = msg.get("chat") or {}
        chat_id = str(chat.get("id") or "").strip()
        if not chat_id or not _PATRON_AVISAME.match(_limpiar_texto_entrada(texto)):
            continue

        remitente = msg.get("from") or {}
        usuario = (remitente.get("username") or remitente.get("first_name") or chat_id).strip()

        parsed = parsear_comando_avisame(texto)
        if not parsed:
            enviar_mensaje_telegram(
                chat_id,
                "Uso: <code>/avisame &lt;url_mercadolibre&gt; &lt;precio_objetivo&gt;</code>\n"
                "Ejemplo: <code>/avisame https://articulo.mercadolibre.com.mx/MLM-123456-producto 1299</code>",
                disable_preview=True,
            )
            continue

        url_orig = parsed["url"]
        precio_obj = parsed["precio_objetivo"]
        mlm_id = (extraer_mlm_fn(url_orig) or "").strip().upper()

        # Buscar duplicado activo o contar activos del usuario
        fila_dup_idx = None
        activos_usuario = 0
        for idx, fila in enumerate(filas[1:], start=2):
            f_chat = fila[col["chat_id"]].strip() if len(fila) > col["chat_id"] else ""
            f_estado = fila[col["estado"]].strip().upper() if len(fila) > col["estado"] else ""
            if f_chat != chat_id or f_estado != "ACTIVO":
                continue
            activos_usuario += 1
            f_url = fila[col["url_original"]].strip() if len(fila) > col["url_original"] else ""
            f_mlm = fila[col["mlm_id"]].strip().upper() if len(fila) > col["mlm_id"] else ""
            if f_url == url_orig or (mlm_id and f_mlm == mlm_id):
                fila_dup_idx = idx

        if fila_dup_idx is not None:
            ws_deseos.update_cell(fila_dup_idx, col["precio_objetivo"] + 1, precio_obj)
            enviar_mensaje_telegram(
                chat_id,
                f"✅ Actualicé tu alerta para este producto a <b>${precio_obj:,} MXN</b>.",
                disable_preview=True,
            )
            procesados += 1
            continue

        if activos_usuario >= MAX_DESEOS_POR_USUARIO:
            enviar_mensaje_telegram(
                chat_id,
                f"⚠️ Alcanzaste el límite de {MAX_DESEOS_POR_USUARIO} deseos activos.",
                disable_preview=True,
            )
            continue

        info = {}
        try:
            info = extraer_datos_fn(url_orig) or {}
        except Exception:
            info = {}

        mlm_final = (info.get("mlm_id") or mlm_id or "").strip().upper()
        titulo = (info.get("titulo") or "Producto de Mercado Libre")[:140]
        ultimo_precio = info.get("precio_actual") or 0
        url_afiliado = blindar_url_fn(info.get("url") or url_orig) or url_orig

        nueva_fila = [
            chat_id,
            usuario,
            url_orig,
            url_afiliado,
            mlm_final,
            titulo,
            precio_obj,
            ultimo_precio,
            "ACTIVO",
            ahora_iso,
            "",
        ]
        ws_deseos.append_row(nueva_fila, value_input_option="USER_ENTERED")
        filas.append([str(x) for x in nueva_fila])
        enviar_mensaje_telegram(
            chat_id,
            f"🔔 ¡Listo! Te avisaré cuando <b>{titulo}</b> baje a <b>${precio_obj:,} MXN</b> o menos.",
            disable_preview=True,
        )
        procesados += 1

    if max_update_id > (int(offset_str) if offset_str.isdigit() else 0):
        _guardar_config_valor(sh, "telegram_offset", str(max_update_id))

    return procesados


def revisar_deseos_activos(sh, extraer_datos_fn, blindar_url_fn) -> int:
    """Revisa deseos en estado ACTIVO y notifica por Telegram si alcanzan el precio objetivo."""
    if not sh:
        return 0

    ws_deseos = _asegurar_hoja(sh, "Deseos", ENCABEZADOS_DESEOS)
    filas = ws_deseos.get_all_values()
    if len(filas) <= 1:
        return 0

    col = _idx_columna(filas[0])
    evaluados = 0
    notificados = 0
    ahora_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    for idx, fila in enumerate(filas[1:], start=2):
        if evaluados >= MAX_EVALUACIONES_DESEOS:
            break

        estado = fila[col["estado"]].strip().upper() if len(fila) > col["estado"] else ""
        if estado != "ACTIVO":
            continue

        chat_id = fila[col["chat_id"]].strip() if len(fila) > col["chat_id"] else ""
        url_orig = fila[col["url_original"]].strip() if len(fila) > col["url_original"] else ""
        url_afil = fila[col["url_afiliado"]].strip() if len(fila) > col["url_afiliado"] else ""
        titulo = fila[col["titulo"]].strip() if len(fila) > col["titulo"] else "Producto"
        try:
            precio_obj = float(fila[col["precio_objetivo"]])
        except (ValueError, IndexError):
            continue

        if not chat_id or not url_orig or precio_obj <= 0:
            continue

        evaluados += 1
        try:
            datos = extraer_datos_fn(url_orig) or {}
            precio_actual = float(datos.get("precio_actual") or 0)
        except Exception as e:
            print(f"[DESEOS] Aviso consultando precio ({url_orig[:50]}): {type(e).__name__}")
            continue

        if precio_actual <= 0:
            print(f"[DESEOS] Precio no disponible/bloqueado para {url_orig[:50]}, se omite.")
            continue

        precio_actual_int = int(round(precio_actual)) if precio_actual.is_integer() else round(precio_actual, 2)
        ws_deseos.update_cell(idx, col["ultimo_precio"] + 1, precio_actual_int)

        if 0 < precio_actual <= precio_obj:
            link_final = blindar_url_fn(datos.get("url") or url_orig) or url_afil or url_orig
            titulo_final = (datos.get("titulo") or titulo)[:140]
            msg = (
                f"🚨 <b>¡Bajó de precio tu producto deseado!</b>\n\n"
                f"📦 {titulo_final}\n"
                f"💰 Precio actual: <b>${precio_actual_int:,} MXN</b>\n"
                f"🎯 Tu objetivo: ${precio_obj:,} MXN\n\n"
                f"👉 <a href=\"{link_final}\">Ver oferta en Mercado Libre</a>"
            )
            if enviar_mensaje_telegram(chat_id, msg, disable_preview=False):
                ws_deseos.update_cell(idx, col["estado"] + 1, "NOTIFICADO")
                ws_deseos.update_cell(idx, col["fecha_notificacion"] + 1, ahora_iso)
                notificados += 1

    return notificados


def ejecutar_fase2_deseos(extraer_datos_fn, blindar_url_fn, extraer_mlm_fn) -> dict:
    """Orquestador aislado de Fase 2 para no afectar el flujo principal si algo falla."""
    resumen = {"comandos": 0, "notificados": 0}
    try:
        sh = _obtener_cliente_sheets()
        if not sh:
            return resumen
        resumen["comandos"] = procesar_comandos_avisame(sh, extraer_datos_fn, blindar_url_fn, extraer_mlm_fn)
        resumen["notificados"] = revisar_deseos_activos(sh, extraer_datos_fn, blindar_url_fn)
    except Exception as e:
        print(f"[DESEOS] Error aislado en Fase 2: {type(e).__name__}: {e}")
    return resumen

