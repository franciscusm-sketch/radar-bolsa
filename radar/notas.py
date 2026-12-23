"""Las notas. Todo va de 0 a 100. Los números son reglas razonadas, no están optimizados con datos."""
import numpy as np
import pandas as pd


def esc(x, a, b):
    """0 si x<=a, 1 si x>=b, y proporcional en medio."""
    return ((x - a) / (b - a)).clip(0, 1) if hasattr(x, "clip") else float(np.clip((x - a) / (b - a), 0, 1))


def acciones(p, base=None):
    """base: acciones que marcan qué es un día normal de mercado (las más negociadas)."""
    c, h, l, v = p["Close"], p["High"], p["Low"], p["Volume"]
    ret = c.pct_change(fill_method=None)
    media = v.shift(1).rolling(20, min_periods=15).mean()
    rv = v / media.where(media > 0)
    # Se divide por el día del mercado: así un día raro para todos (vencimientos,
    # media sesión, reajuste de índices) no enciende todas las alarmas a la vez.
    ref = rv if base is None else rv[rv.columns.intersection(base)]
    rv = rv.div(ref.median(axis=1).clip(lower=.2), axis=0)
    rango = (h - l)
    pos = ((c - l) / rango.where(rango > 0)).fillna(.5)
    quieto = ret.abs() <= .025
    acum = (rv >= 1.4) & quieto & (pos >= .45)

    sube, baja = v.where(ret > 0, 0).tail(20).sum(), v.where(ret < 0, 0).tail(20).sum()
    f = pd.DataFrame({
        "precio": c.iloc[-1], "ret1": ret.iloc[-1], "ret5": c.iloc[-1] / c.iloc[-6] - 1,
        "ret20": c.iloc[-1] / c.iloc[-21] - 1, "rvol": rv.iloc[-1], "cierre_pos": pos.iloc[-1],
        "vol_sube_baja": sube / baja.where(baja > 0), "dias_acum": acum.tail(10).sum()})
    # Para las estrategias de ruptura y de muelle
    antes = h.shift(1)
    f["dist60"] = c.iloc[-1] / antes.tail(60).max() - 1
    f["dist_max"] = c.iloc[-1] / antes.tail(125).max() - 1
    r10 = (h.rolling(10, min_periods=8).max() - l.rolling(10, min_periods=8).min()) / c
    f["compresion"] = r10.iloc[-1] / r10.iloc[-70:-10].median()
    f["rvol5"] = rv.tail(5).mean()
    f["sobre_media50"] = c.iloc[-1] > c.tail(50).mean()
    f["nota_accion"] = 100 * (.45 * esc(f.rvol, 1.2, 4) + .25 * f.cierre_pos * (f.rvol > 1.2)
                              + .30 * esc(f.vol_sube_baja.fillna(1), 1, 2.5))
    # Una empresa con opa pactada: salto fuerte y luego el precio clavado. Ya no se va a disparar.
    calma = ret.tail(5).abs().max() < .006
    salto = ret.iloc[-120:-5].max() > .12
    # O bien, aunque el salto quede lejos: diez días clavada, muy por debajo de lo que suele moverse.
    clavada = (ret.tail(10).abs().max() < .008) & (f.compresion < .25)
    f["opa"] = (calma & salto) | clavada
    f = f[c.iloc[-1].notna() & (c.tail(40).notna().sum() >= 38) & f.rvol.notna()]
    return f, (100 * esc(rv, 1, 3.5)).tail(10)


def _cambio(hoy, ayer):
    """Cambio en calls abiertas, contando solo los vencimientos presentes los dos días."""
    if not isinstance(hoy, str) or not isinstance(ayer, str):
        return np.nan
    a, b = (dict(x.split("=") for x in s.split(";") if x) for s in (hoy, ayer))
    com = a.keys() & b.keys()
    antes = sum(int(b[k]) for k in com)
    return sum(int(a[k]) for k in com) / antes - 1 if antes >= 100 else np.nan


def opciones(f, previo):
    """f: filas de hoy con datos de opciones. previo: filas guardadas de sesiones anteriores."""
    tot = f.call_vol + f.put_vol
    cuota = f.call_vol / tot.where(tot > 0)
    voi = f.call_vol / f.call_oi.where(f.call_oi > 0)
    rel = pd.Series(np.nan, f.index)
    f["call_oi_cambio"] = np.nan
    if len(previo):
        g = previo.dropna(subset=["call_vol"]).groupby("ticker")
        med, n = g.call_vol.median(), g.call_vol.count()
        rel = (f.call_vol / med.where((n >= 5) & (med > 0)).reindex(f.index))
        ult = previo[previo.fecha == previo.fecha.max()].set_index("ticker").oi_venc.reindex(f.index)
        f["call_oi_cambio"] = [_cambio(a, b) for a, b in zip(f.oi_venc, ult)]
    f["call_rel"], f["call_cuota"], f["call_voi"] = rel, cuota, voi
    n_voi = esc(voi, .1, .7)
    n_rel = esc(rel, 1.5, 5).fillna(n_voi)   # hasta tener 5 días guardados, se usa volumen/abiertas
    f["nota_opciones"] = 100 * esc(f.call_vol, 200, 1500) * (
        .25 * esc(cuota, .5, .9).fillna(0) + .25 * n_voi.fillna(0) + .30 * n_rel.fillna(0)
        + .20 * esc(f.otm_pct, .4, .85).fillna(0))
    return f


def calor(f, previo):
    con = f.nota_opciones.notna()
    f["nota_hoy"] = np.where(con, .45 * f.nota_accion + .55 * f.nota_opciones.fillna(0), .6 * f.nota_accion)
    ses = sorted(previo.fecha.unique())[-9:] if len(previo) else []
    rec = previo[previo.fecha.isin(ses)] if len(previo) else previo
    act = (f.nota_opciones >= 50).astype(int)
    oi = (f.call_oi_cambio > .03).astype(int)
    if len(rec):
        g = rec.groupby("ticker")
        act = act + g.nota_opciones.apply(lambda s: (s >= 50).sum()).reindex(f.index).fillna(0)
        oi = oi + g.call_oi_cambio.apply(lambda s: (s > .03).sum()).reindex(f.index).fillna(0)
    f["dias_opc"], f["dias_oi"] = act, oi
    # Las opciones pesan en la persistencia según se va llenando la base de datos.
    w = .5 * min(1, len(ses) / 5)
    f["persistencia"] = 100 * ((1 - w) * esc(f.dias_acum, 0, 5)
                               + w * (.7 * esc(f.dias_opc, 0, 5) + .3 * esc(f.dias_oi, 0, 5)))
    k = pd.Series(1.0, f.index)
    f["ya_movida"] = (f.ret5 > .12) | (f.ret20 > .35)
    f["cayendo"] = (f.ret5 < -.08) | (f.ret20 < -.20)
    k = k.where(~f.ya_movida, k * .6).where(~f.cayendo, k * .8).where(~f.opa, .1)
    f["calor"] = (.5 * f.nota_hoy + .5 * f.persistencia) * k
    f = f.sort_values("calor", ascending=False)
    f["puesto"] = range(1, len(f) + 1)
    return f
