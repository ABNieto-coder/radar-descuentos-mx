import html
import json
import os
import re
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse, unquote, quote

import requests

from reel_publisher import (
    publicar_reel_en_instagram,
    contar_reels_por_nicho,
    responder_comentarios_pendientes,
)
from servicios_extra import (
    notificar_admin,
    evaluar_historial_precio_ml,
    registrar_publicacion_sheet,
    validar_oferta_con_grounding,
    ejecutar_fase2_deseos,
)
from monetizacion_yt import (
    calcular_rentabilidad,
    enviar_borrador_facebook,
    subir_youtube_short,
)
from tiendas_radar import (
    TIENDAS,
    tienda_desde_texto,
    tienda_desde_url,
    es_url_producto_tienda,
    enlace_afiliado as enlace_afiliado_tienda,
    estado_publicable,
)
from fuentes_tiendas import buscar_candidatos_feed
from filtro_real import (
    FUENTES_PRECIO_VALIDAS,
    blindar_link_afiliado as _blindar_link_central,
    cargar_publicaciones_compartidas,
    evaluar_descuento_real,
    palabra_clave_producto,
    puede_publicar_ahora,
    registrar_publicacion_compartida,
)

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CANAL = "@RadarDescuentosMX247"
MATT_WORD = "charlysource"
MATT_TOOL = "29165755"

ARCHIVO_HISTORIAL = "publicados.txt"
MAX_LINEAS_HISTORIAL = 2000
MAX_POSTS_POR_EJECUCION = 1  # separación 3h / máx 4 al día (filtro_real)
MAX_LISTADOS_POR_EJECUCION = 1
MAX_POSTS_IG_POR_EJECUCION = 1
MAX_VALIDACIONES_GROUNDING = 10  # referencia habitual obligatoria por candidato
MAX_CANDIDATAS = 30
PRESUPUESTO_BUSQUEDA_SEG = 240
NICHOS_EXPERIMENTO = ("tecnologia", "cuidado_personal", "hogar", "belleza")
NICHOS_PERMITIDOS = frozenset(NICHOS_EXPERIMENTO)

RSS_URLS = [
    "https://www.promodescuentos.com/rss",
    "https://www.promodescuentos.com/rss/hot",
]
API_MLM_SEARCH = "https://api.mercadolibre.com/sites/MLM/search"

HEADERS_BROWSER = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
}

HEADERS_API = {
    "User-Agent": "Mozilla/5.0 (compatible; RadarDescuentosMX/1.0)",
    "Accept": "application/json",
}

PARAMS_A_LIMPIAR = {
    "matt_word", "matt_tool", "utm_source", "utm_medium", "utm_campaign",
    "utm_term", "utm_content", "gclid", "fbclid", "aff_id", "social_token",
    "tracking_id", "ref",
}

PARAMS_REDIRECCION = {
    "url", "u", "go", "target", "dest", "destination", "redirect",
    "redirect_url", "redirect_uri", "next", "to", "link", "out",
}

HOSTS_PRODUCTO = {
    "mercadolibre.com.mx",
    "www.mercadolibre.com.mx",
    "articulo.mercadolibre.com.mx",
    "m.mercadolibre.com.mx",
}

RUTAS_NO_PRODUCTO = (
    "/glossary", "/ofertas", "/listado", "/tienda/", "/c/", "/gz/", "/categorias",
    "/mas-vendidos", "/cupones", "/supermercado", "/ayuda", "/help", "/social/",
    "/perfil", "/vendedor", "/mis-compras", "/checkout", "/carrito", "/cart",
    "/login", "/registration", "/promotions", "/deals", "/navigation",
)

RUTAS_DESTINO_MUERTO = ("/glossary", "/ofertas", "/categorias", "/mas-vendidos")

SENALES_LISTADO = (
    "toda la tienda", "varios modelos", "varias tallas", "selección de",
    "seleccion de", "productos participantes", "artículos participantes",
    "articulos participantes", "cupones", "cupón", "cupon", "bonificación",
    "bonificacion", "hasta 50%", "hasta 60%", "hasta 40%", "hasta 70%",
)

PALABRAS_CERO_COMISION = (
    "coca-cola", "coca cola", "pepsi", "refresco", "cerveza", "whisky",
    "tequila", "vino tinto", "café molido", "cafe molido", "café soluble",
    "leche ", "galletas", "cereal ", "atún", "atun", "aceite comestible",
    "croquetas", "alimento para perro", "alimento para gato", "despensa",
)

PALABRAS_NICHO_TECH = (
    "audífonos", "audifonos", "earbuds", "tws", "diadema gamer",
    "monitor", "ssd", "nvme", "disco duro", "disco externo",
    "unidad de estado sólido", "unidad de estado solido",
    "usb", "memoria usb", "pendrive", "hub usb", "adaptador usb",
    "gamer", "gaming", "oled", "qled", "mini led",
    "teclado", "teclado mecánico", "teclado mecanico", "mouse",
    "smartwatch", "reloj inteligente", "banda inteligente",
    "cargador", "cargador rápido", "cargador rapido", "power bank",
    "bocina", "altavoz", "barra de sonido", "soundbar",
    "webcam", "cámara web", "camara web", "router", "mesh",
    "tarjeta gráfica", "tarjeta grafica", "gpu", "procesador",
    "laptop", "notebook", "chromebook", "tablet", "ipad",
    "impresora", "proyector", "micrófono", "microfono", "capturadora",
)

PALABRAS_NICHO_CUIDADO = (
    "protector solar", "protectores solares", "bloqueador solar",
    "bloqueador", "uv defender", "anthelios",
    "sérum", "serum", "vitamina c", "retinol", "ácido salicílico",
    "acido salicilico", "ácido hialurónico", "acido hialuronico",
    "niacinamida", "limpiador facial", "gel limpiador",
    "espuma limpiadora", "agua micelar", "tónico facial", "tonico facial",
    "crema facial", "hidratante facial", "contorno de ojos",
    "cuidado facial", "cuidado de la piel", "skincare",
    "bálsamo labial", "balsamo labial", "desodorante", "antitranspirante",
)

PALABRAS_NICHO_HOGAR = (
    "licuadora", "freidora", "aspiradora", "procesador de alimentos",
    "cafetera", "microondas", "refrigerador", "lavadora", "sartén", "sarten",
    "olla", "batidora", "ventilador", "aire acondicionado", "colchón", "colchon",
    "silla ergonómica", "silla ergonomica", "escritorio", "lámpara", "lampara",
    "purificador de aire", "humidificador", "plancha de ropa",
)
PALABRAS_NICHO_BELLEZA = (
    "perfume", "fragancia", "eau de parfum", "eau de toilette", "loción corporal",
    "locion corporal", "shampoo", "champú", "maquillaje", "labial", "rímel",
    "rimel", "base de maquillaje", "crema corporal", "aceite capilar",
    "mascarilla capilar", "depiladora", "afeitadora", "secadora de cabello",
    "plancha de cabello", "cepillo eléctrico", "cepillo electrico",
)

PATRON_PROTECCION_SOLAR = re.compile(r"(?<!\d)(?<!\d\s)(?:fps|spf)\s*[-:]?\s*\d{2,3}\+?(?!\d)")
PATRON_DATO_TECNICO = re.compile(r"(?<!\w)\d{2,3}\s?(?:hz|fps)(?!\w)")

INVISIBLES = re.compile("[\u200b\u200c\u200d\u2060\ufeff\u00ad\u2063]")
PATRON_MLM = re.compile(r"(?<![A-Za-z0-9])(MLM-?\d{6,14})(?!\d)", re.IGNORECASE)


