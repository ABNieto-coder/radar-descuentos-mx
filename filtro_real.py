"""Filtro de descuento real + formato Milo para Radar de Descuentos MX.

Regla central: el precio tachado del vendedor (original_price) y el
porcentaje del título/RSS NUNCA son referencia. Sin precio habitual
verificable de una fuente independiente no se publica como descuento.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from zoneinfo import ZoneInfo

MATT_WORD = "charlysource"
TZ_MX = ZoneInfo("America/Mexico_City")
MAX_POSTS_DIA = 4
MIN_HORAS_ENTRE_POSTS = 3
HORA_INICIO, HORA_FIN = 9, 21
COOLDOWN_REPETIDO_DIAS = 14

_DOMINIOS = ("mercadolibre.com.mx", "meli.la")
_URL_EN_TEXTO = re.compile(r"https?://[^\s<>\"']+")
_PUNTUACION_FINAL = ".,;:!?)]}\u00bb"


def _dominio_ok(host):
    if not host:
        return False
    host = host.lower().rstrip(".")
    return any(host == d or host.endswith("." + d) for d in _DOMINIOS)


def blindar_link_afiliado(url, matt_word=MATT_WORD, matt_tool=None):
    """Única vía para armar el enlace de afiliado. Conserva matt_tool
    solo si ya viene en la URL o la configuración lo pasa explícito."""
    if not isinstance(url, str) or not url:
        return url
    try:
        partes = urlparse(url)
    except ValueError:
        return url
    if partes.scheme not in ("http", "https") or not _dominio_ok(partes.hostname):
        return url
    nuevos, word_puesto, tool_puesto = [], False, False
    for clave, valor in parse_qsl(partes.query, keep_blank_values=True):
        if clave == "matt_word":
            if not word_puesto:
                nuevos.append(("matt_word", matt_word)); word_puesto = True
            continue
        if clave == "matt_tool":
            if not tool_puesto:
                nuevos.append(("matt_tool", matt_tool if matt_tool is not None else valor))
                tool_puesto = True
            continue
        nuevos.append((clave, valor))
    if not word_puesto:
        nuevos.append(("matt_word", matt_word))
    if matt_tool is not None and not tool_puesto:
        nuevos.append(("matt_tool", matt_tool))
    return urlunparse(partes._replace(query=urlencode(nuevos)))


def blindar_links_en_texto(texto, matt_tool=None):
    if not isinstance(texto, str) or not texto:
        return texto
    def _rep(m):
        cruda, sufijo = m.group(0), ""
        while cruda and cruda[-1] in _PUNTUACION_FINAL:
            sufijo = cruda[-1] + sufijo; cruda = cruda[:-1]
        return blindar_link_afiliado(cruda, matt_tool=matt_tool) + sufijo
    return _URL_EN_TEXTO.sub(_rep, texto)


def a_pesos(valor) -> float:
    if isinstance(valor, (int, float)):
        return float(valor)
    limpio = re.sub(r"[^\d.]", "", str(valor or ""))
    try:
        return float(limpio) if limpio else 0.0
    except ValueError:
        return 0.0


def fmt_pesos(valor) -> str:
    v = a_pesos(valor)
    return f"${v:,.0f}" if v else ""


FUENTES_PRECIO_VALIDAS = {"api_ml", "ficha_estructurada"}
PCT_REAL_MIN, PCT_REAL_MAX = 50.0, 70.0
ARCHIVO_PUBLICACIONES_COMPARTIDAS = "ofertas_publicadas.json"


def umbral_para(precio_final: float):
    """Umbral editorial único: 50% real mínimo, sin excepción por rango."""
    return PCT_REAL_MIN, 0.0


def _referencias(oferta: dict):
    """Referencias habituales verificadas: lista de precios o dicts
    {precio, fuente}. Ignora precio_anterior/tachado a propósito."""
    refs = []
    for r in oferta.get("referencias_verificadas") or []:
        if isinstance(r, dict):
            p, fuente = a_pesos(r.get("precio")), str(r.get("fuente") or "verificada")
        else:
            p, fuente = a_pesos(r), "verificada"
        if p > 0:
            refs.append((p, fuente))
    directa = a_pesos(oferta.get("precio_referencia_real"))
    if directa > 0 and all(abs(directa - p) > 0.01 for p, _ in refs):
        refs.append((directa, str(oferta.get("fuente_referencia") or "verificada")))
    return refs


def evaluar_descuento_real(oferta: dict) -> dict:
    precio = a_pesos(oferta.get("precio_final") or oferta.get("precio"))
    envio = a_pesos(oferta.get("envio"))
    cupon = a_pesos(oferta.get("cupon_general"))
    final = precio + envio - cupon if precio else 0.0
    anunciado = a_pesos(str(oferta.get("descuento_anunciado") or "").replace("%", ""))
    base = {"aprobado": False, "motivo": "", "precio_final": final,
            "referencia": 0.0, "ahorro": 0.0, "pct_real": 0.0,
            "descuento_anunciado": anunciado, "excepcion_absoluta": False,
            "fuentes_referencia": []}
    if final <= 0:
        base["motivo"] = "sin precio final verificable"; return base
    if str(oferta.get("precio_fuente") or "") not in FUENTES_PRECIO_VALIDAS:
        base["motivo"] = "precio sin procedencia estructurada (RSS/título/cupón/LLM no cuentan)"
        return base
    if anunciado > 70:
        base["motivo"] = f"descuento anunciado {anunciado:.0f}% > 70%: revisión manual, no publicar"
        return base
    refs = _referencias(oferta)
    if not refs:
        base["motivo"] = "sin precio habitual verificable (el tachado no cuenta)"
        return base
    # Referencia conservadora: la más baja de las fuentes válidas.
    referencia, _ = min(refs, key=lambda x: x[0])
    base["referencia"] = referencia
    base["fuentes_referencia"] = [f for _, f in refs]
    if referencia <= final:
        base["motivo"] = "la referencia habitual no supera al precio final"
        return base
    ahorro = referencia - final
    pct = ahorro / referencia * 100
    base.update(ahorro=ahorro, pct_real=round(pct, 1))
    # Aritmética consistente: ahorro y pct deben cuadrar con antes/ahora.
    if abs((referencia - ahorro) - final) > 0.01 or not (0 < pct < 100):
        base["motivo"] = "aritmética antes/ahora inconsistente"; return base
    if pct > PCT_REAL_MAX:
        base["motivo"] = f"descuento real {pct:.1f}% > 70%: revisión manual, no publicar"
        return base
    if pct < PCT_REAL_MIN:
        base["motivo"] = f"descuento real {pct:.1f}% < 50%: rechazado, sin excepción"
        return base
    base["aprobado"] = True
    base["motivo"] = f"descuento real {pct:.1f}% dentro de 50-70% con referencia verificada"
    return base


def _a_mx(dt):
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(TZ_MX)


def puede_publicar_ahora(publicaciones, ahora=None, mlm_id="", precio_actual=0):
    """publicaciones: iterable de dicts {fecha: datetime, mlm_id, precio}
    o datetimes. Devuelve (bool, motivo)."""
    if publicaciones is None:
        return False, "historial de publicaciones no verificable: no publicar"
    ahora_mx = _a_mx(ahora or datetime.now(timezone.utc))
    if not (HORA_INICIO <= ahora_mx.hour < HORA_FIN or
            (ahora_mx.hour == HORA_FIN and ahora_mx.minute == 0)):
        return False, f"fuera de horario {HORA_INICIO}:00-{HORA_FIN}:00 America/Mexico_City"
    items = []
    for p in publicaciones or []:
        if isinstance(p, dict):
            fecha = p.get("fecha")
            if isinstance(fecha, str):
                try:
                    fecha = datetime.fromisoformat(fecha.replace("Z", "+00:00"))
                except ValueError:
                    return False, "historial de publicaciones corrupto: no publicar"
            if not isinstance(fecha, datetime):
                return False, "historial de publicaciones corrupto: no publicar"
            items.append((_a_mx(fecha), str(p.get("mlm_id") or "").upper(),
                          a_pesos(p.get("precio"))))
        elif isinstance(p, datetime):
            items.append((_a_mx(p), "", 0.0))
        else:
            return False, "historial de publicaciones corrupto: no publicar"
    hoy = [i for i in items if i[0].date() == ahora_mx.date()]
    if len(hoy) >= MAX_POSTS_DIA:
        return False, f"tope de {MAX_POSTS_DIA} ofertas/día alcanzado"
    if items:
        ultima = max(i[0] for i in items)
        if ahora_mx - ultima < timedelta(hours=MIN_HORAS_ENTRE_POSTS):
            return False, f"separación mínima de {MIN_HORAS_ENTRE_POSTS}h entre publicaciones"
    if mlm_id:
        for fecha, mid, precio_prev in items:
            if mid == mlm_id.upper() and ahora_mx - fecha < timedelta(days=COOLDOWN_REPETIDO_DIAS):
                baja_extra = (precio_prev > 0 and precio_actual > 0
                              and precio_actual <= precio_prev * 0.90)
                if not baja_extra:
                    return False, f"producto repetido en {COOLDOWN_REPETIDO_DIAS} días sin baja extra de 10%"
    return True, "ok"



def cargar_publicaciones_compartidas(ruta=ARCHIVO_PUBLICACIONES_COMPARTIDAS):
    """Estado compartido bot+Milo. Fail-closed: falta/corrupción = ValueError.

    Formato: {"version": 1, "publicaciones": [{"fecha_utc": ISO8601,
    "origen": "bot"|"milo", "mlm_id": str, "precio": number,
    "titulo": str, "url": str}]}
    Milo registra aquí cada oferta que publique (commit al repo) y el bot
    registra las suyas; GitHub Actions lo lee antes de publicar.
    """
    with open(ruta, encoding="utf-8") as f:
        datos = json.load(f)
    if not isinstance(datos, dict) or datos.get("version") != 1:
        raise ValueError("ofertas_publicadas.json: versión/esquema inválido")
    pubs = datos.get("publicaciones")
    if not isinstance(pubs, list):
        raise ValueError("ofertas_publicadas.json: publicaciones no es lista")
    salida = []
    for pub in pubs:
        if not isinstance(pub, dict) or pub.get("origen") not in ("bot", "milo"):
            raise ValueError("ofertas_publicadas.json: entrada inválida")
        fecha = datetime.fromisoformat(str(pub.get("fecha_utc") or "").replace("Z", "+00:00"))
        if fecha.tzinfo is None:
            raise ValueError("ofertas_publicadas.json: fecha sin zona horaria")
        salida.append({"fecha": fecha, "mlm_id": str(pub.get("mlm_id") or ""),
                       "precio": a_pesos(pub.get("precio"))})
    return salida


def registrar_publicacion_compartida(oferta, origen="bot", ahora=None,
                                     ruta=ARCHIVO_PUBLICACIONES_COMPARTIDAS):
    """Agrega una oferta publicada al estado compartido (valida antes)."""
    if origen not in ("bot", "milo"):
        raise ValueError("origen debe ser bot o milo")
    cargar_publicaciones_compartidas(ruta)  # fail-closed si está corrupto
    with open(ruta, encoding="utf-8") as f:
        datos = json.load(f)
    fecha = ahora or datetime.now(timezone.utc)
    if fecha.tzinfo is None:
        fecha = fecha.replace(tzinfo=timezone.utc)
    datos["publicaciones"].append({
        "fecha_utc": fecha.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "origen": origen,
        "mlm_id": str(oferta.get("mlm_id") or ""),
        "precio": a_pesos(oferta.get("precio")),
        "titulo": str(oferta.get("titulo") or "")[:180],
        "url": str(oferta.get("url") or ""),
    })
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, ruta)
    return datos["publicaciones"][-1]


_STOP = {"de", "la", "el", "los", "las", "para", "con", "sin", "y", "en",
         "oferta", "mercado", "libre", "nuevo", "nueva", "original"}


def palabra_clave_producto(titulo: str) -> str:
    limpio = unicodedata.normalize("NFKD", titulo or "").encode("ascii", "ignore").decode()
    for token in re.findall(r"[A-Za-z][A-Za-z0-9]{1,14}", limpio):
        if token.lower() not in _STOP:
            return token.upper()
    return "LINK"


def construir_caption_milo(oferta: dict, evaluacion: dict, ahora=None,
                           hashtags=None, matt_tool=None) -> str:
    ahora_mx = _a_mx(ahora or datetime.now(timezone.utc))
    titulo = re.sub(r"\s+", " ", str(oferta.get("titulo") or "")).strip()
    palabra = oferta.get("palabra_clave") or palabra_clave_producto(titulo)
    final, ref = evaluacion["precio_final"], evaluacion["referencia"]
    ahorro, pct = evaluacion["ahorro"], evaluacion["pct_real"]
    primera = f"¡{palabra} A {fmt_pesos(final)}! {titulo}"[:125].rstrip()
    lineas = [primera,
              f"Antes {fmt_pesos(ref)} | Ahora {fmt_pesos(final)} | "
              f"Ahorras {fmt_pesos(ahorro)} (-{pct:.0f}% real)"]
    condiciones = str(oferta.get("condiciones") or "").strip()
    if condiciones:
        lineas.append(condiciones)
    lineas.append(f"Precio verificado el {ahora_mx:%d/%m/%Y} a las {ahora_mx:%H:%M} "
                  "(hora del centro de México). Puede cambiar o agotarse.")
    lineas.append(f"Comenta {palabra} y te mando el link")
    url = blindar_link_afiliado(oferta.get("url") or "", matt_tool=matt_tool)
    if url and url != (oferta.get("url") or "") or "matt_word=" in url:
        lineas.append(url)
    lineas.append("Más ofertas verificadas en Telegram: https://t.me/RadarDescuentosMX247")
    lineas.append("Enlace de afiliado: puedo recibir una comisión sin costo extra para ti.")
    tags = hashtags or ["#OfertasMexico", "#MercadoLibre", "#RadarDeDescuentosMX"]
    lineas.append(" ".join(tags[:6]))
    return "\n".join(lineas)[:2200]
