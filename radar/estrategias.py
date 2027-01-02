"""Las estrategias. Todas usan los mismos datos ya descargados; solo cambia cómo se puntúan (0 a 100).

Para añadir una: escribe su función, apúntala en ESTRATEGIAS y ponla en config.json.
Las reglas son razonadas, no están optimizadas con datos: el marcador dirá cuáles sirven.
"""
import numpy as np

from . import chicharros
from .notas import esc


def general(f):
    return f.calor


def acumulacion(f):
    n = 100 * (.60 * esc(f.dias_acum, 0, 5) + .25 * esc(f.vol_sube_baja.fillna(1), 1, 2.5)
               + .15 * (1 - esc(f.ret20.abs(), .05, .20)))
    return n * np.where(f.ya_movida, .3, 1) * np.where(f.cayendo, .6, 1)


def opciones(f):
    return f.nota_opciones          # vacío si a esa acción no se le han mirado las opciones


def ruptura(f):
    n = 100 * (.45 * esc(f.dist60, -.02, .01) + .35 * esc(f.rvol, 1.2, 3) + .20 * f.cierre_pos)
    return n.where(f.dist60 >= -.02, 0) * np.where(f.ret5 > .20, .5, 1)


def muelle(f):
    n = 100 * (.50 * (1 - esc(f.compresion, .4, 1)) + .30 * esc(f.dist_max, -.15, -.02)
               + .20 * (1 - esc(f.rvol5, .7, 1.2)))
    return n.where(f.sobre_media50, 0)


def squeeze(f):
    # Mitad combustible (cuántos cortos hay atrapados), mitad chispa (si el precio ya les aprieta).
    combustible = .35 * esc(f.corto_pct, .08, .30) + .15 * esc(f.corto_dias, 2, 8).fillna(0)
    chispa = (.20 * esc(f.rvol, 1.2, 3) + .15 * esc(f.ret5, 0, .10) + .15 * esc(f.dist60, -.10, .01))
    n = 100 * (combustible + chispa)
    return n.where(f.corto_pct >= .08) * np.where(f.ret5 < 0, .6, 1)


ESTRATEGIAS = {
    "general": dict(
        nombre="Radar general", funcion=general,
        resumen="La mezcla de todo: actividad de hoy y persistencia de los últimos 10 días.",
        reglas=["La mitad de la nota es la actividad de hoy: volumen de la acción y opciones call.",
                "La otra mitad es la persistencia: días con volumen alto y precio quieto, y actividad repetida en opciones.",
                "Resta si ya ha subido más de un 12 % en 5 días o un 35 % en 20, o si cae con fuerza."]),
    "acumulacion": dict(
        nombre="Acumulación silenciosa", funcion=acumulacion,
        resumen="Las dormidas: alguien compra durante días sin que el precio se mueva.",
        reglas=["60 %: días de los últimos 10 con volumen alto (1,4 veces lo normal) y el precio moviéndose menos de un 2,5 %.",
                "25 %: más volumen en los días que sube que en los que baja, en 20 días.",
                "15 %: el precio apenas ha cambiado en 20 días.",
                "Casi desaparece si la acción ya se ha disparado."]),
    "opciones": dict(
        nombre="Opciones call", funcion=opciones,
        resumen="Apuestas alcistas inusuales en derivados, aunque la acción no se mueva.",
        reglas=["30 %: volumen de calls frente a lo habitual en esa acción (necesita 5 días guardados; hasta entonces, frente a los contratos abiertos).",
                "25 %: volumen de calls frente a los contratos ya abiertos.",
                "25 %: calls frente a puts.",
                "20 %: calls por encima del precio actual, que solo ganan si sube.",
                "Con menos de 1.500 calls en el día la nota baja, y con menos de 200 es cero."]),
    "ruptura": dict(
        nombre="Ruptura de máximos", funcion=ruptura,
        resumen="Acciones que superan su máximo de 60 días con volumen: la que ya arranca.",
        reglas=["45 %: cierra por encima del máximo de los 60 días anteriores, o a menos de un 2 %.",
                "35 %: volumen de hoy frente a lo normal.",
                "20 %: cierra en la parte alta del día.",
                "La mitad de nota si ya ha subido más de un 20 % en 5 días."]),
    "muelle": dict(
        nombre="Muelle comprimido", funcion=muelle,
        resumen="El precio se mueve cada vez menos cerca de máximos, a la espera de decidirse.",
        reglas=["50 %: el rango de los últimos 10 días es estrecho frente al habitual de esa acción.",
                "30 %: está cerca de su máximo de 6 meses.",
                "20 %: el volumen se ha secado en los últimos 5 días.",
                "Solo cuentan las que están por encima de su media de 50 días, y se apartan las que tienen el precio clavado, señal de una opa ya pactada.",
                "No dice hacia dónde romperá: también puede ser hacia abajo."]),
    "squeeze": dict(
        nombre="Short squeeze", funcion=squeeze,
        resumen="Muchos apostando a la baja y el precio subiendo: si se ven obligados a recomprar, aceleran la subida.",
        reglas=["35 %: parte de las acciones en circulación que está vendida en corto. Solo se miran las que más tienen, y da el máximo con un 30 %.",
                "15 %: días que tardarían los cortos en recomprar con el volumen normal, de 2 a 8.",
                "20 %: volumen de hoy frente a lo normal.",
                "15 %: subida de los últimos 5 días. Si está cayendo, la nota baja un 40 %.",
                "15 %: cercanía al máximo de 60 días, donde más duele estar corto.",
                "Las posiciones cortas se publican dos veces al mes y con retraso: pueden haber cambiado. Se descartan las que pasan del 100 %, casi siempre un error.",
                "Muchos cortos también pueden significar que la empresa tiene problemas de verdad."]),
    "chicharros": dict(
        nombre="Chicharros dormidos", funcion=None,      # va aparte: otras acciones y otra nota (chicharros.py)
        resumen="Empresas diminutas que llevan semanas sin saltar y se parecen a las que luego explotaron.",
        reglas=["Mira todas las empresas de EE. UU. de menos de 300 millones, desde 10 centavos por acción.",
                "Dormida: en 20 sesiones no ha tocado +50 % en un día ni ha cerrado ninguno con +25 %.",
                "La nota sale de un estudio con dos años de datos, no de reglas a ojo. Lo que más pesa: un rango amplio en los últimos 20 días, que suela moverse mucho y que se negocie poco dinero.",
                "También suma estar hundida frente a su máximo y que el volumen empiece a despertar.",
                "Probada en un año que no había visto: las 25 primeras de cada día tocaron +50 % en los 5 días siguientes el 14 % de las veces, frente al 1,7 % de una cualquiera.",
                "Pero a 5 días la mayoría había bajado (mediana de −5,6 %) y una de cada cinco perdía más de un 20 %."]),
}


