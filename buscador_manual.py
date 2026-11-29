import html
import json
import os
import re
import time
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse, unquote, quote_plus

import requests

from bot import blindar_link_afiliado, es_url_producto_exacto, normalizar_url
from servicios_extra import notificar_admin

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
MODELOS_TEXTO = [
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
]

HEADERS_WEB = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-MX,es;q=0.9",
}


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


def _buscar_en_mercadolibre_mx(producto: str, presupuesto_max: str) -> list:
    candidatos = []
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", producto.strip()).strip("-").lower()
    url_listado = "https://listado.mercadolibre.com.mx/" + slug + "_ITEM*CONDITION_2230284"

    limite_num = 0.0
    try:
        limite_num = float(presupuesto_max) if presupuesto_max else 0.0
    except ValueError:
        limite_num = 0.0

    try:
        res = requests.get(url_listado, headers=HEADERS_WEB, timeout=20)
        if not res.ok:
            print("Aviso listado Mercado Libre HTTP " + str(res.status_code))
            return candidatos

        html_texto = res.text
        tarjetas = re.findall(
            r'<li[^>]+class="[^"]*ui-search-layout__item[^"]*"[^>]*>(.*?)</li>',
            html_texto,
            flags=re.DOTALL | re.IGNORECASE,
        )

        for card in tarjetas[:15]:
            match_link = re.search(
                r'href="(https://(?:www\.|articulo\.)?mercadolibre\.com\.mx/[^"#?]+)"',
                card,
            )
            if not match_link:
                continue
            url_item = match_link.group(1).strip()

            match_titulo = re.search(
                r'class="[^"]*poly-component__title[^"]*"[^>]*>(.*?)</a>',
                card,
                flags=re.DOTALL,
            ) or re.search(
                r'class="[^"]*ui-search-item__title[^"]*"[^>]*>(.*?)</',
                card,
                flags=re.DOTALL,
            )
            titulo = (
                re.sub(r"<[^>]+>", "", html.unescape(match_titulo.group(1))).strip()
                if match_titulo
                else producto
            )

            match_precio = re.search(
                r'andes-money-amount__fraction"[^>]*>([0-9,\.]+)<',
                card,
            )
            precio_str = "Ver precio en ML"
            if match_precio:
                num_txt = match_precio.group(1).replace(",", "").replace(".", "")
                try:
                    val = float(num_txt)
                    if limite_num > 0 and val > limite_num:
                        continue
                    precio_str = "${:,.0f} MXN".format(val)
                except ValueError:
                    precio_str = "$" + match_precio.group(1) + " MXN"

            match_msi = re.search(
                r"(\d+\s*meses\s*sin\s*intereses)",
                re.sub(r"<[^>]+>", " ", card),
                flags=re.IGNORECASE,
            )
            msi_txt = match_msi.group(1) if match_msi else "Consultar MSI en publicacion"

            es_oficial = "Tienda oficial" in card or "poly-component__seller" in card
            candidatos.append(
                {
                    "tienda": "Mercado Libre" + (" (Tienda Oficial)" if es_oficial else ""),
                    "titulo": titulo[:140],
                    "precio_mxn": precio_str,
                    "msi": msi_txt,
                    "url": url_item,
                    "detalle_extra": "Nuevo en Mercado Libre MX",
                }
            )
    except Exception as e:
        print("Aviso buscando en Mercado Libre: " + type(e).__name__)
    return candidatos[:7]


def _extraer_url_ddg(href_raw: str) -> str:
    if not href_raw:
        return ""
    if href_raw.startswith("//"):
        href_raw = "https:" + href_raw
    try:
        parsed = urlparse(href_raw)
        if "duckduckgo.com" in (parsed.netloc or ""):
            qs = parse_qs(parsed.query)
            uddg = qs.get("uddg")
            if uddg:
                return unquote(uddg[0])
    except ValueError:
        return ""
    return href_raw


def _nombre_tienda_desde_url(url_str: str) -> str:
    try:
        host = (urlparse(url_str).netloc or "").lower()
    except ValueError:
        return "Tienda Mexico"
    mapa = {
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
    }
    for dominio, nombre in mapa.items():
        if dominio in host:
            return nombre
    return host.replace("www.", "")


