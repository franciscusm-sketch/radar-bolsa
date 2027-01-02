"""Estudio: qué se veía en los chicharros antes de explotar. Se ejecuta en GitHub (estudio.yml), no a diario."""
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf
from yfinance import EquityQuery as Q

CACHE = Path("cache"); CACHE.mkdir(exist_ok=True)
EJEMPLOS = ["COPR", "CPOP", "VIVK", "APVO"]


def universo():
    filas, total = [], None
    q = Q("and", [Q("eq", ["region", "us"]), Q("is-in", ["exchange", "NMS", "NYQ", "ASE", "NGM", "NCM"]),
                  Q("lt", ["intradaymarketcap", 300e6]), Q("gt", ["intradayprice", .1])])
    while total is None or len(filas) < total:
        d = yf.screen(q, offset=len(filas), size=250, sortField="intradaymarketcap", sortAsc=False)
        total = d.get("total") or 0
        filas += d.get("quotes") or []
        if not d.get("quotes"):
            break
        time.sleep(1)
    t = pd.DataFrame(filas).drop_duplicates("symbol").set_index("symbol")
    print("universo", total, len(t), t.quoteType.value_counts().to_dict())
    return t[t.quoteType == "EQUITY"]


def panel():
    f = CACHE / "p.pkl"
    if f.exists():
        return pd.read_pickle(f)
    u = universo()
    ts = list(dict.fromkeys(list(u.index) + EJEMPLOS))
    tr = []
    for i in range(0, len(ts), 100):
        d = yf.download(ts[i:i + 100], period="2y", auto_adjust=True, actions=True, progress=False, threads=4, multi_level_index=True)
        tr.append(d.loc[:, d.columns.get_level_values(1).isin(d["Close"].dropna(axis=1, how="all").columns)])
        time.sleep(1)
    d = pd.concat(tr, axis=1).sort_index()
    p = {k: d[k] for k in ("Close", "High", "Low", "Open", "Volume", "Stock Splits")}
    p["u"] = u
    pd.to_pickle(p, f)
    return p


def ejemplos(p):
    for t in EJEMPLOS:
        if t not in p["Close"]:
            print(t, "sin datos"); continue
        i = yf.Ticker(t).info
        print("\n###", t, {k: i.get(k) for k in ("longName", "sector", "country", "marketCap", "floatShares", "sharesOutstanding",
              "shortPercentOfFloat", "fiftyTwoWeekHigh", "fiftyTwoWeekLow")})
        s = p["Stock Splits"][t]; print("splits", {str(a.date()): b for a, b in s[s > 0].items()})
        x = pd.DataFrame({k: p[k][t] for k in ("Open", "High", "Low", "Close", "Volume")}).dropna()
        x["ret"] = (x.Close.pct_change() * 100).round(1)
        x["rvol"] = (x.Volume / x.Volume.shift(1).rolling(50, min_periods=20).median()).round(1)
        print(x.tail(45).round(3).to_string())
        try:
            for n in yf.Ticker(t).news[:6]:
                c = n.get("content", n); print("  noticia", str(c.get("pubDate"))[:10], str(c.get("title"))[:110])
        except Exception as e:
            print("  noticias:", type(e).__name__)


def rasgos(p):
    c, h, l, v = (p[k] for k in ("Close", "High", "Low", "Volume"))
    c = c.where(c > 0); v = v.fillna(0)
    ret = c.pct_change(fill_method=None)
    med = v.shift(1).rolling(50, min_periods=35).median()
    rv = v / med.where(med > 0)
    salto = (h / c.shift(1) - 1) >= .5
    f = {
        "rvol1": rv, "rvol5": v.rolling(5).mean() / med.where(med > 0),
        "max_rvol10": rv.rolling(10).max(),
        "dias_vol10": (rv >= 2).rolling(10).sum(),
        "ret1": ret, "ret5": c / c.shift(5) - 1, "ret20": c / c.shift(20) - 1,
        "rango20": (h.rolling(20).max() / l.rolling(20).min() - 1),
        "volat20": ret.rolling(20).std(), "volat60": ret.rolling(60).std(),
        "compresion": ret.rolling(10).std() / ret.rolling(60).std(),
        "sobre_min": c / l.rolling(120, min_periods=80).min() - 1,
        "bajo_max": c / h.rolling(250, min_periods=120).max() - 1,
        "dolares": (c * v).rolling(20).median(),
        "secado": v.rolling(20).median() / v.shift(20).rolling(100, min_periods=60).median().replace(0, np.nan),
        "saltos_año": salto.rolling(250, min_periods=120).sum(),
        "saltos_60": salto.rolling(60).sum(),
        "cierre_pos": (c - l) / (h - l).where(h > l),
        "dias_sube5": (ret > 0).rolling(5).sum(),
        "split_inv90": ((p["Stock Splits"] > 0) & (p["Stock Splits"] < 1)).rolling(90, min_periods=1).sum(),
    }
    acc = p["u"].reindex(c.columns)
    if "sharesOutstanding" in acc:
        so = pd.to_numeric(acc.sharesOutstanding, errors="coerce")
        f["acciones_M"] = pd.DataFrame(np.broadcast_to(so.values / 1e6, c.shape), c.index, c.columns)
        f["cap_M"] = c * so / 1e6
    fut = pd.concat([h.shift(-k) for k in range(1, 6)]).groupby(level=0).max() / c - 1
    fin5, prox = c.shift(-5) / c - 1, h.shift(-1) / c - 1
    f |= {"y": fut, "y_fin": fin5, "y1": prox}
    d = pd.DataFrame({k: x.stack(future_stack=True) for k, x in f.items()})
    d.index.names = ["fecha", "t"]
    return d


def main():
    p = panel(); print("precios", p["Close"].shape)
    ejemplos(p)
    d = rasgos(p).reset_index()
    d = d.dropna(subset=["y", "rvol1", "rango20"])
    d = d[d.dolares > 10000]
    # No cuenta si ya está explotando: se busca anticipar.
    d["E"] = d.y >= .5
    q = d[(d.ret1 < .15) & (d.ret5 < .25) & (d.saltos_60 >= 0)]
    print("\nfilas", len(d), "base", round(d.E.mean() * 100, 3), "%; sin explotar aún", len(q), round(q.E.mean() * 100, 3), "%; acciones", q.t.nunique())
    print("mediana a 5 días", q.y_fin.median(), "media", q.y_fin.clip(-1, 3).mean())
    base = q.E.mean()
    corte = q.fecha.quantile(.5); print("corte", corte)
    for k in [x for x in q if x not in ("fecha", "t", "y", "y_fin", "y1", "E")]:
        try:
            g = pd.qcut(q[k], 10, duplicates="drop")
            a = q.groupby(g, observed=True).agg(n=("E", "size"), p=("E", "mean"))
            a1 = q[q.fecha <= corte].groupby(g, observed=True).E.mean() / q[q.fecha <= corte].E.mean()
            a2 = q[q.fecha > corte].groupby(g, observed=True).E.mean() / q[q.fecha > corte].E.mean()
            print(f"\n{k}"); print(pd.DataFrame({"n": a.n, "prob%": (a.p * 100).round(2), "x": (a.p / base).round(2), "x1": a1.round(2), "x2": a2.round(2)}).to_string())
        except Exception as e:
            print(k, "error", e)


if __name__ == "__main__":
    main()