def cargar_publicados():
    if not os.path.exists(ARCHIVO_HISTORIAL):
        return set()
    with open(ARCHIVO_HISTORIAL, "r", encoding="utf-8") as f:
        lineas = [line.strip() for line in f if line.strip()]
    if len(lineas) > MAX_LINEAS_HISTORIAL:
        lineas = lineas[-MAX_LINEAS_HISTORIAL:]
        with open(ARCHIVO_HISTORIAL, "w", encoding="utf-8") as f:
            f.write("\n".join(lineas) + "\n")
    return set(lineas)


def guardar_publicado(clave):
    if clave:
        with open(ARCHIVO_HISTORIAL, "a", encoding="utf-8") as f:
            f.write(f"{clave}\n")


def normalizar_url(url_raw):
    if not url_raw:
        return ""
    limpia = unquote(html.unescape(url_raw.strip()))
    limpia = INVISIBLES.sub("", limpia)
    limpia = limpia.rstrip(").,;!?\"'\\]>").split("#")[0].strip()
    if limpia.startswith("http://"):
        limpia = "https://" + limpia[7:]
    if not limpia.startswith("https://"):
        return ""
    sin_esquema = limpia[8:]
    host_candidato = sin_esquema.split("/", 1)[0].split("?", 1)[0]
    if "[" in host_candidato or "]" in host_candidato:
        return ""
    try:
        urlparse(limpia)
    except ValueError:
        return ""
    return limpia


def desempaquetar_url(url_raw, max_profundidad=3):
    actual = normalizar_url(url_raw)
    visitadas = set()
    for _ in range(max_profundidad):
        if not actual or actual in visitadas:
            break
        visitadas.add(actual)
        try:
            partes = urlparse(actual)
            qs = parse_qs(partes.query, keep_blank_values=False)
        except ValueError:
            break

        siguiente = ""
        for k, vals in qs.items():
            if k.lower() in PARAMS_REDIRECCION and vals:
                candidata = normalizar_url(vals[0])
                if candidata and candidata not in visitadas:
                    siguiente = candidata
                    break
        if not siguiente:
            break
        actual = siguiente
    return actual


def extraer_mlm_id(texto):
    match = PATRON_MLM.search(texto or "")
    return match.group(1).upper().replace("-", "") if match else ""


def mlm_desde_url(url):
    try:
        return extraer_mlm_id(urlparse(url or "").path)
    except ValueError:
        return ""


def es_url_producto_exacto(url):
    try:
        limpia = desempaquetar_url(url)
        if not limpia:
            return False
        partes = urlparse(limpia)
        host = (partes.netloc or "").lower().split(":")[0]
        ruta = (partes.path or "").lower()

        if host not in HOSTS_PRODUCTO:
            return False
        if any(seg in ruta for seg in RUTAS_NO_PRODUCTO):
            return False
        return bool(extraer_mlm_id(ruta))
    except ValueError:
        return False


def destino_publicable(url, tier):
    try:
        limpia = desempaquetar_url(url)
        if not limpia:
            return False
        if tier == 1:
            return es_url_producto_exacto(limpia)
        if tier == 2:
            partes = urlparse(limpia)
            host = (partes.netloc or "").lower().split(":")[0]
            return host == "listado.mercadolibre.com.mx" and len((partes.path or "").strip("/")) >= 3
        return False
    except ValueError:
        return False


def blindar_link_afiliado(url_destino):
    """Delega en la función centralizada de filtro_real (matt_word fijo,
    matt_tool solo porque la configuración del proyecto lo declara)."""
    try:
        limpia = desempaquetar_url(url_destino)
        if not limpia:
            return ""
        partes = urlparse(limpia)
        host = (partes.netloc or "").lower()
        if not (host == "mercadolibre.com.mx" or host.endswith(".mercadolibre.com.mx")):
            return ""
        params = {k: v for k, v in parse_qs(partes.query, keep_blank_values=False).items()
                  if k.lower() not in PARAMS_A_LIMPIAR}
        sin_rastreo = urlunparse(("https", host, quote(partes.path or "/", safe="/-_.~%"),
                                  "", urlencode(params, doseq=True), ""))
        return _blindar_link_central(sin_rastreo, matt_tool=MATT_TOOL)
    except ValueError:
        return ""


def verificar_destino_vivo(url, timeout=10):
    base = (url or "").split("?")[0]
    if not base:
        return False
    try:
        resp = requests.get(base, headers=HEADERS_BROWSER, allow_redirects=True, timeout=timeout)
    except requests.RequestException:
        return True

    if resp.status_code in (404, 410):
        print(f"Descartada: el producto ya no existe (HTTP {resp.status_code}) -> {base}")
        return False
    try:
        final = desempaquetar_url(resp.url)
        if final:
            partes = urlparse(final)
            host = (partes.netloc or "").lower().split(":")[0]
            ruta = (partes.path or "").lower()
            if host == "listado.mercadolibre.com.mx":
                print(f"Descartada: redirige a un listado -> {final}")
                return False
            if host.endswith("mercadolibre.com.mx") and any(seg in ruta for seg in RUTAS_DESTINO_MUERTO):
                print(f"Descartada: redirige a una página que no es un producto -> {final}")
                return False
    except ValueError:
        return True
    return True


def extraer_urls_candidatas(texto):
    bruto = html.unescape(texto or "")
    variantes = (bruto, unquote(bruto))
    encontrados = []
    for fuente in variantes:
        for match in re.findall(r"https?://[^\s\"'<>)\]]+", fuente, flags=re.IGNORECASE):
            for cand in (normalizar_url(match), desempaquetar_url(match)):
                if cand and cand not in encontrados:
                    encontrados.append(cand)
    return encontrados


def seguir_redireccion(url, timeout=10):
    try:
        resp = requests.get(url, headers=HEADERS_BROWSER, allow_redirects=True, timeout=timeout)
        if resp.status_code < 400:
            return desempaquetar_url(resp.url), resp.text or ""
    except Exception:
        pass
    return "", ""


def limpiar_titulo_para_busqueda(titulo):
    limpio = html.unescape(titulo or "")
    limpio = re.sub(r"^\s*\d+\s*°\s*[-–—:]?\s*", "", limpio)
    limpio = re.sub(r"(?i)mercado\s*libre\s*:?", "", limpio)
    limpio = re.sub(r"(?i)\b(?:pago|tarjeta|promo|bonificaci[oó]n)\s+[a-z0-9]+\s*[\]\)]*$", "", limpio)
    limpio = re.sub(r"\$\s?[\d,]+(?:\.\d{1,2})?", "", limpio)
    limpio = re.sub(r"\b\d{1,2}\s?%\s?(?:off|descuento|dto)\b", "", limpio, flags=re.IGNORECASE)
    limpio = re.sub(r"(?i)\b(envío gratis|envio gratis|full|msi|meses sin intereses)\b", "", limpio)
    limpio = re.sub(r"[^\w\sáéíóúñÁÉÍÓÚÑ-]", " ", limpio)
    limpio = re.sub(r"\s+", " ", limpio).strip()
    return limpio[:75]


def limpiar_titulo_simple(titulo):
    limpio = html.unescape((titulo or "").strip())
    limpio = INVISIBLES.sub("", limpio.replace("\u00a0", " "))
    limpio = re.sub(r"^\s*\d+\s*°\s*[-–—:]?\s*", "", limpio)
    limpio = re.sub(r"(?i)^mercado\s*libre\s*:?\s*", "", limpio)
    limpio = re.sub(r"\s*[\[\|]\s*Mercado\s*Libre.*$", "", limpio, flags=re.IGNORECASE)
    limpio = re.sub(r"(?i)\b(?:pago|tarjeta)\s+[a-z0-9áéíóúñ]+\s*[\]\)]*$", "", limpio)
    limpio = re.sub(r"\$\s?[\d,]+(?:\.\d{1,2})?", " ", limpio)
    limpio = re.sub(r"\b\d{1,2}\s?%\s?(?:off|de descuento|descuento|dto)\b", " ", limpio, flags=re.IGNORECASE)
    limpio = re.sub(r"\s*[-–|:,/]+\s*$", "", re.sub(r"\s+", " ", limpio).strip())
    return limpio.strip(" -–|:,[]()") or "Oferta disponible"


