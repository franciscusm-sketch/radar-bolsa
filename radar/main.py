"""Radar diario: mercado entero -> acciones con volumen raro -> opciones -> notas -> base de datos -> página y aviso."""
import hashlib
import html
import json
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time as hora, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from . import chicharros, estrategias, fuentes, notas, telegram
from .estrategias import ESTRATEGIAS, motivos

RAIZ = Path(__file__).resolve().parent.parent
PRECIOS = RAIZ / "data/precios"
DIARIO, DETEC, WEB = RAIZ / "data/diario", RAIZ / "data/detecciones.csv", RAIZ / "docs/data.json"
CORTOS = RAIZ / "data/cortos.csv"
NY = ZoneInfo("America/New_York")
PAGINA = os.getenv("PAGINA", "")
COLS = ["fecha", "ticker", "puesto", "calor", "nota_hoy", "persistencia", "nota_accion", "nota_opciones", "precio",
        "ret1", "ret5", "ret20", "rvol", "dias_acum", "dias_opc", "dias_oi", "corto_pct", "corto_dias", "call_vol", "put_vol", "call_oi",
        "put_oi", "call_oi_cambio", "call_rel", "otm_pct", "oi_venc", "contrato"] + ["e_" + i for i, e in ESTRATEGIAS.items() if i != "general" and e["funcion"]]
DE_OPCIONES = ["call_vol", "put_vol", "call_oi", "put_oi", "otm_pct", "oi_venc", "contrato"]


CAMPOS = ["Close", "High", "Low", "Volume"]


def reloj():
    return datetime.now(NY)


def huella():
    """Cambia si cambian la configuración o el programa: entonces hay que recalcular."""
    h = hashlib.sha256()
    for a in [RAIZ / "config.json", *sorted((RAIZ / "radar").glob("*.py"))]:
        h.update(a.read_bytes())
    return h.hexdigest()[:16]


def tapar_huecos(p, carpeta):
    """Yahoo a veces pierde un día entero del histórico. Se tapa con los precios guardados aquí o, si no, por horas."""
    c = p["Close"]
    for d in c.index:
        falta = c.columns[c.loc[d].isna()]
        ruta = carpeta / f"{d:%Y-%m-%d}.csv.gz"
        if not len(falta) or not ruta.exists():
            continue
        g = pd.read_csv(ruta, keep_default_na=False, na_values=[""]).set_index("ticker").reindex(falta)
        # Si ha habido un split desde entonces, el precio guardado ya no encaja: se deja vacío.
        cerca = c[falta].ffill().bfill().loc[d]
        g = g[(np.log(g.Close / cerca).abs() < .4)]
        if not len(g):
            continue
        for k in CAMPOS:
            p[k].loc[d, g.index] = g[k].values
        print(f"Hueco del {d:%d/%m}: {len(g)} acciones con los precios guardados")
    c = p["Close"]
    # Un día falta de verdad si lo han perdido muchas; se piden por horas solo las que siguen sin él.
    malos = [d for d in c.index[-5:] if c.loc[d].isna().sum() >= 20]
    if malos:
        h = fuentes.por_horas(c.columns[c.loc[malos].isna().any()])
        if h is None:
            return
        comun = [d for d in h["Volume"].index if d in c.index and d not in malos]
        escala = (p["Volume"].loc[comun] / h["Volume"].loc[comun].where(lambda x: x > 0)).median() if comun else 1
        for d in malos:
            if d not in h["Close"].index:
                continue
            t = c.columns[c.loc[d].isna()].intersection(h["Close"].columns)
            for k in CAMPOS:
                x = h[k].loc[d, t]
                p[k].loc[d, t] = (x * escala.reindex(t) if k == "Volume" and comun else x).values
            print(f"Hueco del {d:%d/%m}: {len(t)} acciones reconstruidas con datos por horas")


