
import html
import json
import os
import re
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

import requests

from bot import blindar_link_afiliado, es_url_producto_exacto, normalizar_url
from servicios_extra import notificar_admin

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
MODELOS_GROUNDING = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
]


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
        match_asin = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})(?:[/?]|$)", ruta, flags=re.IGNORECASE)
        if match_asin:
            asin = match_asin.group(1).upper()
            ruta_limpia = f"/dp/{asin}"
            params = {}
        else:
            ruta_limpia = re.sub(r"/ref=[^/?#]*", "", ruta) or "/"
            qs = parse_qs(partes.query, keep_blank_values=False)
            params = {
                k: v for k, v in qs.items()
                if k.lower() not in {"tag", "linkcode", "camp", "creative", "creativeasin", "ref", "ref_"}
            }

        if tag_afiliado:
            params["tag"] = [tag_afiliado]

        return urlunparse((
            "https",
            "www.amazon.com.mx",
            ruta_limpia,
            "",
            urlencode(params, doseq=True),
            "",
        ))
    except ValueError:
        return ""


def _monetizar_url_encontrada(url_raw: str) -> tuple:
    """
    Devuelve (url_final, etiqueta_afiliado).
    - Mercado Libre MX: inyecta matt_word=charlysource y matt_tool=29165755 si es producto exacto.
    - Amazon MX: inyecta tag=AMAZON_ASSOCIATE_TAG si está configurado.
    - Otras tiendas: devuelve la URL normalizada sin cambios.
    """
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


def _buscar_mejores_opciones(producto: str, condiciones: str, presupuesto_max: str) -> dict:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Falta GEMINI_API_KEY en los secretos.")

    filtro_presupuesto = (
        f"- Presupuesto máximo: ${presupuesto_max} MXN.\n"
        if presupuesto_max and presupuesto_max != "0"
        else ""
    )

    prompt = (
        "Eres un analista de compras experto en México. Busca en tiendas confiables de México "
        "(Amazon México, Mercado Libre, Liverpool, Palacio de Hierro, Walmart, Costco, Sam's Club, "
        "Apple Store México, MacStore, iShop Mixup, Cyberpuerta, Sears, Sanborns) las mejores opciones vigentes.\n\n"
        f"Producto buscado: {producto}\n"
        f"Condiciones obligatorias: {condiciones}\n"
        f"{filtro_presupuesto}\n"
        "Reglas estrictas:\n"
        "1. Verifica que el artículo sea NUEVO (descarta reacondicionados, 'renewed', usados o exhibición salvo que se pida).\n"
        "2. Verifica si ofrece Meses Sin Intereses (MSI) con tarjetas de crédito bancarias generales "
        "(BBVA, Citibanamex, Banorte, Santander, HSBC, Amex, etc.). Descarta promociones que sean exclusivas "
        "de una sola tarjeta departamental (ej. solo tarjeta de la tienda) si se pidió cualquier tarjeta.\n"
        "3. Ordena las mejores 3 opciones reales de menor a mayor precio total.\n"
        "4. Incluye únicamente URLs reales obtenidas de la búsqueda; nunca inventes enlaces.\n\n"
        "Responde ÚNICAMENTE con un objeto JSON válido con esta estructura:\n"
        "{\n"
        '  "resumen": "conclusión breve en 1 línea sobre dónde conviene más hoy",\n'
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

    ultimo_error = ""
    for modelo in MODELOS_GROUNDING:
        url = f"{GEMINI_BASE_URL}/models/{modelo}:generateContent"
        try:
            res = requests.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "tools": [{"google_search": {}}],
                    "generationConfig": {"temperature": 0.1, "maxOutputTokens": 1200},
                },
                timeout=35,
            )
            if res.status_code == 404:
                continue
            if not res.ok:
                ultimo_error = f"HTTP {res.status_code} en {modelo}"
                continue

            candidatos = res.json().get("candidates") or []
            partes = (candidatos[0].get("content", {}).get("parts") or []) if candidatos else []
            texto = "".join(p.get("text", "") for p in partes).strip()
            limpio = re.sub(r"^```(?:json)?|```$", "", texto, flags=re.MULTILINE).strip()
            match = re.search(r"\{.*\}", limpio, flags=re.DOTALL)
            if match:
                return json.loads(match.group(0))
        except Exception as e:
            ultimo_error = f"{type(e).__name__} en {modelo}"

    raise RuntimeError(f"No se pudo completar la búsqueda con Grounding ({ultimo_error}).")


def main():
    producto = os.environ.get("INPUT_PRODUCTO", "").strip()
    condiciones = os.environ.get("INPUT_CONDICIONES", "Nuevo, vendido por tienda oficial, con meses sin intereses").strip()
    presupuesto = os.environ.get("INPUT_PRESUPUESTO", "").strip()

    if not producto:
        print("Error: no se recibió ningún producto en INPUT_PRODUCTO.")
        return

    print(f"Buscando en web: '{producto}' | Condiciones: '{condiciones}'")
    resultado = _buscar_mejores_opciones(producto, condiciones, presupuesto)

    resumen = html.escape(str(resultado.get("resumen") or "Resultados encontrados"))
    opciones = resultado.get("opciones") or []

    lineas = [
        f"🔎 <b>Búsqueda Manual: {html.escape(producto)}</b>",
        f"<i>{resumen}</i>",
        "",
    ]

    if not opciones:
        lineas.append("No se encontraron coincidencias exactas que cumplan todas las condiciones.")
    else:
        for idx, op in enumerate(opciones[:4], start=1):
            tienda = html.escape(str(op.get("tienda") or "Tienda"))
            titulo = html.escape(str(op.get("titulo") or producto))
            precio = html.escape(str(op.get("precio_mxn") or "Ver precio"))
            msi = html.escape(str(op.get("msi") or "Consultar MSI"))
            url_cruda = str(op.get("url") or "").strip()
            url_final, etiqueta_af = _monetizar_url_encontrada(url_cruda)
            badge = f" <code>[{html.escape(etiqueta_af)}]</code>" if etiqueta_af else ""

            bloque = (
                f"<b>{idx}. {tienda} — {precio}</b>{badge}\n"
                f"• {titulo}\n"
                f"• Pagos: {msi}\n"
            )
            if url_final.startswith("https://"):
                bloque += f"• <a href=\"{html.escape(url_final, quote=True)}\">Ver en {tienda}</a>\n"
            lineas.append(bloque)

    mensaje_final = "\n".join(lineas)
    print(mensaje_final)

    if notificar_admin(mensaje_final):
        print("Reporte enviado correctamente a tu Telegram privado.")
    else:
        print("Aviso: no se pudo enviar por Telegram (revisa TELEGRAM_TOKEN y TELEGRAM_ADMIN_CHAT_ID).")


if __name__ == "__main__":
    main()