def puntuar(f, activas):
    """Añade una columna e_<id> por estrategia. Una posible opa cerrada no interesa en ninguna."""
    for i in activas:
        f["e_" + i] = ESTRATEGIAS[i]["funcion"](f)
        if i != "general":          # la general ya lo descuenta
            f["e_" + i] = f["e_" + i] * np.where(f.opa, .1, 1)
    return f


def motivos(r, i):
    if i == "chicharros":
        return chicharros.motivos(r)
    m = []
    pc = lambda x: f"{abs(x) * 100:.1f} %".replace(".", ",")
    x_ = lambda x: f"{x:.1f}x".replace(".", ",")
    if i == "ruptura":
        m.append(f"supera en un {pc(r.dist60)} su máximo de 60 días" if r.dist60 > 0
                 else f"a un {pc(r.dist60)} de su máximo de 60 días")
    if i == "muelle":
        m.append(f"se mueve un {r.compresion * 100:.0f} % de lo habitual en 10 días")
        m.append("en su máximo de 6 meses" if r.dist_max >= 0 else f"a un {pc(r.dist_max)} de su máximo de 6 meses")
        if r.rvol5 < .9:
            m.append(f"volumen de 5 días en {x_(r.rvol5)} lo normal")
    if i == "squeeze":
        m.append(f"{pc(r.corto_pct)} de las acciones en circulación, vendidas en corto")
        if r.corto_dias >= 2:
            m.append(f"los cortos tardarían {r.corto_dias:.1f} días en recomprar".replace(".", ","))
        if r.corto_cambio >= .1:
            m.append(f"cortos subiendo un {pc(r.corto_cambio)} en un mes")
        elif r.corto_cambio <= -.1:
            m.append(f"cortos bajando un {pc(r.corto_cambio)} en un mes")
        if r.ret5 > .03:
            m.append(f"sube un {pc(r.ret5)} en 5 días")
    if i in ("general", "acumulacion") and r.dias_acum >= 2:
        m.append(f"{int(r.dias_acum)} de 10 días con volumen alto y precio quieto")
    if i == "acumulacion" and r.vol_sube_baja >= 1.3:
        m.append(f"{x_(r.vol_sube_baja)} más volumen al subir que al bajar")
    if i != "muelle" and r.rvol >= 1.5:
        m.append(f"volumen {x_(r.rvol)} lo normal")
    if r.nota_opciones == r.nota_opciones:
        if r.call_rel >= 1.5:
            m.append(f"calls {x_(r.call_rel)} lo habitual")
        if r.call_cuota >= .7 and r.call_vol >= 500:
            m.append(f"{r.call_cuota * 100:.0f} % de las opciones son calls")
        if r.contrato:
            m.append(f"contrato {r.contrato}")
        if r.dias_oi >= 2:
            m.append(f"calls abiertas subiendo {int(r.dias_oi)} días")
    return m
