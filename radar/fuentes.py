"""De dónde salen los datos. Ninguna fuente pide clave, y ninguna es una API oficial con garantías."""
import re
import time
from datetime import date

import pandas as pd

NO_ACCION = re.compile(r"warrant|\bunits?\b|preferred|\brights?\b|notes due|depositary shares each|%", re.I)


def _buscar(condiciones, minimo):
    """Recorre el buscador de Yahoo de 250 en 250. Devuelve la tabla y el total que dice tener."""
    import yfinance as yf
    from yfinance import EquityQuery as Q
    q = Q("and", [Q("eq", ["region", "us"]), Q("is-in", ["exchange", "NMS", "NYQ", "ASE", "NGM", "NCM"])]
          + [Q(op, [campo, valor]) for op, campo, valor in condiciones])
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
    if len(filas) < minimo:
        raise RuntimeError(f"El buscador de Yahoo solo ha devuelto {len(filas)} acciones")
    t = pd.DataFrame(filas).drop_duplicates("symbol").set_index("symbol")
    t = t.reindex(columns=["longName", "shortName", "quoteType", "marketCap", "regularMarketPrice", "sharesOutstanding",
                           "averageDailyVolume3Month", "regularMarketDayHigh", "regularMarketDayLow",
                           "regularMarketVolume", "regularMarketTime", "earningsTimestampStart", "earningsTimestamp"])
    t["nombre"] = t.longName.fillna(t.shortName).fillna("").astype(str)
    t["dinero"] = t.regularMarketPrice * t.averageDailyVolume3Month
    f = pd.to_numeric(t.earningsTimestampStart.fillna(t.earningsTimestamp), errors="coerce")
    t["resultados"] = pd.to_datetime(f, unit="s", utc=True).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    # Última sesión según la cotización, para completar el histórico si va con retraso.
    t["q_fecha"] = pd.to_datetime(pd.to_numeric(t.regularMarketTime, errors="coerce"), unit="s", utc=True
                                  ).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    t = t.rename(columns={"regularMarketPrice": "q_Close", "regularMarketDayHigh": "q_High", "regularMarketDayLow": "q_Low",
                          "regularMarketVolume": "q_Volume", "sharesOutstanding": "acciones"})
    t["sector"], t["cap"] = "", t.marketCap
    t = t[(t.quoteType == "EQUITY") & ~t.nombre.str.contains(NO_ACCION)]
    return t[["nombre", "sector", "cap", "acciones", "dinero", "resultados",
              "q_fecha", "q_Close", "q_High", "q_Low", "q_Volume"]], total


def mercado(cfg) -> pd.DataFrame:
    """Búsqueda gorda: las acciones de EE. UU. que pasan los mínimos de precio, tamaño y dinero negociado."""
    t, total = _buscar([("gt", "intradayprice", cfg["precio_minimo"]),
                        ("gt", "intradaymarketcap", cfg["capitalizacion_minima"]), ("gt", "avgdailyvol3m", 100000)], 300)
    t = t[t.dinero >= cfg["dinero_negociado_minimo"]].sort_values("dinero", ascending=False)
    print(f"Mercado: Yahoo dice {total}, pasan el filtro grueso {len(t)}")
    t.attrs["total"] = total
    return t


def pequenas(cfg) -> pd.DataFrame:
    """Chicharros: todas las empresas por debajo de un tamaño, desde 10 centavos."""
    t, total = _buscar([("gt", "intradayprice", .1), ("lt", "intradaymarketcap", cfg["chicharros_cap_maxima"])], 300)
    print(f"Chicharros: Yahoo dice {total}, quedan {len(t)}")
    return t


def muy_cortas(cfg):
    """Acciones con al menos un 8 % del capital en circulación vendido en corto, según el buscador de Yahoo."""
    import yfinance as yf
    from yfinance import EquityQuery as Q
    for minimo in (8, .08):          # por si Yahoo lo expresa en % o en tanto por uno
        q = Q("and", [Q("eq", ["region", "us"]), Q("is-in", ["exchange", "NMS", "NYQ", "ASE", "NGM", "NCM"]),
                      Q("gt", ["intradayprice", cfg["precio_minimo"]]),
                      Q("gt", ["intradaymarketcap", cfg["capitalizacion_minima"]]),
                      Q("gt", ["short_percentage_of_float.value", minimo])])
        t, total = [], None
        while total is None or len(t) < total:
            try:
                d = yf.screen(q, offset=len(t), size=250, sortField="short_percentage_of_float.value", sortAsc=False)
            except Exception as e:  # yfinance lanza errores muy variados
                print("  buscador de cortos:", type(e).__name__, str(e)[:120])
                break
            nuevas = d.get("quotes") or []
            total = d.get("total") or 0
            t += [x["symbol"] for x in nuevas]
            if not nuevas:
                break
            time.sleep(1)
        print(f"Buscador de cortos (> {minimo}): {len(t)} acciones")
        if t:
            return t
    return []