def completar(p, uni, fecha, carpeta):
    """Pone el último cierre con la cotización si el histórico va con retraso, y tapa los huecos."""
    q = uni[uni.q_fecha == fecha]
    c = p["Close"]
    faltan = [t for t in c.columns[c.iloc[-1].isna()] if t in q.index]
    for k in CAMPOS:
        p[k].loc[c.index[-1], faltan] = pd.to_numeric(q.loc[faltan, "q_" + k]).values
    print(f"Última sesión completada con la cotización en {len(faltan)} acciones")
    tapar_huecos(p, carpeta)


def arrastrar(p):
    """Si a alguna le falta un día suelto, se arrastra el precio anterior (el volumen queda vacío)."""
    for k in ("Close", "High", "Low"):
        ult = p[k].iloc[-1].copy()
        p[k] = p[k].ffill(limit=1)
        p[k].iloc[-1] = ult


def num(x, d=4):
    return None if pd.isna(x) else round(float(x), d)


def escanear_chicharros(cfg, fecha, dias, vivas, recalcular):
    """Escaneo aparte: otras acciones, un año de precios y su propia nota."""
    uni = fuentes.pequenas(cfg)
    p = fuentes.precios(uni.index.tolist() + vivas, periodo="1y", splits=True)
    idx = p["Close"].index
    idx = idx[idx < dias[0]].union(dias)
    p = {k: v.reindex(idx).astype(float) for k, v in p.items()}
    carpeta = PRECIOS.parent / "precios_chicharros"
    completar(p, uni, fecha, carpeta)
    vale = p["Close"].iloc[-1].notna().mean()
    if vale < .6:
        raise RuntimeError(f"solo {vale:.0%} tienen el último cierre")
    guardar_precios(p, fecha, recalcular, carpeta)
    arrastrar(p)
    f, act = chicharros.rasgos(p)
    f = f[f.index.isin(uni.index)]
    con_datos = sorted(f.index[f.bajo_max.notna() & f.rvol1.notna()])
    f = chicharros.puntuar(f, cfg["chicharros_dinero_minimo"]).join(uni[["nombre", "cap", "acciones", "resultados"]])
    f["opa"] = False
    print(f"Chicharros: {len(con_datos)} con datos, {len(f)} dormidas")
    return f, p, act, con_datos


def ficha_chicharro(t, r, p, act):
    return {"n": r.nombre, "precio": num(r.precio), "r1": num(r.ret1), "r5": num(r.ret5), "r20": num(r.ret20),
            "rvol": num(r.rvol1, 2), "prob": num(r.prob), "sin": num(r.split_inv250, 0), "bmx": num(r.bajo_max),
            "sal": num(r["saltos_año"], 0), "din": num(r.dolares, 0), "acs": num(r.acciones, 0), "cap": num(r.cap, 0),
            "res": r.resultados, "et": ["Split inverso reciente"] if r.split_hace <= 20 else [],
            "act": [[d.strftime("%Y-%m-%d"), 0 if pd.isna(x) else round(x)] for d, x in act[t].items()],
            "cierres": [num(x) for x in p["Close"][t].tail(60)]}


def puestos_chicharros(fecha, g):
    """Guarda la lista de hoy en data/chicharros/ y devuelve los puestos de la sesión anterior."""
    carpeta = DIARIO.parent / "chicharros"
    carpeta.mkdir(parents=True, exist_ok=True)
    fs = sorted(carpeta.glob("*.csv"))[-2:]
    v = pd.concat([pd.read_csv(f, keep_default_na=False, na_values=[""]) for f in fs]) if fs else None
    n = g.head(300).reset_index(names="ticker").rename(columns={"e_chicharros": "nota"})
    n = n.assign(fecha=fecha, puesto=range(1, len(n) + 1))
    n = n[["fecha", "ticker", "puesto", "nota", "prob", "precio", "rvol1", "dolares"]].round(4)
    if v is not None:
        mes = v[v.fecha.str[:7].eq(fecha[:7]) & v.fecha.ne(fecha)]
        n = pd.concat([mes, n]) if len(mes) else n
        v = v[v.fecha < fecha]
    n.to_csv(carpeta / f"{fecha[:7]}.csv", index=False)
    return v[v.fecha == v.fecha.max()].set_index("ticker").puesto if v is not None and len(v) else pd.Series(dtype=int)


