"""Prueba sin red, con un mercado inventado. Uso: python -m tests.simulado <carpeta de salida>"""
import sys
from pathlib import Path
import numpy as np
import pandas as pd
from radar import fuentes, main as m, telegram

sal = Path(sys.argv[1]); (sal / "diario").mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(1)
N = 420
T = [f"T{i:03d}" for i in range(N)]
D = pd.bdate_range("2026-03-02", periods=160)
r = rng.normal(0, .015, (160, N + 1)); vol = rng.lognormal(14, .35, (160, N + 1))
r[-60:, 0] = rng.normal(0, .004, 60); vol[-12:, 0] *= 3           # T000: dormida que acumula
r[-40, 1] = .3; r[-39:, 1] = rng.normal(0, .001, 39); vol[-12:, 1] *= 3  # T001: opa
r[-1, 3] = .05; vol[-1, 3] *= 4; r[-75:-1, 3] = rng.normal(0, .003, 74)   # T003: rompe
r[-3:, 2] = .1; vol[-3:, 2] *= 5                                    # T002: ya disparada
c = pd.DataFrame(50 * np.exp(np.cumsum(r, 0)), D, T + ["SPY"])
# Chicharros: C001 muy movida, hundida y con split inverso; C002 explota el último día; el resto, tranquilos.
C = [f"C{i:03d}" for i in range(40)]
rc = rng.normal(0, .01, (160, 40)); rc[:, 1] = np.clip(rng.normal(-.02, .07, 160), -.3, .12); rc[-6:, 1] = -.03; rc[-1, 2] = .6
c = c.join(pd.DataFrame(5 * np.exp(np.cumsum(rc, 0)), D, C))
vol = np.column_stack([vol, rng.lognormal(11, .4, (160, 40))]); vol[:, N + 2] *= 20
tope, HUECO = [130], None
def por_horas(ts):
    k = c.iloc[max(0, tope[0] - 5):tope[0]][[t for t in dict.fromkeys(ts) if t in c]]
    v = pd.DataFrame(vol, D, c.columns).loc[k.index, k.columns]
    return {"Close": k, "High": k * 1.01, "Low": k * .99, "Volume": v * .6}
def precios(ts, periodo="6mo", splits=False):
    k = c.iloc[:tope[0]][[t for t in dict.fromkeys(ts) if t in c]]
    v = pd.DataFrame(vol, D, c.columns).loc[k.index, k.columns]
    if len(k.columns) > 1:
        k = k.copy(); k.iloc[-1, :300] = np.nan; v.iloc[-1, :300] = np.nan
    if HUECO in k.index:              # Yahoo pierde un día entero
        k, v = k.drop(HUECO), v.drop(HUECO)
    x = {"Close": k, "High": k * 1.01, "Low": k * .99, "Volume": v}
    if splits:
        x["Stock Splits"] = k * 0.0
        if "C001" in k:
            x["Stock Splits"].iloc[-30, k.columns.get_loc("C001")] = .1
    return x
def opciones(t, hoy, spot):
    x = 8 if t == "T000" else 1
    def b(k, v, oi, d=hoy):
        return pd.DataFrame({"vence": ["2027-01-15"], "strike": [k], "volume": [v], "openInterest": [oi],
                             "lastTradeDate": [pd.Timestamp(f"{d} 19:00", tz="UTC")]})
    calls = pd.concat([b(spot * 1.2, int(rng.integers(100, 900) * x), 2000), b(spot, 9999, 10, "2026-01-05")], ignore_index=True)
    r = fuentes.resumir(calls, b(45, 500, 2000), spot, hoy)
    assert r["call_vol"] < 9999, "volumen antiguo contado"
    return r
fuentes.precios, fuentes.opciones, fuentes.por_horas = precios, opciones, por_horas
def mercado(cfg):
    u, i = pd.DataFrame({"nombre": "Empresa " + pd.Index(T), "sector": "Prueba", "cap": 1e9, "dinero": 1e8, "resultados": "2026-10-13"}, index=T), tope[0] - 1
    u["q_fecha"] = str(D[i].date())
    x = c.iloc[i][T]
    u["q_Close"], u["q_High"], u["q_Low"], u["q_Volume"] = x, x * 1.01, x * .99, vol[i, :N]
    return u
fuentes.mercado = mercado
def pequenas(cfg):
    i = tope[0] - 1; x = c.iloc[i][C]
    return pd.DataFrame({"nombre": "Chicharro", "cap": 2e7, "acciones": 4e6, "resultados": "2026-10-13", "q_fecha": str(D[i].date()),
                         "q_Close": x, "q_High": x * 1.01, "q_Low": x * .99, "q_Volume": vol[i, N + 1:]}, index=C)
