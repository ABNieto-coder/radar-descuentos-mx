"""Respuestas automáticas a comentarios de TikTok vía TikTok API for Business
(Accounts API). Solo variables de entorno/secretos; sin credenciales en código.

Endpoints oficiales (v1.3, business-api.tiktok.com):
- GET  /business/video/list/          (scope video.list)
- GET  /business/comment/list/        (scope comment.list)
- POST /business/comment/reply/create/ (scope comment.list.manage)
- POST /tt_user/oauth2/refresh_token/ (access_token dura 1 día; refresh 1 año)

Reglas:
- Palabra clave / pide link -> link real de la oferta blindado con
  blindar_link_afiliado() SOLO si el video se mapea de forma segura a la
  oferta (tiktok_ofertas.json o URL de Mercado Libre en la descripción del
  video). Sin mapeo seguro: dirigir a Instagram/Telegram, nunca inventar link.
- BORRAR / TARDE -> respuesta breve.
- Ignora spam, comentarios propios (owner) y ocultos.
- Dedup persistente en tiktok_comentarios_respondidos.txt (lo commitea el
  workflow de comentarios, igual que comentarios_respondidos.txt de Instagram).
"""
import json
import os
import re
import unicodedata

import requests

from filtro_real import blindar_link_afiliado

BASE_URL = "https://business-api.tiktok.com/open_api/v1.3"
ARCHIVO_DEDUP = "tiktok_comentarios_respondidos.txt"
ARCHIVO_MAPEO = "tiktok_ofertas.json"
CUENTA_PROPIA = {"radardescuentosmx", "radardescuentosmx247"}
RESPUESTA_SIN_MAPEO = (
    "¡Hola! El link de la oferta está en Instagram @radardedescuentos247 "
    "y en Telegram RadarDescuentosMX247. Ahí lo compartimos para que no se pierda. 🙌"
)
RESPUESTAS_BINARIAS = {
    "borrar": "¡Gracias por comentar! 🙌",
    "tarde": "¡Gracias por comentar! 🙌",
}
_PATRON_LINK = re.compile(
    r"\b(link|enlace|url|comprar|compra|precio|donde|dónde|quiero|manda|pasa)\b", re.I)
_PATRON_SPAM = re.compile(
    r"(https?://|www\.|t\.me/|wa\.me|gana dinero|cripto|crypto|inversi[oó]n|"
    r"seguidores gratis|follow4follow|casino|apuestas)", re.I)
_PATRON_URL_ML = re.compile(
    r"https?://[^\s\"'<>]*(?:mercadolibre\.com\.mx|meli\.la)[^\s\"'<>]*", re.I)


def _normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]+", " ", texto.lower()).strip()


class TikTokBusinessClient:
    """Cliente mínimo e inyectable (session con get/post) para pruebas offline."""

    def __init__(self, access_token, business_id, session=None, base_url=BASE_URL):
        self.access_token = access_token
        self.business_id = business_id
        self.session = session or requests.Session()
        self.base_url = base_url.rstrip("/")

    def _headers(self):
        return {"Access-Token": self.access_token, "Content-Type": "application/json"}

    @staticmethod
    def _datos(respuesta):
        try:
            cuerpo = respuesta.json()
        except Exception:
            raise RuntimeError(f"TikTok API: respuesta no JSON (HTTP {respuesta.status_code})")
        if respuesta.status_code >= 400 or cuerpo.get("code") not in (0, None):
            # Nunca incluir el token en el error.
            raise RuntimeError(
                f"TikTok API error code={cuerpo.get('code')} "
                f"message={cuerpo.get('message')} HTTP={respuesta.status_code}")
        return cuerpo.get("data") or {}

    def listar_videos(self, max_videos=20):
        videos, cursor = [], 0
        while len(videos) < max_videos:
            params = {
                "business_id": self.business_id,
                "fields": json.dumps(["item_id", "caption", "create_time"]),
                "max_count": min(20, max_videos - len(videos)),
                "cursor": cursor,
            }
            data = self._datos(self.session.get(
                f"{self.base_url}/business/video/list/",
                headers=self._headers(), params=params, timeout=30))
            videos.extend(data.get("videos") or data.get("posts") or [])
            if not data.get("has_more"):
                break
            cursor = data.get("cursor", cursor)
        return videos[:max_videos]

    def listar_comentarios(self, video_id, max_comentarios=30):
        comentarios, cursor = [], 0
        while len(comentarios) < max_comentarios:
            params = {
                "business_id": self.business_id,
                "video_id": str(video_id),
                "status": "PUBLIC",
                "sort_field": "create_time",
                "sort_order": "desc",
                "max_count": min(30, max_comentarios - len(comentarios)),
                "cursor": cursor,
            }
            data = self._datos(self.session.get(
                f"{self.base_url}/business/comment/list/",
                headers=self._headers(), params=params, timeout=30))
            comentarios.extend(data.get("comments") or [])
            if not data.get("has_more"):
                break
            cursor = data.get("cursor", cursor)
        return comentarios[:max_comentarios]

    def responder_comentario(self, video_id, comment_id, texto):
        data = self._datos(self.session.post(
            f"{self.base_url}/business/comment/reply/create/",
            headers=self._headers(),
            json={"business_id": self.business_id, "video_id": str(video_id),
                  "comment_id": str(comment_id), "text": texto[:1200]},
            timeout=30))
        return data