def _ajustar_cantidad_contradictoria(titulo: str, url: str) -> str:
    limpio = limpiar_titulo_simple(titulo)
    url_baja = (url or "").lower()
    if "paquete-de-6" in url_baja or "de-6" in url_baja:
        limpio = re.sub(
            r"(?i)\bpaquete\s+de\s+\d+\s+(.*?)\s+(?:de|paquete\s+de)\s+6\b",
            r"Paquete De 6 \1",
            limpio,
        )
    return re.sub(r"\s+", " ", limpio).strip()


def _oferta_tiene_desajuste_cupon_url(titulo: str, url: str) -> bool:
    tit_bajo = (titulo or "").lower()
    if not re.search(r"\b(?:cup[oó]n|bonificaci[oó]n|meses\s+sin\s+intereses|msi)\b", tit_bajo):
        return False
    palabras_tit = {
        p for p in re.findall(r"[a-z0-9áéíóúñ]{4,}", tit_bajo)
        if p not in {"cupon", "cupón", "bonificacion", "bonificación", "descuento", "bbva", "hsbc", "banorte", "nu", "mercado", "libre", "pago", "tarjeta"}
    }
    if not palabras_tit:
        return True
    slug_url = (urlparse(url or "").path or "").lower().replace("-", " ")
    return not any(p in slug_url for p in palabras_tit)



_PATRON_TITULO_CUPON = re.compile(
    r"\b(?:cup[oó]n(?:es)?|bonificaci[oó]n|cashback|reembolso|"
    r"meses\s+sin\s+intereses|msi)\b", re.IGNORECASE)


def _es_titulo_cupon(titulo: str) -> bool:
    return bool(_PATRON_TITULO_CUPON.search(titulo or ""))


def _titulo_coincide_url(titulo: str, url: str) -> bool:
    """Al menos un token significativo del título debe estar en el slug."""
    slug = (urlparse(url or "").path or "").lower().replace("-", " ")
    slug_norm = unicodedata.normalize("NFKD", slug).encode("ascii", "ignore").decode()
    tit_norm = unicodedata.normalize("NFKD", (titulo or "").lower()).encode("ascii", "ignore").decode()
    stop = {"para", "con", "sin", "del", "las", "los", "una", "uno", "mercado",
            "libre", "oferta", "nuevo", "nueva", "original", "color", "negro",
            "blanco", "gris", "azul", "rojo", "dia", "dias"}
    tokens = [t for t in re.findall(r"[a-z0-9]{3,}", tit_norm) if t not in stop]
    if not tokens:
        return False
    return any(t in slug_norm for t in tokens)


def formatear_precio_mxn(valor):
    try:
        num = float(str(valor).replace(",", "").strip())
        if num <= 0:
            return ""
        if num.is_integer():
            return f"${int(num):,}"
        return f"${num:,.2f}"
    except Exception:
        return ""


def _a_pesos(texto):
    limpio = re.sub(r"[^\d.]", "", str(texto or ""))
    try:
        valor = float(limpio)
    except ValueError:
        return 0
    return int(round(valor)) if valor > 0 else 0


def _normalizar_precio_visible(precio_raw: str) -> str:
    limpio = (precio_raw or "").strip()
    if not limpio:
        return ""
    fmt = formatear_precio_mxn(re.sub(r"[^\d.]", "", limpio))
    return fmt or limpio


def _imagen_es_valida(url_img: str) -> bool:
    limpia = normalizar_url(url_img)
    if not limpia or not limpia.startswith("https://"):
        return False
    try:
        with requests.get(limpia, headers=HEADERS_BROWSER, stream=True, timeout=8) as r:
            if not r.ok:
                return False
            ctype = (r.headers.get("Content-Type") or "").lower()
            primeros_bytes = b""
            for chunk in r.iter_content(chunk_size=1024):
                if chunk:
                    primeros_bytes += chunk
                if len(primeros_bytes) >= 64:
                    break
            if len(primeros_bytes) < 32:
                return False
            if "image/" in ctype:
                return True
            return (
                primeros_bytes[:3] == b"\xff\xd8\xff"
                or primeros_bytes[:8] == b"\x89PNG\r\n\x1a\n"
                or b"WEBP" in primeros_bytes[:16]
            )
    except Exception:
        return False


def _buscar_precio_json(nodo, profundidad=0):
    if profundidad > 6:
        return ""
    if isinstance(nodo, dict):
        if nodo.get("offers"):
            precio = _buscar_precio_json(nodo["offers"], profundidad + 1)
            if precio:
                return precio
        if "price" in nodo:
            precio = formatear_precio_mxn(nodo["price"])
            if precio:
                return precio
        for valor in nodo.values():
            if isinstance(valor, (dict, list)):
                precio = _buscar_precio_json(valor, profundidad + 1)
                if precio:
                    return precio
    elif isinstance(nodo, list):
        for elemento in nodo:
            precio = _buscar_precio_json(elemento, profundidad + 1)
            if precio:
                return precio
    return ""


def _extraer_datos_html_ml(url_producto: str) -> dict:
    datos = {}
    if not url_producto:
        return datos
    try:
        resp = requests.get(url_producto, headers=HEADERS_BROWSER, timeout=10)
        if not resp.ok or not resp.text:
            print(f"[ML-HTML] HTTP {resp.status_code} sin ficha estructurada")
            return datos
        cuerpo = resp.text

        m_title = re.search(
            r'<meta[^>]+(?:property|name)=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
            cuerpo,
            flags=re.IGNORECASE,
        )
        if m_title:
            titulo_limpio = limpiar_titulo_simple(m_title.group(1))
            if len(titulo_limpio) >= 6:
                datos["titulo"] = titulo_limpio

        m_img = re.search(
            r'<meta[^>]+(?:property|name)=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
            cuerpo,
            flags=re.IGNORECASE,
        )
        if m_img:
            img_limpia = normalizar_url(m_img.group(1))
            if img_limpia:
                datos["imagen"] = img_limpia

        for bloque in re.findall(
            r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
            cuerpo,
            flags=re.IGNORECASE | re.DOTALL,
        ):
            try:
                precio_fmt = _buscar_precio_json(json.loads(bloque.strip()))
            except ValueError:
                continue
            if precio_fmt:
                datos["precio"] = precio_fmt
                break

        if "precio" not in datos:
            m_price = re.search(
                r'<meta[^>]+(?:property|name)=["\'](?:product:price:amount|twitter:data1)["\'][^>]+content=["\']([^"\']+)["\']',
                cuerpo,
                flags=re.IGNORECASE,
            )
            if m_price:
                precio_fmt = formatear_precio_mxn(re.sub(r"[^\d.]", "", m_price.group(1)))
                if precio_fmt:
                    datos["precio"] = precio_fmt

        if "precio" not in datos:
            for pat in (r'"current_price"\s*:\s*\{[^}]*"value"\s*:\s*(\d+(?:\.\d{1,2})?)',
                        r'"price"\s*:\s*\{[^}]*"amount"\s*:\s*(\d+(?:\.\d{1,2})?)',
                        r'itemprop=["\']price["\'][^>]+content=["\'](\d+(?:\.\d{1,2})?)'):
                m_alt = re.search(pat, cuerpo)
                if m_alt:
                    precio_fmt = formatear_precio_mxn(m_alt.group(1))
                    if precio_fmt:
                        datos["precio"] = precio_fmt; break
        if "precio" not in datos:
            m_state = re.search(
                r'"price"\s*:\s*(\d+(?:\.\d{1,2})?)\s*,\s*"currency_id"\s*:\s*"MXN"',
                cuerpo,
            )
            if m_state:
                precio_fmt = formatear_precio_mxn(m_state.group(1))
                if precio_fmt:
                    datos["precio"] = precio_fmt

        m_orig = re.search(r'"original_price"\s*:\s*(\d+(?:\.\d{1,2})?)', cuerpo)
        if m_orig:
            orig_fmt = formatear_precio_mxn(m_orig.group(1))
            if orig_fmt:
                datos["precio_tachado"] = orig_fmt  # tachado del vendedor: NO es referencia
    except Exception as e:
        print(f"Aviso leyendo metadatos HTML ML: {type(e).__name__}")

    if datos.get("precio"):
        # JSON-LD / meta product:price / state price+currency: estructurado.
        datos["precio_fuente"] = "ficha_estructurada"
    return datos


