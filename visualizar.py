"""
Genera una pagina HTML (un solo archivo, sin dependencias) para ver los
mejores horarios que encuentra el solver y el backtest de la toma de ramos:

  - Pestanas con el top N por puntaje, mas la mejor opcion para cada sigla de
    los ramos con `opciones` (ej. cada optativo biologico), para compararlas.
  - Grilla semanal por opcion, NRCs para copiar, plan B y puntaje desglosado.
  - Simulacion (simulador.py): probabilidad de que cada opcion siga viable a
    medida que se llenan las secciones, y una trayectoria paso a paso de como
    cambia la recomendacion.

Uso:
    python visualizar.py --abrir
    python visualizar.py --top 5 --pasos 12 --tasa 0.15 --corridas 200 --seed 1
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import webbrowser
from pathlib import Path

import simulador
import solver

# Combinaciones del ranking que se embeben en la pagina para el boton "se lleno".
RANKING_EMBEBIDO = 3000

# Horario de modulos UC vigente desde 2023-2 (modulos de 70 min).
MODULO_HORA = {
    1: "08:20–09:30", 2: "09:40–10:50", 3: "11:00–12:10", 4: "12:20–13:30",
    5: "14:50–16:00", 6: "16:10–17:20", 7: "17:30–18:40", 8: "18:50–20:00",
    9: "20:10–21:20",
}
DIA_NOMBRE = {"L": "Lunes", "M": "Martes", "W": "Miércoles", "J": "Jueves", "V": "Viernes", "S": "Sábado"}
TIPO_NOMBRE = {"CLAS": "Cátedra", "AYU": "Ayudantía", "LAB": "Laboratorio", "TAL": "Taller",
               "TER": "Terreno", "PRA": "Práctica", "TES": "Tesis", "SUP": "Supervisión"}


def _seccion_dict(ramo: str, s: dict, config: dict) -> dict:
    return {
        "ramo": ramo,
        "sigla": s.get("sigla", ramo),
        "nombre": " ".join((s.get("nombre") or "").split()),
        "seccion": s["seccion"],
        "nrc": s["nrc"],
        "profesores": s.get("profesores") or [],
        "disp": s.get("vacantes_disp"),
        "total": s.get("vacantes_total"),
        "prob": s.get("prob_banner"),
        "trivial": bool((config["ramos"].get(ramo) or {}).get("trivial")),
        "resena": (config.get("_resenas") or {}).get(s.get("sigla", ramo)),
        # inv: bloque invisible para el puntaje (config `invisibles`), se dibuja atenuado
        "bloques": [{**b, "inv": solver.es_invisible(ramo, s.get("sigla", ramo), b["tipo"], config)}
                    for b in s["bloques"] if isinstance(b.get("modulo"), int)],
    }


def describir_invisibles(config: dict) -> str:
    """Texto corto con las reglas `invisibles` del config, ej. 'ayudantías, LAB de MAT1630'."""
    partes = []
    for r in config.get("invisibles") or []:
        tipo = TIPO_NOMBRE.get(r.get("tipo"), r.get("tipo") or "todo").lower()
        if "sigla" in r:
            partes.append(f"{tipo} de {r['sigla']}")
        else:
            partes.append({"ayudantía": "ayudantías", "laboratorio": "laboratorios"}.get(tipo, tipo) + " (todas)")
    return ", ".join(partes) or "nada"


def elegir_opciones(ranking: list, config: dict, top_n: int, max_extra_por_ramo: int = 4) -> list:
    """Top N por puntaje + la mejor combinacion de cada sigla de los ramos con opciones.

    `ranking` es [(total, combo)] ordenado. Para ramos con muchas opciones (ej. 39
    teologicos) solo se agregan las `max_extra_por_ramo` mejores siglas que faltan.
    """
    elegidos = [(f"Opción {i + 1}", False, e) for i, e in enumerate(ranking[:top_n])]
    for ramo, cfg in config["ramos"].items():
        if not (cfg or {}).get("opciones") or (cfg or {}).get("trivial"):
            continue
        presentes = {e[1][ramo]["sigla"] for _, _, e in elegidos}
        agregados = 0
        for total, combo in ranking:  # ya viene ordenado: la primera vez que aparece una sigla es su mejor
            sigla = combo[ramo]["sigla"]
            if sigla in presentes:
                continue
            elegidos.append((f"Mejor con {sigla}", True, (total, combo)))
            presentes.add(sigla)
            agregados += 1
            if agregados >= max_extra_por_ramo:
                break
    return elegidos


def armar_datos(config: dict, data_dir: Path, top_n: int, pasos: int, tasa: float,
                corridas: int, seed: int | None, semestre: str | None = None) -> dict:
    secciones = solver.cargar_todo(config, data_dir)
    cfg_b = solver.config_banners(config)
    base = secciones
    if cfg_b:
        # Los datos son el estado FINAL del semestre: se reconstruye lo que habria
        # en tu banner y las opciones se calculan sobre eso.
        solver.anotar_banners(secciones, config)
        base = solver.estado_en_banner(secciones, cfg_b["mio"])
    candidatos = solver.filtrar_candidatos(base, config.get("restricciones", {}))
    vacios = [r for r, secs in candidatos.items() if not secs]

    opciones, simulacion = [], None
    tabla_secciones: list = []
    ranking_embebido: list = []
    if not vacios:
        ctx = solver.Contexto(config, solver.calcular_popularidad(candidatos))
        ranking = solver.ranking(candidatos, config, ctx=ctx)
        elegidos = elegir_opciones(ranking, config, top_n)

        # Para el boton "se lleno": las mejores RANKING_EMBEBIDO combinaciones, con
        # sus secciones en una tabla aparte (sin repetir) para que pese poco.
        tabla_idx: dict = {}
        for tot, combo in ranking[:RANKING_EMBEBIDO]:
            for r, s in combo.items():
                clave = (r, s["nrc"])
                if clave not in tabla_idx:
                    tabla_idx[clave] = len(tabla_idx)
                    tabla_secciones.append(_seccion_dict(r, s, config))
            ranking_embebido.append([round(tot, 1), [tabla_idx[(r, s["nrc"])] for r, s in combo.items()]])

        for etiqueta, extra_flag, (_, combo) in elegidos:
            total, desglose, extra = solver.puntaje(combo, candidatos, config, ctx=ctx)
            planes = {}
            for ramo in combo:
                b = solver.plan_b(combo, ramo, candidatos, config)
                planes[ramo] = _seccion_dict(ramo, b, config) if b else None
            opciones.append({
                "etiqueta": etiqueta,
                "extra": extra_flag,
                "total": round(total, 1),
                "desglose": {k: round(v, 1) for k, v in desglose.items()},
                "secciones": [_seccion_dict(r, s, config) for r, s in combo.items()],
                "plan_b": planes,
            })

        if corridas > 0 and opciones:
            seguir = [{s["ramo"]: s["nrc"] for s in op["secciones"]} for op in opciones]
            if cfg_b:
                mc = simulador.monte_carlo_banners(secciones, config, corridas, seed, seguir)
                tray = simulador.trayectoria_banners(secciones, config)
                modo = {"modo": "banners", "pasos": cfg_b["total"] - 1, "mio": cfg_b["mio"],
                        "n": cfg_b["total"], "sobredemanda": cfg_b["sobredemanda"],
                        "perfiles": cfg_b.get("perfiles") or {}}
            else:
                mc = simulador.monte_carlo(secciones, config, pasos, tasa, corridas, seed, seguir=seguir)
                tray = simulador.simular_trayectoria(secciones, config, pasos, tasa, seed)
                modo = {"modo": "pasos", "pasos": pasos}
            for op, serie in zip(opciones, mc["prob_combos"]):
                op["supervivencia"] = [round(p, 3) for p in serie]
            simulacion = {
                **modo, "tasa": tasa, "corridas": corridas, "seed": seed,
                "alguna": [round(p, 3) for p in mc["prob_alguna"]],
                "trayectoria": [{
                    "paso": ev["paso"],
                    "cambio": ev["cambio"],
                    "llenadas": [f"{sig} s{sec}" for sig, sec, _ in ev["llenadas"]],
                    "total": round(ev["top"][0], 1) if ev["top"] else None,
                    "secciones": [{"ramo": r, "sigla": s.get("sigla", r), "seccion": s["seccion"],
                                   "nrc": s["nrc"], "disp": s.get("vacantes_disp")}
                                  for r, s in ev["top"][3].items()] if ev["top"] else [],
                } for ev in tray],
            }

    jsons = [Path(data_dir) / f"{s}.json" for r, c in config["ramos"].items() for s in solver.siglas_de(r, c)]
    fechas = [p.stat().st_mtime for p in jsons if p.exists()]
    return {
        "ramos": list(config["ramos"].keys()),
        "semestre": str(semestre or config.get("semestre", "2026-2")),
        "invisibles_txt": describir_invisibles(config),
        "opciones": opciones,
        "simulacion": simulacion,
        "tabla_secciones": tabla_secciones,
        "ranking": ranking_embebido,
        "sin_candidatos": vacios,
        "riesgo_umbral": solver.RIESGO_UMBRAL,
        "generado": dt.datetime.now().strftime("%d-%m-%Y %H:%M"),
        "datos_fecha": dt.datetime.fromtimestamp(max(fechas)).strftime("%d-%m-%Y %H:%M") if fechas else None,
        "modulo_hora": MODULO_HORA,
        "dia_nombre": DIA_NOMBRE,
        "tipo_nombre": TIPO_NOMBRE,
    }


PLANTILLA = r"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Horarios UC</title>
<style>
:root {
  color-scheme: light;
  --bg: #f6f5f1; --panel: #fcfcfb; --ink: #1d1d1b; --muted: #6b6a64; --line: #e3e1da; --grid: #ecebe6;
  --accent: #1f5fbf; --warn: #b4441c; --warn-bg: #fbe9e1; --ok: #2c7a4b;
  --c0: #2f6fdb; --c1: #d1495b; --c2: #2c9a6a; --c3: #c98a0b; --c4: #7a4cc2; --c5: #138a9e; --c6: #b5527d;
  --s-sel: #2a78d6; --s-any: #1baf7a; --s-other: #b9b7b0;
  --tint: 14%;
}
@media (prefers-color-scheme: dark) {
  :root {
    color-scheme: dark;
    --bg: #131312; --panel: #1a1a19; --ink: #f0efec; --muted: #a3a197; --line: #33322f; --grid: #2a2a28;
    --accent: #7aa7f0; --warn: #f08a63; --warn-bg: #3a2219; --ok: #6fcf97;
    --c0: #6c9cf0; --c1: #ef7686; --c2: #5cc797; --c3: #e8b54a; --c4: #a98be6; --c5: #4fc0d1; --c6: #e086ad;
    --s-sel: #3987e5; --s-any: #199e70; --s-other: #55544f;
    --tint: 22%;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--ink);
  font: 15px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
main { max-width: 1180px; margin: 0 auto; padding: 24px 16px 48px; }
header h1 { margin: 0 0 4px; font-size: 26px; letter-spacing: -0.01em; }
header p { margin: 0; color: var(--muted); font-size: 13px; }
h2.sec { font-size: 20px; margin: 36px 0 4px; }
p.lead { color: var(--muted); margin: 0 0 16px; font-size: 14px; max-width: 760px; }
.tabs { display: flex; gap: 8px; flex-wrap: wrap; margin: 20px 0 16px; }
.tab { border: 1px solid var(--line); background: var(--panel); color: var(--ink); border-radius: 10px;
  padding: 8px 14px; cursor: pointer; font: inherit; display: flex; gap: 8px; align-items: baseline; }
.tab b { font-size: 15px; }
.tab span { color: var(--muted); font-size: 13px; font-variant-numeric: tabular-nums; }
.tab.extra { border-style: dashed; }
.tab[aria-selected="true"] { border-color: var(--accent); border-style: solid; box-shadow: inset 0 0 0 1px var(--accent); }
.layout { display: grid; grid-template-columns: minmax(0, 1fr) 340px; gap: 16px; align-items: start; }
@media (max-width: 900px) { .layout { grid-template-columns: 1fr; } }
.card { background: var(--panel); border: 1px solid var(--line); border-radius: 14px; padding: 16px; }
.card h3 { font-size: 12px; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); margin: 0 0 12px; }
.scroll { overflow-x: auto; }
table.grid { border-collapse: separate; border-spacing: 4px; width: 100%; min-width: 640px; table-layout: fixed; }
.grid th { font-size: 12px; color: var(--muted); font-weight: 600; padding: 2px 4px; }
.grid th.mod { width: 74px; text-align: left; font-weight: 500; line-height: 1.2; }
.grid th.mod b { display: block; color: var(--ink); font-size: 13px; }
.grid td { height: 56px; border-radius: 8px; background: color-mix(in srgb, var(--line) 35%, transparent);
  vertical-align: top; padding: 0; }
.grid tr.lunch td, .grid tr.lunch th { height: 14px; background: none; font-size: 11px; color: var(--muted); text-align: center; }
.blk { height: 100%; border-radius: 8px; padding: 5px 7px; font-size: 12px; line-height: 1.25;
  background: color-mix(in srgb, var(--rc) var(--tint), var(--panel)); border-left: 4px solid var(--rc); overflow: hidden; }
.blk + .blk { margin-top: 3px; }
.cell-multi .blk { height: auto; }
.blk .s { font-weight: 700; }
.blk.inv { opacity: .45; border-left-style: dashed; background: transparent; }
.blk .t { color: var(--muted); }
.cell-multi { outline: 2px dashed var(--muted); outline-offset: -2px; border-radius: 8px; }
.ramo { padding: 10px 0; border-top: 1px solid var(--line); }
.ramo:first-of-type { border-top: 0; padding-top: 0; }
.ramo .top { display: flex; justify-content: space-between; gap: 8px; align-items: baseline; }
.ramo .name { font-weight: 700; display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: center; }
.dot { width: 10px; height: 10px; border-radius: 3px; background: var(--rc); flex: none; }
.ramo .sub { color: var(--muted); font-size: 13px; }
.nrc { font-family: ui-monospace, "Cascadia Mono", Consolas, monospace; font-size: 13px; }
.badge { font-size: 12px; padding: 1px 7px; border-radius: 99px; background: color-mix(in srgb, var(--ok) 15%, transparent); color: var(--ok);
  font-variant-numeric: tabular-nums; white-space: nowrap; }
.badge.risk { background: var(--warn-bg); color: var(--warn); }
.diff { font-size: 11px; font-weight: 500; color: var(--accent); white-space: nowrap; }
.planb { font-size: 13px; margin-top: 4px; color: var(--muted); }
.sub.br { font-size: 12px; margin-top: 2px; } .sub.br a { color: inherit; } .sub.br.obl { color: var(--warn); }
.planb.none { color: var(--warn); }
button.copy { margin-top: 12px; width: 100%; border: 0; border-radius: 10px; padding: 10px; font: inherit; font-weight: 600;
  background: var(--accent); color: #fff; cursor: pointer; }
@media (prefers-color-scheme: dark) { button.copy { color: #10131a; } }
button.copy.alt { background: transparent; color: var(--accent); box-shadow: inset 0 0 0 1.5px var(--accent); margin-top: 8px; }
p.hint { font-size: 12px; color: var(--muted); margin: 6px 0 0; }
button.lleno { font: inherit; font-size: 11px; border: 1px solid var(--line); background: transparent; color: var(--muted);
  border-radius: 6px; padding: 1px 6px; cursor: pointer; margin-left: 4px; }
button.lleno:hover { border-color: var(--warn); color: var(--warn); }
.llenas { background: var(--warn-bg); color: var(--ink); border-radius: 12px; padding: 10px 14px; margin: 0 0 14px;
  font-size: 13px; display: flex; flex-wrap: wrap; gap: 6px 10px; align-items: center; }
.llenas b { color: var(--warn); }
.llenas button { font: inherit; font-size: 12px; border: 1px solid var(--line); background: var(--panel); color: var(--ink);
  border-radius: 6px; padding: 2px 8px; cursor: pointer; }
.score { display: grid; grid-template-columns: 1fr auto; gap: 4px 12px; font-size: 13px; font-variant-numeric: tabular-nums; }
.score .neg { color: var(--warn); } .score .pos { color: var(--ok); }
.score .tot { border-top: 1px solid var(--line); padding-top: 6px; font-weight: 700; }
.surv { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; text-align: center; }
.surv div { border-radius: 10px; background: color-mix(in srgb, var(--line) 35%, transparent); padding: 8px 4px; }
.surv b { display: block; font-size: 20px; font-variant-numeric: tabular-nums; }
.surv span { font-size: 12px; color: var(--muted); }
.empty { padding: 32px; text-align: center; color: var(--warn); }
.side { display: grid; gap: 16px; }
/* grafico */
.chart-wrap { position: relative; }
.legend { display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: 13px; color: var(--muted); margin-bottom: 8px; }
.legend i { display: inline-block; width: 18px; height: 0; border-top: 2px solid; vertical-align: middle; margin-right: 6px; }
svg.chart { width: 100%; height: auto; display: block; }
svg.chart text { fill: var(--muted); font-size: 12px; font-family: inherit; }
svg.chart .gridl { stroke: var(--grid); stroke-width: 1; }
svg.chart .axis { stroke: var(--line); }
svg.chart .lbl { font-weight: 600; fill: var(--ink); }
svg.chart .other { stroke: var(--s-other); stroke-width: 1.5; fill: none; cursor: pointer; }
svg.chart .other:hover { stroke: var(--muted); }
svg.chart .sel { stroke: var(--s-sel); stroke-width: 2.5; fill: none; }
svg.chart .any { stroke: var(--s-any); stroke-width: 2; fill: none; stroke-dasharray: 6 4; }
svg.chart .dot-sel { fill: var(--s-sel); stroke: var(--panel); stroke-width: 2; }
svg.chart .cross { stroke: var(--muted); stroke-width: 1; }
svg.chart .mio { stroke: var(--ink); stroke-width: 1.5; stroke-dasharray: 2 3; }
.tip { position: absolute; pointer-events: none; background: var(--panel); border: 1px solid var(--line); border-radius: 10px;
  padding: 8px 10px; font-size: 12px; box-shadow: 0 6px 20px rgb(0 0 0 / .12); min-width: 190px; display: none; }
.tip .h { color: var(--muted); margin-bottom: 4px; }
.tip .r { display: grid; grid-template-columns: 14px 44px 1fr; gap: 6px; align-items: center; }
.tip .r i { border-top: 2px solid; }
.tip .r b { font-variant-numeric: tabular-nums; text-align: right; }
.tip .r span { color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
table.data { border-collapse: collapse; width: 100%; font-size: 13px; font-variant-numeric: tabular-nums; }
table.data th, table.data td { padding: 6px 8px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }
table.data th { color: var(--muted); font-weight: 600; font-size: 12px; }
table.data td.n, table.data th.n { text-align: right; }
table.data tr.selrow td { background: color-mix(in srgb, var(--s-sel) 10%, transparent); }
.chip { display: inline-block; padding: 1px 7px; border-radius: 6px; margin: 1px 2px 1px 0; font-size: 12px; white-space: nowrap;
  background: color-mix(in srgb, var(--rc) var(--tint), var(--panel)); border-left: 3px solid var(--rc); }
.chip.chg { box-shadow: 0 0 0 1.5px var(--accent); font-weight: 700; }
.tag { font-size: 11px; color: var(--accent); font-weight: 600; margin-left: 6px; }
details { margin-top: 12px; } summary { cursor: pointer; color: var(--muted); font-size: 13px; }
.two { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; }
.two > .card:first-child { max-width: 860px; }
</style>
</head>
<body>
<main>
  <header>
    <h1>Horarios UC</h1>
    <p id="meta"></p>
  </header>
  <div id="llenas"></div>
  <nav class="tabs" id="tabs" role="tablist"></nav>
  <div id="view"></div>
  <div id="sim"></div>
</main>
<script id="datos" type="application/json">__DATOS__</script>
<script>
const D = JSON.parse(document.getElementById("datos").textContent);
const S = D.simulacion;
const BAN = !!S && S.modo === "banners";
const xl = i => BAN ? i + 1 : i;          // indice del arreglo -> etiqueta (banner o paso)
const xi = v => BAN ? v - 1 : v;          // etiqueta -> indice
const UNI = BAN ? "banner" : "paso";
const hitosX = () => BAN ? [...new Set([8, 12, S.mio].filter(b => b >= 1 && b <= S.n))] : [1, 3, Math.min(6, S.pasos)];
const DIAS = ["L", "M", "W", "J", "V", "S"];
const color = r => `var(--c${D.ramos.indexOf(r) % 7})`;
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const pct = p => Math.round(p * 100) + "%";
const NOMBRES_PUNTAJE = {ventanas: "Ventanas", catedras_pegadas: "Cátedras pegadas", dia_libre: "Día libre",
  modulo_1: "Clases a las 08:20", almuerzo_entremedio: "Almuerzo entremedio", trivial_extremos: "Trivial en un extremo",
  riesgo_cupos: "Riesgo de cupos", robustez: "Robustez de cupos", respaldo: "Respaldo (coordinados)",
  facilidad: "Facilidad", asistencia: "Asistencia (BuscaRamos)", carga: "Carga horas (BuscaRamos)",
  dificultad: "Dificultad (BuscaRamos)", opinion: "Opinión (BuscaRamos)", profesores: "Profesores"};
const resenaTxt = r => !r || !r.resenas ? "BuscaRamos: sin reseñas"
  : `BuscaRamos (${r.resenas} reseña${r.resenas === 1 ? "" : "s"}): ${r.positivas_pct ?? "?"}% positivas · ` +
    `${r.dificultad ? "dificultad " + r.dificultad.toLowerCase() : "dificultad ?"} · ${r.horas ?? "?"} h/sem · ` +
    `asistencia ${(r.asistencia || "?").toLowerCase()}`;
let actual = 0;

/* ---- "Se llenó": secciones marcadas como llenas (se recuerdan en este navegador) ---- */
const CLAVE_LLENAS = "horario-uc-llenas-" + D.semestre;
let llenas = new Set();
try { llenas = new Set(JSON.parse(localStorage.getItem(CLAVE_LLENAS) || "[]")); } catch (e) {}
const guardarLlenas = () => { try { localStorage.setItem(CLAVE_LLENAS, JSON.stringify([...llenas])); } catch (e) {} };

function opcionesActuales() {
  if (!llenas.size) return D.opciones;
  const vivas = D.ranking.filter(([, idx]) => idx.every(i => !llenas.has(D.tabla_secciones[i].nrc)));
  return vivas.slice(0, 5).map(([total, idx], k) => {
    const secciones = idx.map(i => D.tabla_secciones[i]);
    // plan B por ramo: la mejor combinacion que deja todo igual salvo ese ramo
    const plan_b = {};
    secciones.forEach((s, j) => {
      const alt = vivas.find(([, o]) => o[j] !== idx[j] && o.every((x, m) => m === j || x === idx[m]));
      plan_b[s.ramo] = alt ? D.tabla_secciones[alt[1][j]] : null;
    });
    return {etiqueta: `Plan ${k + 1}`, extra: false, total, desglose: null, secciones, plan_b};
  });
}

function renderLlenas() {
  const div = document.getElementById("llenas");
  if (!llenas.size) { div.innerHTML = ""; return; }
  const info = [...llenas].map(nrc => {
    const s = D.tabla_secciones.find(x => x.nrc === nrc);
    return `<span>${s ? `${esc(s.sigla)} s${esc(s.seccion)}` : ""} <span class="nrc">${esc(nrc)}</span>
      <button data-nrc="${esc(nrc)}">desmarcar</button></span>`;
  }).join("");
  div.innerHTML = `<div class="llenas"><b>Marcadas como llenas:</b> ${info} <button id="limpiar">Desmarcar todo</button>
    <span style="color:var(--muted)">Las opciones de abajo ya no las usan (planes calculados de las ${D.ranking.length} mejores).</span></div>`;
  div.querySelectorAll("button[data-nrc]").forEach(b => b.onclick = () => { llenas.delete(b.dataset.nrc); refrescar(); });
  document.getElementById("limpiar").onclick = () => { llenas.clear(); refrescar(); };
}

function marcarLlena(nrc) { llenas.add(nrc); refrescar(); }

function refrescar() {
  guardarLlenas();
  renderLlenas();
  renderTabs();
  if (OPS.length) render(0);
  else document.getElementById("view").innerHTML = `<div class="card empty">Ninguna de las ${D.ranking.length} mejores combinaciones
    sirve sin las secciones marcadas. Desmarca alguna o regenera la página con los cupos actuales.</div>`;
}

let OPS = D.opciones;
function renderTabs() {
  OPS = opcionesActuales();
  const tabs = document.getElementById("tabs");
  tabs.replaceChildren();
  OPS.forEach((op, i) => {
    const b = document.createElement("button");
    b.className = "tab" + (op.extra ? " extra" : ""); b.setAttribute("role", "tab");
    const t = document.createElement("b"); t.textContent = op.etiqueta;
    const s = document.createElement("span"); s.textContent = `${op.total} pts`;
    b.append(t, s);
    b.onclick = () => render(i);
    tabs.append(b);
  });
}

document.getElementById("meta").textContent =
  `Generado ${D.generado}` + (D.datos_fecha ? ` · datos de buscacursos bajados ${D.datos_fecha}` : "");

function render(i) {
  actual = i;
  document.querySelectorAll(".tab").forEach((t, j) => t.setAttribute("aria-selected", j === i));
  const op = OPS[i], base = OPS[0];
  const usados = new Set(op.secciones.flatMap(s => s.bloques.map(b => b.dia)));
  const dias = DIAS.filter(d => d !== "S" || usados.has("S"));
  const celdas = {};
  for (const s of op.secciones) for (const b of s.bloques)
    (celdas[b.dia + b.modulo] ??= []).push({s, b});

  let filas = "";
  for (let m = 1; m <= 9; m++) {
    if (m === 5) filas += `<tr class="lunch"><th></th><td colspan="${dias.length}">almuerzo 13:30–14:50</td></tr>`;
    filas += `<tr><th class="mod"><b>${m}</b>${D.modulo_hora[m]}</th>`;
    for (const d of dias) {
      const xs = celdas[d + m] || [];
      const multi = xs.length > 1 ? ' class="cell-multi" title="Tope permitido (ayudantía, terreno o lab de IIC1103)"' : "";
      filas += `<td${multi}>` + xs.map(({s, b}) =>
        `<div class="blk${b.inv ? " inv" : ""}" style="--rc:${color(s.ramo)}"${b.inv ? ' title="No cuenta para el puntaje"' : ""}><div class="s">${esc(s.sigla)}</div>` +
        `<div class="t">${esc(D.tipo_nombre[b.tipo] || b.tipo)}${b.sala ? " · " + esc(b.sala) : ""}</div></div>`).join("") + "</td>";
    }
    filas += "</tr>";
  }

  const ramos = op.secciones.map(s => {
    const riesgo = s.prob != null ? s.prob < 0.9 : (s.disp ?? 0) <= D.riesgo_umbral;
    const distinto = i > 0 && base.secciones.find(x => x.ramo === s.ramo)?.nrc !== s.nrc;
    const pb = op.plan_b[s.ramo];
    return `<div class="ramo" style="--rc:${color(s.ramo)}">
      <div class="top"><div class="name"><span class="dot"></span>${esc(s.sigla)} · sec ${esc(s.seccion)}
        ${distinto ? '<span class="diff">cambia vs opción 1</span>' : ""}</div>
        <span><button class="lleno" data-nrc="${esc(s.nrc)}" title="Marcar esta sección como llena">se llenó</button></span>
        <span class="badge${riesgo ? " risk" : ""}">${s.prob != null
          ? `~${s.disp} libres en tu banner · ${pct(s.prob)}`
          : `${s.disp ?? "?"}/${s.total ?? "?"} cupos`}</span></div>
      <div class="sub">${esc(s.nombre)}${s.ramo !== s.sigla ? ` <i>(${esc(s.ramo)}${s.trivial ? ", trivial" : ""})</i>` : ""}</div>
      <div class="sub">NRC <span class="nrc">${esc(s.nrc)}</span> · ${esc(s.profesores.join(", ") || "sin profesor")}</div>
      <div class="sub br${s.resena?.asistencia === "Obligatoria" ? " obl" : ""}">${s.resena?.url
        ? `<a href="${esc(s.resena.url)}" target="_blank" rel="noopener">${esc(resenaTxt(s.resena))}</a>` : esc(resenaTxt(s.resena))}</div>
      <div class="planb${pb ? "" : " none"}">${pb
        ? `Plan B: ${esc(pb.sigla)} sec ${esc(pb.seccion)} · NRC <span class="nrc">${esc(pb.nrc)}</span> · ${pb.disp} cupos`
        : "Plan B: sin sección alternativa que calce con el resto fijo"}</div></div>`;
  }).join("");

  const score = Object.entries(op.desglose || {}).filter(([, v]) => v !== 0).map(([k, v]) =>
    `<span>${NOMBRES_PUNTAJE[k] || k}</span><span class="${v < 0 ? "neg" : v > 0 ? "pos" : ""}">${v > 0 ? "+" : ""}${v}</span>`).join("")
    + `<span class="tot">Total</span><span class="tot">${op.total}</span>`;

  const sv = op.supervivencia;
  const hitos = S ? hitosX() : [];
  const surv = sv ? `<section class="card"><h3>Sigue viable en la simulación</h3><div class="surv">${
    hitos.map(p => `<div><b>${pct(sv[xi(p)])}</b><span>${UNI} ${p}${BAN && p === S.mio ? " (tú)" : ""}</span></div>`).join("")}</div></section>` : "";

  document.getElementById("view").innerHTML = `<div class="layout">
    <section class="card"><h3>${esc(op.etiqueta)} · semana</h3><div class="scroll"><table class="grid">
      <thead><tr><th class="mod"></th>${dias.map(d => `<th>${D.dia_nombre[d]}</th>`).join("")}</tr></thead>
      <tbody>${filas}</tbody></table></div>
      <p class="lead" style="font-size:12px;margin:10px 0 0">Atenuado y punteado: no cuenta para el puntaje (${esc(D.invisibles_txt)}).
        Borde punteado en la celda: tope permitido.</p></section>
    <aside class="side">
      <section class="card"><h3>Secciones</h3>${ramos}
        <button class="copy" id="copy">Copiar NRCs</button>
        <button class="copy alt" id="bc">Ver en buscacursos</button>
        <p class="hint">Abre buscacursos, agrega estas secciones a tu “Mi horario” y te lo muestra.
          Si ya tenías cursos ahí, se mezclan: bórralos allá con la ✕.</p></section>
      ${surv}
      <section class="card"><h3>Puntaje</h3><div class="score">${score}</div></section>
    </aside></div>`;

  document.getElementById("copy").onclick = async e => {
    const txt = op.secciones.map(s => s.nrc).join(" ");
    try { await navigator.clipboard.writeText(txt); }
    catch { const t = document.createElement("textarea"); t.value = txt; document.body.append(t); t.select(); document.execCommand("copy"); t.remove(); }
    e.target.textContent = "Copiado: " + txt;
    setTimeout(() => e.target.textContent = "Copiar NRCs", 2500);
  };
  document.getElementById("bc").onclick = e => verEnBuscacursos(op, e.target);
  document.querySelectorAll("button.lleno").forEach(b => b.onclick = () => marcarLlena(b.dataset.nrc));
  if (S) renderChart();
}

/* Agrega las secciones a "Mi horario" de buscacursos navegando una ventana propia:
   miHorario.inc.php?accion=add&sigla=X&seccion=N (lo mismo que hace su boton "Agregar"). */
function verEnBuscacursos(op, btn) {
  const base = "https://buscacursos.uc.cl/";
  const inicio = `${base}?cxml_semestre=${encodeURIComponent(D.semestre)}`;
  const urls = [inicio, ...op.secciones.map(s =>
    `${base}miHorario.inc.php?accion=add&sigla=${encodeURIComponent(s.sigla)}&seccion=${encodeURIComponent(s.seccion)}`), inicio];
  const w = window.open(urls[0], "buscacursos_horario");
  if (!w) { btn.textContent = "El navegador bloqueó la ventana: permite ventanas emergentes"; return; }
  let i = 1;
  btn.disabled = true;
  const paso = () => {
    if (i >= urls.length || w.closed) { btn.disabled = false; btn.textContent = "Ver en buscacursos"; return; }
    btn.textContent = i < urls.length - 1 ? `Agregando ${i}/${urls.length - 2}…` : "Abriendo Mi horario…";
    w.location.href = urls[i++];
    setTimeout(paso, 1500);
  };
  setTimeout(paso, 1500);
}

/* ---------------- grafico de supervivencia ---------------- */
const W = 720, H = 300, M = {l: 44, r: 150, t: 12, b: 34};
const X = p => M.l + (W - M.l - M.r) * p / S.pasos;
const Y = v => M.t + (H - M.t - M.b) * (1 - v);
const path = serie => serie.map((v, p) => `${p ? "L" : "M"}${X(p).toFixed(1)},${Y(v).toFixed(1)}`).join("");

function renderChart() {
  const svg = document.getElementById("chart");
  const op = OPS[actual]?.supervivencia ? OPS[actual] : null;
  let g = "";
  for (const v of [0, .25, .5, .75, 1])
    g += `<line class="gridl" x1="${M.l}" x2="${W - M.r}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${M.l - 8}" y="${Y(v) + 4}" text-anchor="end">${pct(v)}</text>`;
  for (let p = 0; p <= S.pasos; p++)
    if (S.pasos <= 16 || p % 2 === 0) g += `<text x="${X(p)}" y="${H - M.b + 18}" text-anchor="middle">${xl(p)}</text>`;
  g += `<text x="${(M.l + W - M.r) / 2}" y="${H - 2}" text-anchor="middle">${BAN
    ? "banner (prioridad de inscripción; 1 inscribe primero)" : "paso de la toma de ramos"}</text>`;
  if (BAN) g += `<line class="mio" x1="${X(xi(S.mio))}" x2="${X(xi(S.mio))}" y1="${M.t}" y2="${H - M.b}"/>` +
    `<text class="lbl" x="${X(xi(S.mio)) - 6}" y="${M.t + 12}" text-anchor="end">tu banner</text>`;
  D.opciones.forEach((o, j) => { if (!op || j !== actual) g += `<path class="other" data-i="${j}" d="${path(o.supervivencia)}"><title>${esc(o.etiqueta)}</title></path>`; });
  g += `<path class="any" d="${path(S.alguna)}"/>`;
  if (op) g += `<path class="sel" d="${path(op.supervivencia)}"/>`;
  // etiquetas directas al final (se separan si quedan encima)
  let ya = Y(S.alguna[S.pasos]), ys = op ? Y(op.supervivencia[S.pasos]) : -99;
  if (Math.abs(ya - ys) < 16) { if (ya <= ys) { ya -= 8; ys += 8; } else { ya += 8; ys -= 8; } }
  g += `<text class="lbl" x="${W - M.r + 8}" y="${ya + 4}">Alguna combinación</text>`;
  if (op) g += `<text class="lbl" x="${W - M.r + 8}" y="${ys + 4}">${esc(op.etiqueta)}</text>`;
  g += `<line class="cross" id="cross" x1="0" x2="0" y1="${M.t}" y2="${H - M.b}" visibility="hidden"/>`;
  g += `<circle class="dot-sel" id="cdot" r="5" visibility="hidden"/>`;
  g += `<rect x="${M.l}" y="${M.t}" width="${W - M.l - M.r}" height="${H - M.t - M.b}" fill="transparent" id="hit"/>`;
  svg.innerHTML = g;
  svg.querySelectorAll(".other").forEach(el => el.onclick = () => { if (!llenas.size) render(+el.dataset.i); });

  const tip = document.getElementById("tip"), hit = document.getElementById("hit");
  const cross = document.getElementById("cross"), cdot = document.getElementById("cdot");
  hit.onpointermove = ev => {
    const r = svg.getBoundingClientRect(), k = W / r.width;
    const x = (ev.clientX - r.left) * k;
    const p = Math.max(0, Math.min(S.pasos, Math.round((x - M.l) / (W - M.l - M.r) * S.pasos)));
    cross.setAttribute("x1", X(p)); cross.setAttribute("x2", X(p)); cross.setAttribute("visibility", "visible");
    if (op) { cdot.setAttribute("cx", X(p)); cdot.setAttribute("cy", Y(op.supervivencia[p])); cdot.setAttribute("visibility", "visible"); }
    tip.replaceChildren();
    const h = document.createElement("div"); h.className = "h";
    h.textContent = BAN ? `Inicio del banner ${xl(p)}${xl(p) === S.mio ? " (el tuyo)" : ""}` : `Paso ${p}`; tip.append(h);
    const fila = (val, nombre, estilo) => {
      const d = document.createElement("div"); d.className = "r";
      const i = document.createElement("i"); i.style.cssText = estilo;
      const b = document.createElement("b"); b.textContent = pct(val);
      const s = document.createElement("span"); s.textContent = nombre;
      d.append(i, b, s); tip.append(d);
    };
    if (op) fila(op.supervivencia[p], op.etiqueta, "border-color:var(--s-sel)");
    fila(S.alguna[p], "Alguna combinación", "border-color:var(--s-any);border-top-style:dashed");
    D.opciones.forEach((o, j) => { if (!op || j !== actual) fila(o.supervivencia[p], o.etiqueta, "border-color:var(--s-other)"); });
    tip.style.display = "block";
    const px = X(p) / k, wrap = svg.parentElement.getBoundingClientRect().width;
    tip.style.left = (px + 14 + 200 > wrap ? px - 14 - tip.offsetWidth : px + 14) + "px";
    tip.style.top = "8px";
  };
  hit.onpointerleave = () => { tip.style.display = "none"; cross.setAttribute("visibility", "hidden"); cdot.setAttribute("visibility", "hidden"); };

  // tabla equivalente
  const pasosTabla = BAN ? [...new Set([1, 8, 12, S.mio, S.n])] : [...new Set([1, 2, 3, 6, S.pasos].filter(p => p <= S.pasos))];
  document.getElementById("survtable").innerHTML = `<thead><tr><th>Opción</th><th class="n">Pts</th>${
    pasosTabla.map(p => `<th class="n">${UNI} ${p}${BAN && p === S.mio ? " (tú)" : ""}</th>`).join("")}</tr></thead><tbody>${
    D.opciones.map((o, j) => `<tr class="${j === actual ? "selrow" : ""}"><td>${esc(o.etiqueta)}</td><td class="n">${o.total}</td>${
      pasosTabla.map(p => `<td class="n">${pct(o.supervivencia[xi(p)])}</td>`).join("")}</tr>`).join("")
    }<tr><td><i>Alguna combinación</i></td><td></td>${pasosTabla.map(p => `<td class="n">${pct(S.alguna[xi(p)])}</td>`).join("")}</tr></tbody>`;
}

function renderSim() {
  if (!S) return;
  const tray = S.trayectoria.map((ev, k) => {
    const prev = k > 0 ? S.trayectoria[k - 1].secciones : null;
    const chips = ev.secciones.length ? ev.secciones.map(s => {
      const cambio = prev && prev.find(x => x.ramo === s.ramo)?.nrc !== s.nrc;
      return `<span class="chip${cambio ? " chg" : ""}" style="--rc:${color(s.ramo)}">${esc(s.sigla)} s${esc(s.seccion)} · ${BAN ? "~" : ""}${s.disp}</span>`;
    }).join("") : `<span style="color:var(--warn)">Sin combinación posible</span>`;
    const mio = BAN && ev.paso === S.mio;
    return `<tr class="${mio ? "selrow" : ""}"><td class="n">${ev.paso}${mio ? " (tú)" : ""}</td><td>${chips}${ev.cambio ? '<span class="tag">cambia</span>' : ""}</td>
      <td class="n">${ev.total ?? "–"}</td>${BAN ? "" : `<td style="color:var(--muted)">${esc(ev.llenadas.join(", ")) || "–"}</td>`}</tr>`;
  }).join("");

  document.getElementById("sim").innerHTML = `
    <h2 class="sec">Backtest de la toma de ramos</h2>
    <p class="lead">${BAN ? `Los datos son cómo terminó cada sección. Se reconstruye la toma por banners: la demanda de cada
      sección son los cupos que se ocuparon (si terminó llena, ${S.sobredemanda}× su total) y se reparte entre los ${S.n} banners
      ${Object.values(S.perfiles).map(p => `(ramos ${p.prefijos.join("/")}: ${Math.round(p.fraccion * 100)}% entre los banners ${p.rango[0]} y ${p.rango[1]})`).join(" ")};
      el resto, parejo. Las opciones de arriba son las mejores con lo que se espera que quede al llegar tu banner (${S.mio}).
      ${S.corridas} corridas. Una opción “sigue viable” mientras todas sus secciones tengan cupo.`
      : `Simulación sobre los datos bajados: en cada paso cada sección pierde en promedio un ${Math.round(S.tasa * 100)}% de sus cupos
      libres, más rápido si ya se llenó más que las otras secciones de su sigla. ${S.corridas} corridas. Una opción
      “sigue viable” mientras todas sus secciones tengan cupo.`}</p>
    <div class="two">
      <section class="card"><h3>Probabilidad de que la opción siga viable</h3>
        <div class="legend"><span><i style="border-color:var(--s-sel)"></i>Opción seleccionada</span>
          <span><i style="border-color:var(--s-any);border-top-style:dashed"></i>Alguna combinación posible</span>
          <span><i style="border-color:var(--s-other)"></i>Otras opciones (clic para verla)</span></div>
        <div class="chart-wrap"><svg class="chart" id="chart" viewBox="0 0 ${W} ${H}" role="img"
          aria-label="Probabilidad de que cada opción siga viable"></svg><div class="tip" id="tip"></div></div>
        <details><summary>Ver como tabla</summary><div class="scroll"><table class="data" id="survtable"></table></div></details>
      </section>
      <section class="card"><h3>${BAN ? "Mejor horario según el banner" : `Una trayectoria (semilla ${S.seed ?? "aleatoria"})`}</h3>
        <p class="lead" style="font-size:13px">${BAN
          ? "Mejor horario si inscribieras al inicio de cada banner, con los cupos que se espera que queden (~). El borde azul marca la sección que cambió."
          : "Mejor horario recalculado en cada paso. El número es lo que quedaba de cupos; el borde azul marca la sección que cambió."}</p>
        <div class="scroll"><table class="data"><thead><tr><th class="n">${BAN ? "Banner" : "Paso"}</th><th>Mejor horario</th><th class="n">Pts</th>${BAN ? "" : "<th>Se llenaron</th>"}</tr></thead>
        <tbody>${tray}</tbody></table></div></section>
    </div>`;
}

if (!D.opciones.length) {
  document.getElementById("view").innerHTML = `<div class="card empty">${D.sin_candidatos.length
    ? "Sin secciones candidatas para: " + esc(D.sin_candidatos.join(", ")) + " (revisa vacantes o no_antes_de_modulo)."
    : "No hay combinaciones factibles: todas las secciones topan entre sí."}</div>`;
} else {
  renderSim();
  refrescar();
}
</script>
</body>
</html>
"""


def generar_html(datos: dict) -> str:
    # </ dentro del JSON cerraria el <script>; se escapa.
    payload = json.dumps(datos, ensure_ascii=False).replace("</", "<\\/")
    return PLANTILLA.replace("__DATOS__", payload)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--data-dir", default=str(solver.DATA_DIR))
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--pasos", type=int, default=12)
    ap.add_argument("--tasa", type=float, default=simulador.TASA_DEFAULT)
    ap.add_argument("--corridas", type=int, default=200, help="0 para no simular")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--semestre", default=None, help="semestre para el boton de buscacursos (por defecto el del config)")
    ap.add_argument("--out", default="horarios.html")
    ap.add_argument("--abrir", action="store_true", help="abre la pagina en el navegador al terminar")
    args = ap.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

    config = solver.cargar_config(args.config)
    datos = armar_datos(config, Path(args.data_dir), args.top, args.pasos, args.tasa, args.corridas, args.seed,
                        args.semestre)
    out = Path(args.out)
    out.write_text(generar_html(datos), encoding="utf-8")
    print(f"Escrito {out.resolve()} ({len(datos['opciones'])} opciones)")
    if args.abrir:
        webbrowser.open(out.resolve().as_uri())


if __name__ == "__main__":
    main()
