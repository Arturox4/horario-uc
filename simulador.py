"""
Simulador de toma de ramos: hace bajar las vacantes de cada seccion con el
tiempo (mas rapido en las secciones populares) y recalcula la recomendacion
del solver en cada paso, para ver cuando y como cambia.

Modelo (interpretacion mia, ajustable por CLI):
  - El tiempo avanza en pasos discretos (por ejemplo, horas desde que abre la
    toma de ramos).
  - En cada paso, cada seccion pierde Binomial(vacantes_disp, p) cupos, con
    p = min(1, tasa * popularidad).
  - popularidad = (fraccion libre promedio del ramo) / (fraccion libre de la
    seccion), acotada a [POP_MIN, POP_MAX]. Fraccion libre = disp / total.
    O sea: una seccion que ya se lleno mas que sus hermanas del mismo ramo se
    considera mas demandada y se sigue llenando mas rapido.
  - Todo es reproducible con --seed.

Uso:
    # una trayectoria, recalculando el top 1 en cada paso
    python simulador.py --pasos 12 --tasa 0.15 --seed 1

    # Monte Carlo: probabilidad de que la opcion inicial siga viable en el tiempo
    python simulador.py --pasos 12 --corridas 200
"""

from __future__ import annotations

import argparse
import copy
import random
import sys
from pathlib import Path

import solver

TASA_DEFAULT = 0.15
POP_MIN, POP_MAX = solver.POP_MIN, solver.POP_MAX


# ---------------------------------------------------------------- modelo

# Misma definicion que usa el solver para el puntaje de robustez.
calcular_popularidad = solver.calcular_popularidad


def _binomial(rng: random.Random, n: int, p: float) -> int:
    if n <= 0 or p <= 0:
        return 0
    if p >= 1:
        return n
    return sum(1 for _ in range(n) if rng.random() < p)


def avanzar_paso(secciones_por_ramo: dict, popularidad: dict, tasa: float, rng: random.Random) -> list:
    """Baja vacantes in place. Devuelve las secciones que se llenaron en este paso."""
    llenadas = []
    for secciones in secciones_por_ramo.values():
        for s in secciones:
            disp = s.get("vacantes_disp") or 0
            if disp <= 0:
                continue
            p = tasa * popularidad.get(s["nrc"], 1.0)
            s["vacantes_disp"] = disp - _binomial(rng, disp, p)
            if s["vacantes_disp"] <= 0:
                llenadas.append(s)
    return llenadas


def combo_viable(combo_nrcs: dict, secciones_por_ramo: dict) -> bool:
    """True si todas las secciones del combo (sigla -> nrc) siguen con cupo."""
    for sigla, nrc in combo_nrcs.items():
        sec = next((s for s in secciones_por_ramo[sigla] if s["nrc"] == nrc), None)
        if sec is None or (sec.get("vacantes_disp") or 0) <= 0:
            return False
    return True


def resolver(secciones_por_ramo: dict, config: dict, facilidad: dict | None = None):
    """Top 1 actual o None si no hay combinacion factible."""
    candidatos = solver.filtrar_candidatos(secciones_por_ramo, config.get("restricciones", {}))
    if any(not secs for secs in candidatos.values()):
        return None
    top = solver.top_combos(candidatos, config, n=1, facilidad=facilidad)
    return top[0] if top else None


def hay_alguna_combinacion(secciones_por_ramo: dict, config: dict) -> bool:
    candidatos = solver.filtrar_candidatos(secciones_por_ramo, config.get("restricciones", {}))
    if any(not secs for secs in candidatos.values()):
        return False
    # Backtracking con salida temprana (mascaras de topes del solver): basta con encontrar una.
    ctx = solver.Contexto(config)
    opciones = [[ctx.feat(r, s).ctrl for s in secs] for r, secs in candidatos.items()]

    def rec(i: int, ocupado: int) -> bool:
        if i == len(opciones):
            return True
        return any(not ctrl & ocupado and rec(i + 1, ocupado | ctrl) for ctrl in opciones[i])

    return rec(0, 0)


def _nrcs(combo: dict) -> dict:
    return {sigla: s["nrc"] for sigla, s in combo.items()}


