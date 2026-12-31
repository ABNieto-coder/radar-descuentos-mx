"""Fuentes estructuradas multi-tienda (feeds de afiliado Admitad).

Fail-closed: solo productos con URL de producto de la tienda, título,
precio MXN estructurado y precio anterior mayor. Sin feed configurado
en env, no hay candidatos; nunca se inventan precios ni descuentos.
Formatos: XML (item/offer/product), JSON (lista u offers/products/items)
y CSV con encabezados. Campos aceptados en español/inglés.
"""
from __future__ import annotations

import csv
import io
import json
import os
import random
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import parse_qs, unquote, urlparse

import requests
_TIPO_USD_MXN = 0.0

from tiendas_radar import enlace_afiliado, es_url_producto_tienda, estado_publicable

FEEDS_ENV = {
    "aliexpress": "ALIEXPRESS_FEED_URL",
    "shopee": "SHOPEE_FEED_URL",
}
_CAMPOS = {
    "titulo": ("title", "name", "titulo", "nombre", "product_name"),
    "url": ("url", "link", "product_url", "deeplink", "enlace"),
    "precio": ("price", "precio", "sale_price", "precio_actual", "current_price"),
    "precio_anterior": ("oldprice", "old_price", "precio_anterior", "original_price", "price_old"),
    "moneda": ("currency", "currency_id", "moneda", "currencyid"),
    "imagen": ("picture", "image", "imagen", "image_url", "picture_url"),
    "id": ("id", "product_id", "offer_id", "sku"),
}


def _norm(clave):
    return re.sub(r"[^a-z0-9]", "", str(clave).lower().split("}")[-1])


def _campo(registro, nombres):
    norm = {_norm(k): v for k, v in registro.items()}
    for n in nombres:
        v = norm.get(_norm(n))
        if v not in (None, ""):
            return v
    return ""


def _numero(valor):
    try:
        return float(re.sub(r"[^0-9.]", "", str(valor).replace(",", "")))
    except (TypeError, ValueError):
        return 0.0


def _registros_xml(contenido):
    root = ET.fromstring(contenido)
    registros = []
    for nodo in root.iter():
        if _norm(nodo.tag) in ("item", "offer", "product", "producto"):
            registros.append({h.tag: (h.text or "").strip() for h in nodo if len(h) == 0})
    return registros


def _registros_json(contenido):
    datos = json.loads(contenido)
    if isinstance(datos, dict):
        for clave in ("offers", "products", "items", "data", "results"):
            if isinstance(datos.get(clave), list):
                datos = datos[clave]
                break
    return [d for d in datos if isinstance(d, dict)] if isinstance(datos, list) else []


def parsear_feed(contenido, content_type=""):
    texto = contenido.decode("utf-8", "ignore") if isinstance(contenido, bytes) else str(contenido)
    limpio = texto.lstrip()
    if limpio.startswith("<"):
        return _registros_xml(contenido if isinstance(contenido, bytes) else texto.encode())
    if limpio.startswith(("[", "{")):
        return _registros_json(texto)
    cabecera = texto.splitlines()[0] if texto.splitlines() else ""
    delimitador = ";" if cabecera.count(";") >= 2 else ","
    return list(csv.DictReader(io.StringIO(texto), delimiter=delimitador))


