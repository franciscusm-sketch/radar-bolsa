# Radar de bolsa

Cada día de mercado, tras el cierre de Nueva York, busca acciones de EE. UU. con actividad inusual en volumen y en opciones call, guarda el resultado, publica una tabla y avisa por Telegram.

1. **Todo el mercado** (buscador de Yahoo Finance): se descartan las pequeñas y poco negociadas.
2. **Unas 1.500 acciones** (Yahoo Finance): volumen frente a lo normal y días de acumulación con el precio quieto.
3. **Hasta 300 acciones** (Yahoo Finance): opciones que vencen en los próximos 100 días.
4. **Hasta 400 acciones con muchos cortos** (Yahoo Finance): posiciones cortas, que se refrescan cada 5 días.
5. **Chicharros** (menos de 300 millones): un año de precios y una nota propia, sacada de `estudios/chicharros.py`.
6. **Notas**, base de datos en `data/`, página en `docs/` y mensaje.

## Cambiar cosas
Todo está en `config.json`:
- `telegram_modo`: `siempre` (cada día) o `solo_importante` (solo si hay algo nuevo por encima del umbral).
- `estrategias`: cuáles están activas, cuáles avisan por Telegram y desde qué nota (`umbral`).
- `lista_fija`: acciones cuyas opciones se miran siempre.

Al guardar un cambio, la última sesión se recalcula sola con las opciones ya guardadas, sin mandar mensajes. También se puede preparar desde la página, en **Qué escanea**.

## Estrategias
Están en `radar/estrategias.py`. Para añadir una: escribe su función, apúntala en `ESTRATEGIAS` y ponla en `config.json`.

## Lanzarlo a mano
Pestaña **Actions**, **Radar diario**, **Run workflow**.

## Reutilizarlo
`radar/telegram.py` envía cualquier texto: `python -m radar.telegram "mensaje"`.

Datos gratuitos, sin garantía. No es una recomendación de inversión.
