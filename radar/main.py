"""Radar diario: mercado entero -> acciones con volumen raro -> opciones -> notas -> base de datos -> página y aviso."""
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

from . import fuentes, notas, telegram

RAIZ = Path(__file__).resolve().parent.parent
DIARIO, DETEC, WEB = RAIZ / "data/diario", RAIZ / "data/detecciones.csv", RAIZ / "docs/data.json"
NY = ZoneInfo("America/New_York")
PAGINA = os.getenv("PAGINA", "")
COLS = ["fecha", "ticker", "puesto", "calor", "nota_hoy", "persistencia", "nota_accion", "nota_opciones", "precio",
        "ret1", "ret5", "ret20", "rvol", "dias_acum", "dias_opc", "dias_oi", "call_vol", "put_vol", "call_oi",
        "put_oi", "call_oi_cambio", "call_rel", "otm_pct", "oi_venc", "contrato"]


def leer_previo(antes_de):
    fs = sorted(DIARIO.glob("*.csv"))[-3:]
    if not fs:
        return pd.DataFrame(columns=COLS)
    d = pd.concat([pd.read_csv(f, keep_default_na=False, na_values=[""]) for f in fs])
    return d[d.fecha < antes_de]


def guardar_dia(f, fecha):
    ruta = DIARIO / f"{fecha[:7]}.csv"
    n = f.reset_index(names="ticker").assign(fecha=fecha)[COLS].round(4)
    if ruta.exists():
        v = pd.read_csv(ruta, keep_default_na=False, na_values=[""])
        v = v[v.fecha != fecha]
        n = pd.concat([v, n]) if len(v) else n
    n.to_csv(ruta, index=False)


def leer_detec():
    if DETEC.exists():
        return pd.read_csv(DETEC, keep_default_na=False, na_values=[""])
    return pd.DataFrame(columns=["fecha", "ticker", "calor", "precio"]
                        + [f"{q}_{n}" for n in (5, 10, 20) for q in ("ret", "spy")])


def evaluar(det, cierre):
    """Qué hizo cada detección a 5, 10 y 20 sesiones, y qué hizo el S&P 500 en el mismo tiempo."""
    dias = [d.strftime("%Y-%m-%d") for d in cierre.index]
    for i, r in det.iterrows():
        if r.fecha not in dias or r.ticker not in cierre:
            continue
        a = dias.index(r.fecha)
        for n in (5, 10, 20):
            if pd.isna(r[f"ret_{n}"]) and a + n < len(dias):
                for q, t in (("ret", r.ticker), ("spy", "SPY")):
                    det.loc[i, f"{q}_{n}"] = round(cierre[t].iloc[a + n] / cierre[t].iloc[a] - 1, 4)
    return det


def motivos(r):
    m = []
    if r.dias_acum >= 2:
        m.append(f"{int(r.dias_acum)} de 10 días con volumen alto y precio quieto")
    if r.rvol >= 1.5:
        m.append(f"volumen {r.rvol:.1f}x lo normal")
    if pd.notna(r.nota_opciones):
        if r.call_rel >= 1.5:
            m.append(f"calls {r.call_rel:.1f}x lo habitual")
        if r.call_cuota >= .7 and r.call_vol >= 500:
            m.append(f"{r.call_cuota:.0%} de las opciones son calls")
        if r.contrato:
            m.append(f"contrato {r.contrato}")
        if r.dias_oi >= 2:
            m.append(f"calls abiertas subiendo {int(r.dias_oi)} días")
    return m