def _buscar_en_duckduckgo_mx(producto: str) -> list:
    resultados = []
    consultas = [
        producto + " precio amazon mexico liverpool walmart",
        producto + " meses sin intereses macstore palacio de hierro",
    ]
    urls_vistas = set()

    for q in consultas:
        try:
            res = requests.get(
                "https://lite.duckduckgo.com/lite/?q=" + quote_plus(q) + "&kl=mx-es",
                headers=HEADERS_WEB,
                timeout=20,
            )
            if not res.ok:
                continue

            html_texto = res.text
            enlaces = re.findall(
                r'<a[^>]+rel="nofollow"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
                html_texto,
                flags=re.DOTALL | re.IGNORECASE,
            )
            for href_raw, titulo_html in enlaces:
                url_real = _extraer_url_ddg(html.unescape(href_raw))
                if not url_real.startswith("https://") or url_real in urls_vistas:
                    continue
                if "duckduckgo.com" in url_real:
                    continue
                urls_vistas.add(url_real)

                titulo_limpio = re.sub(r"<[^>]+>", "", html.unescape(titulo_html)).strip()
                match_precio = re.search(
                    r"\$\s?[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{2})?",
                    titulo_limpio,
                )
                precio_detectado = (
                    match_precio.group(0).replace(" ", "") + " MXN"
                    if match_precio
                    else "Ver precio en tienda"
                )

                resultados.append(
                    {
                        "tienda": _nombre_tienda_desde_url(url_real),
                        "titulo": titulo_limpio[:140],
                        "precio_mxn": precio_detectado,
                        "msi": "Revisar MSI en tienda",
                        "url": url_real,
                        "detalle_extra": "Resultado web Mexico",
                    }
                )
        except Exception as e:
            print("Aviso DuckDuckGo Lite: " + type(e).__name__)
    return resultados[:8]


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
        "Presupuesto maximo: $" + presupuesto_max + " MXN.\n"
        if presupuesto_max and presupuesto_max != "0"
        else ""
    )

    prompt = (
        "Eres un analista de compras experto en Mexico. Te entrego resultados reales extraidos "
        "hoy de tiendas de Mexico. Selecciona y ordena las mejores 3 opciones que cumplan las condiciones.\n\n"
        "Producto buscado: " + producto + "\n"
        "Condiciones obligatorias: " + condiciones + "\n"
        + filtro_presupuesto
        + "\nReglas estrictas:\n"
        "1. Descarta fundas, micas, cargadores, accesorios, productos reacondicionados ('renewed', 'reacondicionado', 'usado') salvo que se pida.\n"
        "2. Prioriza productos vendidos por tienda oficial y con Meses Sin Intereses (MSI) con tarjetas bancarias.\n"
        "3. Ordena las mejores 3 opciones de menor a mayor precio.\n"
        "4. Usa UNICAMENTE las URLs exactas incluidas en la lista de candidatos; nunca inventes ni alteres una URL.\n\n"
        "Candidatos encontrados:\n"
        + json.dumps(candidatos, ensure_ascii=False, indent=2)
        + "\n\nDevuelve SOLO un objeto JSON valido con esta estructura exacta:\n"
        "{\n"
        '  "resumen": "conclusion breve en 1 linea sobre donde conviene mas hoy",\n'
        '  "opciones": [\n'
        "    {\n"
        '      "tienda": "Nombre de la tienda",\n'
        '      "titulo": "Modelo y capacidad exactos",\n'
        '      "precio_mxn": "$00,000 MXN",\n'
        '      "msi": "ej. Hasta 12 MSI con tarjetas participantes",\n'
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
            if res.status_code == 429:
                errores.append(modelo + ": HTTP 429 (cuota)")
                time.sleep(3)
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
        "resumen": "Resultados directos encontrados sin filtrado IA (cuota en espera).",
        "opciones": candidatos[:3],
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
    resultados_ml = _buscar_en_mercadolibre_mx(producto, presupuesto)
    resultados_web = _buscar_en_duckduckgo_mx(producto)
    todos = resultados_ml + resultados_web
    print(
        "Candidatos recolectados: "
        + str(len(resultados_ml))
        + " en Mercado Libre, "
        + str(len(resultados_web))
        + " en otras tiendas."
    )

    if not todos:
        mensaje_vacio = (
            "\U0001f50e <b>Busqueda Manual: "
            + html.escape(producto)
            + "</b>\nNo se obtuvieron resultados web en este intento. Intenta con un termino mas corto."
        )
        print(mensaje_vacio)
        notificar_admin(mensaje_vacio)
        return

    resultado = _filtrar_con_gemini_texto(producto, condiciones, presupuesto, todos)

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

    if notificar_admin(mensaje_final):
        print("Reporte enviado correctamente a tu Telegram privado.")
    else:
        print(
            "Aviso: no se pudo enviar por Telegram (revisa TELEGRAM_TOKEN y TELEGRAM_ADMIN_CHAT_ID)."
        )


if __name__ == "__main__":
    main()
