"""
Solver de horario: backtracking sobre las secciones de cada ramo en config.yaml,
usando los JSON normalizados que deja scraper.py en data/.

Uso:
    python solver.py --config config.yaml --data-dir data --top 5
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path

import yaml

DATA_DIR = Path("data")
DIAS_ORDEN = ["L", "M", "W", "J", "V", "S"]
MODULOS = range(1, 10)
RIESGO_UMBRAL = 5  # vacantes_disp <= este valor se considera riesgoso
RESPALDO_TOPE = 3  # respaldos contados como maximo por ramo coordinado, para que no domine el puntaje
ALMUERZO_DESPUES_DE = 4  # el almuerzo (13:30-14:50) va entre el modulo 4 y el 5
POP_MIN, POP_MAX = 0.25, 4.0  # cotas del factor de popularidad (ver calcular_popularidad)
ROBUSTEZ_PASO = 3  # defaults de config `robustez`: P(sigue viable) al paso 3...
ROBUSTEZ_TASA = 0.15  # ...con la misma tasa por defecto del simulador
RESENAS_K = 3  # "reseñas virtuales" en la mediana: con pocas reseñas el dato pesa poco (ver vector_resenas)
RESENAS_ARCHIVO = "buscaramos.json"
PERSONALES_ARCHIVO = "datos_personales.json"


def cargar_config(path: str = "config.yaml") -> dict:
    with open(path, encoding="utf-8") as f:
        config = yaml.safe_load(f)
    return con_datos_personales(config, Path(path).resolve().parent)


def con_datos_personales(config: dict, carpeta: Path) -> dict:
    """Agrega banner y ventanas de datos_personales.json (junto al config, fuera de git) si existe."""
    try:
        datos = json.loads((carpeta / PERSONALES_ARCHIVO).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return config
    if datos.get("banner") and config.get("banners"):
        config["banners"]["mio"] = datos["banner"]
    if datos.get("ventanas"):
        config["ventanas_inscripcion"] = datos["ventanas"]
    return config


def cargar_secciones(sigla: str, data_dir: Path = DATA_DIR) -> list[dict]:
    path = Path(data_dir) / f"{sigla}.json"
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def siglas_de(ramo: str, ramo_cfg: dict | None) -> list[str]:
    """Un ramo puede ser una sigla fija o un cupo con `opciones` (ej. un optativo de una lista)."""
    return list((ramo_cfg or {}).get("opciones") or [ramo])


def resolver_areas_fg(config: dict, data_dir: Path = DATA_DIR) -> dict:
    """Ramos con `areas_fg: [EISU, ...]` toman sus `opciones` de data_dir/areas_fg.json.

    Ese indice lo escribe `scraper.py --area-fg ...`, asi cada semestre usa los FG que
    realmente se dictaron. `excluir_prefijos: [DPT]` en el ramo descarta siglas.
    """
    for ramo, cfg in config["ramos"].items():
        areas = (cfg or {}).get("areas_fg")
        if not areas:
            continue
        path = Path(data_dir) / "areas_fg.json"
        if not path.exists():
            raise FileNotFoundError(f"{ramo} usa areas_fg pero falta {path}: corre scraper.py --area-fg "
                                    f"{' '.join(areas)} --out-dir {data_dir}")
        indice = json.loads(path.read_text(encoding="utf-8"))
        excluir = tuple((cfg or {}).get("excluir_prefijos") or ())
        opciones: list[str] = []
        for area in areas:
            for s in indice.get(area, []):
                if s not in opciones and not (excluir and s.startswith(excluir)):
                    opciones.append(s)
        cfg["opciones"] = opciones
    return config


def cargar_todo(config: dict, data_dir: Path = DATA_DIR) -> dict:
    """ramo -> todas las secciones de todas sus siglas posibles.

    Si a una opcion le falta su JSON en data/, avisa y la salta (hay que correr scraper.py).
    """
    resolver_areas_fg(config, data_dir)
    resultado = {}
    for ramo, cfg in config["ramos"].items():
        secciones = []
        for sigla in siglas_de(ramo, cfg):
            try:
                secciones.extend(cargar_secciones(sigla, data_dir))
            except FileNotFoundError:
                print(f"Aviso: falta {Path(data_dir) / (sigla + '.json')} (opcion de {ramo}); "
                      f"corre: python scraper.py {sigla}", file=sys.stderr)
        resultado[ramo] = secciones
    cargar_resenas(config, data_dir)
    return resultado


def cargar_resenas(config: dict, data_dir: Path = DATA_DIR) -> dict:
    """Lee data/buscaramos.json (si existe) y lo deja en config["_resenas"] para el puntaje."""
    path = Path(data_dir) / RESENAS_ARCHIVO
    if not path.exists():
        path = DATA_DIR / RESENAS_ARCHIVO  # las reseñas no dependen del semestre
    if "_resenas" not in config:
        config["_resenas"] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return config["_resenas"]


def _mediana(xs: list) -> float:
    xs = sorted(xs)
    if not xs:
        return 0.0
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def vector_resenas(resenas: dict) -> dict:
    """sigla -> (asistencia, carga, dificultad, opinion) a partir del resumen de BuscaRamos.

    Cada valor se "encoge" hacia neutro segun cuantas reseñas lo respaldan:
    peso = n / (n + RESENAS_K). Asi un ramo con 1 reseña casi no se mueve.
      asistencia: +1 Opcional, -1 Obligatoria            (n = votos de asistencia)
      carga:      horas/sem por sobre la mediana (shrink hacia la mediana)
      dificultad: +1 Baja, 0 Media, -1 Alta
      opinion:    fraccion positiva sobre la mediana     (n = reseñas)
    Ramos sin datos quedan en 0 (neutro).
    """
    horas_med = _mediana([r["horas"] for r in resenas.values() if r.get("horas") is not None])
    pos_med = _mediana([r["positivas_pct"] / 100 for r in resenas.values() if r.get("positivas_pct") is not None])
    vec = {}
    for sigla, r in resenas.items():
        n = r.get("resenas") or 0
        nv = r.get("votos_asistencia") or 0
        peso, peso_v = n / (n + RESENAS_K), nv / (nv + RESENAS_K)
        asis = {"Opcional": 1, "Obligatoria": -1}.get(r.get("asistencia"), 0) * peso_v
        carga = (r["horas"] - horas_med) * peso if r.get("horas") is not None else 0.0
        dif = {"Baja": 1, "Media": 0, "Alta": -1}.get(r.get("dificultad"), 0) * peso
        opin = (r["positivas_pct"] / 100 - pos_med) * peso if r.get("positivas_pct") is not None else 0.0
        vec[sigla] = (asis, carga, dif, opin)
    return vec


def etiqueta(ramo: str, seccion: dict) -> str:
    """'MAT1620' o, para un ramo con opciones, 'OPT_BIO=BIO143M'."""
    sigla = seccion.get("sigla", ramo)
    return ramo if sigla == ramo else f"{ramo}={sigla}"


def cumple_restricciones_individuales(seccion: dict, restricciones: dict) -> bool:
    if "prob_banner" in seccion:
        # modo banners: lo que importa es la probabilidad de que quede cupo en tu banner
        if seccion["prob_banner"] < restricciones.get("prob_minima", 0.05):
            return False
    elif (seccion.get("vacantes_disp") or 0) <= 0:
        return False
    campus_ok = restricciones.get("campus_permitidos")
    if campus_ok:
        online = "online" in (seccion.get("formato") or "").lower()
        if not online and seccion.get("campus") and seccion["campus"] not in campus_ok:
            return False
    no_antes = restricciones.get("no_antes_de_modulo")
    if no_antes:
        for b in seccion["bloques"]:
            if isinstance(b["modulo"], int) and b["modulo"] < no_antes:
                return False
    return True


def filtrar_candidatos(secciones_por_ramo: dict, restricciones: dict) -> dict:
    return {
        sigla: [s for s in secciones if cumple_restricciones_individuales(s, restricciones)]
        for sigla, secciones in secciones_por_ramo.items()
    }


def _puede_topar(ramo_cfg: dict | None) -> set:
    return set((ramo_cfg or {}).get("puede_topar") or [])


# Reglas de tope de la Escuela de Ingenieria UC (pagina "Inscripcion de cursos"):
#   - No se acepta tope entre catedras, laboratorios y talleres (CLAS/LAB/TAL).
#   - Los cursos DPT, RII y CARA cuentan como catedra (todos sus bloques).
#   - No se controla el tope de ayudantias (AYU) ni de salidas a terreno (TER)...
#   - ...salvo las ayudantias de cursos de la Facultad de Matematicas (MAT), que SI se controlan.
#   - No se controla el tope del laboratorio de IIC1103.
# Tipos desconocidos se tratan como controlados (lado seguro).
PREFIJOS_COMO_CATEDRA = ("DPT", "RII", "CARA")
PREFIJOS_AYU_CONTROLADA = ("MAT",)
TIPOS_SIN_CONTROL = {"AYU", "TER"}
EXCEPCIONES_SIN_CONTROL = {("IIC1103", "LAB")}


def bloque_controlado(sigla: str, tipo: str, excusado: set = frozenset()) -> bool:
    """True si un tope de este bloque cuenta como conflicto segun las reglas de la Escuela.

    `excusado` es el `puede_topar` del ramo en config.yaml: un permiso extra que
    el usuario puede dar a mano (nunca aplica a CLAS ni a cursos tipo catedra).
    """
    sigla = sigla or ""
    if sigla.startswith(PREFIJOS_COMO_CATEDRA):
        return True
    if tipo == "CLAS":
        return True
    if (sigla, tipo) in EXCEPCIONES_SIN_CONTROL or tipo in excusado:
        return False
    if tipo == "AYU":
        return sigla.startswith(PREFIJOS_AYU_CONTROLADA)
    return tipo not in TIPOS_SIN_CONTROL


def hay_tope(b1: dict, excusado1: set, b2: dict, excusado2: set, sigla1: str = "", sigla2: str = "") -> bool:
    """True si b1 y b2 caen en el mismo dia/modulo y ese tope no esta permitido.

    Solo hay conflicto si AMBOS bloques son controlados: un bloque sin control
    (ej. una ayudantia que no es de MAT) puede toparse con cualquier cosa.
    """
    if b1["dia"] != b2["dia"] or b1["modulo"] != b2["modulo"]:
        return False
    return bloque_controlado(sigla1, b1["tipo"], excusado1) and bloque_controlado(sigla2, b2["tipo"], excusado2)


def hay_conflicto(sec_a: dict, excusado_a: set, sec_b: dict, excusado_b: set) -> bool:
    sa, sb = sec_a.get("sigla", ""), sec_b.get("sigla", "")
    for b1 in sec_a["bloques"]:
        for b2 in sec_b["bloques"]:
            if hay_tope(b1, excusado_a, b2, excusado_b, sa, sb):
                return True
    return False


def es_invisible(ramo: str, sigla: str, tipo: str, config: dict | None) -> bool:
    """Bloques que no cuentan para el puntaje (config `invisibles`), ej. ayudantias o labs a los que no vas.

    Cada regla es {sigla?, tipo?}: calza si coinciden todas las claves que trae.
    `sigla` calza con la sigla real o con el nombre del ramo en config.
    Ojo: solo afecta el puntaje. Los topes siguen las reglas de la Escuela + `puede_topar`.
    """
    for regla in (config or {}).get("invisibles") or []:
        if not regla:
            continue
        if "tipo" in regla and regla["tipo"] != tipo:
            continue
        if "sigla" in regla and regla["sigla"] not in (sigla, ramo):
            continue
        return True
    return False


# ---- precalculo por seccion como mascaras de bits
#
# Con optativos de muchas siglas (ej. 39 teologicos) hay cientos de miles de
# combinaciones, asi que topes y puntaje se calculan con operaciones de bits:
#   ctrl     -> celdas (dia, modulo) con bloques CONTROLADOS para topes:
#               dos secciones topan  <=>  (ctrl_a & ctrl_b) != 0
#   vis[d]   -> modulos del dia d con bloques visibles (no `invisibles`)
#   clas[d]  -> lo mismo, solo CLAS visibles (para catedras pegadas)
# Bit (m - 1) = modulo m. Equivale a hay_conflicto() y a contar bloque por bloque.

_DIA_IDX = {d: i for i, d in enumerate(DIAS_ORDEN)}
_MASCARA_MANANA = (1 << ALMUERZO_DESPUES_DE) - 1  # modulos 1..4


class _Feat:
    __slots__ = ("ctrl", "vis", "clas", "trivial", "resena")

    def __init__(self, ctrl: int, vis: int, clas: int, trivial: bool, resena: tuple):
        self.ctrl, self.vis, self.clas, self.trivial, self.resena = ctrl, vis, clas, trivial, resena


class Contexto:
    """Cache de mascaras y probabilidades por seccion, valido mientras no cambien config,
    candidatos ni vacantes (crear uno nuevo si cambian)."""

    def __init__(self, config: dict | None = None, popularidad: dict | None = None):
        self.config = config or {}
        self.ramos_cfg = self.config.get("ramos", {}) or {}
        self.dias_deseados = (self.config.get("restricciones") or {}).get("dias_libres_deseados") or []
        self.popularidad = popularidad
        self._feat: dict = {}
        self._prob: dict = {}
        self._alts: dict = {}
        self._forma: dict = {}
        self._compat: dict = {}
        self.resenas = vector_resenas(self.config.get("_resenas") or {})

    def feat(self, ramo: str, sec: dict) -> _Feat:
        clave = (ramo, id(sec))
        hit = self._feat.get(clave)
        if hit is None:
            # se guarda la seccion junto al resultado para que su id no se reutilice
            hit = self._feat[clave] = (sec, self._calcular(ramo, sec))
        return hit[1]

    def _calcular(self, ramo: str, sec: dict) -> _Feat:
        sigla = sec.get("sigla", ramo)
        exc = _puede_topar(self.ramos_cfg.get(ramo))
        ctrl = vis = clas = 0
        for b in sec["bloques"]:
            d, m = _DIA_IDX.get(b["dia"]), b["modulo"]
            if d is None or not isinstance(m, int) or not 1 <= m <= 9:
                continue
            bit = 1 << (d * 9 + m - 1)
            if bloque_controlado(sigla, b["tipo"], exc):
                ctrl |= bit
            if not es_invisible(ramo, sigla, b["tipo"], self.config):
                vis |= bit
                if b["tipo"] == "CLAS":
                    clas |= bit
        trivial = bool((self.ramos_cfg.get(ramo) or {}).get("trivial"))
        return _Feat(ctrl, vis, clas, trivial, self.resenas.get(sigla, (0.0, 0.0, 0.0, 0.0)))

    def alternativas(self, ramo: str, candidatos: dict) -> list:
        """[(nrc, ctrl)] de las secciones candidatas del ramo (asume candidatos fijos en este contexto)."""
        hit = self._alts.get(ramo)
        if hit is None:
            hit = self._alts[ramo] = [(s["nrc"], self.feat(ramo, s).ctrl) for s in candidatos.get(ramo, [])]
        return hit

    def compatibles(self, ramo: str, resto: int, candidatos: dict) -> frozenset:
        """NRCs candidatos del ramo que no topan con la mascara `resto`."""
        clave = (ramo, resto)
        hit = self._compat.get(clave)
        if hit is None:
            hit = self._compat[clave] = frozenset(
                nrc for nrc, ctrl in self.alternativas(ramo, candidatos) if not ctrl & resto)
        return hit

    def forma(self, vis: int, clas: int, triv: int) -> tuple:
        """(ventanas, pegadas, dias_libres, modulo_1, almuerzo, trivial_extremos) de unas mascaras."""
        clave = (vis, clas, triv)
        hit = self._forma.get(clave)
        if hit is None:
            hit = self._forma[clave] = (
                _ventanas(vis), _pegadas(clas), _dias_libres(vis, self.dias_deseados),
                _modulo_1(vis), _almuerzo(vis), _trivial_extremos(vis, triv))
        return hit

    def prob(self, sec: dict, tasa: float, pasos: int) -> float:
        if "prob_banner" in sec:
            return sec["prob_banner"]
        clave = (id(sec), tasa, pasos)
        hit = self._prob.get(clave)
        if hit is None:
            p = tasa * (self.popularidad or {}).get(sec["nrc"], 1.0)
            hit = self._prob[clave] = (sec, prob_seccion_viable(sec.get("vacantes_disp") or 0, p, pasos))
        return hit[1]


def backtracking(candidatos: dict, config: dict, ctx: Contexto | None = None) -> list[dict]:
    """Devuelve todas las combinaciones (ramo -> seccion) sin conflictos duros."""
    ctx = ctx or Contexto(config)
    ramos = list(candidatos.keys())
    opciones = [[(s, ctx.feat(r, s).ctrl) for s in candidatos[r]] for r in ramos]

    combos: list[dict] = []
    elegido: list = []

    def rec(i: int, ocupado: int) -> None:
        if i == len(ramos):
            combos.append(dict(zip(ramos, elegido)))
            return
        for seccion, ctrl in opciones[i]:
            if not ctrl & ocupado:
                elegido.append(seccion)
                rec(i + 1, ocupado | ctrl)
                elegido.pop()

    rec(0, 0)
    return combos


def _dias(combo: dict, ctx: Contexto) -> tuple[int, int, int]:
    """Mascaras de la combinacion: visibles, CLAS visibles y visibles de ramos triviales."""
    vis = clas = triv = 0
    for ramo, s in combo.items():
        f = ctx.feat(ramo, s)
        vis |= f.vis
        clas |= f.clas
        if f.trivial:
            triv |= f.vis
    return vis, clas, triv


def _por_dia(mascara: int) -> list[int]:
    """Separa una mascara empaquetada en 6 mascaras de 9 bits (bit m-1 = modulo m)."""
    return [(mascara >> (9 * i)) & 0x1FF for i in range(len(DIAS_ORDEN))]


def _ventanas(vis: int) -> int:
    total = 0
    for m in _por_dia(vis):
        k = m.bit_count()
        if k >= 2:
            total += m.bit_length() - (m & -m).bit_length() + 1 - k
    return total


def _pegadas(clas: int) -> int:
    return sum((m & (m >> 1)).bit_count() for m in _por_dia(clas))


def _dias_libres(vis: int, dias_deseados: list) -> int:
    dias = _por_dia(vis)
    return sum(1 for d in dias_deseados if d not in _DIA_IDX or not dias[_DIA_IDX[d]])


def _modulo_1(vis: int) -> int:
    return sum(1 for m in _por_dia(vis) if m & 1)


def _almuerzo(vis: int) -> int:
    return sum(1 for m in _por_dia(vis) if m & _MASCARA_MANANA and m >> ALMUERZO_DESPUES_DE)


def _trivial_extremos(vis: int, triv: int) -> int:
    total = 0
    for m, t in zip(_por_dia(vis), _por_dia(triv)):
        if not m or not t:
            continue
        lo, hi = (m & -m).bit_length() - 1, m.bit_length() - 1
        total += (t >> lo) & 1
        if hi != lo:
            total += (t >> hi) & 1
    return total


def contar_ventanas(combo: dict, config: dict | None = None) -> int:
    """Modulos libres entre la primera y la ultima clase visible de cada dia (el almuerzo no cuenta)."""
    return _ventanas(_dias(combo, Contexto(config))[0])


def contar_catedras_pegadas(combo: dict, config: dict | None = None) -> int:
    """Pares de modulos de CLAS consecutivos (sin hueco) en un mismo dia."""
    return _pegadas(_dias(combo, Contexto(config))[1])


def contar_dias_libres(combo: dict, dias_deseados: list, config: dict | None = None) -> int:
    return _dias_libres(_dias(combo, Contexto(config))[0], dias_deseados)


def contar_modulo_1(combo: dict, config: dict | None = None) -> int:
    """Dias con algun bloque visible a las 08:20 (modulo 1)."""
    return _modulo_1(_dias(combo, Contexto(config))[0])


def contar_almuerzo_entremedio(combo: dict, config: dict | None = None) -> int:
    """Dias con clases visibles antes (mod 1-4) Y despues (mod 5-9) del almuerzo."""
    return _almuerzo(_dias(combo, Contexto(config))[0])


def contar_trivial_extremos(combo: dict, config: dict | None = None) -> int:
    """Extremos de dia (primer o ultimo modulo visible) ocupados por un ramo `trivial: true`."""
    vis, _, triv = _dias(combo, Contexto(config))
    return _trivial_extremos(vis, triv)


def contar_riesgo_cupos(combo: dict, umbral: int = RIESGO_UMBRAL) -> int:
    return sum(1 for s in combo.values() if (s.get("vacantes_disp") or 0) <= umbral)


# ---- robustez: mismo modelo que simulador.py, pero calculado exacto (sin Monte Carlo)

def calcular_popularidad(secciones_por_ramo: dict) -> dict:
    """NRC -> factor de popularidad (1.0 = promedio de su sigla).

    popularidad = fraccion libre promedio de la sigla / fraccion libre de la seccion,
    acotada a [POP_MIN, POP_MAX]. Se compara por sigla real: en un ramo con
    opciones cada sigla es un curso distinto con su propia demanda.
    """
    por_sigla: dict = {}
    for secciones in secciones_por_ramo.values():
        for s in secciones:
            por_sigla.setdefault(s.get("sigla"), []).append(s)
    pop = {}
    for secciones in por_sigla.values():
        fracs = {}
        for s in secciones:
            total = s.get("vacantes_total") or 0
            disp = s.get("vacantes_disp") or 0
            if total > 0 and disp > 0:
                fracs[s["nrc"]] = disp / total
        if not fracs:
            continue
        media = sum(fracs.values()) / len(fracs)
        for nrc, f in fracs.items():
            pop[nrc] = max(POP_MIN, min(POP_MAX, media / f))
    return pop


def prob_seccion_viable(disp: int, p: float, pasos: int) -> float:
    """P(queda >= 1 cupo tras `pasos`), si cada cupo se va con prob p en cada paso (como el simulador)."""
    if disp <= 0:
        return 0.0
    p = min(1.0, max(0.0, p))
    sigue_un_cupo = (1 - p) ** pasos
    return 1 - (1 - sigue_un_cupo) ** disp


def prob_combo_viable(combo: dict, popularidad: dict, tasa: float, pasos: int) -> float:
    prob = 1.0
    for s in combo.values():
        p = tasa * popularidad.get(s["nrc"], 1.0)
        prob *= prob_seccion_viable(s.get("vacantes_disp") or 0, p, pasos)
    return prob


def _respaldos(combo: dict, candidatos: dict, ctx: Contexto, feats: list | None = None) -> dict:
    feats = feats or [(r, s, ctx.feat(r, s)) for r, s in combo.items()]
    respaldos = {}
    for i, (ramo, elegido, _) in enumerate(feats):
        if not (ctx.ramos_cfg.get(ramo) or {}).get("coordinado"):
            continue
        resto = 0
        for j, (_, _, f) in enumerate(feats):
            if j != i:
                resto |= f.ctrl
        compat = ctx.compatibles(ramo, resto, candidatos)
        n = len(compat) - (elegido["nrc"] in compat)
        respaldos[ramo] = min(n, RESPALDO_TOPE)
    return respaldos


def contar_respaldos(combo: dict, candidatos: dict, config: dict) -> dict:
    """Para ramos coordinados, cuantas otras secciones siguen siendo compatibles."""
    return _respaldos(combo, candidatos, Contexto(config))


def puntaje_profesores(combo: dict, config: dict) -> tuple[float, list]:
    preferidos = set(config.get("profes_preferidos") or [])
    evitar = set(config.get("profes_evitar") or [])
    if not preferidos and not evitar:
        return 0.0, []
    pesos = config.get("pesos", {})
    peso_pref = pesos.get("profes_preferidos", 0)
    peso_evitar = pesos.get("profes_evitar", 0)

    total = 0.0
    detalle = []
    for sigla, seccion in combo.items():
        for prof in seccion.get("profesores", []):
            if prof in preferidos:
                total += peso_pref
                detalle.append(f"+{peso_pref} preferido {prof} ({sigla})")
            elif prof in evitar:
                total += peso_evitar
                detalle.append(f"{peso_evitar} evitar {prof} ({sigla})")
    return total, detalle


# Componentes del puntaje, en orden. Cada uno se multiplica por pesos[nombre];
# "profesores" va aparte porque ya viene ponderado.
COMPONENTES = ("ventanas", "catedras_pegadas", "dia_libre", "modulo_1", "almuerzo_entremedio",
               "trivial_extremos", "riesgo_cupos", "robustez", "respaldo", "facilidad",
               "asistencia", "carga", "dificultad", "opinion")


def _medir(combo: dict, candidatos: dict, config: dict, ctx: Contexto, facilidad: dict | None) -> tuple:
    """(valores por componente en orden COMPONENTES, respaldos, prob_viable, prof_total, prof_detalle)."""
    feats = [(r, s, ctx.feat(r, s)) for r, s in combo.items()]
    vis = clas = triv = 0
    asis = carga = dif = opin = 0.0
    for _, _, f in feats:
        vis |= f.vis
        clas |= f.clas
        if f.trivial:
            triv |= f.vis
        a, c, d, o = f.resena
        asis += a
        carga += c
        dif += d
        opin += o

    pesos = config.get("pesos", {})
    respaldos = _respaldos(combo, candidatos, ctx, feats) if pesos.get("respaldo") else {}

    prob_viable = None
    if pesos.get("robustez"):
        if ctx.popularidad is None:
            ctx.popularidad = calcular_popularidad(candidatos)
        rob_cfg = config.get("robustez") or {}
        tasa, paso = rob_cfg.get("tasa", ROBUSTEZ_TASA), rob_cfg.get("paso", ROBUSTEZ_PASO)
        prob_viable = 1.0
        for _, s, _ in feats:
            prob_viable *= ctx.prob(s, tasa, paso)

    facilidad_total = 0.0
    if facilidad:
        for ramo, seccion in combo.items():
            clave = f"{seccion.get('sigla', ramo)}-{seccion['seccion']}"
            if clave in facilidad:
                facilidad_total += facilidad[clave].get("puntaje", 0)

    ventanas, pegadas, libres, modulo_1, almuerzo, triviales = ctx.forma(vis, clas, triv)
    valores = (
        ventanas,
        pegadas,
        libres,
        modulo_1,
        almuerzo,
        triviales,
        contar_riesgo_cupos(combo),
        prob_viable or 0,
        sum(respaldos.values()),
        facilidad_total,
        asis,
        carga,
        dif,
        opin,
    )
    prof_total, prof_detalle = puntaje_profesores(combo, config)
    return valores, respaldos, prob_viable, prof_total, prof_detalle


def _vector_pesos(config: dict) -> tuple:
    pesos = config.get("pesos", {})
    return tuple(pesos.get(k, 0) for k in COMPONENTES)


def puntaje(combo: dict, candidatos: dict, config: dict, facilidad: dict | None = None,
            popularidad: dict | None = None, ctx: Contexto | None = None) -> tuple:
    """Puntaje total y desglosado.

    facilidad es opcional: {"SIGLA-seccion": {"puntaje": 0-10}}.
    popularidad (para la robustez) se calcula desde `candidatos` si no se pasa.
    Los bloques `invisibles` del config no cuentan para ventanas, dias, modulo 1, etc.
    `ctx` reutiliza el precalculo entre llamadas (top_combos lo usa).
    """
    ctx = ctx or Contexto(config, popularidad)
    valores, respaldos, prob_viable, prof_total, prof_detalle = _medir(combo, candidatos, config, ctx, facilidad)
    desglose = {k: v * w for k, v, w in zip(COMPONENTES, valores, _vector_pesos(config))}
    desglose["profesores"] = prof_total
    total = sum(desglose.values())
    extra = {
        "ventanas_count": valores[0],
        "catedras_pegadas_count": valores[1],
        "dias_libres_count": valores[2],
        "modulo_1_count": valores[3],
        "almuerzo_entremedio_count": valores[4],
        "trivial_extremos_count": valores[5],
        "riesgo_cupos_count": valores[6],
        "prob_viable": prob_viable,
        "respaldos": respaldos,
        "profesores_detalle": prof_detalle,
    }
    return total, desglose, extra


def ranking(candidatos: dict, config: dict, facilidad: dict | None = None,
            ctx: Contexto | None = None) -> list[tuple[float, dict]]:
    """Todas las combinaciones factibles como (total, combo), de mayor a menor puntaje.

    Solo calcula el total (sin armar el desglose), que es lo caro con cientos de
    miles de combinaciones. El desglose se pide despues con puntaje() para las
    que se van a mostrar. Empates: se mantiene el orden del backtracking.
    """
    ctx = ctx or Contexto(config, calcular_popularidad(candidatos))
    w = _vector_pesos(config)
    evaluados = []
    for combo in backtracking(candidatos, config, ctx):
        valores, _, _, prof_total, _ = _medir(combo, candidatos, config, ctx, facilidad)
        total = prof_total
        for v, p in zip(valores, w):
            total += v * p
        evaluados.append((total, combo))
    evaluados.sort(key=lambda t: t[0], reverse=True)
    return evaluados


# ---- medir una vez, ponderar muchas (para la app interactiva)

def medir_todas(candidatos: dict, config: dict, facilidad: dict | None = None) -> list[tuple]:
    """[(valores, prof_total, combo)] de TODAS las combinaciones factibles, sin ponderar.

    `valores` va en el orden de COMPONENTES y no depende de los pesos, asi que al
    mover un peso basta con reponderar() (una multiplicacion por combinacion) en
    vez de volver a medir. Respaldo y robustez se calculan siempre.
    """
    calc = {**config, "pesos": {**(config.get("pesos") or {}), "respaldo": 1, "robustez": 1}}
    ctx = Contexto(calc, calcular_popularidad(candidatos))
    medidas = []
    for combo in backtracking(candidatos, calc, ctx):
        valores, _, _, prof_total, _ = _medir(combo, candidatos, calc, ctx, facilidad)
        medidas.append((valores, prof_total, combo))
    return medidas


def _estimar_combinaciones(ctrls: list[list[int]], muestras: int = 4000) -> float:
    """Cuantas combinaciones (parciales o completas) recorreria el backtracking, por muestreo."""
    rnd = random.Random(1)
    vivas = [0] * len(ctrls)
    for _ in range(muestras):
        ocupado = 0
        for i, xs in enumerate(ctrls):
            c = rnd.choice(xs)
            if c & ocupado:
                break
            ocupado |= c
            vivas[i] += 1
    producto, peor = 1, 0.0
    for v, xs in zip(vivas, ctrls):
        producto *= len(xs)
        peor = max(peor, producto * v / muestras)
    return peor


def recortar(candidatos: dict, config: dict, limite: int) -> dict:
    """Si hay demasiadas combinaciones deja las secciones mas prometedoras de los ramos con mas opciones.

    1) Entre secciones con el mismo horario quedan las 2 mejores (reseñas y cupo): el resto daria
       planes iguales con menos puntaje.
    2) Si aun no basta, sale de a poco la peor del ramo con mas secciones.
    Devuelve `candidatos` tal cual cuando cabe.
    """
    ctx = Contexto(config, calcular_popularidad(candidatos))
    ctrls = lambda c: [[ctx.feat(r, s).ctrl for s in secs] for r, secs in c.items()]  # noqa: E731
    if _estimar_combinaciones(ctrls(candidatos)) <= limite:
        return candidatos
    p, rob = config.get("pesos") or {}, config.get("robustez") or {}

    def nota(ramo, s):
        asis, carga, dif, opin = ctx.feat(ramo, s).resena
        return (asis * p.get("asistencia", 0) + carga * p.get("carga", 0) + dif * p.get("dificultad", 0)
                + opin * p.get("opinion", 0) + p.get("robustez", 0)
                * ctx.prob(s, rob.get("tasa", ROBUSTEZ_TASA), rob.get("paso", ROBUSTEZ_PASO)))

    out = {}
    for ramo, secs in candidatos.items():
        por_horario: dict = {}
        for s in sorted(secs, key=lambda s: -nota(ramo, s)):
            f = ctx.feat(ramo, s)
            por_horario.setdefault((f.ctrl, f.vis, f.clas), []).append(s)
        out[ramo] = [s for grupo in por_horario.values() for s in grupo[:2]]
        out[ramo].sort(key=lambda s: -nota(ramo, s))
    while _estimar_combinaciones(ctrls(out)) > limite:
        ramo = max(out, key=lambda r: len(out[r]))
        if len(out[ramo]) <= 3:
            break
        out[ramo] = out[ramo][:max(3, int(len(out[ramo]) * 0.85))]
    return out


def reponderar(medidas: list, pesos: dict) -> list[tuple[float, int]]:
    """[(total, indice en medidas)] de mayor a menor (empates: orden del backtracking)."""
    w = tuple(pesos.get(k, 0) for k in COMPONENTES)
    totales = []
    for i, (valores, prof_total, _) in enumerate(medidas):
        t = prof_total
        for v, p in zip(valores, w):
            t += v * p
        totales.append((t, i))
    totales.sort(key=lambda x: x[0], reverse=True)
    return totales


def desglose_de(valores: tuple, prof_total: float, pesos: dict) -> dict:
    d = {k: v * pesos.get(k, 0) for k, v in zip(COMPONENTES, valores)}
    d["profesores"] = prof_total
    return d


# ---- modelo de banners (prioridad de inscripcion 1..N, el 1 inscribe primero)
#
# Los datos de buscacursos de un semestre ya terminado son el estado FINAL de
# cada seccion. Con eso se reconstruye la toma:
#   demanda   = cupos que se ocuparon (total - libres). Si termino en 0, la
#               demanda real fue mayor que el total: se estima total * sobredemanda.
#   reparto   = cada alumno de esa demanda cae en un banner segun el "perfil" de
#               la sigla (ej. ramos de ingenieria: 85% entre los banners 8 y 16).
#   en el banner b quedan: total - (alumnos de los banners 1..b-1).
# Supuestos: secciones independientes; nadie se cambia de seccion al llenarse.

BANNERS_DEFAULT = {"total": 16, "mio": 15, "sobredemanda": 1.25, "prob_minima": 0.05}


def config_banners(config: dict) -> dict | None:
    """Config `banners` con defaults, o None si no usa el modelo o falta decir cual es tu banner."""
    b = config.get("banners")
    b = {**BANNERS_DEFAULT, **b} if b else None
    return b if b and b["mio"] else None


def pesos_banners(sigla: str, cfg_b: dict) -> list[float]:
    """Fraccion de la demanda de la sigla que inscribe en cada banner (suma 1)."""
    n = cfg_b.get("total", 16)
    for perfil in (cfg_b.get("perfiles") or {}).values():
        if sigla.startswith(tuple(perfil.get("prefijos") or ())):
            lo, hi = perfil["rango"]
            frac = perfil["fraccion"]
            dentro = [b for b in range(1, n + 1) if lo <= b <= hi]
            fuera = n - len(dentro)
            return [frac / len(dentro) if lo <= b <= hi else ((1 - frac) / fuera if fuera else 0.0)
                    for b in range(1, n + 1)]
    return [1 / n] * n


def demanda_seccion(sec: dict, sobredemanda: float) -> int:
    total = sec.get("vacantes_total") or 0
    libres = sec.get("vacantes_disp") or 0
    if total > 0 and libres <= 0:
        return round(total * sobredemanda)
    return max(0, total - libres)


def prob_queda_cupo(total: int, demanda: int, p: float) -> float:
    """P(Binomial(demanda, p) <= total - 1): que no se hayan ocupado todos los cupos."""
    if total <= 0:
        return 0.0
    if demanda < total or p <= 0:
        return 1.0
    if p >= 1:
        return 0.0
    lp, lq = math.log(p), math.log1p(-p)
    acum = 0.0
    for k in range(total):
        acum += math.exp(math.lgamma(demanda + 1) - math.lgamma(k + 1) - math.lgamma(demanda - k + 1)
                         + k * lp + (demanda - k) * lq)
    return min(1.0, acum)


def fracciones_demanda(ref_dir: Path, config: dict) -> dict:
    """Demanda / cupos de un semestre ya terminado, para estimar la de uno que recien se publica.

    Devuelve {"profesor": {(sigla, profesor): f}, "sigla": {sigla: f}, "global": f}.
    """
    sobre = (config_banners(config) or BANNERS_DEFAULT)["sobredemanda"]
    por_prof: dict = {}
    por_sigla: dict = {}
    todo = [0, 0]
    for path in sorted(Path(ref_dir).glob("*.json")):
        datos = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(datos, list):
            continue                     # areas_fg.json, buscaramos.json, descarga.json
        for s in datos:
            total = s.get("vacantes_total") or 0
            if total <= 0:
                continue
            sigla = s.get("sigla")
            grupos = [por_prof.setdefault((sigla, p), [0, 0]) for p in set(s.get("profesores") or [])]
            for g in [*grupos, por_sigla.setdefault(sigla, [0, 0]), todo]:
                g[0] += demanda_seccion(s, sobre)
                g[1] += total
    if not todo[1]:
        raise ValueError(f"no hay secciones con cupos en la referencia {ref_dir}")
    return {"profesor": {k: d / t for k, (d, t) in por_prof.items()},
            "sigla": {k: d / t for k, (d, t) in por_sigla.items()},
            "global": todo[0] / todo[1]}


def demanda_estimada(sec: dict, fracciones: dict) -> int:
    """Demanda esperada segun la referencia: mismo profesor > misma sigla > promedio general."""
    sigla = sec.get("sigla")
    profes = [fracciones["profesor"][(sigla, p)] for p in sec.get("profesores") or []
              if (sigla, p) in fracciones["profesor"]]
    f = sum(profes) / len(profes) if profes else fracciones["sigla"].get(sigla, fracciones["global"])
    return round((sec.get("vacantes_total") or 0) * f)


def anotar_banners(secciones_por_ramo: dict, config: dict, fracciones: dict | None = None) -> dict:
    """Agrega a cada seccion (in place) `_demanda` y `_pesos_banner` segun su estado final.

    Con `fracciones` (semestre recien publicado o en plena toma) la demanda es la mayor entre
    la ya vista y la estimada: sin eso, una oferta sin inscritos daria 100% de cupo a todo.
    """
    cfg_b = config_banners(config) or BANNERS_DEFAULT
    pesos_por_sigla: dict = {}
    for secciones in secciones_por_ramo.values():
        for s in secciones:
            sigla = s.get("sigla", "")
            if sigla not in pesos_por_sigla:
                pesos_por_sigla[sigla] = pesos_banners(sigla, cfg_b)
            s["_pesos_banner"] = pesos_por_sigla[sigla]
            s["_demanda"] = demanda_seccion(s, cfg_b["sobredemanda"])
            if fracciones:
                s["_demanda"] = max(s["_demanda"], demanda_estimada(s, fracciones))
            s["_total"] = s.get("vacantes_total") or 0
    return secciones_por_ramo


def estado_en_banner(secciones_por_ramo: dict, banner: int) -> dict:
    """Copia de las secciones como se esperan al INICIO del banner (ya inscribieron 1..banner-1).

    vacantes_disp = cupos esperados; prob_banner = P(queda al menos 1 cupo).
    Requiere anotar_banners() antes.
    """
    estado = {}
    for ramo, secciones in secciones_por_ramo.items():
        nuevas = []
        for s in secciones:
            p = sum(s["_pesos_banner"][:banner - 1])
            esperado = max(0, round(s["_total"] - s["_demanda"] * p))
            nuevas.append({**s, "vacantes_disp": esperado,
                           "prob_banner": prob_queda_cupo(s["_total"], s["_demanda"], p)})
        estado[ramo] = nuevas
    return estado


def plan_b(combo: dict, ramo: str, candidatos: dict, config: dict) -> dict | None:
    """Mejor alternativa para `ramo` si la seccion elegida se cae, manteniendo el resto fijo."""
    ramos_cfg = config.get("ramos", {})
    excusados = {r: _puede_topar(ramos_cfg.get(r)) for r in combo}
    resto = {r: s for r, s in combo.items() if r != ramo}
    elegido = combo[ramo]

    alternativas = [
        alt
        for alt in candidatos.get(ramo, [])
        if alt["nrc"] != elegido["nrc"]
        and all(not hay_conflicto(alt, excusados[ramo], s, excusados[r]) for r, s in resto.items())
    ]
    if not alternativas:
        return None
    alternativas.sort(key=lambda s: s.get("vacantes_disp", 0), reverse=True)
    return alternativas[0]


def top_combos(candidatos: dict, config: dict, n: int = 5, facilidad: dict | None = None) -> list:
    """[(total, desglose, extra, combo)] de las n mejores combinaciones."""
    ctx = Contexto(config, calcular_popularidad(candidatos))
    return [(*puntaje(combo, candidatos, config, facilidad, ctx=ctx), combo)
            for _, combo in ranking(candidatos, config, facilidad, ctx)[:n]]


def dibujar_grilla(combo: dict, ancho: int = 16) -> str:
    celdas = {(d, m): [] for d in DIAS_ORDEN for m in MODULOS}
    for ramo, seccion, b in _bloques_combo(combo):
        if b["dia"] in DIAS_ORDEN and isinstance(b["modulo"], int) and b["modulo"] in MODULOS:
            celdas[(b["dia"], b["modulo"])].append(f"{seccion.get('sigla', ramo)}-{b['tipo']}")

    lineas = ["Mod".ljust(5) + "".join(d.center(ancho) for d in DIAS_ORDEN)]
    lineas.append("-" * len(lineas[0]))
    for m in MODULOS:
        fila = str(m).ljust(5)
        for d in DIAS_ORDEN:
            contenido = ",".join(celdas[(d, m)]) or "."
            fila += contenido.center(ancho)
        lineas.append(fila)
    return "\n".join(lineas)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--data-dir", default=str(DATA_DIR))
    ap.add_argument("--top", type=int, default=5)
    args = ap.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")

    config = cargar_config(args.config)
    secciones_por_ramo = cargar_todo(config, Path(args.data_dir))
    candidatos = filtrar_candidatos(secciones_por_ramo, config.get("restricciones", {}))

    vacios = [r for r, secs in candidatos.items() if not secs]
    if vacios:
        print(f"Sin secciones candidatas para: {', '.join(vacios)} (revisa vacantes/no_antes_de_modulo)", file=sys.stderr)
        return

    top = top_combos(candidatos, config, n=args.top)
    if not top:
        print("No hay combinaciones factibles: todas las secciones topan entre si.", file=sys.stderr)
        return

    for rank, (total, desglose, extra, combo) in enumerate(top, start=1):
        print(f"\n=== Opcion {rank}: puntaje {total:.1f} ===")
        for ramo, seccion in combo.items():
            print(f"  {etiqueta(ramo, seccion)} sec {seccion['seccion']} NRC {seccion['nrc']} - {', '.join(seccion['profesores'])} (disp {seccion['vacantes_disp']})")
        print("  Desglose:", {k: round(v, 1) for k, v in desglose.items()})
        for ramo in combo:
            b = plan_b(combo, ramo, candidatos, config)
            if b:
                print(f"  Plan B {ramo}: {b.get('sigla', ramo)} sec {b['seccion']} NRC {b['nrc']} (disp {b.get('vacantes_disp')})")
            else:
                print(f"  Plan B {ramo}: no hay alternativa compatible")

    print("\nGrilla de la opcion 1:\n")
    print(dibujar_grilla(top[0][3]))


if __name__ == "__main__":
    main()
