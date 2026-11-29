import html
import json
import os
import re
import time
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

import requests

from bot import blindar_link_afiliado, es_url_producto_exacto, normalizar_url

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
MODELOS_GROUNDING = [
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
]

TIENDAS_MX = {
    "mercadolibre.com.mx": "Mercado Libre",
    "amazon.com.mx": "Amazon Mexico",
    "liverpool.com.mx": "Liverpool",
    "elpalaciodehierro.com": "El Palacio de Hierro",
    "walmart.com.mx": "Walmart Mexico",
    "costco.com.mx": "Costco Mexico",
    "sams.com.mx": "Sams Club Mexico",
    "apple.com": "Apple Store Mexico",
    "macstoreonline.com.mx": "MacStore",
    "ishopmixup.com": "iShop Mixup",
    "cyberpuerta.mx": "Cyberpuerta",
    "sears.com.mx": "Sears Mexico",
    "sanborns.com.mx": "Sanborns",
}


def _enviar_telegram_privado(mensaje_html: str) -> bool:
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_ADMIN_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("Error Telegram: faltan TELEGRAM_TOKEN o TELEGRAM_ADMIN_CHAT_ID.")
        return False

    try:
        res = requests.post(
            "https://api.telegram.org/bot" + token + "/sendMessage",
            json={
                "chat_id": chat_id,
                "text": mensaje_html,
                "parse_mode": "HTML",
                "disable_web_page_preview": False,
            },
            timeout=20,
        )
        if res.ok:
            return True

        print("Error API Telegram HTTP " + str(res.status_code) + ": " + res.text[:200])
        return False
    except Exception as e:
        print("Excepcion enviando Telegram: " + type(e).__name__ + " - " + str(e)[:120])
        return False


def _blindar_link_amazon_mx(url_raw: str, tag_afiliado: str) -> str:
    limpia = normalizar_url(url_raw)
    if not limpia:
        return ""
    try:
        partes = urlparse(limpia)
        host = (partes.netloc or "").lower().split(":")[0]
        if host not in ("amazon.com.mx", "www.amazon.com.mx"):
            return ""

        ruta = partes.path or "/"
        match_asin = re.search(
            r"/(?:dp|gp/product)/([A-Z0-9]{10})(?:[/?]|$)",
            ruta,
            flags=re.IGNORECASE,
        )
        if match_asin:
            asin = match_asin.group(1).upper()
            ruta_limpia = "/dp/" + asin
            params = {}
        else:
            ruta_limpia = re.sub(r"/ref=[^/?#]*", "", ruta) or "/"
            qs = parse_qs(partes.query, keep_blank_values=False)
            params = {
                k: v
                for k, v in qs.items()
                if k.lower()
                not in {
                    "tag",
                    "linkcode",
                    "camp",
                    "creative",
                    "creativeasin",
                    "ref",
                    "ref_",
                }
            }

        if tag_afiliado:
            params["tag"] = [tag_afiliado]

        return urlunparse(
            (
                "https",
                "www.amazon.com.mx",
                ruta_limpia,
                "",
                urlencode(params, doseq=True),
                "",
            )
        )
    except ValueError:
        return ""


def _monetizar_url_encontrada(url_raw: str) -> tuple:
    limpia = normalizar_url(url_raw)
    if not limpia:
        return "", ""

    try:
        host = (urlparse(limpia).netloc or "").lower().split(":")[0]
    except ValueError:
        return limpia, ""

    if host == "mercadolibre.com.mx" or host.endswith(".mercadolibre.com.mx"):
        if es_url_producto_exacto(limpia):
            afiliado_ml = blindar_link_afiliado(limpia)
            if afiliado_ml:
                return afiliado_ml, "Afiliado ML"
        return limpia, ""

    if host in ("amazon.com.mx", "www.amazon.com.mx"):
        tag_amz = os.environ.get("AMAZON_ASSOCIATE_TAG", "").strip()
        url_amz = _blindar_link_amazon_mx(limpia, tag_amz)
        if url_amz:
            return url_amz, ("Afiliado Amazon" if tag_amz else "")

    return limpia, ""