def guardar_precios(p, fecha, conservar, carpeta):
    carpeta.mkdir(parents=True, exist_ok=True)
    d = pd.DataFrame({k: p[k].iloc[-1] for k in CAMPOS}).dropna().round(4)
    d["Volume"] = d.Volume.astype("int64")
    ruta = carpeta / f"{fecha}.csv.gz"
    if conservar and ruta.exists():     # al recalcular solo se añaden las acciones nuevas
        v = pd.read_csv(ruta, keep_default_na=False, na_values=[""]).set_index("ticker")
        d = pd.concat([v, d[~d.index.isin(v.index)]])
    d.rename_axis("ticker").to_csv(ruta, compression={"method": "gzip", "mtime": 0})


def leer_cortos(tickers, hilos):
    """Posiciones cortas, guardadas en data/cortos.csv. Como cambian dos veces al mes, se refrescan cada 5 días."""
    cols = ["corto_pct", "corto_dias", "corto_acc", "corto_antes", "corto_fecha", "consultado"]
    v = pd.DataFrame(columns=cols)
    if CORTOS.exists():
        v = pd.read_csv(CORTOS, keep_default_na=False, na_values=[""]).set_index("ticker").reindex(columns=cols)
    hoy = reloj().strftime("%Y-%m-%d")
    limite = (reloj() - timedelta(days=5)).strftime("%Y-%m-%d")
    frescos = set(v.index[v.consultado.astype(str) > limite])
    pedir = [t for t in dict.fromkeys(tickers) if t not in frescos]
    with ThreadPoolExecutor(hilos) as ex:
        res = dict(zip(pedir, ex.map(fuentes.cortos, pedir)))
    n = pd.DataFrame.from_dict({t: r | {"consultado": hoy} for t, r in res.items() if isinstance(r, dict)}, orient="index")
    if len(n):
        n = n.reindex(columns=cols)
        v = pd.concat([v[~v.index.isin(n.index)], n]) if len(v) else n
        v.sort_index().rename_axis("ticker").to_csv(CORTOS)
    v = v[v.index.isin(tickers)].copy()
    for c in cols[:4]:
        v[c] = pd.to_numeric(v[c], errors="coerce")
    print(f"Cortos: {len(pedir)} consultadas, errores {dict(Counter(r for r in res.values() if isinstance(r, str)))}; "
          f"{v.corto_pct.notna().sum()} con dato, {(v.corto_pct >= .08).sum()} desde el 8 %; "
          f"fechas {v.corto_fecha.value_counts().head(3).to_dict()}")
    v = v[~(v.corto_pct > 1)]      # más del 100 % en corto casi siempre es un dato mal calculado
    v["corto_cambio"] = v.corto_acc / v.corto_antes.where(v.corto_antes > 0) - 1
    return v[["corto_pct", "corto_dias", "corto_cambio", "corto_fecha"]]


def leer_dia(fecha):
    ruta = DIARIO / f"{fecha[:7]}.csv"
    if not ruta.exists():
        return pd.DataFrame(columns=COLS)
    d = pd.read_csv(ruta, keep_default_na=False, na_values=[""])
    return d[d.fecha == fecha].set_index("ticker").reindex(columns=[c for c in COLS if c != "ticker"])


def leer_previo(antes_de):
    fs = sorted(DIARIO.glob("*.csv"))[-3:]
    if not fs:
        return pd.DataFrame(columns=COLS)
    d = pd.concat([pd.read_csv(f, keep_default_na=False, na_values=[""]) for f in fs])
    return d[d.fecha < antes_de].reindex(columns=COLS)