def main():
    cfg = json.loads((RAIZ / "config.json").read_text())
    forzar = os.getenv("FORZAR", "") == "true"
    ahora = datetime.now(NY)

    spy = fuentes.precios(["SPY"])["Close"]
    abierto = ahora.weekday() < 5 and hora(9, 25) <= ahora.time() <= hora(16, 20)
    if abierto and spy.index[-1].date() == ahora.date():
        print("La bolsa está abierta: los datos de hoy están a medias. No se hace nada.")
        return
    fecha = spy.index[-1].strftime("%Y-%m-%d")
    ruta = DIARIO / f"{fecha[:7]}.csv"
    if ruta.exists() and not forzar and fecha in set(pd.read_csv(ruta, usecols=["fecha"]).fecha):
        print(f"La sesión {fecha} ya estaba hecha.")
        return
    print("Sesión:", fecha)

    previo, det = leer_previo(fecha), leer_detec()
    det = det[det.fecha != fecha]
    uni = fuentes.mercado(cfg)
    vivas = det[det.ret_20.isna()].ticker.tolist()
    lista = uni.index[:cfg["max_acciones"]].tolist() + cfg["lista_fija"] + vivas + ["SPY"]
    p = fuentes.precios(lista)
    # Solo sesiones cerradas, según el SPY pedido al principio: a primera hora Yahoo
    # ya puede traer una fila de hoy, a medias, para algunas acciones.
    print("Últimas filas:", {d.strftime("%Y-%m-%d"): int(n) for d, n in p["Close"].tail(3).notna().sum(axis=1).items()})
    p = {k: v.reindex(spy.index) for k, v in p.items()}
    q = uni[uni.q_fecha == fecha]
    faltan = [t for t in p["Close"].columns[p["Close"].iloc[-1].isna()] if t in q.index]
    for k in p:
        p[k] = p[k].astype(float)
        p[k].loc[p[k].index[-1], faltan] = pd.to_numeric(q.loc[faltan, "q_" + k]).values
    print(f"Última sesión completada con la cotización en {len(faltan)} acciones")
    if p["Close"].iloc[-1].notna().mean() < .8:
        raise RuntimeError("Faltan los precios de la última sesión en muchas acciones")
    f, actividad = notas.acciones(p)
    f = f.drop(index="SPY", errors="ignore")
    print(f"Con precios válidos: {len(f)}")
    if len(f) < 300:
        raise RuntimeError(f"Solo {len(f)} acciones con datos: no es fiable, no se publica")

    # A quién se le miran las opciones: fijas, las calientes de estos días, las que
    # acumulan, las de volumen raro y las más negociadas (por si solo se mueven en opciones).
    cal = []
    if len(previo):
        cal = (previo[previo.fecha.isin(sorted(previo.fecha.unique())[-5:])]
               .groupby("ticker").calor.max().nlargest(90).index.tolist())
    f2 = f[~f.opa]
    orden = (cfg["lista_fija"] + cal + f2.assign(x=f2.dias_acum * 12 + f2.nota_accion).nlargest(170, "x").index.tolist()
             + uni.index[:100].tolist() + f2.nlargest(300, "nota_accion").index.tolist())
    orden = [t for t in dict.fromkeys(orden) if t in f.index][:cfg["max_opciones"]]
    ses = datetime.strptime(fecha, "%Y-%m-%d").date()
    with ThreadPoolExecutor(cfg["hilos_opciones"]) as ex:
        res = dict(zip(orden, ex.map(lambda t: fuentes.opciones(t, ses, f.precio[t]), orden)))
    ops = {t: o for t, o in res.items() if isinstance(o, dict)}
    print(f"Opciones: {len(ops)} de {len(orden)} cadenas; {sum(o is None for o in res.values())} sin opciones; "
          f"errores {dict(Counter(o for o in res.values() if isinstance(o, str)))}")
    campos = ["call_vol", "put_vol", "call_oi", "put_oi", "otm_pct", "oi_venc", "contrato"]
    od = pd.DataFrame.from_dict(ops, orient="index").reindex(columns=campos)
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
    for c in f.columns.difference(["contrato", "oi_venc", "opa"]):
        f[c] = pd.to_numeric(f[c], errors="coerce")
    f = notas.calor(f, previo)
    f = f.join(uni[["nombre", "sector", "cap"]])

    # Resultados dentro de los próximos 10 días naturales
    lim = (ses + timedelta(days=10)).isoformat()
    r = uni.resultados.reindex(f.index)
    f["resultados"] = r.where((r > fecha) & (r <= lim), "").fillna("").astype(str)

    # Detecciones nuevas
    todas = sorted(set(previo.fecha)) + [fecha]
    recientes = set(det[det.fecha.isin(todas[-cfg["dias_sin_repetir_aviso"]:])].ticker)
    nuevas = f[(f.calor >= cfg["umbral_aviso"]) & ~f.opa & ~f.index.isin(recientes)].head(cfg["max_en_mensaje"])
    if len(nuevas):
        n = nuevas.reset_index(names="ticker")[["ticker", "calor", "precio"]].assign(fecha=fecha).round(4)
        det = pd.concat([det, n]).reset_index(drop=True) if len(det) else n.reindex(columns=det.columns)
    det = evaluar(det.reset_index(drop=True), p["Close"])
    det.to_csv(DETEC, index=False)
    # Se guardan todas las que tienen opciones, y además las mejores aunque no las tengan.
    guardar_dia(f[f.nota_opciones.notna() | (f.puesto <= 200)], fecha)

    ant = previo[previo.fecha == previo.fecha.max()].set_index("ticker").puesto if len(previo) else pd.Series(dtype=float)
    hist = previo.pivot_table(index="fecha", columns="ticker", values="nota_opciones") if len(previo) else pd.DataFrame()
    filas = []
    for t, r in f.head(100).iterrows():
        act = []
        for d, x in actividad[t].items():
            k = d.strftime("%Y-%m-%d")
            y = r.nota_opciones if k == fecha else (hist.at[k, t] if k in hist.index and t in hist else None)
            act.append([k, round(max(0 if pd.isna(x) else x, 0 if y is None or pd.isna(y) else y))])
        et = [n for n, s in (("Ya se ha movido", r.ya_movida), ("Cayendo", r.cayendo), ("Posible opa", r.opa)) if s]
        num = lambda x, d=4: None if pd.isna(x) else round(float(x), d)
        filas.append({
            "t": t, "n": str(r.nombre) if pd.notna(r.nombre) else "", "s": str(r.sector) if pd.notna(r.sector) else "",
            "p": int(r.puesto), "ant": int(ant[t]) if t in ant.index else None,
            "calor": num(r.calor, 1), "hoy": num(r.nota_hoy, 1), "per": num(r.persistencia, 1),
            "na": num(r.nota_accion, 1), "no": num(r.nota_opciones, 1), "precio": num(r.precio, 2),
            "r1": num(r.ret1), "r5": num(r.ret5), "r20": num(r.ret20), "rvol": num(r.rvol, 2),
            "calls": num(r.call_vol, 0), "puts": num(r.put_vol, 0), "oi": num(r.call_oi_cambio),
            "nuevo": t in nuevas.index, "et": et, "res": r.resultados, "mot": motivos(r), "act": act,
            "cierres": [num(x, 2) for x in p["Close"][t].tail(60)]})
    marc = []
    for n in (5, 10, 20):
        x = det.dropna(subset=[f"ret_{n}"])
        marc.append({"n": n, "casos": len(x), "media": round(x[f"ret_{n}"].mean(), 4) if len(x) else None,
                     "spy": round(x[f"spy_{n}"].mean(), 4) if len(x) else None,
                     "gana": round((x[f"ret_{n}"] > x[f"spy_{n}"]).mean(), 3) if len(x) else None})
    WEB.write_text(json.dumps({
        "fecha": fecha, "hecho": datetime.now(ZoneInfo("UTC")).isoformat(timespec="minutes"),
        "sesiones": len(todas), "miradas": len(f), "con_opciones": len(od), "umbral": cfg["umbral_aviso"],
        "dias": [d.strftime("%Y-%m-%d") for d in p["Close"].index[-60:]], "filas": filas, "marcador": marc,
        "detecciones": json.loads(det.sort_values("fecha", ascending=False).head(200).to_json(orient="records")),
    }, ensure_ascii=False, separators=(",", ":")))

    if len(nuevas) or cfg["telegram_modo"] == "siempre":
        e = html.escape
        lin = [f"<b>Radar de bolsa, {fecha[8:]}/{fecha[5:7]}</b>"]
        if len(nuevas):
            lin.append(f"\n🔥 <b>Nuevas por encima de {cfg['umbral_aviso']}</b>")
            for t, r in nuevas.iterrows():
                res = f" ⚠️ resultados el {r.resultados[8:]}/{r.resultados[5:7]}" if r.resultados else ""
                lin.append(f"<b>{e(t)}</b> {r.calor:.0f}/100, ${r.precio:.2f}{res}\n{e('; '.join(motivos(r)[:3]))}")
        else:
            lin.append("\nHoy nada nuevo por encima del umbral. Las cinco primeras:")
            lin += [f"{int(r.puesto)}. <b>{e(t)}</b> {r.calor:.0f}/100, ${r.precio:.2f}" for t, r in f.head(5).iterrows()]
        if not len(od):
            lin.append("\nHoy no ha habido datos de opciones.")
        if PAGINA:
            lin.append(f'\n<a href="{e(PAGINA)}">Ver la tabla completa</a>')
        telegram.enviar("\n".join(lin))
    print(f.head(25)[["calor", "nota_hoy", "persistencia", "nota_accion", "nota_opciones", "rvol", "dias_acum",
                      "ret5", "opa"]].round(2).to_string())
    print("Calor, percentiles 50/90/95/99:", f.calor.quantile([.5, .9, .95, .99]).round(1).tolist(),
          "| nuevas:", len(nuevas))


if __name__ == "__main__":
    sys.exit(main())