def enriquecer_oferta_con_ml(oferta: dict) -> dict:
    if oferta.get("tier") != 1:
        return oferta

    oferta.setdefault("imagen_fuente", "rss" if oferta.get("imagen") else "")
    mlm_id = (oferta.get("mlm_id") or "").strip().upper()
    api_ok = False

    if mlm_id:
        try:
            resp = requests.get(
                f"https://api.mercadolibre.com/items/{mlm_id}",
                headers=HEADERS_API,
                timeout=8,
            )
            data = resp.json() if resp.ok else {}
            if isinstance(data, dict) and data.get("id"):
                titulo_ml = limpiar_titulo_simple(data.get("title") or "")
                if len(titulo_ml) >= 6:
                    oferta["titulo"] = titulo_ml
                    api_ok = True

                precio_fmt = formatear_precio_mxn(data.get("price"))
                if precio_fmt:
                    oferta["precio"] = precio_fmt
                    oferta["precio_fuente"] = "api_ml"
                    api_ok = True

                # original_price = precio tachado del vendedor. Se guarda solo
                # como dato anunciado; jamás como referencia ni descuento.
                original_price = data.get("original_price")
                price = data.get("price")
                if original_price and price and float(original_price) > float(price):
                    pct = round((1 - (float(price) / float(original_price))) * 100)
                    if 1 <= pct <= 95:
                        oferta["descuento_anunciado"] = f"{pct}% OFF"
                        oferta["precio_tachado"] = formatear_precio_mxn(original_price)

                pictures = data.get("pictures") or []
                if isinstance(pictures, list) and pictures:
                    pic_url = pictures[0].get("secure_url") if isinstance(pictures[0], dict) else ""
                    if pic_url:
                        oferta["imagen"] = normalizar_url(pic_url)
                        oferta["imagen_fuente"] = "api"
        except Exception as e:
            print(f"Aviso enriqueciendo oferta {mlm_id} desde API ML: {type(e).__name__}")

    if not api_ok or oferta.get("imagen_fuente") != "api":
        datos_html = _extraer_datos_html_ml((oferta.get("url") or "").split("?")[0])
        if datos_html.get("imagen"):
            oferta["imagen"] = datos_html["imagen"]
            oferta["imagen_fuente"] = "og"
        if not api_ok:
            for campo in ("titulo", "precio", "precio_tachado", "precio_fuente"):
                if datos_html.get(campo):
                    oferta[campo] = datos_html[campo]
            # Sin cálculo de descuento desde el tachado: eso lo decide
            # evaluar_descuento_real() contra referencia habitual verificada.
            pass

    return oferta


def blindar_datos_oferta(oferta: dict) -> dict:
    # El precio RSS/título/cupón JAMÁS es precio final: se guarda solo para
    # detectar bait y se borra antes de enriquecer. Sin precio estructurado
    # de API ML o ficha, la oferta se descarta (fail-closed).
    precio_rss = _a_pesos(oferta.get("precio"))
    descuento_rss = oferta.get("descuento_anunciado") or oferta.get("descuento") or ""
    oferta["precio_rss_no_verificado"] = precio_rss
    _es_ml = oferta.get("tienda", "mercado_libre") == "mercado_libre"
    if _es_ml or oferta.get("precio_fuente") != "ficha_estructurada":
        oferta["precio"] = ""
        oferta["precio_fuente"] = ""
    oferta["descuento_anunciado"] = descuento_rss
    oferta["descuento"] = ""  # solo descuento real verificado
    oferta["precio_anterior"] = ""

    if _es_titulo_cupon(oferta.get("titulo") or ""):
        oferta["descartar"] = "título de cupón/bonificación: no es un producto"
        return oferta
    if _oferta_tiene_desajuste_cupon_url(oferta.get("titulo") or "", oferta.get("url") or ""):
        oferta["descartar"] = "el título de cupón/promo no coincide con la ruta del producto"
        return oferta
    if not str(oferta.get("origen") or "").startswith("feed-") and not _titulo_coincide_url(oferta.get("titulo") or "", oferta.get("url_cruda") or oferta.get("url") or ""):
        oferta["descartar"] = "el título no coincide con la ruta del producto"
        return oferta

    oferta["titulo"] = _ajustar_cantidad_contradictoria(
        oferta.get("titulo") or "",
        oferta.get("url") or "",
    )
    if _es_ml:
        oferta = enriquecer_oferta_con_ml(oferta)
    oferta["titulo"] = _ajustar_cantidad_contradictoria(
        oferta.get("titulo") or "",
        oferta.get("url") or "",
    )
    if _es_titulo_cupon(oferta.get("titulo") or ""):
        oferta["descartar"] = "título de cupón/bonificación tras enriquecer"
        return oferta
    if not str(oferta.get("origen") or "").startswith("feed-") and not _titulo_coincide_url(oferta.get("titulo") or "", oferta.get("url_cruda") or oferta.get("url") or ""):
        oferta["descartar"] = "el título enriquecido no coincide con la ruta del producto"
        return oferta
    if oferta.get("precio_fuente") not in FUENTES_PRECIO_VALIDAS:
        oferta["precio"] = ""
        oferta["descartar"] = "sin precio estructurado de API ML/ficha: no publicar"
        return oferta

    precio_limpio = _normalizar_precio_visible(oferta.get("precio") or "")
    if precio_limpio:
        oferta["precio"] = precio_limpio

    precio_actual = _a_pesos(oferta.get("precio"))
    if not precio_actual:
        oferta["descartar"] = "sin precio estructurado de API ML/ficha: no publicar"
        return oferta
    if precio_rss and abs(precio_actual - precio_rss) > precio_rss * 0.10:
        oferta["descartar"] = (
            f"el precio estructurado (${precio_actual:,}) difiere >10% del "
            f"anunciado en RSS (${precio_rss:,}): posible cupón/bait")
        return oferta

    imagen_actual = normalizar_url(oferta.get("imagen") or "")
    if imagen_actual and _imagen_es_valida(imagen_actual):
        oferta["imagen"] = imagen_actual
        return oferta

    mlm_id = (oferta.get("mlm_id") or "").strip().upper()
    if mlm_id:
        try:
            resp = requests.get(
                f"https://api.mercadolibre.com/items/{mlm_id}",
                headers=HEADERS_API,
                timeout=8,
            )
            data = resp.json() if resp.ok else {}
            if isinstance(data, dict):
                candidatas = []
                for pic in (data.get("pictures") or []):
                    if isinstance(pic, dict) and pic.get("secure_url"):
                        candidatas.append(normalizar_url(pic["secure_url"]))
                for thumb_key in ("secure_thumbnail", "thumbnail"):
                    if data.get(thumb_key):
                        candidatas.append(normalizar_url(data[thumb_key]))
                for cand in candidatas:
                    if cand and _imagen_es_valida(cand):
                        oferta["imagen"] = cand
                        oferta["imagen_fuente"] = "api"
                        return oferta
        except Exception as e:
            print(f"Aviso validando imagen ML para {mlm_id}: {type(e).__name__}")

    oferta["imagen"] = ""
    oferta["imagen_fuente"] = ""
    return oferta


def _contar_coincidencias(texto, palabras):
    total = 0
    for palabra in palabras:
        if re.search(r"(?<!\w)" + re.escape(palabra) + r"(?!\w)", texto):
            total += 1
    return total