def guardar_dia(f, fecha):
    ruta = DIARIO / f"{fecha[:7]}.csv"
    n = f.reset_index(names="ticker").assign(fecha=fecha).reindex(columns=COLS).round(4)
    if ruta.exists():
        v = pd.read_csv(ruta, keep_default_na=False, na_values=[""])
        v = v[v.fecha != fecha]
        n = pd.concat([v, n]) if len(v) else n
    n.to_csv(ruta, index=False)


def leer_detec():
    if DETEC.exists():
        d = pd.read_csv(DETEC, keep_default_na=False, na_values=[""]).rename(columns={"calor": "nota"})
        if "estrategia" not in d:
            d.insert(1, "estrategia", "general")
        for n in (5, 10, 20):
            if f"max_{n}" not in d:
                d[f"max_{n}"] = np.nan
        return d
    return pd.DataFrame(columns=["fecha", "estrategia", "ticker", "nota", "precio"]
                        + [f"{q}_{n}" for n in (5, 10, 20) for q in ("ret", "spy", "max")])


def evaluar(det, cierre, alto):
    """Qué hizo cada detección a 5, 10 y 20 sesiones, hasta dónde llegó a tocar, y qué hizo el S&P 500."""
    dias = [d.strftime("%Y-%m-%d") for d in cierre.index]
    for i, r in det.iterrows():
        if r.fecha not in dias or r.ticker not in cierre:
            continue
        a = dias.index(r.fecha)
        for n in (5, 10, 20):
            if pd.isna(r[f"ret_{n}"]) and a + n < len(dias):
                for q, t in (("ret", r.ticker), ("spy", "SPY")):
                    det.loc[i, f"{q}_{n}"] = round(cierre[t].iloc[a + n] / cierre[t].iloc[a] - 1, 4)
            if pd.isna(r[f"max_{n}"]) and a + n < len(dias):
                det.loc[i, f"max_{n}"] = round(alto[r.ticker].iloc[a + 1:a + n + 1].max() / cierre[r.ticker].iloc[a] - 1, 4)
    return det


