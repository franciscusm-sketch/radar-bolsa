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
        "saltos_60": salto.rolling(60).sum(), "saltos_20": salto.rolling(20).sum(),
        "max_ret20": ret.rolling(20).max(),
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


VAR = {  # transformaciones sencillas y acotadas
    "volat60": lambda x: np.log(x.clip(.01, .25)),
    "rango20": lambda x: np.log(x.clip(.05, 3)),
    "bajo_max": lambda x: np.log((1 + x).clip(.02, 1)),
    "ret20": lambda x: x.clip(-.6, .3),
    "rvol5": lambda x: np.log(x.clip(.3, 30)),
    "max_rvol10": lambda x: np.log(x.clip(1, 100)),
    "saltos_año": lambda x: x.clip(0, 5),
    "split_inv90": lambda x: x.clip(0, 1),
    "split_inv250": lambda x: x.clip(0, 2),
    "dolares": lambda x: np.log(x.clip(1e4, 1e7)),
    "acciones_M": lambda x: np.log(x.clip(.3, 100)),
}


def ajustar(d, vs):
    X = pd.DataFrame({k: VAR[k](d[k]) for k in vs}); m, s = X.mean(), X.std()
    Z = np.column_stack([np.ones(len(X)), ((X - m) / s).fillna(0)]); y = d.E.values.astype(float); b = np.zeros(Z.shape[1])
    for _ in range(25):
        p = 1 / (1 + np.exp(-Z @ b)); w = p * (1 - p)
        b += np.linalg.solve((Z * w[:, None]).T @ Z + np.eye(len(b)), Z.T @ (y - p) - b * 1e-3)
    return m, s, b


def aplicar(d, mod, vs):
    m, s, b = mod
    return b[0] + ((pd.DataFrame({k: VAR[k](d[k]) for k in vs}) - m) / s).fillna(0).values @ b[1:]


def informe(d, col, nombre):
    d = d.dropna(subset=["y"]); base = d.E.mean(); print(f"\n== {nombre}: base {base * 100:.2f}%, {len(d) / d.fecha.nunique():.0f} por día")
    r = d.groupby("fecha")[col].rank(ascending=False, method="first")
    for n in (5, 10, 25, 50, 100):
        x = d[r <= n]
        print(f"  {n} primeras: +50% en 5 días {x.E.mean() * 100:.1f}% (x{x.E.mean() / base:.1f}), +100% {(x.y >= 1).mean() * 100:.1f}%, "
              f"al día siguiente +50% {(x.y1 >= .5).mean() * 100:.1f}% | cierre a 5 días: mediana {x.y_fin.median() * 100:.1f}%, media {x.y_fin.clip(-1, 5).mean() * 100:.1f}%, "
              f"pierde más del 20% {(x.y_fin < -.2).mean() * 100:.0f}% | acciones distintas {x.t.nunique()}")


def main():
    p = panel()
    d = rasgos(p).reset_index()
    sp = p["Stock Splits"]; inv = ((sp > 0) & (sp < 1)).astype(float)
    print("splits inversos", inv.sum().sum(), "último día", p["Close"].index[-1])
    for n in (90, 250):
        x = inv.rolling(n, min_periods=1).sum().stack(future_stack=True).rename(f"split_inv{n}").reset_index()
        x.columns = ["fecha", "t", f"split_inv{n}"]
        d = d.drop(columns=[f"split_inv{n}"], errors="ignore").merge(x, on=["fecha", "t"], how="left")
    d = d.dropna(subset=["rvol1", "rango20", "bajo_max"]); d = d[d.dolares > 10000]
    d["E"] = d.y >= .5
    # Dormidas: nada de +50 % intradía ni +25 % al cierre en 20 sesiones, y sin haber arrancado ya.
    q = d[(d.ret1 < .15) & (d.ret5 < .25) & (d.saltos_20 == 0) & (d.max_ret20 < .25)].copy()
    fe = sorted(q.fecha.unique()); c1 = fe[len(fe) // 2]
    a, b = q[(q.fecha < fe[len(fe) // 2 - 6]) & q.y.notna()], q[q.fecha >= c1]
    print("ajuste", len(a), "hasta", c1, "| prueba", len(b))
    for k in ("split_inv90", "split_inv250", "saltos_año"):
        print(k, b.dropna(subset=["y"]).groupby(b[k].clip(upper=4)).E.agg(["size", "mean"]).round(4).to_dict("index"))
    todas = list(VAR)
    casos = {"completa": todas, "sin nº de acciones": [v for v in todas if v != "acciones_M"],
             "sencilla": ["volat60", "bajo_max", "max_rvol10", "saltos_año", "split_inv250"]}
    for n, vs in casos.items():
        mod = ajustar(a, vs); print("\ncoeficientes", {k: round(x, 2) for k, x in zip(["cte"] + vs, mod[2])})
        b["s"] = aplicar(b, mod, vs); informe(b, "s", n)
        if n == "sin nº de acciones":
            import json
            z = b.dropna(subset=["y"])
            cor = z.s.quantile([0, .5, .7, .8, .9, .95, .98, .99, .995, 1]).values
            g = z.groupby(pd.cut(z.s, cor, include_lowest=True), observed=True)
            tab = g.agg(s=("s", "median"), n=("E", "size"), p=("E", "mean")); print(tab.to_string())
            print("MODELO", json.dumps({"media": mod[0].to_dict(), "desv": mod[1].to_dict(), "cte": mod[2][0],
                                        "peso": dict(zip(vs, map(float, mod[2][1:]))), "s": tab.s.tolist(), "p": tab.p.tolist()}))
        for dia in ("2026-12-29", "2026-12-30"):
            z = b[b.fecha == dia].copy(); z["pos"] = z.s.rank(ascending=False)
            print("  ", dia, len(z), z[z.t.isin(EJEMPLOS)][["t", "pos"]].values.tolist())
    b["v"] = b.volat60; informe(b, "v", "solo volatilidad")
    b["r"] = np.random.default_rng(1).random(len(b)); informe(b, "r", "al azar")
    # ¿Ayuda el silencio previo? Dentro de las 10 % mejores, según el volumen de estos días.
    z = b.dropna(subset=["y"]).copy(); z = z[z.s >= z.groupby("fecha").s.transform(lambda x: x.quantile(.9))]
    for k in ("rvol1", "rvol5", "compresion", "ret1", "ret5", "ret20", "secado", "cierre_pos", "dolares", "acciones_M"):
        g = pd.qcut(z[k], 5, duplicates="drop"); print("\n", z.groupby(g, observed=True).E.agg(["size", "mean"]).round(4).to_string())
    dd = d[d.t.isin(EJEMPLOS) & (d.fecha >= "2026-12-28")]
    print(dd[["fecha", "t", *todas, "ret1", "ret5", "max_ret20", "saltos_20", "rvol1"]].round(3).T.to_string())


if __name__ == "__main__":
    main()