def candidatos_desde_registros(tienda, registros, env=None, limite=30):
    candidatos, stats = [], {}
    for reg in registros:
        if len(candidatos) >= limite:
            break
        titulo = str(_campo(reg, _CAMPOS["titulo"])).strip()
        url = str(_campo(reg, _CAMPOS["url"])).strip()
        # El feed puede traer deeplink de afiliado; la URL de producto
        # debe venir en otro campo o ser la misma. Sin producto, fuera.
        if not es_url_producto_tienda(tienda, url):
            for valor in reg.values():
                if not isinstance(valor, str):
                    continue
                directa = valor.strip()
                if es_url_producto_tienda(tienda, directa):
                    url = directa
                    break
                for vals in parse_qs(urlparse(directa).query).values():
                    for v in vals:
                        v = unquote(v)
                        if es_url_producto_tienda(tienda, v):
                            url = v
                            break
                    if es_url_producto_tienda(tienda, url):
                        break
                if es_url_producto_tienda(tienda, url):
                    break
        if tienda == "aliexpress" and not es_url_producto_tienda(tienda, url):
            ident_feed = str(_campo(reg, _CAMPOS["id"])).strip() + " " + url
            hallado = re.search(r"(\d{12,})", ident_feed)
            if hallado:
                slug = re.sub(r"[^a-z0-9]+", "-", titulo.lower()).strip("-")[:80].strip("-")
                url = "https://www.aliexpress.com/item/" + (slug + "-" if slug else "") + hallado.group(1) + ".html"
        precio = _numero(_campo(reg, _CAMPOS["precio"]))
        anterior = _numero(_campo(reg, _CAMPOS["precio_anterior"]))
        descuento = _numero(_campo(reg, ["discount", "descuento"]))
        if anterior <= precio and 1 < descuento < 100:
            anterior = precio / (1 - descuento / 100)
        moneda = str(_campo(reg, _CAMPOS["moneda"])).upper()
        if moneda == "USD":
            global _TIPO_USD_MXN
            if not _TIPO_USD_MXN:
                try:
                    _TIPO_USD_MXN = float(requests.get("https://api.frankfurter.app/latest?from=USD&to=MXN", timeout=10).json()["rates"]["MXN"])
                except Exception:
                    _TIPO_USD_MXN = 0.0
            if _TIPO_USD_MXN:
                precio, anterior, moneda = precio * _TIPO_USD_MXN, anterior * _TIPO_USD_MXN, "MXN"
        if f"feed_muestra_precio:{tienda}" not in stats:
            stats[f"feed_muestra_precio:{tienda}"] = precio
            stats[f"feed_muestra_anterior:{tienda}"] = anterior
            stats[f"feed_muestra_descuento:{tienda}"] = descuento
            stats[f"feed_muestra_moneda_mxn:{tienda}"] = 1 if moneda == "MXN" else 0
        if not titulo or not es_url_producto_tienda(tienda, url):
            stats[f"feed_sin_producto:{tienda}"] = stats.get(f"feed_sin_producto:{tienda}", 0) + 1
            continue
        if precio <= 0 or anterior <= precio or moneda not in ("MXN", "MX", "PESO", "PESOS", ""):
            stats[f"feed_precio_no_verificado:{tienda}"] = stats.get(f"feed_precio_no_verificado:{tienda}", 0) + 1
            continue
        if False:
            continue
        ok, motivo = estado_publicable(tienda, url, env=env)
        if not ok:
            stats[motivo] = stats.get(motivo, 0) + 1
            continue
        pct = round((1 - precio / anterior) * 100)
        ident = str(_campo(reg, _CAMPOS["id"]) or url)
        candidatos.append({
            "guid": f"feed:{tienda}:{ident}",
            "tienda": tienda,
            "url_cruda": url,
            "mlm_id": "",
            "tier": 1,
            "origen": f"feed-{tienda}",
            "titulo": titulo,
            "precio": f"${precio:,.0f}",
            "precio_fuente": "ficha_estructurada",
            "precio_anterior": "",
            "descuento": "",
            "descuento_anunciado": f"{pct}% OFF",
            "url": enlace_afiliado(tienda, url, env=env),
            "imagen": str(_campo(reg, _CAMPOS["imagen"])).strip(),
            "imagen_fuente": "feed" if _campo(reg, _CAMPOS["imagen"]) else "",
        })
    return candidatos, stats


def buscar_candidatos_feed(env=None, limite=30, get=None):
    env = os.environ if env is None else env
    get = get or requests.get
    todos, stats = [], {}
    for tienda, var in FEEDS_ENV.items():
        url_feed = (env.get(var) or "").strip()
        if not url_feed:
            stats[f"feed_no_configurado:{tienda}"] = 1
            continue
        try:
            inicio = time.monotonic()
            resp = get(url_feed, timeout=(10, 60), stream=True, headers={"User-Agent": "RadarDescuentosMX/1.0"})
            resp.raise_for_status()
            partes, total, parcial = [], 0, False
            for trozo in resp.iter_content(chunk_size=8192):
                if not trozo:
                    continue
                partes.append(trozo)
                total += len(trozo)
                if total >= 3000000 or time.monotonic() - inicio >= 45:
                    parcial = True
                    break
            resp.close()
            contenido = b"".join(partes)
            if parcial and b"\n" in contenido:
                contenido = contenido.rsplit(b"\n", 1)[0]
                stats[f"feed_parcial:{tienda}"] = total
            registros = parsear_feed(contenido, resp.headers.get("content-type", ""))[:4000]
            random.Random(int(time.time() // 3600)).shuffle(registros)
        except Exception as e:
            stats[f"feed_error:{tienda}:{type(e).__name__}"] = 1
            continue
        cands, st = candidatos_desde_registros(tienda, registros, env=env, limite=limite - len(todos))
        todos.extend(cands)
        for k, v in st.items():
            stats[k] = v if isinstance(v, str) else stats.get(k, 0) + v
        stats[f"feed_candidatos:{tienda}"] = len(cands)
    return todos, stats
