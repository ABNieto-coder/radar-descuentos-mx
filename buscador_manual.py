import html
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse, quote_plus

import requests

from bot import blindar_link_afiliado, es_url_producto_exacto, normalizar_url

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
MODELOS_TEXTO = [
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemma-4-31b-it",
]

HEADERS_WEB = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
    "Accept-Language": "es-MX,es;q=0.9",
}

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
    "promodescuentos.com": "Promodescuentos MX",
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


def _buscar_en_google_news_mx(producto: str) -> list:
    candidatos = []
    urls_vistas = set()
    consultas = [
        producto + " precio MXN",
        producto + " oferta Mercado Libre Amazon Liverpool",
        producto + " meses sin intereses Mexico",
    ]

    for q in consultas:
        url_rss = (
            "https://news.google.com/rss/search?q="
            + quote_plus(q)
            + "&hl=es-419&gl=MX&ceid=MX:es-419"
        )
        try:
            res = requests.get(url_rss, headers=HEADERS_WEB, timeout=15)
            if not res.ok:
                continue

            raiz = ET.fromstring(res.text)
            for item in raiz.findall(".//item")[:8]:
                titulo = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                desc_html = (item.findtext("description") or "").strip()
                source_el = item.find("source")
                source_url = (source_el.attrib.get("url") if source_el is not None else "") or ""
                source_name = (source_el.text if source_el is not None else "") or ""

                desc_limpia = re.sub(r"<[^>]+>", " ", html.unescape(desc_html)).strip()

                url_final = link
                if "news.google.com" in link:
                    try:
                        r_head = requests.get(
                            link,
                            headers=HEADERS_WEB,
                            allow_redirects=True,
                            timeout=8,
                        )
                        if r_head.url and "news.google.com" not in r_head.url:
                            url_final = r_head.url
                    except Exception:
                        pass

                if "news.google.com" in url_final and source_url.startswith("https://"):
                    url_final = source_url

                if not url_final.startswith("https://") or url_final in urls_vistas:
                    continue
                urls_vistas.add(url_final)

                tienda_detectada = _identificar_tienda_mx(url_final) or source_name.strip() or "Tienda Mexico"
                texto_completo = titulo + " " + desc_limpia
                match_precio = re.search(
                    r"\$\s?[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{2})?",
                    texto_completo,
                )
                precio_str = (
                    match_precio.group(0).replace(" ", "") + " MXN"
                    if match_precio
                    else "Ver precio en tienda"
                )

                match_msi = re.search(
                    r"(\d+\s*(?:MSI|meses\s*sin\s*intereses))",
                    texto_completo,
                    flags=re.IGNORECASE,
                )
                msi_str = (
                    match_msi.group(1)
                    if match_msi
                    else "Consultar MSI en tienda"
                )

                candidatos.append(
                    {
                        "tienda": tienda_detectada,
                        "titulo": titulo[:150],
                        "precio_mxn": precio_str,
                        "msi": msi_str,
                        "url": url_final,
                        "detalle_extra": desc_limpia[:240],
                    }
                )
        except Exception as e:
            print("Aviso Google News MX: " + type(e).__name__)

    return candidatos


def _buscar_en_bing_rss_mx(producto: str) -> list:
    candidatos = []
    urls_vistas = set()
    consultas = [
        producto + " precio MXN mercadolibre.com.mx",
        producto + " precio MXN amazon.com.mx",
        producto + " meses sin intereses liverpool.com.mx walmart.com.mx",
    ]

    for q in consultas:
        try:
            res = requests.get(
                "https://www.bing.com/search",
                params={"q": q, "format": "rss", "mkt": "es-MX"},
                headers=HEADERS_WEB,
                timeout=15,
            )
            if not res.ok:
                continue

            raiz = ET.fromstring(res.text)
            for item in raiz.findall(".//item")[:8]:
                titulo = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                desc = (item.findtext("description") or "").strip()

                if not link.startswith("https://") or link in urls_vistas:
                    continue

                tienda_valida = _identificar_tienda_mx(link)
                if not tienda_valida:
                    continue

                urls_vistas.add(link)
                texto_completo = titulo + " " + desc
                match_precio = re.search(
                    r"\$\s?[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{2})?",
                    texto_completo,
                )
                precio_str = (
                    match_precio.group(0).replace(" ", "") + " MXN"
                    if match_precio
                    else "Ver precio en tienda"
                )

                match_msi = re.search(
                    r"(\d+\s*(?:MSI|meses\s*sin\s*intereses))",
                    texto_completo,
                    flags=re.IGNORECASE,
                )
                msi_str = (
                    match_msi.group(1)
                    if match_msi
                    else "Consultar MSI en tienda"
                )

                candidatos.append(
                    {
                        "tienda": tienda_valida,
                        "titulo": titulo[:150],
                        "precio_mxn": precio_str,
                        "msi": msi_str,
                        "url": link,
                        "detalle_extra": desc[:240],
                    }
                )
        except Exception as e:
            print("Aviso Bing RSS MX: " + type(e).__name__)

    return candidatos


