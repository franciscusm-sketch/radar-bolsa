"""De dónde salen los datos. Ninguna fuente pide clave, y ninguna es una API oficial con garantías."""
import re
import time
from datetime import date, timedelta

import pandas as pd
import requests

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130 Safari/537.36",
      "Accept": "application/json, text/plain, */*"}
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


def _num(x):
    try:
        return float(re.sub(r"[$,%\s]", "", str(x)))
    except ValueError:
        return float("nan")


def mercado(cfg) -> pd.DataFrame:
    """Búsqueda gorda: todas las acciones de EE. UU. en una sola petición, ya filtradas."""
    d = _json("https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=25&offset=0&download=true")
    filas = ((d or {}).get("data") or {}).get("rows")
    if not filas:
        raise RuntimeError("Nasdaq no ha devuelto la lista de acciones")
    t = pd.DataFrame(filas)
    total = len(t)
    t["precio"], t["cap"], t["vol"] = t["lastsale"].map(_num), t["marketCap"].map(_num), t["volume"].map(_num)
    t["dinero"] = t.precio * t.vol
    t["ticker"] = t.symbol.str.strip().str.replace("/", "-", regex=False)
    ok = ((t.precio >= cfg["precio_minimo"]) & (t.cap >= cfg["capitalizacion_minima"])
          & (t.dinero >= cfg["dinero_negociado_minimo"]) & ~t.name.astype(str).str.contains(NO_ACCION)
          & ~t.ticker.str.contains(r"\^"))
    t = t[ok].sort_values("dinero", ascending=False).drop_duplicates("ticker")
    print(f"Mercado: {total} valores, {len(t)} pasan el filtro grueso")
    t = t.rename(columns={"name": "nombre"})
    t["sector"] = t["sector"].fillna("") if "sector" in t else ""
    return t.set_index("ticker")[["nombre", "sector", "cap", "dinero"]]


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


def resultados(desde: date, dias=10):
    """Fechas próximas de presentación de resultados: {ticker: fecha}."""
    sale = {}
    for i in range(1, dias + 1):
        f = desde + timedelta(days=i)
        if f.weekday() > 4:
            continue
        d = _json(f"https://api.nasdaq.com/api/calendar/earnings?date={f}", intentos=2)
        for x in (((d or {}).get("data") or {}).get("rows")) or []:
            sale.setdefault(x["symbol"].replace("/", "-").replace(".", "-"), f.isoformat())
        time.sleep(.3)
    return sale
