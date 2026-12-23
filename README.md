# Radar de bolsa

Cada día de mercado, tras el cierre de Nueva York, busca acciones de EE. UU. con actividad inusual en volumen y en opciones call, guarda el resultado, publica una tabla y avisa por Telegram.

1. **Todo el mercado** (buscador de Yahoo Finance): se descartan las pequeñas y poco negociadas.
2. **Unas 1.500 acciones** (Yahoo Finance): volumen frente a lo normal y días de acumulación con el precio quieto.
3. **Hasta 300 acciones** (Yahoo Finance): opciones que vencen en los próximos 100 días.
4. **Notas**, base de datos en `data/`, página en `docs/` y mensaje.

## Cambiar cosas
Todo está en `config.json`:
- `telegram_modo`: `siempre` (cada día) o `solo_importante` (solo si hay algo nuevo por encima del umbral).
- `umbral_aviso`: calor mínimo para avisar.
- `lista_fija`: acciones cuyas opciones se miran siempre.

## Lanzarlo a mano
Pestaña **Actions**, **Radar diario**, **Run workflow**.

## Reutilizarlo
`radar/telegram.py` envía cualquier texto: `python -m radar.telegram "mensaje"`.

Datos gratuitos, sin garantía. No es una recomendación de inversión.