def detectar_nicho_oferta(titulo: str, url: str = "") -> str:
    texto = f"{titulo or ''} {url or ''}".lower().replace("-", " ")
    cuidado = _contar_coincidencias(texto, PALABRAS_NICHO_CUIDADO)
    if PATRON_PROTECCION_SOLAR.search(texto):
        cuidado += 1
    tech = _contar_coincidencias(texto, PALABRAS_NICHO_TECH)
    if PATRON_DATO_TECNICO.search(texto):
        tech += 1
    puntajes = {
        "tecnologia": tech,
        "cuidado_personal": cuidado,
        "hogar": _contar_coincidencias(texto, PALABRAS_NICHO_HOGAR),
        "belleza": _contar_coincidencias(texto, PALABRAS_NICHO_BELLEZA),
    }
    mejor = max(puntajes, key=lambda k: puntajes[k])
    return mejor if puntajes[mejor] > 0 else "general"


def buscar_permalink_ml_api(consulta):
    if not consulta:
        return ""
    try:
        resp = requests.get(
            API_MLM_SEARCH,
            params={"q": consulta, "limit": 3},
            headers=HEADERS_API,
            timeout=6,
        )
        if resp.status_code != 200:
            return ""
        data = resp.json()
        resultados = data.get("results") if isinstance(data, dict) else []
        if not isinstance(resultados, list):
            return ""
        for item in resultados:
            if not isinstance(item, dict):
                continue
            permalink = desempaquetar_url(item.get("permalink", ""))
            if es_url_producto_exacto(permalink):
                return permalink
    except Exception:
        return ""
    return ""


def _rescatar_url_producto_desde_html(cuerpo_html, etiqueta_origen):
    for interna in extraer_urls_candidatas(cuerpo_html):
        if es_url_producto_exacto(interna):
            return interna, 1, etiqueta_origen
        if "meli.la/" in interna.lower():
            final_meli, cuerpo_meli = seguir_redireccion(interna)
            if es_url_producto_exacto(final_meli):
                return final_meli, 1, f"{etiqueta_origen}-meli"
            for sub in extraer_urls_candidatas(cuerpo_meli):
                if es_url_producto_exacto(sub):
                    return sub, 1, f"{etiqueta_origen}-meli-html"
    return "", 0, ""


def resolver_oferta_con_nivel(link_rss, descripcion, xml_item, titulo):
    candidatos = extraer_urls_candidatas(f"{link_rss} {descripcion} {xml_item}")

    for cand in candidatos:
        if es_url_producto_exacto(cand):
            return cand, 1, "rss"

    for cand in candidatos:
        if "meli.la/" in cand.lower():
            final_u, cuerpo = seguir_redireccion(cand)
            if es_url_producto_exacto(final_u):
                return final_u, 1, "meli.la"
            rescatada, nivel, origen = _rescatar_url_producto_desde_html(cuerpo, "meli.la-html")
            if rescatada:
                return rescatada, nivel, origen

    match_thread = re.search(r"-(\d{5,9})(?:[/?#]|$)", link_rss or "")
    if match_thread and "promodescuentos.com" in (link_rss or "").lower():
        thread_id = match_thread.group(1)
        for endpoint, etiqueta in (
            (f"https://www.promodescuentos.com/visit/threadmain/{thread_id}", "visit"),
            (f"https://www.promodescuentos.com/visit/hottopic/{thread_id}", "visit-hot"),
        ):
            final_u, cuerpo = seguir_redireccion(endpoint)
            if es_url_producto_exacto(final_u):
                return final_u, 1, etiqueta
            rescatada, nivel, origen = _rescatar_url_producto_desde_html(cuerpo, f"{etiqueta}-html")
            if rescatada:
                return rescatada, nivel, origen

    if link_rss and "promodescuentos.com" in link_rss.lower():
        _, cuerpo_post = seguir_redireccion(link_rss)
        rescatada, nivel, origen = _rescatar_url_producto_desde_html(cuerpo_post, "post-html")
        if rescatada:
            return rescatada, nivel, origen

    titulo_bajo = (titulo or "").lower()
    if any(s in titulo_bajo for s in SENALES_LISTADO):
        return "", 99, "descartado-listado"

    consulta = limpiar_titulo_para_busqueda(titulo)

    permalink_api = buscar_permalink_ml_api(consulta)
    if permalink_api and es_url_producto_exacto(permalink_api):
        return permalink_api, 1, "api-ml"

    slug = slug_listado(consulta)
    if len(slug) >= 8:
        return f"https://listado.mercadolibre.com.mx/{slug}", 2, "listado"

    return "", 99, "sin-link"


def slug_listado(consulta):
    sin_acentos = unicodedata.normalize("NFKD", consulta or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", sin_acentos.lower()).strip("-")


def extraer_precio_y_descuento(titulo, descripcion):
    texto = html.unescape(f"{titulo} {descripcion}")
    precios = re.findall(r"\$\s?[\d,]+(?:\.\d{1,2})?", texto)
    descuento = re.search(r"(\d{1,2}\s?%\s?(?:OFF|de descuento|dto)?)", texto, flags=re.IGNORECASE)
    return (
        precios[0].replace(" ", "") if precios else "",
        descuento.group(1).strip() if descuento else "",
    )


def escapar_html(texto):
    return html.escape(html.unescape(texto or "").strip())



def resolver_url_tienda(tienda, link_rss, descripcion, xml_item):
    """Solo URL de producto de la tienda (tier 1); sin rescate ML."""
    candidatos = extraer_urls_candidatas(f"{link_rss} {descripcion} {xml_item}")
    for cand in candidatos:
        if es_url_producto_tienda(tienda, cand):
            return cand, 1, "rss-tienda"
    enlaces = list(candidatos)
    m = re.search(r"-(\d{5,9})(?:[/?#]|$)", link_rss or "")
    if m and "promodescuentos.com" in (link_rss or "").lower():
        enlaces += [f"https://www.promodescuentos.com/visit/threadmain/{m.group(1)}",
                    f"https://www.promodescuentos.com/visit/hottopic/{m.group(1)}"]
    if link_rss and "promodescuentos.com" in link_rss.lower():
        enlaces.append(link_rss)
    for enlace in enlaces:
        if "promodescuentos.com" not in enlace.lower():
            continue
        final_u, cuerpo = seguir_redireccion(enlace)
        if es_url_producto_tienda(tienda, final_u):
            return final_u, 1, "rss-tienda-visit"
        for sub in extraer_urls_candidatas(cuerpo):
            if es_url_producto_tienda(tienda, sub):
                return sub, 1, "rss-tienda-html"
    return "", 99, "sin-link-tienda"


def precio_jsonld_mxn(url):
    """Precio estructurado JSON-LD offers.price en MXN o 0 (fail-closed)."""
    try:
        resp = requests.get(url, headers=HEADERS_BROWSER, timeout=12)
        if resp.status_code != 200:
            return 0
        for bloque in re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
                                 resp.text, flags=re.I | re.S):
            try:
                datos = json.loads(html.unescape(bloque.strip()))
            except Exception:
                continue
            pila = datos if isinstance(datos, list) else [datos]
            while pila:
                nodo = pila.pop()
                if isinstance(nodo, list):
                    pila.extend(nodo); continue
                if not isinstance(nodo, dict):
                    continue
                pila.extend(v for v in nodo.values() if isinstance(v, (dict, list)))
                ofertas = nodo.get("offers")
                for of in (ofertas if isinstance(ofertas, list) else [ofertas]):
                    if not isinstance(of, dict):
                        continue
                    if str(of.get("priceCurrency") or "").upper() != "MXN":
                        continue
                    try:
                        precio = float(str(of.get("price")).replace(",", ""))
                    except (TypeError, ValueError):
                        continue
                    if precio > 0:
                        return precio
    except Exception:
        return 0
    return 0