def _identificar_tienda_mx(url_str: str) -> str:
    try:
        partes = urlparse(url_str)
        host = (partes.netloc or "").lower().split(":")[0]
        path = (partes.path or "").lower()
    except ValueError:
        return ""

    if not host:
        return ""

    for dominio, nombre in TIENDAS_MX.items():
        if host == dominio or host.endswith("." + dominio):
            if dominio == "apple.com" and not path.startswith("/mx"):
                return ""
            return nombre
    return ""


def _extraer_urls_grounding(candidato: dict) -> list:
    urls_mx = []
    meta = candidato.get("groundingMetadata") or {}
    chunks = meta.get("groundingChunks") or []
    for ch in chunks:
        web = ch.get("web") or {}
        uri = str(web.get("uri") or "").strip()
        titulo = str(web.get("title") or "").strip()
        if uri.startswith("https://") and _identificar_tienda_mx(uri):
            urls_mx.append({"tienda": _identificar_tienda_mx(uri), "titulo": titulo, "url": uri})
    return urls_mx


def _buscar_con_gemini_grounding(
    producto: str, condiciones: str, presupuesto_max: str
) -> dict:
    api_key = (
        os.environ.get("GEMINI_BUSCADOR_KEY", "").strip()
        or os.environ.get("GEMINI_API_KEY", "").strip()
    )
    if not api_key:
        raise RuntimeError("Falta GEMINI_BUSCADOR_KEY o GEMINI_API_KEY en los secretos.")

    filtro_presupuesto = (
        "- Presupuesto maximo: $" + presupuesto_max + " MXN.\n"
        if presupuesto_max and presupuesto_max != "0"
        else ""
    )

    prompt = (
        "Eres un analista de compras experto en Mexico. Usa Google Search para buscar precios reales vigentes hoy en "
        "tiendas oficiales de Mexico (Amazon Mexico, Mercado Libre Mexico, Liverpool, El Palacio de Hierro, Walmart Mexico, "
        "Costco Mexico, Sams Club Mexico, Apple Store Mexico, MacStore, iShop Mixup).\n\n"
        "Producto buscado: " + producto + "\n"
        "Condiciones: " + condiciones + "\n"
        + filtro_presupuesto
        + "\nInstrucciones:\n"
        "1. Encuentra las mejores 3 opciones disponibles hoy en tiendas de Mexico.\n"
        "2. Indica el precio real en MXN y los Meses Sin Intereses (MSI) disponibles segun la tienda.\n"
        "3. Incluye URLs reales de esas tiendas en Mexico (mercadolibre.com.mx, amazon.com.mx, liverpool.com.mx, etc.).\n\n"
        "Responde UNICAMENTE con un objeto JSON valido (sin markdown) con esta estructura:\n"
        "{\n"
        '  "resumen": "conclusion breve en 1 linea sobre donde conviene mas comprar hoy",\n'
        '  "opciones": [\n'
        "    {\n"
        '      "tienda": "Nombre de la tienda",\n'
        '      "titulo": "Modelo y capacidad exactos",\n'
        '      "precio_mxn": "$00,000 MXN",\n'
        '      "msi": "ej. Hasta 12 o 18 MSI con tarjetas bancarias",\n'
        '      "url": "https://..."\n'
        "    }\n"
        "  ]\n"
        "}"
    )

    errores = []
    for modelo in MODELOS_GROUNDING:
        url = GEMINI_BASE_URL + "/models/" + modelo + ":generateContent"
        try:
            res = requests.post(
                url,
                headers={
                    "x-goog-api-key": api_key,
                    "Content-Type": "application/json",
                },
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "tools": [{"google_search": {}}],
                    "generationConfig": {
                        "temperature": 0.1,
                        "maxOutputTokens": 2048,
                    },
                },
                timeout=40,
            )
            if res.status_code in (429, 503):
                errores.append(modelo + ": HTTP " + str(res.status_code))
                time.sleep(3)
                continue
            if not res.ok:
                detalle = res.text[:140].replace("\n", " ")
                errores.append(modelo + ": HTTP " + str(res.status_code) + " (" + detalle + ")")
                continue

            data = res.json()
            candidatos = data.get("candidates") or []
            if not candidatos:
                errores.append(modelo + ": sin candidatos")
                continue

            candidato0 = candidatos[0]
            fuentes_reales = _extraer_urls_grounding(candidato0)

            partes = candidato0.get("content", {}).get("parts") or []
            texto = "".join(p.get("text", "") for p in partes).strip()
            limpio = re.sub(
                r"^```(?:json)?|```$", "", texto, flags=re.MULTILINE
            ).strip()
            match = re.search(r"\{.*\}", limpio, flags=re.DOTALL)
            if match:
                parsed = json.loads(match.group(0))
                opciones = parsed.get("opciones") or []
                for idx, op in enumerate(opciones):
                    u = str(op.get("url") or "").strip()
                    if (not u.startswith("https://") or "vertexaisearch" in u) and idx < len(fuentes_reales):
                        op["url"] = fuentes_reales[idx]["url"]
                return parsed

            errores.append(modelo + ": sin JSON (" + limpio[:100].replace("\n", " ") + ")")
        except Exception as e:
            errores.append(modelo + ": " + type(e).__name__ + " - " + str(e)[:100])

    raise RuntimeError("Fallo Grounding (" + " | ".join(errores) + ")")


