"""
App local para armar el horario y seguir la toma de ramos en vivo.

Abre una pagina en el navegador donde eliges que tanto te importa cada cosa
(recalcula al instante), ves en que orden inscribir, marcas secciones como
"inscrita" o "se lleno", copias NRCs y, el dia de la toma, sigues los cupos de
buscacursos en vivo (cada 5 s).

Uso:
    python app.py --config config_sem3.yaml --data-dir data/2026-1 --semestre 2026-1
    python app.py --config config_sem3.yaml --data-dir data/2027-1 --semestre 2027-1   # dia de la toma

Por defecto solo escucha en 127.0.0.1 (no es visible desde otros equipos).
Con --red se abre a la red local (el celular en el mismo wifi entra con la IP del PC).
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import sys
import threading
import time
import traceback
import unicodedata
import urllib.parse
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

import mis_ramos
import scraper
import solver
import visualizar

CARPETA_APP = Path(__file__).resolve().parent / "app"
MIN_ENTRE_ACTUALIZACIONES = 5        # segundos entre dos actualizaciones pedidas a mano
MIN_AUTO_SEGUNDOS = 5                # pausa minima entre el fin de una vuelta en vivo y la siguiente
EN_PARALELO = 3                      # pedidos simultaneos a buscacursos (cada uno tarda 1,5 a 3 s)
COMPLETO_CADA = 30                   # cada cuanto se piden TODAS las siglas (las otras vueltas: solo las del plan)
TIMEOUT_SIGLA = 5                    # s; buscacursos a veces se queda pegado 30 s en una consulta
TIMEOUT_AREA = 25                    # s; las paginas de areas de FG son grandes
FG_CADA = 120                       # las areas de FG (paginas grandes, poco riesgo) se refrescan cada 2 min
OPCIONES_A_MOSTRAR = 8
MAX_COMBINACIONES = 250_000          # sobre esto se comparan solo las secciones mas prometedoras (ver recortar)
MAX_BUSQUEDA = 40                    # resultados del buscador de ramos
SIN_REEMPLAZO = 100                  # "perdida" si una seccion se llena y no queda ningun otro plan

# Lo que la interfaz muestra de cada peso. `base` es el valor del nivel del medio
# ("Ojala no" / "Ojala si"); los cuatro niveles son 0, base/2, base y 2*base.
COMPONENTES_UI = [
    # tu semana
    {"clave": "ventanas", "grupo": "semana", "nombre": "Ventanas entre clases", "base": -3, "min": -10, "max": 0,
     "paso": 0.5, "ayuda": "Por cada módulo libre entre dos clases del mismo día."},
    {"clave": "modulo_1", "grupo": "semana", "nombre": "Clases a las 08:20", "base": -3, "min": -10, "max": 0,
     "paso": 0.5, "ayuda": "Por cada día que empieza en el módulo 1."},
    {"clave": "almuerzo_entremedio", "grupo": "semana", "nombre": "Clases antes y después de almuerzo", "base": -2,
     "min": -8, "max": 0, "paso": 0.5, "ayuda": "Por cada día con clases a ambos lados del almuerzo."},
    {"clave": "dia_libre", "grupo": "semana", "nombre": "Días libres", "base": 5, "min": 0, "max": 15, "paso": 0.5,
     "ayuda": "Por cada día marcado que queda sin clases."},
    {"clave": "catedras_pegadas", "grupo": "semana", "nombre": "Cátedras una tras otra", "base": 2, "min": 0,
     "max": 5, "paso": 0.5, "ayuda": "Por cada par de cátedras seguidas el mismo día."},
    {"clave": "trivial_extremos", "grupo": "semana", "nombre": "FG al inicio o al final del día", "base": 2,
     "min": 0, "max": 6, "paso": 0.5, "ayuda": "Por cada vez que el FG queda como primera o última clase del día."},
    # cupos
    {"clave": "robustez", "grupo": "cupos", "nombre": "Que todo tenga cupo cuando me toque", "base": 10, "min": 0,
     "max": 30, "paso": 1, "ayuda": "Multiplica la probabilidad (0 a 1) de que todas las secciones tengan cupo."},
    {"clave": "riesgo_cupos", "grupo": "cupos", "nombre": "Secciones casi llenas", "base": -2, "min": -8, "max": 0,
     "paso": 0.5, "ayuda": "Por cada sección con 5 cupos o menos."},
    {"clave": "respaldo", "grupo": "cupos", "nombre": "Tener secciones de reemplazo", "base": 1, "min": 0, "max": 3,
     "paso": 0.25, "ayuda": "Por cada otra sección del mismo ramo que también calza (máximo 3 por ramo)."},
    # ramos (reseñas de BuscaRamos)
    {"clave": "asistencia", "grupo": "ramos", "nombre": "Asistencia opcional", "base": 2, "min": 0, "max": 6,
     "paso": 0.5, "ayuda": "Suma si la asistencia es opcional y resta si es obligatoria."},
    {"clave": "carga", "grupo": "ramos", "nombre": "Ramos con muchas horas de estudio", "base": -0.5, "min": -2,
     "max": 0, "paso": 0.1, "ayuda": "Por cada hora semanal sobre la mediana de los ramos."},
    {"clave": "dificultad", "grupo": "ramos", "nombre": "Ramos fáciles", "base": 1.5, "min": 0, "max": 5, "paso": 0.5,
     "ayuda": "Suma si las reseñas dicen dificultad baja y resta si dicen alta."},
    {"clave": "opinion", "grupo": "ramos", "nombre": "Ramos bien evaluados", "base": 3, "min": 0, "max": 8,
     "paso": 0.5, "ayuda": "Según el porcentaje de reseñas positivas."},
]
FACTORES_NIVEL = [0, 0.5, 1, 2]
for _c in COMPONENTES_UI:
    _c["niveles"] = [round(_c["base"] * f, 3) for f in FACTORES_NIVEL]

PRESETS = {
    "Semana compacta": {"ventanas": -6, "modulo_1": -6, "almuerzo_entremedio": -4, "catedras_pegadas": 4},
    "Ir a la segura": {"robustez": 20, "riesgo_cupos": -4, "respaldo": 2},
    "Ramos livianos": {"asistencia": 4, "carga": -1, "dificultad": 3, "opinion": 6},
}


def _ahora() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if not unicodedata.combining(c))


def _sin_repetidos(med: list) -> list:
    """Con dos optativos de la misma lista: fuera las que repiten curso y las que son la misma al reves."""
    vistos, out = set(), []
    for m in med:
        secs = m[2].values()
        nrcs = frozenset(s["nrc"] for s in secs)
        if len({s.get("sigla") for s in secs}) == len(m[2]) and nrcs not in vistos:
            vistos.add(nrcs)
            out.append(m)
    return out


class Estado:
    """Todo lo que la app sabe: config, secciones cargadas, cache de medidas y la actualizacion en vivo."""

    def __init__(self, config_path: Path, data_dir: Path, semestre: str, referencia: Path | None = None):
        self.lock = threading.RLock()
        self.config_path, self.data_dir, self.semestre = config_path, data_dir, semestre
        self.config_base = solver.cargar_config(str(config_path))
        self.config_original = copy.deepcopy(self.config_base)
        self.mis_ramos = mis_ramos.leer(self.config_original, config_path)
        self._usar_ramos()
        self.pesos_config = dict(self.config_base.get("pesos") or {})
        self.pesos_guardados_path = config_path.with_suffix(".pesos.json")
        self.pesos_inicio = {**self.pesos_config, **self._leer_pesos_guardados()}
        # semestre terminado del que se estima la demanda (para uno recien publicado)
        self.fracciones = (solver.fracciones_demanda(referencia, self.config_base)
                           if referencia and self.config_base.get("banners") else None)
        self.version = 0
        self.actualizado = None          # ultima actualizacion en vivo (iso)
        self.actualizando = False
        self.ultimo_pedido = 0.0
        self.ultimo_fg = 0.0
        self.ultimo_completo = 0.0
        self.forzar_completa = False
        self.foco: list[str] = []        # siglas del plan que se esta mirando (las que se piden cada pocos segundos)
        self.ultima_vuelta: dict | None = None
        self.error = None
        self.eventos: list[dict] = []
        self.auto = {"activo": False, "segundos": MIN_AUTO_SEGUNDOS}
        self._cache: dict = {}
        self._catalogo: tuple = (None, [])
        self._huella = None
        self.bajando_areas = False
        self.lock_aplicar = threading.Lock()
        self.cargar()
        self._visto = self._disp_actual()
        self._importado = self._marca_importacion()

    # ---------- ramos de la persona
    def _usar_ramos(self) -> None:
        self.config_base["ramos"] = mis_ramos.a_config(self.mis_ramos, self.config_original, self.data_dir)

    def cambiar_ramos(self, ramos: list | None) -> None:
        """Guarda la lista de ramos que armo la persona (None = volver a la del config)."""
        nuevos = mis_ramos.por_defecto(self.config_original) if ramos is None else mis_ramos.validar(ramos, self.config_original)
        with self.lock_aplicar, self.lock:
            self.mis_ramos = nuevos
            self._usar_ramos()
            self._huella = None              # otros ramos: hay que recalcular aunque los cupos sean iguales
            self.cargar()
            self._visto = self._disp_actual()
            mis_ramos.guardar(nuevos, self.config_path)

    def catalogo(self) -> list[dict]:
        """Todos los cursos descargados del semestre, para el buscador."""
        marca = (self._marca_importacion(), self.data_dir.stat().st_mtime_ns)
        if self._catalogo[0] == marca:
            return self._catalogo[1]
        cursos = []
        for path in sorted(self.data_dir.glob("*.json")):
            secs = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(secs, list) or not secs:
                continue
            profes = sorted({p for s in secs for p in s.get("profesores") or []})
            areas = sorted({s["area_fg"] for s in secs if s.get("area_fg")})
            cursos.append({**self._curso(secs), "areas": areas,
                           "secciones": len(secs), "disponibles": sum(1 for s in secs if self._elegible(s)),
                           "campus": sorted({s["campus"] for s in secs if s.get("campus")}),
                           "_texto": _sin_tildes(" ".join([secs[0]["sigla"], secs[0]["nombre"], *areas, *profes]))})
        self._catalogo = (marca, cursos)
        return cursos

    def buscar(self, texto: str) -> dict:
        """Cursos que calzan con todas las palabras (sigla, nombre, area de FG o profesor)."""
        palabras = _sin_tildes(texto).split()
        if not palabras:
            return {"total": 0, "cursos": []}
        hallados = []
        for c in self.catalogo():
            if all(p in c["_texto"] for p in palabras):
                nombre = _sin_tildes(c["nombre"])
                hallados.append((not c["sigla"].lower().startswith(palabras[0]),
                                 not all(p in nombre for p in palabras), not c["disponibles"], nombre, c))
        hallados.sort(key=lambda t: t[:4])
        return {"total": len(hallados),
                "cursos": [{k: v for k, v in t[4].items() if k != "_texto"} for t in hallados[:MAX_BUSQUEDA]]}

    def _elegible(self, s: dict) -> bool:
        """Cumple campus y horario minimo (el cupo se ve aparte)."""
        return solver.cumple_restricciones_individuales({**s, "vacantes_disp": 1, "prob_banner": 1},
                                                        self.config_base.get("restricciones") or {})

    def _curso(self, secs: list) -> dict:
        r = (self.config.get("_resenas") or {}).get(secs[0]["sigla"]) or {}
        return {"sigla": secs[0]["sigla"], "nombre": " ".join(secs[0]["nombre"].split()),
                "creditos": secs[0].get("creditos"), "resenas": r.get("resenas"), "positivas": r.get("positivas_pct")}

    # ---------- datos
    def _marca_importacion(self) -> int:
        """Cambia cada vez que dia_descarga.py termina de escribir datos nuevos."""
        try:
            return (self.data_dir / "descarga.json").stat().st_mtime_ns
        except FileNotFoundError:
            return 0

    def revisar_importacion(self) -> bool:
        marca = self._marca_importacion()
        if marca == self._importado:
            return False
        self._importado = marca
        self._aplicar()
        self.error = None
        return True

    def _bloqueado(self, e: Exception) -> None:
        """buscacursos pidio verificacion: se apaga el modo en vivo en vez de insistir."""
        self.auto = {**self.auto, "activo": False}
        self.error = f"{e}. En vivo apagado: guarda las páginas desde Chrome y usa dia_descarga.py --paginas"

    def _leer_pesos_guardados(self) -> dict:
        try:
            return json.loads(self.pesos_guardados_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}

    @property
    def tiene_banners(self) -> bool:
        return solver.config_banners(self.config_base) is not None

    def guardar_personales(self, banner, ventanas: list) -> None:
        """Banner y ventanas de inscripcion: quedan solo en este computador (el archivo esta en .gitignore)."""
        total = (self.config_base.get("banners") or {}).get("total", 16)
        banner = int(banner) if banner else None
        if banner is not None and not 1 <= banner <= total:
            raise ValueError(f"el banner va de 1 a {total}")
        limpias = []
        for v in ventanas or []:
            desde, hasta = (dt.time.fromisoformat(v[k]).strftime("%H:%M") for k in ("desde", "hasta"))
            if hasta <= desde:
                raise ValueError("la ventana tiene que terminar después de empezar")
            limpias.append({"fecha": dt.date.fromisoformat(v["fecha"]).isoformat(), "desde": desde, "hasta": hasta})
        limpias.sort(key=lambda v: (v["fecha"], v["desde"]))
        with self.lock_aplicar, self.lock:
            (self.config_path.parent / solver.PERSONALES_ARCHIVO).write_text(
                json.dumps({"banner": banner, "ventanas": limpias}, indent=2), encoding="utf-8")
            for cfg in (self.config_base, self.config_original):
                if cfg.get("banners"):
                    cfg["banners"]["mio"] = banner
                cfg["ventanas_inscripcion"] = limpias
            self._huella = None
            self.cargar()

    def cargar(self) -> None:
        with self.lock:
            cfg = copy.deepcopy(self.config_base)
            secciones = solver.cargar_todo(cfg, self.data_dir)
            if self.tiene_banners:
                solver.anotar_banners(secciones, cfg, self.fracciones)
            self.config, self.secciones = cfg, secciones
            # En vivo se recarga cada pocos segundos: solo se recalcula todo si algo cambio de verdad.
            huella = tuple(sorted((s["nrc"], s.get("vacantes_disp"), s.get("vacantes_total"), len(s.get("bloques") or []))
                                  for secs in secciones.values() for s in secs))
            if huella != self._huella:
                self._huella = huella
                self.version += 1
                self._cache.clear()
            jsons = list(self.data_dir.glob("*.json"))
            self.datos_fecha = (dt.datetime.fromtimestamp(max(p.stat().st_mtime for p in jsons)).isoformat(timespec="seconds")
                                if jsons else None)

    def _candidatos(self, modo: str, llenas: set, fijas: set, dias: list) -> tuple[dict, dict]:
        cfg = copy.copy(self.config)
        cfg["restricciones"] = {**(cfg.get("restricciones") or {}), "dias_libres_deseados": list(dias)}
        if modo == "banners" and self.tiene_banners:
            base = solver.estado_en_banner(self.secciones, solver.config_banners(cfg)["mio"])
        else:
            cfg = {k: v for k, v in cfg.items() if k != "banners"}
            base = self.secciones
        cand = solver.filtrar_candidatos(base, cfg["restricciones"])
        solo = {r["id"]: set(r["solo"]) for r in self.mis_ramos}
        con_lista = {r["id"] for r in self.mis_ramos if r["lista"]}
        sueltas = {s for r in self.mis_ramos if not r["lista"] for s in r["opciones"]}
        for ramo in cand:
            if solo.get(ramo):
                cand[ramo] = [s for s in cand[ramo] if s["sigla"] in solo[ramo] or s["nrc"] in solo[ramo]]
            if ramo in con_lista:                 # si ya tomas ese curso aparte, no cuenta como optativo
                cand[ramo] = [s for s in cand[ramo] if s["sigla"] not in sueltas]
            fija = [s for s in base[ramo] if s["nrc"] in fijas]   # una seccion inscrita vale aunque ya no tenga cupo
            cand[ramo] = fija[:1] if fija else [s for s in cand[ramo] if s["nrc"] not in llenas]
        return cfg, cand

    def medidas(self, modo: str, llenas: set, fijas: set, dias: list) -> tuple:
        clave = (self.version, modo, frozenset(llenas), frozenset(fijas), tuple(dias))
        with self.lock:
            hit = self._cache.get(clave)
            if hit is None:
                cfg, cand = self._candidatos(modo, llenas, fijas, dias)
                vacios = [r for r, secs in cand.items() if not secs]
                antes = {r: len(secs) for r, secs in cand.items()}
                med = []
                if cand and not vacios:
                    cand = solver.recortar(cand, cfg, MAX_COMBINACIONES)
                    med = _sin_repetidos(solver.medir_todas(cand, cfg))
                cfg["_recorte"] = {r: [len(cand[r]), n] for r, n in antes.items() if len(cand[r]) < n}
                hit = (cfg, cand, med, vacios)
                if len(self._cache) > 8:
                    self._cache.pop(next(iter(self._cache)))
                self._cache[clave] = hit
            return hit

    # ---------- resolver
    def resolver(self, pesos: dict, modo: str, llenas: set, fijas: set, dias: list) -> dict:
        t0 = time.perf_counter()
        cfg, cand, med, vacios = self.medidas(modo, llenas, fijas, dias)
        pesos = {**self.pesos_config, **{k: float(v) for k, v in pesos.items()}}
        orden = solver.reponderar(med, pesos) if med else []
        ramos = list(cand)
        top = orden[:OPCIONES_A_MOSTRAR]

        # Plan B por ramo: la mejor combinacion que deja todo igual salvo ese ramo.
        nrcs = lambda combo: tuple(combo[r]["nrc"] for r in ramos)  # noqa: E731
        pendientes = {}
        for k, (_, i) in enumerate(top):
            t = nrcs(med[i][2])
            for j in range(len(ramos)):
                pendientes.setdefault((j, t[:j] + t[j + 1:]), []).append((k, t[j]))
        plan_b: dict = {}
        for _, i in orden:
            if not pendientes:
                break
            t = nrcs(med[i][2])
            for j in range(len(ramos)):
                clave = (j, t[:j] + t[j + 1:])
                if clave in pendientes:
                    quedan = []
                    for k, propio in pendientes[clave]:
                        if t[j] != propio:
                            plan_b[(k, j)] = med[i][2][ramos[j]]
                        else:
                            quedan.append((k, propio))
                    if quedan:
                        pendientes[clave] = quedan
                    else:
                        del pendientes[clave]

        alts = self._alternativas(med, orden, ramos, top, cand)
        p_llena = self._prob_llenarse(cfg, cand)

        opciones = []
        for k, (total, i) in enumerate(top):
            valores, prof, combo = med[i]
            opciones.append({
                "total": round(total, 2),
                "desglose": {c: round(v, 2) for c, v in solver.desglose_de(valores, prof, pesos).items()},
                "prob": round(valores[solver.COMPONENTES.index("robustez")], 3),
                "secciones": [visualizar._seccion_dict(r, combo[r], cfg) for r in ramos],
                "plan_b": {r: (visualizar._seccion_dict(r, plan_b[(k, j)], cfg) if (k, j) in plan_b else None)
                           for j, r in enumerate(ramos)},
                "orden": self._orden_toma(total, combo, ramos, med, alts, p_llena, fijas),
            })
        return {"opciones": opciones, "combinaciones": len(med), "sin_candidatos": vacios,
                "recorte": cfg.get("_recorte") or {},
                "version": self.version, "modo": modo, "ms": round((time.perf_counter() - t0) * 1000)}

    # ---------- orden de toma
    @staticmethod
    def _alternativas(med, orden, ramos, top, cand) -> dict:
        """(j, nrc) -> (total, i): la mejor combinacion cuyo ramo j NO usa esa seccion.

        Es el plan al que caes si esa seccion se llena (puede cambiar tambien otros ramos).
        Como `orden` va de mejor a peor, basta la primera combinacion que difiera.
        """
        pend = {j: {med[i][2][r]["nrc"] for _, i in top} for j, r in enumerate(ramos) if len(cand[r]) > 1}
        alts = {}
        for total, i in orden:
            if not pend:
                break
            combo = med[i][2]
            for j in list(pend):
                v = combo[ramos[j]]["nrc"]
                for x in [x for x in pend[j] if x != v]:
                    alts[(j, x)] = (total, i)
                    pend[j].discard(x)
                if not pend[j]:
                    del pend[j]
        return alts

    @staticmethod
    def _prob_llenarse(cfg, cand) -> dict:
        """NRC -> probabilidad de que la seccion se llene antes de que la inscribas (mismo modelo que la robustez)."""
        rob = cfg.get("robustez") or {}
        tasa, paso = rob.get("tasa", solver.ROBUSTEZ_TASA), rob.get("paso", solver.ROBUSTEZ_PASO)
        pop = solver.calcular_popularidad(cand)
        out = {}
        for secs in cand.values():
            for s in secs:
                q = s["prob_banner"] if "prob_banner" in s else solver.prob_seccion_viable(
                    s.get("vacantes_disp") or 0, tasa * pop.get(s["nrc"], 1.0), paso)
                out[s["nrc"]] = round(1 - q, 3)
        return out

    @staticmethod
    def _orden_toma(total, combo, ramos, med, alts, p_llena, fijas) -> list:
        """Secciones del plan en el orden en que conviene inscribirlas (las inscritas no aparecen).

        Primero va la que mas puntaje esperado pierdes si te la ganan:
        prob. de que se llene x (puntaje del plan - puntaje del mejor plan sin ella).
        Si no queda ningun plan sin ella, la perdida cuenta como SIN_REEMPLAZO.
        """
        filas = []
        for j, r in enumerate(ramos):
            s = combo[r]
            if s["nrc"] in fijas:
                continue
            p = p_llena.get(s["nrc"], 0.0)
            alt = alts.get((j, s["nrc"]))
            if alt:
                perdida = max(0.0, total - alt[0])
                otro = med[alt[1]][2]
                cambios = [{"ramo": r2, "sigla": otro[r2].get("sigla", r2), "seccion": otro[r2]["seccion"],
                            "nrc": otro[r2]["nrc"]} for r2 in ramos if otro[r2]["nrc"] != combo[r2]["nrc"]]
            else:
                perdida, cambios = None, []
            costo = SIN_REEMPLAZO if perdida is None else perdida
            filas.append({"ramo": r, "nrc": s["nrc"], "p_llena": p,
                          "perdida": None if perdida is None else round(perdida, 2),
                          "cambios": cambios, "prioridad": round(p * costo, 3)})
        filas.sort(key=lambda f: (-f["prioridad"], -f["p_llena"],
                                  -(SIN_REEMPLAZO if f["perdida"] is None else f["perdida"])))
        return filas

    # ---------- actualizacion en vivo
    def actualizar(self, completa: bool = False) -> dict:
        with self.lock:
            self.forzar_completa = self.forzar_completa or completa
            if self.actualizando:
                return {"ok": False, "motivo": "Ya se está actualizando."}
            espera = MIN_ENTRE_ACTUALIZACIONES - (time.time() - self.ultimo_pedido)
            if espera > 0:
                return {"ok": False, "motivo": f"Espera {max(1, round(espera))} s: así no saturamos buscacursos."}
            self.actualizando, self.ultimo_pedido, self.error = True, time.time(), None
        threading.Thread(target=self._actualizar, daemon=True).start()
        return {"ok": True}

    def _fuentes(self) -> tuple[list, list, set]:
        sueltas, areas, excluir = [], [], set()
        for ramo, rc in self.config_base["ramos"].items():
            rc = rc or {}
            if rc.get("areas_fg"):
                areas += [a for a in rc["areas_fg"] if a not in areas]
                excluir.update(rc.get("excluir_prefijos") or [])
            else:
                sueltas += [s for s in solver.siglas_de(ramo, rc) if s not in sueltas]
        return sueltas, areas, excluir

    def _guardar(self, sigla: str, secs: list) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / f"{sigla}.json").write_text(json.dumps(secs, ensure_ascii=False, indent=2), encoding="utf-8")

    def _actualizar(self) -> None:
        """Una vuelta en vivo: pide las siglas a buscacursos en paralelo y registra que cambio.

        Vuelta corta: solo las siglas del plan que estas mirando (lo urgente).
        Cada COMPLETO_CADA s: todas las siglas. Las areas de FG van aparte (ver _actualizar_areas)
        para que sus paginas grandes no frenen la vuelta.
        """
        try:
            sueltas, areas, _ = self._fuentes()
            ahora = time.time()
            completa = self.forzar_completa or not self.foco or ahora - self.ultimo_completo >= COMPLETO_CADA
            if not completa:
                sueltas = list(self.foco)
            if areas and ahora - self.ultimo_fg >= FG_CADA and not self.bajando_areas:
                self.bajando_areas = True
                threading.Thread(target=self._actualizar_areas, daemon=True).start()

            # Si una consulta se pega se salta en esta vuelta (queda el dato anterior) y va en la siguiente.
            def bajar_sigla(sigla):
                try:
                    self._guardar(sigla, scraper.scrape_sigla(sigla, self.semestre, delay=0, use_cache=False,
                                                              timeout=TIMEOUT_SIGLA)[0])
                    return None
                except requests.RequestException:
                    return sigla

            with ThreadPoolExecutor(max_workers=EN_PARALELO) as ex:
                fallidas = [s for s in ex.map(bajar_sigla, sueltas) if s]
            if sueltas and len(fallidas) == len(sueltas):
                raise RuntimeError("buscacursos no respondió a ninguna consulta")
            if completa:
                self.ultimo_completo, self.forzar_completa = ahora, False
            self.ultima_vuelta = {"siglas": len(sueltas), "completa": completa, "sin_respuesta": fallidas,
                                  "segundos": round(time.time() - ahora, 1)}
            self._aplicar()
        except scraper.SitioBloqueado as e:
            self._bloqueado(e)
        except Exception as e:  # se muestra en la interfaz
            traceback.print_exc()
            self.error = f"No se pudo actualizar: {e}"
        finally:
            self.actualizando = False

    def _actualizar_areas(self) -> None:
        try:
            _, areas, excluir = self._fuentes()

            def bajar_area(area):
                try:
                    return area, scraper.scrape_area_fg(area, self.semestre, tuple(excluir), delay=0,
                                                        use_cache=False, timeout=TIMEOUT_AREA)
                except requests.RequestException:
                    return area, None

            with ThreadPoolExecutor(max_workers=2) as ex:
                por_area = [(a, x) for a, x in ex.map(bajar_area, areas) if x is not None]
            if por_area:
                indice_path = self.data_dir / "areas_fg.json"
                indice = json.loads(indice_path.read_text(encoding="utf-8")) if indice_path.exists() else {}
                for area, por_sigla in por_area:
                    indice[area] = list(por_sigla)
                    for sigla, (secs, _) in por_sigla.items():
                        self._guardar(sigla, secs)
                indice_path.write_text(json.dumps(indice, ensure_ascii=False, indent=2), encoding="utf-8")
                self.ultimo_fg = time.time()     # si ninguna respondio, se reintenta en la proxima vuelta
                self._aplicar()
        except scraper.SitioBloqueado as e:
            self._bloqueado(e)
        except Exception:
            traceback.print_exc()
        finally:
            self.bajando_areas = False

    def _aplicar(self) -> None:
        """Recarga los archivos y anota que secciones cambiaron desde lo ultimo que se vio."""
        with self.lock_aplicar:
            antes = self._visto
            self.cargar()
            hora = _ahora()
            nuevos = []
            for secs in self.secciones.values():
                for s in secs:
                    a = antes.get(s["nrc"])
                    if a is None:
                        continue
                    vn = s.get("vacantes_disp") or 0
                    if a == vn:
                        continue
                    tipo = "se_lleno" if vn <= 0 < a else ("bajo" if vn < a else "subio")
                    nuevos.append({"hora": hora, "tipo": tipo, "nrc": s["nrc"], "sigla": s.get("sigla"),
                                   "seccion": s["seccion"], "antes": a, "ahora": vn})
            nuevos.sort(key=lambda e: (e["tipo"] != "se_lleno", e["ahora"]))
            self._visto = self._disp_actual()
            with self.lock:
                self.eventos = (nuevos + self.eventos)[:200]
                self.actualizado = hora

    def _disp_actual(self) -> dict:
        return {s["nrc"]: s.get("vacantes_disp") or 0 for secs in self.secciones.values() for s in secs}

    def bucle_auto(self) -> None:
        while True:
            time.sleep(0.5)
            try:
                self.revisar_importacion()
            except Exception:
                traceback.print_exc()
            a = self.auto
            # cada N s desde que EMPEZO la vuelta anterior (si una vuelta tarda mas, la siguiente parte al terminar)
            if a["activo"] and not self.actualizando and time.time() - self.ultimo_pedido >= a["segundos"]:
                self.actualizar()

    # ---------- info para la interfaz
    def _siglas_lista(self, lista: dict) -> list:
        if lista.get("areas_fg"):
            cfg = {"ramos": {"x": dict(lista)}}
            try:
                return solver.resolver_areas_fg(cfg, self.data_dir)["ramos"]["x"]["opciones"]
            except FileNotFoundError:
                return []
        return [s for s in lista["opciones"] if (self.data_dir / f"{s}.json").exists()]

    def _cursos(self, ramo: str) -> list[dict]:
        """Cursos y secciones que se pueden elegir en un ramo (sin las de otro campus)."""
        por_sigla: dict = {}
        for s in self.secciones.get(ramo, []):
            if self._elegible(s):
                por_sigla.setdefault(s["sigla"], []).append(s)
        lista = next((r["lista"] for r in self.mis_ramos if r["id"] == ramo), None)
        oficiales = (mis_ramos.listas(self.config_original).get(lista) or {}).get("opciones")
        cursos = []
        for sigla, secs in por_sigla.items():
            cursos.append({**self._curso(secs), "fuera_de_lista": bool(oficiales) and sigla not in oficiales, "secciones": [{
                "nrc": s["nrc"], "seccion": s["seccion"], "profesor": ", ".join(s.get("profesores") or []),
                "disp": s.get("vacantes_disp"), "total": s.get("vacantes_total"),
                "bloques": [[b["dia"], b["modulo"], b["tipo"]] for b in s.get("bloques") or []]} for s in secs]})
        return sorted(cursos, key=lambda c: _sin_tildes(c["nombre"]))

    def info(self) -> dict:
        cfg = self.config
        ramos = [{**r, "ramo": r["id"], "cursos": self._cursos(r["id"])} for r in self.mis_ramos]
        listas = [{"lista": k, "nombre": v["nombre"], "opciones": len(self._siglas_lista(v))}
                  for k, v in mis_ramos.listas(self.config_original).items()]
        cb = solver.config_banners(cfg)
        return {
            "config": self.config_path.name, "semestre": self.semestre, "data_dir": str(self.data_dir),
            "ramos": ramos, "listas": listas, "max_ramos": mis_ramos.MAX_RAMOS, "componentes": COMPONENTES_UI, "presets": PRESETS,
            "pesos_config": self.pesos_config, "pesos_inicio": self.pesos_inicio, "min_auto": MIN_AUTO_SEGUNDOS,
            "dias_inicio": (cfg.get("restricciones") or {}).get("dias_libres_deseados") or [],
            "modos": (["banners"] if cb else []) + ["vivo"], "banner": cb["mio"] if cb else None,
            "banners_total": (cfg.get("banners") or {}).get("total"),
            "ventanas": [{**v, "fecha": str(v.get("fecha"))} for v in cfg.get("ventanas_inscripcion") or []],
            "invisibles_txt": visualizar.describir_invisibles(cfg),
            "modulo_hora": visualizar.MODULO_HORA, "dia_nombre": visualizar.DIA_NOMBRE,
            "tipo_nombre": visualizar.TIPO_NOMBRE, "riesgo_umbral": solver.RIESGO_UMBRAL,
            **self.estado_vivo(),
        }

    def estado_vivo(self) -> dict:
        return {"version": self.version, "actualizado": self.actualizado, "datos_fecha": self.datos_fecha,
                "actualizando": self.actualizando, "error": self.error, "auto": self.auto,
                "ultima_vuelta": self.ultima_vuelta,
                "eventos": self.eventos[:60]}


def crear_handler(estado: Estado):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # silencioso salvo errores
            pass

        def _json(self, data, code: int = 200):
            cuerpo = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            try:
                self.wfile.write(cuerpo)
            except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
                pass  # la pagina cancelo el pedido (llego otro calculo mas nuevo)

        def _archivo(self, nombre: str, tipo: str):
            path = CARPETA_APP / nombre
            if not path.is_file():
                return self._json({"error": "no existe"}, 404)
            cuerpo = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", tipo)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)

        def do_GET(self):
            ruta = self.path.split("?")[0]
            if ruta in ("/", "/index.html"):
                return self._archivo("index.html", "text/html; charset=utf-8")
            if ruta == "/app.js":
                return self._archivo("app.js", "text/javascript; charset=utf-8")
            if ruta == "/app.css":
                return self._archivo("app.css", "text/css; charset=utf-8")
            if ruta == "/api/info":
                return self._json(estado.info())
            if ruta == "/api/buscar":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("q", [""])[0]
                return self._json(estado.buscar(q))
            if ruta == "/api/estado":
                return self._json(estado.estado_vivo())
            return self._json({"error": "no existe"}, 404)

        def do_POST(self):
            # otra pagina abierta en el navegador no puede cambiar tus datos ni tus ramos
            origen = self.headers.get("Origin")
            if origen and urllib.parse.urlparse(origen).netloc != self.headers.get("Host"):
                return self._json({"error": "origen no permitido"}, 403)
            try:
                largo = int(self.headers.get("Content-Length") or 0)
                cuerpo = json.loads(self.rfile.read(largo) or b"{}")
            except ValueError:
                return self._json({"error": "JSON inválido"}, 400)
            ruta = self.path.split("?")[0]
            try:
                if ruta == "/api/resolver":
                    return self._json(estado.resolver(
                        cuerpo.get("pesos") or {}, cuerpo.get("modo") or "vivo",
                        set(cuerpo.get("llenas") or []), set(cuerpo.get("fijas") or []),
                        cuerpo.get("dias") or []))
                if ruta in ("/api/ramos", "/api/personales"):
                    try:
                        if ruta == "/api/ramos":
                            estado.cambiar_ramos(cuerpo.get("ramos"))
                        else:
                            estado.guardar_personales(cuerpo.get("banner"), cuerpo.get("ventanas"))
                    except (ValueError, KeyError, TypeError) as e:
                        return self._json({"error": str(e)}, 400)
                    return self._json(estado.info())
                if ruta == "/api/actualizar":
                    return self._json(estado.actualizar(completa=True))
                if ruta == "/api/foco":
                    conocidas = {s for r, rc in estado.config["ramos"].items() for s in solver.siglas_de(r, rc or {})}
                    conocidas |= {s.get("sigla") for secs in estado.secciones.values() for s in secs}
                    estado.foco = [s for s in (cuerpo.get("siglas") or []) if s in conocidas][:12]
                    return self._json({"foco": estado.foco})
                if ruta == "/api/auto":
                    segundos = max(MIN_AUTO_SEGUNDOS, int(cuerpo.get("segundos") or MIN_AUTO_SEGUNDOS))
                    estado.auto = {"activo": bool(cuerpo.get("activo")), "segundos": segundos}
                    return self._json(estado.auto)
                if ruta == "/api/pesos":
                    pesos = {k: float(v) for k, v in (cuerpo.get("pesos") or {}).items()}
                    estado.pesos_guardados_path.write_text(json.dumps(pesos, indent=2), encoding="utf-8")
                    estado.pesos_inicio = {**estado.pesos_config, **pesos}
                    return self._json({"ok": True, "archivo": estado.pesos_guardados_path.name})
            except Exception as e:
                traceback.print_exc()
                return self._json({"error": str(e)}, 500)
            return self._json({"error": "no existe"}, 404)

    return Handler


def _ip_local() -> str:
    """IP del PC en la red local (no manda nada: un socket UDP solo elige la interfaz)."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config_sem3.yaml")
    ap.add_argument("--data-dir", default=str(solver.DATA_DIR))
    ap.add_argument("--semestre", default=None, help="semestre de buscacursos para actualizar en vivo (ej. 2027-1)")
    ap.add_argument("--referencia", default=None,
                    help="datos de un semestre terminado para estimar la demanda (ej. data/2026-1)")
    ap.add_argument("--puerto", type=int, default=8800)
    ap.add_argument("--no-abrir", action="store_true")
    ap.add_argument("--red", action="store_true",
                    help="abrir la app a la red local (otros equipos del mismo wifi pueden entrar)")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

    config_path = Path(args.config).resolve()
    semestre = args.semestre or str(solver.cargar_config(str(config_path)).get("semestre", "2026-2"))
    estado = Estado(config_path, Path(args.data_dir), semestre,
                    Path(args.referencia) if args.referencia else None)
    threading.Thread(target=estado.bucle_auto, daemon=True).start()
    servidor = ThreadingHTTPServer(("0.0.0.0" if args.red else "127.0.0.1", args.puerto), crear_handler(estado))
    url = f"http://127.0.0.1:{args.puerto}/"
    print(f"Horario UC en {url}  (Ctrl+C para cerrar)", flush=True)
    if args.red:
        print(f"En la red local: http://{_ip_local()}:{args.puerto}/  (cualquiera en el mismo wifi puede entrar)", flush=True)
    if not args.no_abrir:
        webbrowser.open(url)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