fuentes.pequenas = pequenas
fuentes.muy_cortas = lambda cfg: ["T003", "T010", "T011", "NOEXISTE"]
pedidas = []
def cortos(t):
    pedidas.append(t)
    return {"T011": "YFError"}.get(t) or {"corto_pct": .3, "corto_dias": 7, "corto_acc": 120, "corto_antes": 100, "corto_fecha": "2026-11-30"}
fuentes.cortos = cortos
m.PRECIOS, m.CORTOS = sal / "precios", sal / "cortos.csv"
m.DIARIO, m.DETEC, m.WEB = sal / "diario", sal / "det.csv", sal / "data.json"
# Configuración propia, con una nota mínima baja para que haya detecciones de chicharros que evaluar
import json
cfg = json.loads((m.RAIZ / "config.json").read_text()); cfg["estrategias"]["chicharros"]["umbral"] = 5
(sal / "config.json").write_text(json.dumps(cfg)); m.RAIZ = sal
enviados = []; telegram.enviar = enviados.append
from datetime import datetime
m.reloj = lambda: datetime(2026, 12, 23, 18, 0, tzinfo=m.NY)       # bolsa cerrada
for tope[0] in range(130, 161):
    m.main()
f = pd.concat([pd.read_csv(x) for x in sorted(m.DIARIO.glob("*.csv"))])
u = f[f.fecha == f.fecha.max()].set_index("ticker")
assert u.loc["T000", "puesto"] == 1, "la dormida debería ir primera"
assert "T001" not in set(pd.read_csv(m.DETEC).ticker), "la opa no debe avisar"
assert f.groupby("fecha").ticker.apply(lambda s: s.is_unique).all()
assert f.fecha.nunique() == 31 and pd.read_csv(m.DETEC).ret_5.notna().any()
assert u.e_ruptura.idxmax() == "T003", "la que rompe debería ir primera en ruptura"
assert (u.loc["T001", ["e_acumulacion", "e_muelle"]] < 15).all(), "la opa no debe salir en ninguna"
assert u.e_squeeze.idxmax() == "T003" and u.e_squeeze.notna().sum() == 2, "squeeze"
assert pedidas.count("T003") == 1, "los cortos se deben guardar y no volver a pedir"
w = __import__("json").loads(m.WEB.read_text()); chi = [e for e in w["estrategias"] if e["id"] == "chicharros"][0]
assert chi["filas"][0]["t"] == "C001", "la movida y hundida debería ir primera"
assert "C002" not in {x["t"] for x in chi["filas"]} and not {x["t"] for e in w["estrategias"][:6] for x in e["filas"]} & set(C)
assert w["acciones"]["C001"]["sin"] == 1 and chi["filas"][0]["ant"]
dd = pd.read_csv(m.DETEC); assert dd[dd.estrategia == "chicharros"].max_5.notna().any(), "los chicharros se evalúan"
# Repetir sin cambios no hace nada; con cambios recalcula sin pedir opciones ni mandar mensajes.
import json
antes, n = m.WEB.read_text(), len(enviados)
m.main(); assert m.WEB.read_text() == antes
def no(*a): raise AssertionError("no debe pedir opciones")
m.reloj = lambda: datetime(2026, 12, 23, 12, 0, tzinfo=m.NY)       # bolsa abierta
fuentes.opciones, m.huella = no, lambda: "otra"
m.main(); assert len(enviados) == n
a, b = json.loads(antes), json.loads(m.WEB.read_text())
for x, y in zip(a["estrategias"], b["estrategias"]):      # solo se admite la diferencia de redondear lo guardado
    y = {z["t"]: z["nota"] for z in y["filas"]}
    assert all(abs(z["nota"] - y[z["t"]]) < .3 for z in x["filas"][:20]), "recalcular cambia el resultado"
claves = lambda d: {(x["fecha"], x["estrategia"], x["ticker"]) for x in d["detecciones"]}
assert claves(a) == claves(b)
# Con el último día perdido en el histórico, y con y sin precios propios, sale casi lo mismo.
import shutil
HUECO, buena = D[159], {x["t"]: x["nota"] for x in a["estrategias"][3]["filas"]}
for n, borrar in enumerate((False, True)):
    if borrar:
        shutil.rmtree(m.PRECIOS)
    fuentes.mercado = lambda cfg: mercado(cfg).assign(q_fecha="2030-01-01")
    m.huella = lambda: f"hueco{n}"
    m.main()
    z = {x["t"]: x["nota"] for x in json.loads(m.WEB.read_text())["estrategias"][3]["filas"]}
    assert all(abs(z[t] - buena[t]) < 1 for t in list(buena)[:20]), "tapar el hueco cambia las notas"
print(enviados[-1]); print("TODO BIEN")