def main():
    cfg = json.loads((RAIZ / "config.json").read_text())
    forzar = os.getenv("FORZAR", "") == "true"
    ahora = reloj()

    activas = [i for i, e in cfg["estrategias"].items() if e["activa"] and i in ESTRATEGIAS and ESTRATEGIAS[i]["funcion"]]
    con_chi = cfg["estrategias"].get("chicharros", {}).get("activa", False)
    if not activas:
        raise RuntimeError("No hay ninguna estrategia activa en config.json")

    # Las sesiones se sacan del SPY, juntando diario y por horas por si a uno le falta algún día.
    pspy = fuentes.precios(["SPY"])
    hspy = fuentes.por_horas(["SPY"])
    dias = pspy["Close"].dropna(how="all").index
    if hspy is not None:
        dias = dias.union(hspy["Close"].index)
    abierto = ahora.weekday() < 5 and hora(9, 25) <= ahora.time() <= hora(16, 45)
    if abierto:   # lo de hoy está a medias: se trabaja con la última sesión cerrada
        dias = dias[dias.strftime("%Y-%m-%d") < ahora.strftime("%Y-%m-%d")]
    fecha = dias[-1].strftime("%Y-%m-%d")
    guardado, marca = leer_dia(fecha), huella()
    hecha = len(guardado) > 0
    try:
        igual = json.loads(WEB.read_text()).get("huella") == marca
    except (OSError, ValueError):
        igual = False
    if hecha and igual and not forzar:
        print(f"La sesión {fecha} ya estaba hecha y nada ha cambiado.")
        return
    if abierto and not hecha:
        print("La bolsa está abierta y la última sesión no está guardada. No se hace nada.")
        return
    # Recalcular: mismas opciones ya guardadas, reglas o ajustes nuevos. No manda mensajes.
    recalcular = hecha and (abierto or not forzar) and guardado.nota_opciones.notna().sum() >= 50
    print("Sesión:", fecha, "(recalculada con las opciones guardadas)" if recalcular else "")

    previo, det = leer_previo(fecha), leer_detec()
    det = det[det.fecha != fecha]
    uni = fuentes.mercado(cfg)
    vivas = det[det.ret_20.isna() & (det.estrategia != "chicharros")].ticker.tolist()
    vivas_chi = det[det.ret_20.isna() & (det.estrategia == "chicharros")].ticker.unique().tolist()
    # Para el short squeeze: las que más cortos tienen, aunque no estén entre las más negociadas.
    cortas = []
    if "squeeze" in activas:
        cortas = [t for t in fuentes.muy_cortas(cfg) if t in uni.index][:cfg["max_cortas"]]
    lista = uni.index[:cfg["max_acciones"]].tolist() + cfg["lista_fija"] + cortas + vivas + ["SPY"]
    p = fuentes.precios(lista)
    print("Últimas filas:", {d.strftime("%Y-%m-%d"): int(n) for d, n in p["Close"].tail(3).notna().sum(axis=1).items()})
    # Solo sesiones cerradas: Yahoo ya puede traer una fila de hoy, a medias.
    p = {k: v.reindex(dias).astype(float) for k, v in p.items()}
    for k in p:
        p[k]["SPY"] = pspy[k]["SPY"].reindex(dias)
    completar(p, uni, fecha, PRECIOS)
    if recalcular:      # el cierre guardado en su día es el oficial
        x = guardado.precio[guardado.index.isin(p["Close"].columns)]
        p["Close"].loc[dias[-1], x.index] = x.values
    if p["Close"].iloc[-1].notna().mean() < .8:
        raise RuntimeError("Faltan los precios de la última sesión en muchas acciones")
    guardar_precios(p, fecha, recalcular, PRECIOS)
    arrastrar(p)
    f, actividad = notas.acciones(p, uni.index[:cfg["max_acciones"]])
    f = f.drop(index="SPY", errors="ignore")
    print(f"Con precios válidos: {len(f)}")
    if len(f) < 300:
        raise RuntimeError(f"Solo {len(f)} acciones con datos: no es fiable, no se publica")

    vacio = pd.DataFrame(columns=["corto_pct", "corto_dias", "corto_cambio", "corto_fecha"])
    f = f.join(leer_cortos([t for t in cortas if t in f.index], cfg["hilos_opciones"]) if cortas else vacio)
    f["corto_fecha"] = f.corto_fecha.astype(object).where(f.corto_fecha.notna(), "")
    for c in ("corto_pct", "corto_dias", "corto_cambio"):
        f[c] = pd.to_numeric(f[c], errors="coerce")

    # A quién se le miran las opciones: fijas, las calientes de estos días, las que
    # acumulan, las de volumen raro y las más negociadas (por si solo se mueven en opciones).
    cal = []
    if len(previo):
        cal = (previo[previo.fecha.isin(sorted(previo.fecha.unique())[-5:])]
               .groupby("ticker").calor.max().nlargest(90).index.tolist())
    f2 = f[~f.opa]
    orden = (cfg["lista_fija"] + cal + f2.assign(x=f2.dias_acum * 12 + f2.nota_accion).nlargest(170, "x").index.tolist()
             + (f2.assign(x=estrategias.squeeze(f2)).nlargest(30, "x").index.tolist() if cortas else [])
             + uni.index[:100].tolist() + f2.nlargest(300, "nota_accion").index.tolist())
    orden = [t for t in dict.fromkeys(orden) if t in f.index][:cfg["max_opciones"]]
    ses = datetime.strptime(fecha, "%Y-%m-%d").date()
    if recalcular:
        orden = []
    with ThreadPoolExecutor(cfg["hilos_opciones"]) as ex:
        res = dict(zip(orden, ex.map(lambda t: fuentes.opciones(t, ses, f.precio[t]), orden)))
    ops = {t: o for t, o in res.items() if isinstance(o, dict)}
    print(f"Opciones: {len(ops)} de {len(orden)} cadenas; {sum(o is None for o in res.values())} sin opciones; "
          f"errores {dict(Counter(o for o in res.values() if isinstance(o, str)))}")
    od = pd.DataFrame.from_dict(ops, orient="index").reindex(columns=DE_OPCIONES)
    if recalcular:
        od = guardado.loc[guardado.nota_opciones.notna() & guardado.index.isin(f.index), DE_OPCIONES].copy()
    if len(od):
        print(f"  con volumen de calls: {(od.call_vol > 0).mean():.0%}, con posiciones abiertas: {(od.call_oi > 0).mean():.0%}, "
              f"mediana de calls {od.call_vol.median():.0f}, de abiertas {od.call_oi.median():.0f}")
        if (od.call_oi > 0).mean() < .5:   # a veces Yahoo las da a cero de madrugada
            print("AVISO: sin posiciones abiertas; hoy no se usan.")
            od[["call_oi", "put_oi", "oi_venc"]] = np.nan
    # Si casi ninguna cadena trae volumen, la fuente ha fallado: mejor sin opciones que con ceros falsos.
    if len(od) and (od.call_vol > 0).mean() < .5:
        print("AVISO: opciones sin volumen; se descartan hoy.")
        od = od.iloc[:0]
    con = notas.opciones(f.loc[od.index].join(od), previo)
    f = f.join(con[[c for c in con if c not in f]])
    for c in ("contrato", "oi_venc"):
        f[c] = f[c].astype(object).where(f[c].notna(), "").astype(str)
    for c in f.columns.difference(["contrato", "oi_venc", "opa", "sobre_media50", "corto_fecha"]):
        f[c] = pd.to_numeric(f[c], errors="coerce")
    f = notas.calor(f, previo)
    f = estrategias.puntuar(f, activas)
    f = f.join(uni[["nombre", "sector", "cap"]])

    # Resultados dentro de los próximos 10 días naturales
    lim = (ses + timedelta(days=10)).isoformat()
    r = uni.resultados.reindex(f.index)
    f["resultados"] = r.where((r > fecha) & (r <= lim), "").fillna("").astype(str)

    # Los chicharros van aparte; si fallan, el resto del radar sale igual.
    fc = None
    if con_chi:
        try:
            fc, pc, act_chi, chi_todas = escanear_chicharros(cfg, fecha, dias, vivas_chi, recalcular)
            r = fc.resultados
            fc["resultados"] = r.where((r > fecha) & (r <= lim), "").fillna("").astype(str)
            activas = activas + ["chicharros"]
        except Exception as e:
            fc = None
            print("AVISO: chicharros ha fallado:", type(e).__name__, str(e)[:300])

    # Cada estrategia: su lista ordenada, sus detecciones nuevas y el puesto de ayer.
    todas = sorted(set(previo.fecha)) + [fecha]
    ayer = previo[previo.fecha == previo.fecha.max()].set_index("ticker") if len(previo) else previo.set_index("ticker")
    ventana = todas[-cfg["dias_sin_repetir_aviso"]:]
    listas, nuevas, ant, mejores = {}, {}, {}, set()
    for i in activas:
        col, umbral = "e_" + i, cfg["estrategias"][i]["umbral"]
        g = fc if i == "chicharros" else f[f[col] > 0].sort_values(col, ascending=False)
        rec = set(det[(det.estrategia == i) & det.fecha.isin(ventana)].ticker)
        n = g[(g[col] >= umbral) & ~g.opa & ~g.index.isin(rec)].head(cfg["max_en_mensaje"])
        listas[i], nuevas[i] = g.head(100 if i == "general" else 60), n
        if i == "chicharros":
            ant[i] = puestos_chicharros(fecha, g)
        else:
            mejores |= set(g.index[:120])
            a = ayer["calor" if i == "general" else col].dropna()
            ant[i] = a[a > 0].rank(ascending=False, method="first").astype(int)
        if len(n):
            n = (n.reset_index(names="ticker")[["ticker", col, "precio"]].rename(columns={col: "nota"})
                 .assign(fecha=fecha, estrategia=i).round(4).reindex(columns=det.columns))
            det = pd.concat([det, n], ignore_index=True) if len(det) else n
        print(f"{i}: percentiles 50/90/95/99 {(fc if i == 'chicharros' else f)[col].quantile([.5, .9, .95, .99]).round(1).tolist()}, "
              f"{int((g[col] >= umbral).sum())} sobre {umbral}, {len(nuevas[i])} nuevas | "
              + ", ".join(f"{t} {x:.0f}" for t, x in g[col].head(8).items()))
    cierre, alto = p["Close"], p["High"]
    if fc is not None:
        mas = pc["Close"].columns.difference(cierre.columns)
        cierre, alto = cierre.join(pc["Close"][mas]), alto.join(pc["High"][mas])
    det = evaluar(det.reset_index(drop=True), cierre, alto)
    det.to_csv(DETEC, index=False)
    # Se guardan todas las que tienen opciones, y las mejores de cada estrategia aunque no las tengan.
    guardar_dia(f[f.nota_opciones.notna() | (f.puesto <= 200) | f.index.isin(mejores)], fecha)

    hist = previo.pivot_table(index="fecha", columns="ticker", values="nota_opciones") if len(previo) else pd.DataFrame()
    fichas = {}
    for t in dict.fromkeys(t for i, g in listas.items() if i != "chicharros" for t in g.index):
        r, act = f.loc[t], []
        for d, x in actividad[t].items():
            k = d.strftime("%Y-%m-%d")
            y = r.nota_opciones if k == fecha else (hist.at[k, t] if k in hist.index and t in hist else None)
            act.append([k, round(max(0 if pd.isna(x) else x, 0 if y is None or pd.isna(y) else y))])
        fichas[t] = {
            "n": str(r.nombre) if pd.notna(r.nombre) else "", "hoy": num(r.nota_hoy, 1), "per": num(r.persistencia, 1),
            "precio": num(r.precio, 2), "r1": num(r.ret1), "r5": num(r.ret5), "r20": num(r.ret20),
            "rvol": num(r.rvol, 2), "dac": num(r.dias_acum, 0), "vsb": num(r.vol_sube_baja, 2), "d60": num(r.dist60),
            "dmx": num(r.dist_max), "com": num(r.compresion, 3), "rv5": num(r.rvol5, 2), "cpo": num(r.cierre_pos, 2),
            "calls": num(r.call_vol, 0), "puts": num(r.put_vol, 0), "voi": num(r.call_voi, 3),
            "cuo": num(r.call_cuota, 3), "cpc": num(r.corto_pct), "cdi": num(r.corto_dias, 1), "cca": num(r.corto_cambio, 3), "cfe": r.corto_fecha, "oi": num(r.call_oi_cambio), "res": r.resultados, "act": act,
            "et": [n for n, s in (("Ya se ha movido", r.ya_movida), ("Cayendo", r.cayendo), ("Posible opa", r.opa)) if s],
            "cierres": [num(x, 2) for x in p["Close"][t].tail(60)]}

    if fc is not None:
        for t, r in listas["chicharros"].iterrows():
            fichas[t] = fichas.get(t, {}) | ficha_chicharro(t, r, pc, act_chi)

    def marcador(d):
        sale = []
        for n in (5, 10, 20):
            x = d.dropna(subset=[f"ret_{n}"])
            sale.append({"n": n, "casos": len(x), "media": num(x[f"ret_{n}"].mean()), "spy": num(x[f"spy_{n}"].mean()),
                         "gana": num((x[f"ret_{n}"] > x[f"spy_{n}"]).mean(), 3) if len(x) else None,
                         "toca": num((x[f"max_{n}"] >= .5).mean(), 3) if len(x) else None})
        return sale

    web = []
    for i in activas:
        e = ESTRATEGIAS[i]
        web.append({"id": i, "nombre": e["nombre"], "resumen": e["resumen"], "umbral": cfg["estrategias"][i]["umbral"],
                    "filas": [{"t": t, "p": k, "nota": num(r["e_" + i], 1), "ant": int(ant[i][t]) if t in ant[i].index else None,
                               "nuevo": t in nuevas[i].index, "mot": motivos(r, i)}
                              for k, (t, r) in enumerate(listas[i].iterrows(), 1)],
                    "marcador": marcador(det[det.estrategia == i])})
    WEB.write_text(json.dumps({
        "fecha": fecha, "hecho": datetime.now(ZoneInfo("UTC")).isoformat(timespec="minutes"), "huella": marca,
        "repo": os.getenv("GITHUB_REPOSITORY", ""), "sesiones": len(todas), "miradas": len(f), "con_opciones": len(od),
        "embudo": [uni.attrs.get("total"), len(uni), len(f), len(od)],
        "chi": [len(chi_todas), len(fc)] if fc is not None else None, "chi_todas": chi_todas if fc is not None else [],
        "todas": sorted(f.index), "opcs": sorted(od.index),
        "catalogo": {i: {k: e[k] for k in ("nombre", "resumen", "reglas")} for i, e in ESTRATEGIAS.items()},
        "dias": [d.strftime("%Y-%m-%d") for d in p["Close"].index[-60:]], "acciones": fichas, "estrategias": web,
        "detecciones": json.loads(det.sort_values(["fecha", "nota"], ascending=False).head(400).to_json(orient="records")),
    }, ensure_ascii=False, separators=(",", ":")))

    avisan = [i for i in activas if cfg["estrategias"][i]["avisar"]]
    if recalcular:
        print("Recalculado: no se manda mensaje.")
    elif any(len(nuevas[i]) for i in avisan) or cfg["telegram_modo"] == "siempre":
        telegram.enviar(mensaje(cfg, fecha, activas, avisan, listas, nuevas, len(od)))


