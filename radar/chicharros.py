"""Chicharros: empresas diminutas que llevan semanas paradas y se parecen a las que luego explotaron.

La nota sale de un estudio (estudios/chicharros.py) con dos años de datos y unas 2.800 acciones de menos de
300 millones. Se ajustó con el primer año y se probó en el segundo, que no había visto:
- Una cualquiera tocó +50 % en los 5 días siguientes el 1,7 % de las veces; las 25 primeras de cada día, el 14,3 %.
- Aun así, a 5 días la mediana de esas 25 cerró un 5,6 % abajo y un 22 % perdió más de un 20 %.
El estudio solo incluye empresas que siguen cotizando, así que la realidad es algo peor.
"""
import numpy as np
import pandas as pd

from .notas import esc

MEDIA = {"volat60": -3.42811, "rango20": -1.52779, "bajo_max": -0.70454, "ret20": -0.03561, "rvol5": 0.20217, "max_rvol10": 1.16138, "saltos_año": 0.6348, "split_inv90": 0.04585, "split_inv250": 0.1081, "dolares": 12.65971}
DESV = {"volat60": 0.80307, "rango20": 0.96461, "bajo_max": 0.86414, "ret20": 0.1605, "rvol5": 0.72649, "max_rvol10": 0.96244, "saltos_año": 1.25862, "split_inv90": 0.20916, "split_inv250": 0.33826, "dolares": 1.64792}
PESO = {"volat60": 0.63893, "rango20": 0.70281, "bajo_max": -0.26115, "ret20": 0.08832, "rvol5": 0.19387, "max_rvol10": -0.09162, "saltos_año": 0.01498, "split_inv90": 0.02571, "split_inv250": -0.10515, "dolares": -0.48317}
CTE = -4.9884
# Puntuación del modelo -> frecuencia real de tocar +50 % en 5 días, medida en el año de prueba.
PUNTOS = [-6.2733, -4.3453, -3.6974, -3.1564, -2.6237, -2.168, -1.7764, -1.5109, -1.1382]
FRECUENCIA = [0.0011, 0.0088, 0.0211, 0.037, 0.0653, 0.0968, 0.1203, 0.1216, 0.1777]


def rasgos(p):
    """Mismos cálculos que en el estudio, para la última sesión."""
    c, h, l, v, sp = p["Close"], p["High"], p["Low"], p["Volume"].fillna(0), p["Stock Splits"].fillna(0)
    c = c.where(c > 0)
    ret = c.pct_change(fill_method=None)
    med = v.shift(1).rolling(50, min_periods=35).median()
    rv = v / med.where(med > 0)
    salto = (h / c.shift(1) - 1) >= .5
    inv = (sp > 0) & (sp < 1)
    sesiones = pd.Series(range(len(c) - 1, -1, -1), c.index)
    f = pd.DataFrame({
        "precio": c.iloc[-1], "ret1": ret.iloc[-1], "ret5": c.iloc[-1] / c.iloc[-6] - 1, "ret20": c.iloc[-1] / c.iloc[-21] - 1,
        "volat60": ret.tail(60).std().where(ret.tail(60).notna().sum() >= 55),
        "rango20": (h.tail(20).max() / l.tail(20).min() - 1).where(c.tail(20).notna().all()),
        "bajo_max": (c.iloc[-1] / h.tail(250).max() - 1).where(h.tail(250).notna().sum() >= 120),
        "rvol1": rv.iloc[-1], "rvol5": v.tail(5).mean() / med.iloc[-1].where(med.iloc[-1] > 0), "max_rvol10": rv.tail(10).max(),
        "saltos_año": salto.tail(250).sum(), "saltos_20": salto.tail(20).sum(), "max_ret20": ret.tail(20).max(),
        "split_inv90": inv.tail(90).sum(), "split_inv250": inv.tail(250).sum(),
        "split_hace": inv.apply(lambda x: sesiones[x].min() if x.any() else np.nan),
        "dolares": (c * v).tail(20).median()})
    return f, (100 * esc(rv, 1, 10)).tail(10)


TRANSFORMA = {
    "volat60": lambda x: np.log(x.clip(.01, .25)), "rango20": lambda x: np.log(x.clip(.05, 3)),
    "bajo_max": lambda x: np.log((1 + x).clip(.02, 1)), "ret20": lambda x: x.clip(-.6, .3),
    "rvol5": lambda x: np.log(x.clip(.3, 30)), "max_rvol10": lambda x: np.log(x.clip(1, 100)),
    "saltos_año": lambda x: x.clip(0, 5), "split_inv90": lambda x: x.clip(0, 1), "split_inv250": lambda x: x.clip(0, 2),
    "dolares": lambda x: np.log(x.clip(1e4, 1e7)),
}


def puntuar(f, dinero_minimo):
    """Deja solo las dormidas y les pone nota. 100 equivale a un 18 % de frecuencia histórica."""
    f = f.dropna(subset=["rvol1", "rango20", "bajo_max", "precio"])
    # Dormida: en 20 sesiones no ha tocado +50 % en un día ni ha cerrado ninguno con +25 %, y no ha arrancado ya.
    f = f[(f.dolares > dinero_minimo) & (f.ret1 < .15) & (f.ret5 < .25) & (f.saltos_20 == 0) & (f.max_ret20 < .25)].copy()
    f["s"] = CTE + sum(((t(f[k]) - MEDIA[k]) / DESV[k]).fillna(0) * PESO[k] for k, t in TRANSFORMA.items())
    f["prob"] = np.interp(f.s, PUNTOS, FRECUENCIA)
    f["e_chicharros"] = 100 * f.prob / .18
    return f.sort_values("s", ascending=False)


def motivos(r):
    m = []
    n = int(r.split_inv250)
    if n:
        m.append(f"{n} {'split inverso' if n == 1 else 'splits inversos'} en un año, el último hace {int(r.split_hace)} sesiones")
    if r.bajo_max < -.5:
        m.append(f"un {abs(r.bajo_max) * 100:.0f} % por debajo de su máximo de un año")
    v = int(r["saltos_año"])
    if v:
        m.append(f"ya ha saltado más de un 50 % en un día {v} {'vez' if v == 1 else 'veces'} este año")
    if r.ret20 < -.2:
        m.append(f"ha caído un {abs(r.ret20) * 100:.0f} % en 20 días")
    if r.max_rvol10 >= 5:
        m.append(f"un día reciente con {r.max_rvol10:.0f} veces su volumen normal")
    elif r.rvol5 < .7:
        m.append("volumen dormido estos días")
    if r.volat60 > .07:
        m.append("suele dar bandazos grandes de un día para otro")
    if r.dolares < 100000:
        m.append("se negocia muy poco: cuesta entrar y salir")
    return m