# ---------------------------------------------------------- simulaciones

def simular_trayectoria(secciones_por_ramo: dict, config: dict, pasos: int, tasa: float, seed: int | None) -> list:
    """Una corrida. Devuelve una lista de eventos por paso (paso 0 = estado inicial)."""
    estado = copy.deepcopy(secciones_por_ramo)
    popularidad = calcular_popularidad(estado)
    rng = random.Random(seed)

    eventos = []
    anterior = None
    for paso in range(pasos + 1):
        llenadas = [] if paso == 0 else avanzar_paso(estado, popularidad, tasa, rng)
        mejor = resolver(estado, config)
        actual = _nrcs(mejor[3]) if mejor else None
        eventos.append({
            "paso": paso,
            "llenadas": [(s["sigla"], s["seccion"], s["nrc"]) for s in llenadas],
            # copia: las secciones del combo se siguen mutando en los pasos siguientes
            "top": copy.deepcopy(mejor),
            "cambio": paso > 0 and actual != anterior,
        })
        anterior = actual
        if mejor is None:
            break
    return eventos


def monte_carlo(secciones_por_ramo: dict, config: dict, pasos: int, tasa: float, corridas: int,
                seed: int | None, seguir: list[dict] | None = None) -> dict:
    """Probabilidad por paso de que cada combinacion de `seguir` siga viable y de que exista alguna.

    `seguir` es una lista de combos {ramo: nrc}; si es None se sigue solo la opcion 1 inicial.
    """
    inicial = resolver(secciones_por_ramo, config)
    if inicial is None:
        return {"inicial": None}
    seguir = seguir or [_nrcs(inicial[3])]
    popularidad = calcular_popularidad(secciones_por_ramo)
    rng = random.Random(seed)

    vivas = [[0] * (pasos + 1) for _ in seguir]
    alguna = [0] * (pasos + 1)
    for _ in range(corridas):
        estado = copy.deepcopy(secciones_por_ramo)
        sigue = [True] * len(seguir)
        sigue_alguna = True
        for paso in range(pasos + 1):
            if paso > 0:
                avanzar_paso(estado, popularidad, tasa, rng)
            for k, combo in enumerate(seguir):
                if sigue[k]:
                    sigue[k] = combo_viable(combo, estado)
                vivas[k][paso] += sigue[k]
            if sigue_alguna:
                sigue_alguna = hay_alguna_combinacion(estado, config)
            alguna[paso] += sigue_alguna
    prob_combos = [[v / corridas for v in serie] for serie in vivas]
    return {
        "inicial": inicial,
        "prob_combos": prob_combos,
        "prob_opcion1": prob_combos[0],
        "prob_alguna": [a / corridas for a in alguna],
    }


# ------------------------------------------------ simulacion por banners

def _tomados_por_banner(sec: dict, rng: random.Random) -> list[int]:
    """acum[b-1] = alumnos de la demanda de la seccion que inscribieron antes del banner b."""
    resto, resto_w, total = sec["_demanda"], 1.0, 0
    acum = [0]
    for w in sec["_pesos_banner"]:
        k = 0
        if resto > 0 and resto_w > 1e-12 and w > 0:
            k = rng.binomialvariate(resto, min(1.0, w / resto_w))
        resto -= k
        resto_w -= w
        total += k
        acum.append(total)
    return acum


