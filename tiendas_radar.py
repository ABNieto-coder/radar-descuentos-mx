"""Registro multi-tienda Radar de Descuentos MX (2026-12-27).

Fail-closed: una tienda solo es publicable si tiene afiliado activo y
enlace de afiliado real. Sin enlace confirmado -> pendiente, no se
publica y no se inventan IDs ni plantillas.
"""
from __future__ import annotations

import os
import re
from urllib.parse import quote, urlparse

# afiliado: "activo" | "pendiente_enlace" | "sin_afiliado" | "promo_app"
TIENDAS = {
    "mercado_libre": {
        "nombre": "Mercado Libre México",
        "dominios": ("mercadolibre.com.mx", "meli.la"),
        "claves_texto": ("mercado libre", "mercadolibre", "meli.la"),
        "afiliado": "activo",  # matt_word/matt_tool en filtro_real.py
        "patron_producto": r"MLM-?\d{6,}",
    },
    "aliexpress": {
        "nombre": "AliExpress",
        "dominios": ("aliexpress.com", "aliexpress.us", "s.click.aliexpress.com"),
        "claves_texto": ("aliexpress", "ali express"),
        "afiliado": "pendiente_enlace",  # Admitad activo; plantilla en env
        "patron_producto": r"/item/(?:[^/]*-)?\d+\.html",
        "env_plantilla": "ALIEXPRESS_AFFILIATE_TEMPLATE",  # debe contener {url}
    },
    "temu": {
        "nombre": "Temu",
        "dominios": ("temu.com", "temu.to"),
        "claves_texto": ("temu",),
        # El enlace confirmado es de invitación a la app (paga por usuario
        # nuevo), NO lleva al producto: no usarlo como link de producto.
        "afiliado": "promo_app",
        "enlace_promo_app": "https://temu.to/k/go7dwe0aqzi",
        "codigo": "rff867307",
        "patron_producto": r"-g-\d+\.html",
    },
    "coppel": {
        "nombre": "Coppel",
        "dominios": ("coppel.com",),
        "claves_texto": ("coppel",),
        "afiliado": "sin_afiliado",  # Admitad rechazó Coppel MX 2026-12-30
        "patron_producto": r"/p/[^/?#]+",
        "env_plantilla": "ADMITAD_DEEPLINK_COPPEL",
    },
    "shein": {
        "nombre": "SHEIN México",
        "dominios": ("shein.com.mx", "shein.com"),
        "claves_texto": ("shein",),
        "afiliado": "sin_afiliado",  # sin afiliado confirmado; no publicar
        "patron_producto": r"-p-\d+\.html",
        "env_plantilla": "ADMITAD_DEEPLINK_SHEIN",
    },
    "shopee": {
        "nombre": "Shopee México",
        "dominios": ("shopee.com.mx", "shopee.mx"),
        "claves_texto": ("shopee",),
        "afiliado": "pendiente_enlace",  # Admitad aprobado; falta plantilla en env
        "patron_producto": r"-i\.\d+\.\d+",
        "env_plantilla": "ADMITAD_DEEPLINK_SHOPEE",
    },
    "amazon_mx": {
        "nombre": "Amazon México",
        "dominios": ("amazon.com.mx", "amzn.to"),
        "claves_texto": ("amazon",),
        # Amazon Afiliados MX no acepta solicitantes nuevos (verificado
        # 2026-12-27): sin comisión posible, no publicar.
        "afiliado": "sin_afiliado",
        "patron_producto": r"/(?:dp|gp/product)/[A-Z0-9]{10}",
    },
}


def _host(url: str) -> str:
    try:
        return (urlparse(url or "").hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def tienda_desde_url(url: str) -> str:
    host = _host(url)
    for clave, cfg in TIENDAS.items():
        if any(host == d or host.endswith("." + d) for d in cfg["dominios"]):
            return clave
    return ""


def tienda_desde_texto(texto: str) -> str:
    bajo = (texto or "").lower()
    for clave, cfg in TIENDAS.items():
        if any(c in bajo for c in cfg["claves_texto"]):
            return clave
    return ""


def es_url_producto_tienda(clave: str, url: str) -> bool:
    cfg = TIENDAS.get(clave)
    if not cfg or tienda_desde_url(url) != clave:
        return False
    return bool(re.search(cfg["patron_producto"], urlparse(url).path or "", re.I))


def enlace_afiliado(clave: str, url_producto: str, env=None) -> str:
    """Enlace publicable o '' si la tienda aún no tiene afiliado real.

    Mercado Libre lo arma filtro_real.blindar_link_afiliado (matt_*);
    aquí solo se resuelven las demás tiendas vía plantilla confirmada
    en variable de entorno con marcador {url}. Sin plantilla, ''.
    """
    cfg = TIENDAS.get(clave)
    if not cfg or not es_url_producto_tienda(clave, url_producto):
        return ""
    if cfg["afiliado"] != "pendiente_enlace":
        return ""  # activo=ML (otra vía); promo_app/sin_afiliado no publican producto
    plantilla = (env if env is not None else os.environ).get(cfg.get("env_plantilla", ""), "")
    if "{url}" not in plantilla:
        return ""
    return plantilla.replace("{url}", quote(url_producto, safe=""))


def estado_publicable(clave: str, url_producto: str, env=None) -> tuple[bool, str]:
    cfg = TIENDAS.get(clave)
    if not cfg:
        return False, "tienda_no_registrada"
    if not es_url_producto_tienda(clave, url_producto):
        return False, f"url_no_producto:{clave}"
    if clave == "mercado_libre":
        return True, "activo"
    if cfg["afiliado"] == "sin_afiliado":
        return False, f"sin_afiliado:{clave}"
    if cfg["afiliado"] == "promo_app":
        return False, f"solo_promo_app:{clave}"
    if not enlace_afiliado(clave, url_producto, env=env):
        return False, f"pendiente_enlace_afiliado:{clave}"
    return True, "activo"
