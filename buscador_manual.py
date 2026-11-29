import html
import json
import os
import re
import time
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

import requests

from bot import blindar_link_afiliado, es_url_producto_exacto, normalizar_url
from servicios_extra import notificar_admin

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
MODELOS_GROUNDING = [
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


def _buscar_mejores_opciones(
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
        "Eres un analista de compras experto en Mexico. Usa Google Search para buscar en tiendas confiables de Mexico "
        "(Amazon Mexico, Mercado Libre, Liverpool, Palacio de Hierro, Walmart, Costco, Sams Club, "
        "Apple Store Mexico, MacStore, iShop Mixup, Cyberpuerta, Sears, Sanborns) las mejores opciones vigentes.\n\n"
        "Producto buscado: " + producto + "\n"
        "Condiciones obligatorias: " + condiciones + "\n"
        + filtro_presupuesto
        + "\nReglas estrictas:\n"
        "1. Verifica que el articulo sea NUEVO (descarta reacondicionados, renewed, usados o exhibicion salvo que se pida).\n"
        "2. Verifica si ofrece Meses Sin Intereses (MSI) con tarjetas de credito bancarias generales "
        "(BBVA, Citibanamex, Banorte, Santander, HSBC, Amex, etc.). Descarta promociones exclusivas "
        "de una sola tarjeta departamental si se pidio cualquier tarjeta.\n"
        "3. Ordena las mejores 3 opciones reales de menor a mayor precio total.\n"
        "4. Incluye unicamente URLs reales obtenidas de la busqueda; nunca inventes enlaces.\n\n"
        "Devuelve SOLO un objeto JSON valido sin texto adicional ni bloques markdown, con esta estructura exacta:\n"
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
            if res.status_code == 404:
                errores.append(modelo + ": HTTP 404")
                continue
            if res.status_code == 429:
                errores.append(modelo + ": HTTP 429 (cuota)")
                time.sleep(4)
                continue
            if not res.ok:
                detalle = res.text[:140].replace("\n", " ")
                errores.append(
                    modelo + ": HTTP " + str(res.status_code) + " (" + detalle + ")"
                )
                continue

            data = res.json()
            candidatos = data.get("candidates") or []
            if not candidatos:
                errores.append(
                    modelo
                    + ": sin candidatos ("
                    + str(data.get("promptFeedback", ""))[:100]
                    + ")"
                )
                continue

            partes = candidatos[0].get("content", {}).get("parts") or []
            texto = "".join(p.get("text", "") for p in partes).strip()
            limpio = re.sub(
                r"^```(?:json)?|```$", "", texto, flags=re.MULTILINE
            ).strip()
            match = re.search(r"\{.*\}", limpio, flags=re.DOTALL)
            if not match:
                muestra = (
                    limpio[:140].replace("\n", " ") if limpio else "respuesta vacia"
                )
                errores.append(modelo + ": sin JSON (" + muestra + ")")
                continue

            return json.loads(match.group(0))
        except Exception as e:
            errores.append(modelo + ": " + type(e).__name__ + " - " + str(e)[:100])

    detalle_final = " | ".join(errores) if errores else "sin detalle"
    raise RuntimeError(
        "No se pudo completar la busqueda con Grounding (" + detalle_final + ")."
    )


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
    resultado = _buscar_mejores_opciones(producto, condiciones, presupuesto)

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