def renovar_access_token(env, session=None):
    """Renueva con refresh_token (1 año) si están client_id/secret/refresh.
    Devuelve (access_token, business_id) o (None, business_id)."""
    business_id = env.get("TIKTOK_BUSINESS_ID") or ""
    client_id = env.get("TIKTOK_CLIENT_ID") or env.get("TIKTOK_APP_ID") or ""
    client_secret = env.get("TIKTOK_CLIENT_SECRET") or env.get("TIKTOK_APP_SECRET") or ""
    refresh = env.get("TIKTOK_REFRESH_TOKEN") or ""
    if client_id and client_secret and refresh:
        sesion = session or requests.Session()
        respuesta = sesion.post(
            f"{BASE_URL}/tt_user/oauth2/refresh_token/",
            headers={"Content-Type": "application/json"},
            json={"client_id": client_id, "client_secret": client_secret,
                  "grant_type": "refresh_token", "refresh_token": refresh},
            timeout=30)
        data = TikTokBusinessClient._datos(respuesta)
        if data.get("access_token"):
            # open_id de la respuesta = business_id si no vino en secretos.
            return data["access_token"], business_id or data.get("open_id") or ""
    return env.get("TIKTOK_ACCESS_TOKEN") or None, business_id


def cargar_mapeo(ruta=ARCHIVO_MAPEO):
    """video_id -> {url, titulo, palabra_clave}. Archivo versionado, sin secretos."""
    try:
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
        return datos if isinstance(datos, dict) else {}
    except (OSError, ValueError):
        return {}


def url_oferta_segura(video, mapeo):
    """URL real solo con mapeo seguro: tiktok_ofertas.json o URL ML en caption."""
    entrada = (mapeo or {}).get(str(video.get("item_id") or video.get("video_id") or ""))
    if isinstance(entrada, dict) and entrada.get("url"):
        return entrada["url"]
    if isinstance(entrada, str) and entrada:
        return entrada
    m = _PATRON_URL_ML.search(video.get("caption") or "")
    return m.group(0).rstrip(".,)") if m else None


def respuesta_para_comentario(comentario, video=None, mapeo=None):
    """Texto de respuesta o None si no se debe responder."""
    if comentario.get("owner"):
        return None
    if (comentario.get("username") or "").lower().lstrip("@") in CUENTA_PROPIA:
        return None
    if (comentario.get("status") or "PUBLIC").upper() != "PUBLIC":
        return None
    texto = comentario.get("text") or ""
    if _PATRON_SPAM.search(texto):
        return None
    normalizado = _normalizar(texto)
    if normalizado in RESPUESTAS_BINARIAS:
        return RESPUESTAS_BINARIAS[normalizado]
    entrada = (mapeo or {}).get(str((video or {}).get("item_id") or "")) or {}
    palabra = _normalizar(entrada.get("palabra_clave") or "") if isinstance(entrada, dict) else ""
    pide_link = bool(_PATRON_LINK.search(texto)) or (palabra and normalizado == palabra)
    # Comentario de una sola palabra en video de oferta = palabra clave del CTA.
    if not pide_link and len(normalizado.split()) == 1 and len(normalizado) >= 2:
        pide_link = True
    if not pide_link:
        return None
    url = url_oferta_segura(video or {}, mapeo)
    if url:
        return (f"¡Hola! Aquí está el link de la oferta: {blindar_link_afiliado(url)} "
                "(enlace de afiliado) 🙌")
    return RESPUESTA_SIN_MAPEO


def _cargar_dedup(ruta):
    try:
        with open(ruta, encoding="utf-8") as f:
            return {linea.strip() for linea in f if linea.strip()}
    except OSError:
        return set()


def _guardar_dedup(ruta, ids):
    with open(ruta, "w", encoding="utf-8") as f:
        for cid in sorted(ids):
            f.write(f"{cid}\n")


def responder_comentarios_tiktok(cliente=None, env=None, ruta_dedup=ARCHIVO_DEDUP,
                                 ruta_mapeo=ARCHIVO_MAPEO, max_videos=20):
    """Revisa videos recientes y responde. Sin secretos: no hace nada (0)."""
    env = os.environ if env is None else env
    if cliente is None:
        access_token, business_id = renovar_access_token(env)
        if not access_token or not business_id:
            print("[TIKTOK] Sin TIKTOK_ACCESS_TOKEN/TIKTOK_BUSINESS_ID; se omite.")
            return 0
        cliente = TikTokBusinessClient(access_token, business_id)
    mapeo = cargar_mapeo(ruta_mapeo)
    respondidos = _cargar_dedup(ruta_dedup)
    enviados = 0
    for video in cliente.listar_videos(max_videos=max_videos):
        video_id = str(video.get("item_id") or video.get("video_id") or "")
        if not video_id:
            continue
        for comentario in cliente.listar_comentarios(video_id):
            cid = str(comentario.get("comment_id") or "")
            if not cid or cid in respondidos or comentario.get("parent_comment_id"):
                continue
            texto = respuesta_para_comentario(comentario, video, mapeo)
            if not texto:
                continue
            cliente.responder_comentario(video_id, cid, texto)
            respondidos.add(cid)
            enviados += 1
            _guardar_dedup(ruta_dedup, respondidos)  # persistir tras cada envío
    print(f"[TIKTOK] Respuestas enviadas: {enviados}")
    return enviados


if __name__ == "__main__":
    responder_comentarios_tiktok()