def _filtrar_con_gemini_texto(
    producto: str, condiciones: str, presupuesto_max: str, candidatos: list
) -> dict:
    api_key = (
        os.environ.get("GEMINI_BUSCADOR_KEY", "").strip()
        or os.environ.get("GEMINI_API_KEY", "").strip()
    )
    if not api_key:
        raise RuntimeError("Falta GEMINI_BUSCADOR_KEY o GEMINI_API_KEY en los secretos.")

    filtro_presupuesto = (
        "Presupuesto maximo deseado: $" + presupuesto_max + " MXN.\n"
        if presupuesto_max and presupuesto_max != "0"
        else ""
    )

    prompt = (
        "Eres un analista de compras experto en Mexico. Te entrego resultados reales extraidos "
        "para Mexico. Selecciona las mejores 3 opciones disponibles para el producto buscado.\n\n"
        "Producto buscado: " + producto + "\n"
        "Preferencias del usuario: " + condiciones + "\n"
        + filtro_presupuesto
        + "\nReglas de seleccion:\n"
        "1. Prioriza tiendas mexicanas (Mercado Libre, Amazon Mexico, Liverpool, Palacio de Hierro, Walmart, Costco, MacStore, iShop, Apple Store Mexico) y ofertas de Promodescuentos MX.\n"
        "2. Descarta sitios de EE.UU. (bestbuy.com, apple.com sin /mx), paginas en frances/ingles extranjero, fundas, micas o productos reacondicionados.\n"
        "3. Si el fragmento de busqueda no menciona MSI explicitamente, NO descartes una tienda oficial mexicana; indica 'Confirmar MSI en tienda'.\n"
        "4. Usa UNICAMENTE las URLs exactas incluidas en la lista de candidatos; nunca inventes ni alteres una URL.\n\n"
        "Candidatos encontrados:\n"
        + json.dumps(candidatos, ensure_ascii=False, indent=2)
        + "\n\nDevuelve SOLO un objeto JSON valido con esta estructura exacta:\n"
        "{\n"
        '  "resumen": "conclusion breve en 1 linea sobre las mejores opciones encontradas en Mexico",\n'
        '  "opciones": [\n'
        "    {\n"
        '      "tienda": "Nombre de la tienda",\n'
        '      "titulo": "Modelo y descripcion",\n'
        '      "precio_mxn": "$00,000 MXN o Ver precio en tienda",\n'
        '      "msi": "ej. Hasta 12 MSI o Confirmar MSI en tienda",\n'
        '      "url": "https://..."\n'
        "    }\n"
        "  ]\n"
        "}"
    )

    errores = []
    for modelo in MODELOS_TEXTO:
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
                    "generationConfig": {
                        "temperature": 0.1,
                        "maxOutputTokens": 2048,
                        "responseMimeType": "application/json",
                    },
                },
                timeout=35,
            )
            if res.status_code == 404:
                errores.append(modelo + ": HTTP 404")
                continue
            if res.status_code in (429, 503):
                errores.append(modelo + ": HTTP " + str(res.status_code))
                time.sleep(2)
                continue
            if not res.ok:
                detalle = res.text[:140].replace("\n", " ")
                errores.append(
                    modelo + ": HTTP " + str(res.status_code) + " (" + detalle + ")"
                )
                continue

            data = res.json()
            candidatos_resp = data.get("candidates") or []
            if not candidatos_resp:
                errores.append(modelo + ": sin candidatos")
                continue

            partes = candidatos_resp[0].get("content", {}).get("parts") or []
            texto = "".join(p.get("text", "") for p in partes).strip()
            limpio = re.sub(
                r"^```(?:json)?|```$", "", texto, flags=re.MULTILINE
            ).strip()
            match = re.search(r"\{.*\}", limpio, flags=re.DOTALL)
            if match:
                return json.loads(match.group(0))

            errores.append(modelo + ": respuesta sin JSON valido")
        except Exception as e:
            errores.append(modelo + ": " + type(e).__name__ + " - " + str(e)[:100])

    print(
        "Aviso: Gemini no pudo filtrar ("
        + " | ".join(errores)
        + "). Usando respaldo directo."
    )
    return {
        "resumen": "Opciones encontradas para Mexico.",
        "opciones": candidatos[:4],
    }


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

    print("Buscando en web: '" + producto + "' | Condiciones: '" + condiciones + "'")
    res_bing = _buscar_en_bing_rss_mx(producto)
    res_gnews = _buscar_en_google_news_mx(producto)

    urls_vistas = set()
    todos = []
    for item in res_bing + res_gnews:
        if item["url"] not in urls_vistas:
            urls_vistas.add(item["url"])
            todos.append(item)

    print(
        "Candidatos recolectados: "
        + str(len(res_bing))
        + " en tiendas MX directas, "
        + str(len(res_gnews))
        + " en noticias/ofertas MX."
    )
    for muestra in todos[:4]:
        print("  -> Muestra: [" + muestra["tienda"] + "] " + muestra["titulo"][:65] + " | " + muestra["url"][:80])

    if not todos:
        mensaje_vacio = (
            "\U0001f50e <b>Busqueda Manual: "
            + html.escape(producto)
            + "</b>\nNo se obtuvieron resultados en tiendas de Mexico en este intento. Intenta con un termino mas corto."
        )
        print(mensaje_vacio)
        _enviar_telegram_privado(mensaje_vacio)
        return

    resultado = _filtrar_con_gemini_texto(producto, condiciones, presupuesto, todos)

    resumen = html.escape(
        str(resultado.get("resumen") or "Resultados encontrados")
    )
    opciones = resultado.get("opciones") or []

    if not opciones:
        opciones = todos[:4]

    lineas = [
        "\U0001f50e <b>Busqueda Manual: " + html.escape(producto) + "</b>",
        "<i>" + resumen + "</i>",
        "",
    ]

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
