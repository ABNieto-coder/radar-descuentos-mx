import os
import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

def _parsear_precio(precio):
    if isinstance(precio, (int, float)):
        return float(precio)
    limpio = str(precio or "").replace("$", "").replace(",", "").strip()
    try:
        return float(limpio)
    except ValueError:
        return 0.0

def _parsear_descuento(desc):
    if isinstance(desc, (int, float)):
        return int(desc)
    import re
    m = re.search(r"(\d+)", str(desc or ""))
    return int(m.group(1)) if m else 0

def calcular_rentabilidad(precio, nicho, descuento_pct):
    p = _parsear_precio(precio)
    d = _parsear_descuento(descuento_pct)
    n = (nicho or "general").strip().lower()

    tasas = {
        "hogar": 0.08,
        "herramientas": 0.08,
        "belleza": 0.08,
        "mascotas": 0.08,
        "cocina": 0.08,
        "moda": 0.08,
        "suplementos": 0.08,
        "deportes": 0.07,
        "bebes": 0.07,
        "bebés": 0.07,
        "vehiculos": 0.07,
        "vehículos": 0.07,
        "tecnologia": 0.015,
        "tecnología": 0.015,
        "celulares": 0.015,
        "videojuegos": 0.015,
        "general": 0.05,
    }
    tasa = tasas.get(n, 0.05)
    comision_est = round(p * tasa, 2)
    comision_minima = float(os.getenv("COMISION_MINIMA_MXN", "45"))

    cumple_comision = comision_est >= comision_minima
    cumple_promo = d >= 50 and p >= 250

    if cumple_comision or cumple_promo:
        motivo = f"Rentable (comisión ${comision_est} >= ${comision_minima})" if cumple_comision else f"Rentable por promo (desc {d}% >= 50%, precio ${p} >= 250)"
        return True, comision_est, motivo
    else:
        motivo = f"No rentable (comisión ${comision_est} < ${comision_minima} y desc {d}% < 50%)"
        return False, comision_est, motivo

def enviar_borrador_facebook(producto, link_afiliado, comision_est):
    chat_id = os.getenv("TELEGRAM_FB_CHANNEL_ID", "").strip()
    if not chat_id:
        return
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or os.getenv("TELEGRAM_TOKEN", "").strip()
    if not token:
        return

    titulo = producto.get("titulo", "Oferta")
    precio = producto.get("precio", "")
    precio_ant = producto.get("precio_anterior", "")
    descuento = producto.get("descuento", "")
    imagen = producto.get("imagen", "")

    lineas = [
        f"🔥 <b>{titulo}</b>",
    ]
    if precio_ant:
        lineas.append(f"Antes: <s>{precio_ant}</s>")
    if precio:
        lineas.append(f"Ahora: <b>{precio}</b>")
    if descuento:
        lineas.append(f"Descuento: {descuento}")
    lineas.extend([
        "",
        f"🔗 {link_afiliado}",
        f"💰 Comisión estimada: ${comision_est}",
    ])
    texto = "\n".join(lineas)

    url_api = f"https://api.telegram.org/bot{token}/sendPhoto" if imagen else f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    if imagen:
        payload["photo"] = imagen
        payload["caption"] = texto
    else:
        payload["text"] = texto

    try:
        requests.post(url_api, json=payload, timeout=15)
    except Exception as e:
        print(f"Aviso enviando borrador FB: {e}")

def subir_youtube_short(video_path, titulo_producto, link_afiliado, nicho="general"):
    if not video_path or not os.path.exists(video_path):
        return
    client_id = os.getenv("YT_CLIENT_ID", "").strip()
    client_secret = os.getenv("YT_CLIENT_SECRET", "").strip()
    refresh_token = os.getenv("YT_REFRESH_TOKEN", "").strip()

    if not client_id or not client_secret or not refresh_token:
        return

    try:
        creds = Credentials(
            None,
            refresh_token=refresh_token,
            client_id=client_id,
            client_secret=client_secret,
            token_uri="https://oauth2.googleapis.com/token",
        )
        youtube = build("youtube", "v3", credentials=creds)

        descripcion = (
            f"{titulo_producto}\n\n"
            f"🔗 Consigue la oferta aquí: {link_afiliado}\n\n"
            f"#Shorts #Ofertas #{nicho or 'general'}"
        )

        body = {
            "snippet": {
                "title": f"{titulo_producto[:90]} #Shorts",
                "description": descripcion[:5000],
                "tags": ["Shorts", "Ofertas", "Descuentos", nicho or "general"],
                "categoryId": "28",
            },
            "status": {
                "privacyStatus": "public",
                "selfDeclaredMadeForKids": False,
            },
        }

        media = MediaFileUpload(video_path, chunksize=-1, resumable=True)
        request = youtube.videos().insert(
            part="snippet,status",
            body=body,
            media_body=media,
        )
        response = None
        while response is None:
            status, response = request.next_chunk()
        print(f"YouTube Short subido exitosamente: {response.get('id')}")
    except Exception as e:
        print(f"Aviso subiendo YouTube Short: {e}")