def buscar_ofertas_filtradas(publicados=None):
    publicados = publicados or set()
    ofertas = []
    vistos_dedup = set()
    vistos_guid = set()
    stats = Counter()
    inicio = time.monotonic()
    terminar = False

    for feed_url in RSS_URLS:
        if terminar:
            break
        try:
            resp = requests.get(feed_url, headers=HEADERS_BROWSER, timeout=15)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
        except Exception as e:
            print(f"Aviso RSS {feed_url}: {type(e).__name__}")
            continue

        for idx, item in enumerate(root.findall("./channel/item"), start=1):
            if len(ofertas) >= MAX_CANDIDATAS:
                terminar = True
                break
            if time.monotonic() - inicio > PRESUPUESTO_BUSQUEDA_SEG:
                print("Aviso: se agotó el tiempo de búsqueda; se usan las ofertas resueltas hasta ahora.")
                terminar = True
                break

            stats["rss_total"] += 1
            titulo = (item.findtext("title") or "").strip()
            link_rss = (item.findtext("link") or "").strip()
            guid = (item.findtext("guid") or link_rss or f"item-{idx}").strip()
            descripcion = item.findtext("description") or ""

            if not titulo:
                continue
            if guid in publicados or guid in vistos_guid:
                stats["ya_publicado"] += 1
                continue
            vistos_guid.add(guid)

            if _es_titulo_cupon(titulo):
                stats["cupon"] += 1
                continue

            texto_bajo = f"{titulo} {descripcion} {link_rss}".lower()
            tienda = tienda_desde_texto(texto_bajo)
            if not tienda:
                stats["tienda_no_registrada"] += 1
                continue
            stats[f"tienda:{tienda}"] += 1
            if tienda == "mercado_libre":
                stats["ml_detectadas"] += 1
            if any(p in texto_bajo for p in PALABRAS_CERO_COMISION):
                stats["cero_comision"] += 1
                continue

            xml_item = ET.tostring(item, encoding="unicode", method="xml") or ""
            precio_jsonld = 0
            if tienda == "mercado_libre":
                url_cruda, tier, origen = resolver_oferta_con_nivel(link_rss, descripcion, xml_item, titulo)
                if tier > 2 or not url_cruda:
                    stats[f"sin_resolucion:{origen}"] += 1
                    continue
                if not destino_publicable(url_cruda, tier):
                    stats["destino_no_valido"] += 1
                    print(f"Descartada por destino no válido ({origen}): {url_cruda}")
                    continue
                url_afiliado = blindar_link_afiliado(url_cruda)
            else:
                url_cruda, tier, origen = resolver_url_tienda(tienda, link_rss, descripcion, xml_item)
                if tier != 1 or not url_cruda:
                    stats[f"sin_resolucion:{tienda}"] += 1
                    continue
                ok_pub, motivo_pub = estado_publicable(tienda, url_cruda)
                if not ok_pub:
                    stats[motivo_pub] += 1
                    continue
                url_afiliado = enlace_afiliado_tienda(tienda, url_cruda)
                # Precio estructurado obligatorio (JSON-LD MXN) y coherente con RSS.
                precio_jsonld = precio_jsonld_mxn(url_cruda)
                precio_rss_tmp, _ = extraer_precio_y_descuento(titulo, descripcion)
                rss_num = _a_pesos(precio_rss_tmp)
                if not precio_jsonld or (rss_num and abs(precio_jsonld - rss_num) > rss_num * 0.10):
                    stats[f"precio_no_verificado:{tienda}"] += 1
                    continue
            if not url_afiliado:
                stats["afiliado_invalido"] += 1
                continue

            mlm_id = mlm_desde_url(url_afiliado) if tienda == "mercado_libre" else ""
            clave_dedup = f"{tienda}:{mlm_id or guid}"
            if clave_dedup in vistos_dedup or (mlm_id and mlm_id in publicados):
                stats["mlm_duplicado"] += 1
                continue
            vistos_dedup.add(clave_dedup)

            precio, descuento = extraer_precio_y_descuento(titulo, descripcion)
            img_match = re.search(r'src=["\'](https?://[^"\']+)["\']', descripcion)
            imagen = normalizar_url(img_match.group(1)) if img_match else ""

            stats[f"aceptada_tier_{tier}"] += 1
            ofertas.append({
                "guid": guid,
                "tienda": tienda,
                "url_cruda": url_cruda,
                "mlm_id": mlm_id,
                "tier": tier,
                "origen": origen,
                "titulo": titulo,
                "precio": (f"${precio_jsonld:,.0f}" if precio_jsonld else precio),
                "precio_fuente": ("ficha_estructurada" if precio_jsonld else "rss_no_verificado"),
                "precio_anterior": "",
                "descuento": "",
                "descuento_anunciado": descuento,
                "url": url_afiliado,
                "imagen": imagen,
                "imagen_fuente": "rss" if imagen else "",
            })

    # Feeds estructurados de afiliado (AliExpress/Shopee): misma compuerta
    # fail-closed que ML; sin feed/plantilla en env no entra nada.
    if len(ofertas) < MAX_CANDIDATAS:
        cands_feed, stats_feed = buscar_candidatos_feed(limite=MAX_CANDIDATAS - len(ofertas))
        for k, v in stats_feed.items():
            stats[k] += v
        for cand in cands_feed:
            clave = f"{cand['tienda']}:{cand['guid']}"
            if cand['guid'] in publicados or clave in vistos_dedup:
                stats['feed_duplicado'] += 1
                continue
            vistos_dedup.add(clave)
            ofertas.append(cand)
    resumen_stats = ", ".join(f"{k}={v}" for k, v in sorted(stats.items()))
    print(f"Resumen RSS: {resumen_stats or 'sin elementos'}")

    if stats.get("ml_detectadas", 0) >= 5 and len(ofertas) == 0:
        notificar_admin(
            "⚠️ <b>Alerta Radar MX</b>\n"
            f"Se detectaron {stats['ml_detectadas']} menciones de Mercado Libre en RSS, "
            "pero 0 enlaces resolvieron. Posible bloqueo HTTP o cambio de redirección."
        )

    def _pct_anunciado(o):
        m=re.search(r"(\d{1,3})", str(o.get("descuento_anunciado") or ""))
        return int(m.group(1)) if m else 0
    # Preselección: grounding (máx 10) solo a mayor descuento anunciado primero.
    ofertas.sort(key=lambda x: (x["tier"], -_pct_anunciado(x)))
    return ofertas


def construir_link_compartir(titulo, url_afiliado):
    titulo_limpio = limpiar_titulo_simple(titulo)
    texto = (
        f"Oferta en {CANAL}:\n"
        f"{titulo_limpio}\n\n"
        f"{url_afiliado}"
    )
    return f"https://t.me/share/url?url={quote(url_afiliado)}&text={quote(texto)}"


def _recortar_texto(texto, max_chars):
    limpio = re.sub(r"\s+", " ", texto or "").strip()
    if len(limpio) <= max_chars:
        return limpio
    corte = limpio[: max_chars + 1].rsplit(" ", 1)[0].strip()
    return corte or limpio[:max_chars]


def _telegram_post(metodo, payload, intentos=2):
    for _ in range(intentos):
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{TOKEN}/{metodo}",
                json=payload,
                timeout=20,
            )
            data = r.json() if r.content else {}
        except (requests.RequestException, ValueError) as e:
            print(f"Aviso Telegram {metodo}: {type(e).__name__}")
            time.sleep(2)
            continue

        if data.get("ok"):
            return True
        if r.status_code == 429:
            espera = int((data.get("parameters") or {}).get("retry_after", 3))
            time.sleep(min(max(espera, 1), 20))
            continue
        print(f"Aviso Telegram {metodo}: HTTP {r.status_code} {data.get('description', '')}")
        return False
    return False