def monte_carlo_banners(secciones_por_ramo: dict, config: dict, corridas: int, seed: int | None,
                        seguir: list[dict]) -> dict:
    """Por banner b (1..N): probabilidad de que cada combo de `seguir` ({ramo: nrc}) tenga
    cupo en TODAS sus secciones al inicio del banner b, y de que exista alguna combinacion.

    `secciones_por_ramo` es el estado final del semestre, anotado con solver.anotar_banners.
    """
    n = (solver.config_banners(config) or solver.BANNERS_DEFAULT)["total"]
    rng = random.Random(seed)
    vivas = [[0] * n for _ in seguir]
    alguna = [0] * n
    for _ in range(corridas):
        estado = {r: [dict(s) for s in secs] for r, secs in secciones_por_ramo.items()}
        acum = {id(s): _tomados_por_banner(s, rng) for secs in estado.values() for s in secs}
        por_nrc = {(r, s["nrc"]): s for r, secs in estado.items() for s in secs}
        hay = True
        for b in range(1, n + 1):
            for secs in estado.values():
                for s in secs:
                    s["vacantes_disp"] = max(0, s["_total"] - acum[id(s)][b - 1])
            for k, combo in enumerate(seguir):
                if all((por_nrc.get((r, nrc)) or {}).get("vacantes_disp", 0) > 0 for r, nrc in combo.items()):
                    vivas[k][b - 1] += 1
            if hay:  # si en un banner no hay ninguna, en los siguientes tampoco
                hay = hay_alguna_combinacion(estado, config)
            alguna[b - 1] += hay
    return {
        "prob_combos": [[v / corridas for v in serie] for serie in vivas],
        "prob_alguna": [a / corridas for a in alguna],
    }


def trayectoria_banners(secciones_por_ramo: dict, config: dict) -> list:
    """Mejor horario al inicio de cada banner, con los cupos ESPERADOS en ese momento."""
    n = (solver.config_banners(config) or solver.BANNERS_DEFAULT)["total"]
    eventos, anterior = [], None
    for b in range(1, n + 1):
        mejor = resolver(solver.estado_en_banner(secciones_por_ramo, b), config)
        actual = _nrcs(mejor[3]) if mejor else None
        eventos.append({"paso": b, "llenadas": [], "top": mejor, "cambio": b > 1 and actual != anterior})
        anterior = actual
    return eventos


# ------------------------------------------------------------------ CLI

def _linea_combo(combo: dict) -> str:
    return " + ".join(f"{solver.etiqueta(ramo, s)} s{s['seccion']}({s['vacantes_disp']})" for ramo, s in combo.items())


def imprimir_trayectoria(eventos: list) -> None:
    for ev in eventos:
        llenas = ", ".join(f"{sig} s{sec}" for sig, sec, _ in ev["llenadas"])
        if ev["top"] is None:
            print(f"Paso {ev['paso']:>2}: SIN COMBINACION FACTIBLE" + (f"  | se llenaron: {llenas}" if llenas else ""))
            continue
        total, _, _, combo = ev["top"]
        marca = " <-- CAMBIA" if ev["cambio"] else ""
        print(f"Paso {ev['paso']:>2}: {total:5.1f}  {_linea_combo(combo)}{marca}")
        if llenas:
            print(f"          se llenaron: {llenas}")


def imprimir_monte_carlo(res: dict, corridas: int) -> None:
    if res["inicial"] is None:
        print("No hay combinacion factible ni siquiera en el estado inicial.")
        return
    total, _, _, combo = res["inicial"]
    print(f"Opcion 1 inicial ({total:.1f}): {_linea_combo(combo)}")
    print(f"\n{corridas} corridas. Probabilidad por paso:\n")
    print("Paso  Opcion1 viable  Alguna combinacion")
    for paso, (p1, pa) in enumerate(zip(res["prob_opcion1"], res["prob_alguna"])):
        print(f"{paso:>4}  {p1:>13.0%}  {pa:>18.0%}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--data-dir", default=str(solver.DATA_DIR))
    ap.add_argument("--pasos", type=int, default=12)
    ap.add_argument("--tasa", type=float, default=TASA_DEFAULT,
                    help="fraccion de cupos que pierde por paso una seccion de popularidad promedio")
    ap.add_argument("--corridas", type=int, default=0,
                    help="si es > 0, corre Monte Carlo en vez de una sola trayectoria")
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

    config = solver.cargar_config(args.config)
    secciones = solver.cargar_todo(config, Path(args.data_dir))

    if args.corridas > 0:
        res = monte_carlo(secciones, config, args.pasos, args.tasa, args.corridas, args.seed)
        imprimir_monte_carlo(res, args.corridas)
    else:
        imprimir_trayectoria(simular_trayectoria(secciones, config, args.pasos, args.tasa, args.seed))


if __name__ == "__main__":
    main()
