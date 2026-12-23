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
tope = [130]
def precios(ts):
    k = c.iloc[:tope[0]][[t for t in dict.fromkeys(ts) if t in c]]
    v = pd.DataFrame(vol, D, c.columns).loc[k.index, k.columns]
    if len(k.columns) > 1:
        k = k.copy(); k.iloc[-1, :300] = np.nan; v.iloc[-1, :300] = np.nan
    return {"Close": k, "High": k * 1.01, "Low": k * .99, "Volume": v}
def opciones(t, hoy, spot):
    x = 8 if t == "T000" else 1
    def b(k, v, oi, d=hoy):
        return pd.DataFrame({"vence": ["2027-01-15"], "strike": [k], "volume": [v], "openInterest": [oi],
                             "lastTradeDate": [pd.Timestamp(f"{d} 19:00", tz="UTC")]})
    calls = pd.concat([b(spot * 1.2, int(rng.integers(100, 900) * x), 2000), b(spot, 9999, 10, "2026-01-05")], ignore_index=True)
    r = fuentes.resumir(calls, b(45, 500, 2000), spot, hoy)
    assert r["call_vol"] < 9999, "volumen antiguo contado"
    return r
fuentes.precios, fuentes.opciones = precios, opciones
def mercado(cfg):
    u, i = pd.DataFrame({"nombre": "Empresa " + pd.Index(T), "sector": "Prueba", "cap": 1e9, "dinero": 1e8, "resultados": "2026-10-13"}, index=T), tope[0] - 1
    u["q_fecha"] = str(D[i].date())
    x = c.iloc[i][T]
    u["q_Close"], u["q_High"], u["q_Low"], u["q_Volume"] = x, x * 1.01, x * .99, vol[i, :N]
    return u
fuentes.mercado = mercado
m.DIARIO, m.DETEC, m.WEB = sal / "diario", sal / "det.csv", sal / "data.json"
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
# Repetir sin cambios no hace nada; con cambios recalcula sin pedir opciones ni mandar mensajes.
import json
antes, n = m.WEB.read_text(), len(enviados)
m.main(); assert m.WEB.read_text() == antes
def no(*a): raise AssertionError("no debe pedir opciones")
m.reloj = lambda: datetime(2026, 12, 23, 12, 0, tzinfo=m.NY)       # bolsa abierta
fuentes.opciones, m.huella = no, lambda: "otra"
m.main(); assert len(enviados) == n
a, b = json.loads(antes), json.loads(m.WEB.read_text())
assert a["estrategias"] == b["estrategias"] and a["detecciones"] == b["detecciones"], "recalcular cambia el resultado"
print(enviados[-1]); print("TODO BIEN")
