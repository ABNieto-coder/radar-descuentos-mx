# Registro compartido de ofertas publicadas

`ofertas_publicadas.json` es la fuente compartida bot + Milo para la
separación de 3 h y el tope de 4 ofertas/día (America/Mexico_City).

- El bot registra automáticamente cada oferta que publica (`origen: "bot"`)
  y GitHub Actions sube el archivo actualizado.
- Milo registra cada oferta que publique agregando una entrada
  `origen: "milo"` con `fecha_utc` ISO8601 con zona, `mlm_id`, `precio`,
  `titulo` y `url` con `matt_word=charlysource`, y haciendo commit a `main`.
- Si el archivo falta o está corrupto, el bot NO publica (fail-closed).