def cortos(ticker):
    """Posiciones cortas de una acción. Las bolsas las publican dos veces al mes y con unos días de retraso."""
    import yfinance as yf
    for intento in range(2):
        try:
            i = yf.Ticker(ticker).info
            f = i.get("dateShortInterest")
            return {"corto_pct": i.get("shortPercentOfFloat"), "corto_dias": i.get("shortRatio"),
                    "corto_acc": i.get("sharesShort"), "corto_antes": i.get("sharesShortPriorMonth"),
                    "corto_fecha": pd.Timestamp(f, unit="s").strftime("%Y-%m-%d") if f else ""}
        except Exception as e:  # yfinance lanza errores muy variados
            nombre = type(e).__name__
            if intento or "RateLimit" not in nombre:
                return nombre
            time.sleep(60)


def precios(tickers, lote=100, periodo="6mo", splits=False):
    """Cierres, máximos, mínimos y volumen (Yahoo Finance) y, si se pide, también los splits."""
    import yfinance as yf
    trozos, pendientes = [], list(dict.fromkeys(tickers))
    for vuelta in range(3):
        fallan = []
        for i in range(0, len(pendientes), lote):
            grupo = pendientes[i:i + lote]
            try:
                d = yf.download(grupo, period=periodo, auto_adjust=True, actions=splits, progress=False,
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
    return {k: d[k] for k in ("Close", "High", "Low", "Volume") + (("Stock Splits",) if splits else ())}


def por_horas(tickers, lote=100):
    """Últimos cinco días reconstruidos desde datos de 60 minutos, para tapar huecos del histórico diario.

    El volumen por horas no incluye las subastas, así que sale más bajo que el diario: hay que escalarlo.
    """
    import yfinance as yf
    trozos, tickers = [], list(dict.fromkeys(tickers))
    for i in range(0, len(tickers), lote):
        try:
            d = yf.download(tickers[i:i + lote], period="5d", interval="60m", auto_adjust=True, progress=False,
                            threads=4, group_by="column", multi_level_index=True)
        except Exception as e:  # yfinance lanza errores muy variados
            print("  Yahoo por horas:", type(e).__name__)
            continue
        if len(d):
            trozos.append(d.loc[:, d.columns.get_level_values(1).isin(d["Close"].dropna(axis=1, how="all").columns)])
        time.sleep(1)
    if not trozos:
        return None
    d = pd.concat(trozos, axis=1).sort_index()
    dia = pd.DatetimeIndex(d.index.tz_convert("America/New_York").date)
    como = {"Close": "last", "High": "max", "Low": "min", "Volume": "sum"}
    return {k: d[k].groupby(dia).agg(v) for k, v in como.items()}


def _elegir(vencimientos, hoy, dias=100, tope=6):
    """Vencimientos a mirar: los próximos 100 días; si hay muchos, los 3 primeros y los mensuales."""
    v = [x for x in vencimientos if 0 <= (date.fromisoformat(x) - hoy).days <= dias]
    if len(v) <= tope:
        return v
    mens = [x for x in v[3:] if 15 <= date.fromisoformat(x).day <= 21 and date.fromisoformat(x).weekday() >= 3]
    return sorted(set(v[:3] + mens[:tope - 3]))


def resumir(c, p, spot, hoy):
    """Resume calls (c) y puts (p) en unos pocos números. Columnas: vence, strike, volume, openInterest, lastTradeDate."""
    r = {}
    for d in (c, p):
        # Yahoo deja el volumen del último día que se negoció cada contrato: solo vale el de esta sesión.
        dia = pd.to_datetime(d.lastTradeDate, utc=True).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
        d["vol"] = pd.to_numeric(d.volume, errors="coerce").where(dia == hoy.isoformat(), 0).fillna(0)
        d["oi"] = pd.to_numeric(d.openInterest, errors="coerce").fillna(0)
    r["call_vol"], r["put_vol"], r["call_oi"], r["put_oi"] = c.vol.sum(), p.vol.sum(), c.oi.sum(), p.oi.sum()
    r["otm_pct"] = c[c.strike > spot * 1.02].vol.sum() / c.vol.sum() if c.vol.sum() else 0
    # Posiciones abiertas por vencimiento, para comparar luego solo los que coinciden.
    r["oi_venc"] = ";".join(f"{v}={int(x)}" for v, x in c.groupby("vence").oi.sum().items())
    # Contrato más llamativo: más volumen hoy que posiciones abiertas había.
    raro = c[(c.vol >= 300) & (c.vol > c.oi) & (c.vence > (pd.Timestamp(hoy) + pd.Timedelta(days=3)).strftime("%Y-%m-%d"))]
    r["contrato"] = ""
    if len(raro):
        x = raro.loc[raro.vol.idxmax()]
        r["contrato"] = (f"{x.strike:g}C {x.vence[8:]}/{x.vence[5:7]}/{x.vence[2:4]}: "
                         f"{int(x.vol):,} negociados, {int(x.oi):,} abiertos").replace(",", ".").replace(". ", ", ", 1)
    return r


def opciones(ticker, hoy, spot):
    import yfinance as yf
    for intento in range(2):
        try:
            t = yf.Ticker(ticker)
            cs, ps = [], []
            for v in _elegir(t.options, hoy):
                k = t.option_chain(v)
                cs.append(k.calls.assign(vence=v))
                ps.append(k.puts.assign(vence=v))
            if not cs:
                return None
            return resumir(pd.concat(cs, ignore_index=True), pd.concat(ps, ignore_index=True), spot, hoy)
        except Exception as e:  # yfinance lanza errores muy variados
            nombre = type(e).__name__
            if intento or "RateLimit" not in nombre:
                return nombre
            time.sleep(60)
