"""De dónde salen los datos. Ninguna fuente pide clave, y ninguna es una API oficial con garantías."""
import re
import time
from datetime import date

import pandas as pd
import requests

UA = {"User-Agent": "radar-bolsa/1.0 (uso personal)", "Accept": "application/json"}
NO_ACCION = re.compile(r"warrant|\bunits?\b|preferred|\brights?\b|notes due|depositary shares each|%", re.I)


def _json(url, intentos=3, **kw):
    for i in range(intentos):
        try:
            r = requests.get(url, headers=UA, timeout=30, **kw)
            if r.status_code in (403, 404):
                return None
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            print(f"  reintento {i + 1}: {url.split('?')[0]} -> {type(e).__name__}")
            time.sleep(3 * (i + 1))
    return None


def mercado(cfg) -> pd.DataFrame:
    """Búsqueda gorda: el buscador de Yahoo filtra todo el mercado de EE. UU. de 250 en 250."""
    import yfinance as yf
    from yfinance import EquityQuery as Q
    q = Q("and", [Q("eq", ["region", "us"]), Q("is-in", ["exchange", "NMS", "NYQ", "ASE", "NGM", "NCM"]),
                  Q("gt", ["intradayprice", cfg["precio_minimo"]]),
                  Q("gt", ["intradaymarketcap", cfg["capitalizacion_minima"]]),
                  Q("gt", ["avgdailyvol3m", 100000])])
    filas, total = [], None
    while total is None or len(filas) < total:
        for i in range(4):
            try:
                d = yf.screen(q, offset=len(filas), size=250, sortField="intradaymarketcap", sortAsc=False)
                break
            except Exception as e:  # yfinance lanza errores muy variados
                print("  buscador de Yahoo:", type(e).__name__, str(e)[:120])
                time.sleep(20 * (i + 1))
        else:
            break
        nuevas = d.get("quotes") or []
        total = d.get("total") or 0
        filas += nuevas
        if not nuevas:
            break
        time.sleep(1)
    if len(filas) < 300:
        raise RuntimeError(f"El buscador de Yahoo solo ha devuelto {len(filas)} acciones")
    t = pd.DataFrame(filas).drop_duplicates("symbol").set_index("symbol")
    t = t.reindex(columns=["longName", "shortName", "quoteType", "marketCap", "regularMarketPrice",
                           "averageDailyVolume3Month", "regularMarketDayHigh", "regularMarketDayLow",
                           "regularMarketVolume", "regularMarketTime", "earningsTimestampStart", "earningsTimestamp"])
    t["nombre"] = t.longName.fillna(t.shortName).fillna("").astype(str)
    t["dinero"] = t.regularMarketPrice * t.averageDailyVolume3Month
    f = pd.to_numeric(t.earningsTimestampStart.fillna(t.earningsTimestamp), errors="coerce")
    t["resultados"] = pd.to_datetime(f, unit="s", utc=True).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    # Última sesión según la cotización, para completar el histórico si va con retraso.
    t["q_fecha"] = pd.to_datetime(pd.to_numeric(t.regularMarketTime, errors="coerce"), unit="s", utc=True
                                  ).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    t = t.rename(columns={"regularMarketPrice": "q_Close", "regularMarketDayHigh": "q_High",
                          "regularMarketDayLow": "q_Low", "regularMarketVolume": "q_Volume"})
    t["sector"], t["cap"] = "", t.marketCap
    ok = (t.quoteType == "EQUITY") & (t.dinero >= cfg["dinero_negociado_minimo"]) & ~t.nombre.str.contains(NO_ACCION)
    print(f"Mercado: Yahoo dice {total}, recibidas {len(filas)}, pasan el filtro grueso {ok.sum()}")
    return t[ok].sort_values("dinero", ascending=False)[[
        "nombre", "sector", "cap", "dinero", "resultados", "q_fecha", "q_Close", "q_High", "q_Low", "q_Volume"]]


def precios(tickers, lote=100):
    """Seis meses de cierres, máximos, mínimos y volumen (Yahoo Finance)."""
    import yfinance as yf
    trozos, pendientes = [], list(dict.fromkeys(tickers))
    for vuelta in range(3):
        fallan = []
        for i in range(0, len(pendientes), lote):
            grupo = pendientes[i:i + lote]
            try:
                d = yf.download(grupo, period="6mo", auto_adjust=True, progress=False,
                                threads=4, group_by="column", multi_level_index=True)
            except Exception as e:  # yfinance lanza errores muy variados
                print("  Yahoo:", type(e).__name__)
                d = pd.DataFrame()
            buenos = []
            if len(d):
                c = d["Close"].dropna(axis=1, how="all")
                buenos = list(c.columns)
                trozos.append(d.loc[:, d.columns.get_level_values(1).isin(buenos)])
            fallan += [x for x in grupo if x not in buenos]
            time.sleep(1.5)
        print(f"Yahoo, vuelta {vuelta + 1}: faltan {len(fallan)} de {len(pendientes)}")
        if len(fallan) <= max(5, len(tickers) * .03):
            break
        pendientes = fallan
        time.sleep(45)
    if not trozos:
        raise RuntimeError("Yahoo no ha devuelto precios")
    d = pd.concat(trozos, axis=1).sort_index()
    return {k: d[k] for k in ("Close", "High", "Low", "Volume")}


OCC = re.compile(r"^(.+?)(\d{6})([CP])(\d{8})$")


def leer_cadena(d, hoy: date):
    """Resume la cadena de opciones de Cboe (con retraso) en unos pocos números."""
    d = (d or {}).get("data") or {}
    filas = []
    for o in d.get("options") or []:
        m = OCC.match(o.get("option", ""))
        if not m:
            continue
        f = m[2]
        vence = date(2000 + int(f[:2]), int(f[2:4]), int(f[4:]))
        filas.append((m[3], int(m[4]) / 1000, (vence - hoy).days, vence, o.get("volume") or 0,
                      o.get("open_interest") or 0, ((o.get("bid") or 0) + (o.get("ask") or 0)) / 2))
    if not filas:
        return None
    o = pd.DataFrame(filas, columns=["tipo", "strike", "dias", "vence", "vol", "oi", "precio"])
    o = o[o.dias >= 0]
    c, p = o[o.tipo == "C"], o[o.tipo == "P"]
    spot = d.get("close") or d.get("current_price") or 0
    fuera = c[(c.strike > spot * 1.02) & (c.dias <= 90)]
    r = {"call_vol": c.vol.sum(), "put_vol": p.vol.sum(), "call_oi": c.oi.sum(), "put_oi": p.oi.sum(),
         "otm_pct": fuera.vol.sum() / c.vol.sum() if c.vol.sum() else 0,
         "iv30": d.get("iv30"), "ultima_op": str(d.get("last_trade_time") or "")[:10], "contrato": ""}
    # Contrato más llamativo: más volumen hoy que posiciones abiertas había.
    raro = c[(c.vol >= 300) & (c.vol > c.oi) & (c.dias >= 3)]
    if len(raro):
        x = raro.loc[raro.vol.idxmax()]
        r["contrato"] = f"{x.strike:g}C {x.vence:%d/%m/%y}: {int(x.vol):,} vs {int(x.oi):,}".replace(",", ".")
    return r


def opciones(ticker, hoy):
    d = _json(f"https://cdn.cboe.com/api/global/delayed_quotes/options/{ticker.replace('-', '.')}.json", intentos=2)
    return leer_cadena(d, hoy)