def mensaje(cfg, fecha, activas, avisan, listas, nuevas, n_opc):
    e = html.escape
    lin = [f"<b>Radar de bolsa, {fecha[8:]}/{fecha[5:7]}</b>"]
    for i in avisan:
        col, nom = "e_" + i, e(ESTRATEGIAS[i]["nombre"])
        if len(nuevas[i]):
            lin.append(f"\n🔥 <b>{nom}: nuevas por encima de {cfg['estrategias'][i]['umbral']}</b>")
            for t, r in nuevas[i].iterrows():
                res = f" ⚠️ resultados el {r.resultados[8:]}/{r.resultados[5:7]}" if r.resultados else ""
                lin.append(f"<b>{e(t)}</b> {r[col]:.0f}/100, ${r.precio:.{2 if r.precio >= 1 else 3}f}{res}\n{e('; '.join(motivos(r, i)[:3]))}")
        elif cfg["telegram_modo"] == "siempre":
            lin.append(f"\n<b>{nom}</b>: nada nuevo. Las cinco primeras:")
            lin += [f"{k}. <b>{e(t)}</b> {r[col]:.0f}/100, ${r.precio:.{2 if r.precio >= 1 else 3}f}"
                    for k, (t, r) in enumerate(listas[i].head(5).iterrows(), 1)]
    otras = [f"{e(ESTRATEGIAS[i]['nombre'])} {len(nuevas[i])}" for i in activas if i not in avisan and len(nuevas[i])]
    if otras:
        lin.append("\nNuevas en otras estrategias: " + ", ".join(otras) + ".")
    if cfg["estrategias"].get("chicharros", {}).get("activa") and "chicharros" not in activas:
        lin.append("\nHoy ha fallado el escaneo de chicharros.")
    if not n_opc:
        lin.append("\nHoy no ha habido datos de opciones.")
    if PAGINA:
        lin.append(f'\n<a href="{e(PAGINA)}">Ver las tablas completas</a>')
    return "\n".join(lin)


if __name__ == "__main__":
    sys.exit(main())