def construir_caption_telegram(oferta):
    titulo = escapar_html(_recortar_texto(limpiar_titulo_simple(oferta.get("titulo") or ""), 180))
    precio = (oferta.get("precio") or "").strip()
    # Solo valores reales verificados; nunca el tachado ni el % del RSS.
    anterior = (oferta.get("precio_anterior") or "").strip() if oferta.get("descuento_real_verificado") else ""
    descuento = (oferta.get("descuento") or "").strip() if oferta.get("descuento_real_verificado") else ""
    etiqueta = "OFERTA DIRECTA" if oferta.get("tier") == 1 else "OFERTA DESTACADA"

    if precio:
        lineas = [f"<b>{escapar_html(precio)}</b> · {titulo}"]
    else:
        lineas = [f"<b>{titulo}</b>"]

    p_ahora, p_antes = _a_pesos(precio), _a_pesos(anterior)
    if anterior and p_antes > p_ahora > 0:
        lineas.append("")
        lineas.append(f"Antes: <s>{escapar_html(anterior)}</s> | Ahora: <b>{escapar_html(precio)}</b>")
        if descuento:
            lineas.append(f"Ahorras ${p_antes - p_ahora:,} ({escapar_html(descuento)})")
    if oferta.get("condiciones"):
        lineas.append(escapar_html(str(oferta["condiciones"])))
    if oferta.get("fecha_verificacion"):
        lineas.append(f"<i>Precio verificado: {escapar_html(str(oferta['fecha_verificacion']))} (centro de México).</i>")

    lineas.extend([
        "",
        f"<code>{etiqueta}</code> {TIENDAS.get(oferta.get('tienda', 'mercado_libre'), TIENDAS['mercado_libre'])['nombre']} • {CANAL}",
        "<i>Enlace de afiliado. Precios y disponibilidad sujetos a cambio.</i>",
    ])
    return "\n".join(lineas)[:1000]


def publicar_en_telegram(oferta):
    if not TOKEN:
        print("Error: TELEGRAM_TOKEN no configurado.")
        return False

    _tienda = oferta.get("tienda", "mercado_libre")
    if _tienda == "mercado_libre":
        url_afiliado = blindar_link_afiliado(oferta.get("url", ""))
        _destino_ok = destino_publicable(url_afiliado, oferta.get("tier"))
    else:
        _cruda = oferta.get("url_cruda") or ""
        _ok_pub, _ = estado_publicable(_tienda, _cruda)
        url_afiliado = enlace_afiliado_tienda(_tienda, _cruda) if _ok_pub else ""
        _destino_ok = bool(url_afiliado)
    titulo_crudo = (oferta.get("titulo") or "").strip()
    if not url_afiliado or not titulo_crudo:
        return False
    if not _destino_ok:
        print(f"Bloqueada: el enlace no es una página de producto ni un listado válido -> {url_afiliado}")
        return False

    caption = construir_caption_telegram(oferta)
    texto_boton = "Ver producto" if oferta.get("tier") == 1 else "Ver oferta"
    botones = {
        "inline_keyboard": [
            [{"text": texto_boton, "url": url_afiliado}],
            [{"text": "Compartir", "url": construir_link_compartir(titulo_crudo, url_afiliado)}],
        ]
    }

    if oferta.get("imagen") and oferta["imagen"].startswith("https://"):
        if _telegram_post("sendPhoto", {
            "chat_id": CANAL,
            "photo": oferta["imagen"],
            "caption": caption,
            "parse_mode": "HTML",
            "reply_markup": botones,
        }):
            return True

    return _telegram_post("sendMessage", {
        "chat_id": CANAL,
        "text": caption,
        "parse_mode": "HTML",
        "reply_markup": botones,
        "disable_web_page_preview": True,
    })


def elegir_para_reel(publicadas, maximo):
    conteo = contar_reels_por_nicho()
    pool = [o for o in publicadas if o.get("tier") == 1 and o.get("precio")
            and o.get("descuento_real_verificado")
            and o.get("nicho") in NICHOS_PERMITIDOS
            and o.get("precio_fuente") in FUENTES_PRECIO_VALIDAS]
    elegidas = []

    while pool and len(elegidas) < maximo:
        def clave(o):
            nicho = o.get("nicho", "general")
            return (
                0 if nicho in NICHOS_EXPERIMENTO else 1,
                conteo.get(nicho, 0),
                0 if o.get("descuento_real") else 1,
            )
        mejor = min(pool, key=clave)
        elegidas.append(mejor)
        pool.remove(mejor)
        conteo[mejor.get("nicho", "general")] += 1
    return elegidas


def _porcentaje_descuento_num(oferta: dict) -> int:
    """Solo el descuento real verificado; nunca tachado/RSS."""
    if oferta.get("descuento_real") is not None:
        return int(round(float(oferta["descuento_real"])))
    return 0


def _publicaciones_recientes(ruta_log="reels_log.csv",
                             ruta_compartida="ofertas_publicadas.json"):
    """Historial bot+Milo para tope/separación. Fail-closed.

    Lee reels_log.csv (bot) + ofertas_publicadas.json (compartido bot/Milo).
    Si falta o está corrupto cualquiera, levanta OSError/ValueError y el
    llamador NO publica.
    """
    import csv as _csv
    from datetime import datetime as _dt, timezone as _tz
    filas = []
    with open(ruta_log, newline="", encoding="utf-8") as f:
        lector = _csv.DictReader(f)
        if not lector.fieldnames or "fecha_utc" not in lector.fieldnames:
            raise ValueError("reels_log.csv sin encabezado válido")
        for fila in lector:
            fecha = _dt.strptime((fila.get("fecha_utc") or "").strip(),
                                 "%Y-%m-%d %H:%M").replace(tzinfo=_tz.utc)
            filas.append({"fecha": fecha, "mlm_id": fila.get("mlm_id") or "",
                          "precio": _a_pesos(fila.get("precio"))})
    filas.extend(cargar_publicaciones_compartidas(ruta_compartida))
    return filas