def main():
    producto = os.environ.get("INPUT_PRODUCTO", "").strip()
    condiciones = os.environ.get(
        "INPUT_CONDICIONES",
        "Nuevo, vendido por tienda oficial, con meses sin intereses",
    ).strip()
    presupuesto = os.environ.get("INPUT_PRESUPUESTO", "").strip()

    if not producto:
        print("Error: no se recibio ningun producto en INPUT_PRODUCTO.")
        return

    print("Buscando con Google Search Grounding: '" + producto + "'")
    resultado = _buscar_con_gemini_grounding(producto, condiciones, presupuesto)

    resumen = html.escape(
        str(resultado.get("resumen") or "Resultados encontrados")
    )
    opciones = resultado.get("opciones") or []

    lineas = [
        "\U0001f50e <b>Busqueda Manual: " + html.escape(producto) + "</b>",
        "<i>" + resumen + "</i>",
        "",
    ]

    if not opciones:
        lineas.append(
            "No se encontraron coincidencias exactas que cumplan todas las condiciones."
        )
    else:
        for idx, op in enumerate(opciones[:4], start=1):
            tienda = html.escape(str(op.get("tienda") or "Tienda"))
            titulo = html.escape(str(op.get("titulo") or producto))
            precio = html.escape(str(op.get("precio_mxn") or "Ver precio"))
            msi = html.escape(str(op.get("msi") or "Consultar MSI"))
            url_cruda = str(op.get("url") or "").strip()
            url_final, etiqueta_af = _monetizar_url_encontrada(url_cruda)
            badge = (
                " <code>[" + html.escape(etiqueta_af) + "]</code>"
                if etiqueta_af
                else ""
            )

            bloque = (
                "<b>"
                + str(idx)
                + ". "
                + tienda
                + " - "
                + precio
                + "</b>"
                + badge
                + "\n"
                + "• "
                + titulo
                + "\n"
                + "• Pagos: "
                + msi
                + "\n"
            )
            if url_final.startswith("https://"):
                bloque += (
                    '• <a href="'
                    + html.escape(url_final, quote=True)
                    + '">Ver en '
                    + tienda
                    + "</a>\n"
                )
            lineas.append(bloque)

    mensaje_final = "\n".join(lineas)
    print(mensaje_final)

    if _enviar_telegram_privado(mensaje_final):
        print("Reporte enviado correctamente a tu Telegram privado.")
    else:
        print("Aviso: revisa el error de Telegram arriba.")


if __name__ == "__main__":
    main()
