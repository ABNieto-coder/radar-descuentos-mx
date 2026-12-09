# TikTok API for Business — respuestas automáticas a comentarios

El bot responde comentarios de TikTok con la Accounts API oficial. Milo sigue
auditando comentarios cada 30 minutos por si alguno requiere más información;
el bot contesta luego luego lo estándar (palabra clave/link, BORRAR/TARDE).

## Setup (una vez, lo hace Abel)

1. Crear cuenta/app de desarrollador en TikTok API for Business
   (business-api.tiktok.com). Desde el 2026-03-20 TikTok exige completar el
   *Accounts API Access Application Form* antes de crear una app nueva con
   permisos de TikTok Accounts.
2. En la app pedir permisos TikTok Accounts: **Get Account Media**
   (`video.list`), **Get Business Comment** (`comment.list`) y
   **Manage Account Comment** (`comment.list.manage`).
3. Autorizar la cuenta **@radardescuentosmx** (iniciando sesión con
   **abelsnietow@gmail.com**, nunca charlysource) con la *TikTok account
   holder authorization URL* de la app.
4. Intercambiar el `auth_code` (válido 10 min) en
   `POST /open_api/v1.3/tt_user/oauth2/token/` y guardar de la respuesta:
   `access_token` (dura 1 día), `refresh_token` (1 año) y `open_id`
   (= `business_id`).
5. Guardar en GitHub → Settings → Secrets and variables → Actions:
   - `TIKTOK_BUSINESS_ID` = open_id
   - `TIKTOK_REFRESH_TOKEN`
   - `TIKTOK_CLIENT_ID` (App ID) y `TIKTOK_CLIENT_SECRET`
   - `TIKTOK_ACCESS_TOKEN` (opcional; si hay refresh, el bot renueva solo)

Nunca pegar estos valores en el código ni en el chat.

## Mapeo video → oferta (link real)

Para responder con el link real blindado, el video debe mapearse de forma
segura en `tiktok_ofertas.json`:

```json
{"7717055122014047509": {"url": "https://www.mercadolibre.com.mx/.../p/MLM...",
                          "palabra_clave": "JBL"}}
```

También sirve si la descripción del video ya trae la URL de Mercado Libre.
Sin mapeo seguro el bot dirige a Instagram @radardedescuentos247 o Telegram
RadarDescuentosMX247; nunca inventa un link.

## Flujo

Workflow `comentarios.yml` → `python bot.py --solo-comentarios` responde
Instagram y luego TikTok (`tiktok_comentarios.py`). Dedup persistente en
`tiktok_comentarios_respondidos.txt`, commiteado por el workflow.