def main(solo_comentarios: bool = False):
    if solo_comentarios:
        respuestas_ig = responder_comentarios_pendientes()
        respuestas_tt = 0
        try:
            from tiktok_comentarios import responder_comentarios_tiktok
            respuestas_tt = responder_comentarios_tiktok()
        except Exception as e:  # TikTok nunca debe romper Instagram
            print(f"[TIKTOK] Aviso: {e}")
        print(f"Revisión rápida terminada. Respuestas comentarios: "
              f"Instagram {respuestas_ig} | TikTok {respuestas_tt}")
        return

    # Puerta editorial: horario 09-21 MX, máx 4/día, separación 3h.
    try:
        historial_pub = _publicaciones_recientes()
    except Exception as e:
        print(f"Sin publicación: historial no verificable ({type(e).__name__}: {e}).")
        respuestas_ig = responder_comentarios_pendientes()
        print(f"Ejecución terminada. Respuestas comentarios: {respuestas_ig}")
        return
    puede, motivo_puerta = puede_publicar_ahora(historial_pub)
    if not puede:
        print(f"Sin publicación: {motivo_puerta}.")
        respuestas_ig = responder_comentarios_pendientes()
        print(f"Ejecución terminada. Respuestas comentarios: {respuestas_ig}")
        return

    publicados = cargar_publicados()
    ofertas = buscar_ofertas_filtradas(publicados)

    nuevas = []
    listados = 0
    groundings_usados = 0
    from collections import Counter as _Counter
    descartes = _Counter()

    for oferta in ofertas:
        if len(nuevas) >= MAX_POSTS_POR_EJECUCION:
            break
        if oferta["tier"] != 1:
            continue  # listados sin producto exacto no tienen referencia verificable

        guid, mlm_id = oferta["guid"], oferta["mlm_id"]
        if guid in publicados or (mlm_id and mlm_id in publicados):
            continue
        if oferta.get("tienda", "mercado_libre") == "mercado_libre":
            if not destino_publicable(oferta["url"], oferta["tier"]):
                continue
        elif not estado_publicable(oferta["tienda"], oferta.get("url_cruda") or "")[0]:
            continue
        if oferta["tier"] == 1 and not verificar_destino_vivo(oferta["url"]):
            guardar_publicado(guid)
            publicados.add(guid)
            continue

        oferta = blindar_datos_oferta(oferta)
        if oferta.get("descartar"):
            print(f"Descartada: {oferta['descartar']} -> {oferta['titulo']}")
            guardar_publicado(guid)
            publicados.add(guid)
            continue

        precio_num = _a_pesos(oferta.get("precio"))
        if not precio_num:
            descartes["sin_precio"] += 1; continue
        oferta["nicho"] = detectar_nicho_oferta(oferta.get("titulo") or "", oferta.get("url") or "")
        if oferta["nicho"] not in NICHOS_PERMITIDOS:
            descartes["nicho"] += 1; continue
        puede, motivo_rep = puede_publicar_ahora(
            historial_pub, mlm_id=mlm_id, precio_actual=precio_num)
        if not puede:
            print(f"Descartada ({motivo_rep}): {oferta['titulo']}")
            continue

        referencias = list(oferta.get("referencias_verificadas") or [])
        if mlm_id:
            hist = evaluar_historial_precio_ml(mlm_id, oferta.get("titulo") or "", precio_num)
            if hist.get("referencia_historial"):
                referencias.append({"precio": hist["referencia_historial"],
                                    "fuente": "historial 30 días"})
        # Si historial ya prueba >=50% real, no gastar grounding.
        _hist_ok = any(r["precio"] >= precio_num*2 for r in referencias)
        if not _hist_ok and groundings_usados < MAX_VALIDACIONES_GROUNDING:
            groundings_usados += 1
            verif = validar_oferta_con_grounding(oferta.get("titulo") or "", precio_num)
            if verif.get("es_oferta_real") is True and verif.get("precio_referencia_web"):
                referencias.append({"precio": verif["precio_referencia_web"],
                                    "fuente": verif.get("tienda") or "web"})
        oferta["referencias_verificadas"] = referencias

        evaluacion = evaluar_descuento_real(oferta)
        if not evaluacion["aprobado"]:
            # No se marca publicada: puede reintentarse si aparece referencia.
            descartes[evaluacion["motivo"].split(":")[0][:60]] += 1
            print(f"Descartada por filtro real ({evaluacion['motivo']}): {oferta['titulo']}")
            continue
        from datetime import datetime as _dt
        from filtro_real import TZ_MX as _TZ, fmt_pesos as _fmt
        oferta["descuento_real_verificado"] = True
        oferta["descuento_real"] = evaluacion["pct_real"]
        oferta["descuento"] = f"{evaluacion['pct_real']:.0f}% OFF"
        oferta["precio_anterior"] = _fmt(evaluacion["referencia"])
        oferta["precio_referencia_real"] = evaluacion["referencia"]
        oferta["ahorro_real"] = evaluacion["ahorro"]
        oferta["palabra_clave"] = palabra_clave_producto(oferta.get("titulo") or "")
        oferta["fecha_verificacion"] = _dt.now(_TZ).strftime("%d/%m/%Y %H:%M")

        nuevas.append(oferta)

    print(f"Resumen descartes: {dict(descartes)} groundings={groundings_usados}")
    publicadas_sesion = []
    for oferta in nuevas:
        ok_r, com_r, _ = calcular_rentabilidad(oferta.get("precio"), oferta.get("nicho"), _porcentaje_descuento_num(oferta))
        if not ok_r:
            print(f"Descartada por rentabilidad: {oferta.get('titulo')}")
            guardar_publicado(oferta["guid"])
            publicados.add(oferta["guid"])
            continue
        oferta["_comision_est"] = com_r

        if publicar_en_telegram(oferta):
            guardar_publicado(oferta["guid"])
            publicados.add(oferta["guid"])
            if oferta["mlm_id"]:
                guardar_publicado(oferta["mlm_id"])
                publicados.add(oferta["mlm_id"])
            publicadas_sesion.append(oferta)
            try:
                registro = registrar_publicacion_compartida(oferta, origen="bot")
                from datetime import datetime as _dt2
                historial_pub.append({
                    "fecha": _dt2.fromisoformat(registro["fecha_utc"].replace("Z", "+00:00")),
                    "mlm_id": registro["mlm_id"], "precio": registro["precio"]})
            except Exception as e:
                print(f"Aviso registrando oferta compartida: {type(e).__name__}: {e}")

            enviar_borrador_facebook(oferta, oferta.get("url"), com_r)

            pct_real = _porcentaje_descuento_num(oferta)
            if oferta["tier"] == 1 and pct_real >= 65:
                notificar_admin(
                    f"🔥 <b>Ganga verificada ({pct_real}% OFF)</b>\n"
                    f"{escapar_html(oferta['titulo'])}\n"
                    f"Precio: <b>{escapar_html(oferta.get('precio', ''))}</b>\n"
                    f"{oferta['url']}"
                )

            print(
                f"Publicado [Tier {oferta['tier']}/{oferta['origen']}/{oferta['nicho']}]: "
                f"{oferta['titulo']} ({oferta.get('precio', '')}) -> {oferta['url']}"
            )
            time.sleep(1)

    ig_enviados = 0
    for oferta in elegir_para_reel(publicadas_sesion, MAX_POSTS_IG_POR_EJECUCION):
        ok_r, com_r, _ = calcular_rentabilidad(oferta.get("precio"), oferta.get("nicho"), _porcentaje_descuento_num(oferta))
        if not ok_r:
            print(f"Descartada para reel por rentabilidad (antes de guion/video): {oferta.get('titulo')}")
            continue
        if publicar_reel_en_instagram(oferta):
            ig_enviados += 1
            oferta["_publico_reel"] = True
            enviar_borrador_facebook(oferta, oferta.get("url"), com_r)
            video_path = oferta.get("video_path") or "output.mp4"
            subir_youtube_short(video_path, oferta.get("titulo"), oferta.get("url"), oferta.get("nicho"))
        else:
            notificar_admin(
                "⚠️ <b>Fallo publicando Reel en Instagram</b>\n"
                f"Producto: {escapar_html((oferta.get('titulo') or '')[:100])}\n"
                "Revisa IG_ACCESS_TOKEN o logs de GitHub Actions."
            )

    for oferta in publicadas_sesion:
        registrar_publicacion_sheet(oferta, publico_reel=bool(oferta.get("_publico_reel")))

    respuestas_ig = responder_comentarios_pendientes()
    resumen_deseos = ejecutar_fase2_deseos(
        _extraer_datos_producto_ml,
        blindar_link_afiliado,
        mlm_desde_url,
    )

    print(
        f"Ejecución terminada. Telegram: {len(publicadas_sesion)} (Listados: {listados}) | "
        f"Instagram Reels: {ig_enviados} | Respuestas comentarios: {respuestas_ig} | "
        f"Deseos: +{resumen_deseos.get('comandos', 0)} / {resumen_deseos.get('notificados', 0)} alertas"
    )


def _extraer_datos_producto_ml(url: str) -> dict:
    """Extrae título, MLM_ID y precio actual de una URL de Mercado Libre MX para Fase 2."""
    url_limpia = desempaquetar_url(url) or url
    mlm_id = mlm_desde_url(url_limpia)
    oferta = enriquecer_oferta_con_ml(
        {
            "tier": 1,
            "url": url_limpia,
            "mlm_id": mlm_id,
            "titulo": "",
            "precio": "",
        }
    )
    return {
        "url": url_limpia,
        "mlm_id": mlm_id or oferta.get("mlm_id") or "",
        "titulo": oferta.get("titulo") or "",
        "precio_actual": _a_pesos(oferta.get("precio")),
    }


if __name__ == "__main__":
    main(solo_comentarios="--solo-comentarios" in sys.argv[1:])
