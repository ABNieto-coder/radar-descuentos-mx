import json
import os
import re
from datetime import datetime, timezone, timedelta

import requests

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"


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
    resultado = {"es_minimo_reciente": True, "minimo_previo": 0, "motivo": ""}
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
        return {"es_oferta_real": True, "precio_referencia_web": None, "tienda": "", "motivo": "sin JSON"}
    data = json.loads(match.group(0))
    return {
        "es_oferta_real": bool(data.get("es_oferta_real", True)),
        "precio_referencia_web": data.get("precio_referencia_web"),
        "tienda": str(data.get("tienda_comparada") or "")[:40],
        "motivo": str(data.get("motivo") or "")[:100],
    }


def validar_oferta_con_grounding(titulo: str, precio_ml: int) -> dict:
    """
    Usa Google Search Grounding en Gemini para comprobar si el precio de Mercado Libre
    es competitivo frente a otras tiendas en México. En duda o error, deja pasar.
    """
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    defecto = {"es_oferta_real": True, "precio_referencia_web": None, "tienda": "", "motivo": ""}
    if not api_key or not titulo or precio_ml <= 0:
        return defecto

    prompt = (
        f"Busca el precio actual en México (en pesos mexicanos MXN) de este producto:\n"
        f"\"{titulo}\"\n"
        f"Mercado Libre lo anuncia en ${precio_ml:,} MXN.\n"
        f"Compara con Amazon México, Walmart, Liverpool o tiendas oficiales en México.\n"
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
            print(f"[GROUNDING] Aviso Gemini HTTP {res.status_code} (se deja pasar)")
            return defecto

        candidatos = res.json().get("candidates") or []
        partes = (candidatos[0].get("content", {}).get("parts") or []) if candidatos else []
        texto = "".join(p.get("text", "") for p in partes).strip()
        return _parsear_respuesta_grounding(texto)
    except Exception as e:
        print(f"[GROUNDING] Aviso validando precio web (se deja pasar): {type(e).__name__}")
        return defecto

