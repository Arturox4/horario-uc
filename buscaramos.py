"""
Baja el resumen de reseñas de BuscaRamos (OSUC, buscaramos.osuc.dev) para cada
sigla del config y lo guarda en data/buscaramos.json.

Solo lee la pagina publica de cada ramo (https://buscaramos.osuc.dev/<SIGLA>),
que su robots.txt permite. NO usa /api/ (robots.txt lo prohibe). Cachea el HTML
en cache/buscaramos/ y espera entre pedidos reales.

Por ramo guarda: % de reseñas positivas, n de reseñas, dificultad
(Baja/Media/Alta), horas semanales, asistencia (Opcional/Obligatoria) y n de
votos de asistencia. Ramos sin reseñas quedan con None.

Uso:
    python buscaramos.py                 # todas las siglas de config.yaml
    python buscaramos.py IIC1103 TTF083  # solo esas
    python buscaramos.py --no-cache
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

import solver

BASE_URL = "https://buscaramos.osuc.dev/"
CACHE_DIR = Path("cache") / "buscaramos"
SALIDA = solver.DATA_DIR / "buscaramos.json"
DEFAULT_DELAY = 3.0
MAX_ERRORES_SEGUIDOS = 5  # con tantos errores seguidos se asume que el sitio esta caido
HEADERS = {"User-Agent": "horario-uc/1.0 (planificador personal de horario; lee paginas publicas, sin /api/)"}

_ultimo_pedido: float | None = None

_RE_OPINION = re.compile(r"Opinión General .*? (\d+) % positivas de (\d+) reseñas")
_RE_DIFICULTAD = re.compile(r"Nivel de Dificultad (\w+) (\d+(?:[.,]\d+)?) horas semanales")
_RE_ASISTENCIA = re.compile(r"Asistencia (\w+) Basado en (\d+) votos")
_RE_TOTAL = re.compile(r"Total Reseñas (\d+)")


def fetch_html(sigla: str, delay: float = DEFAULT_DELAY, use_cache: bool = True) -> str:
    global _ultimo_pedido
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache = CACHE_DIR / f"{sigla}.html"
    if use_cache and cache.exists():
        return cache.read_text(encoding="utf-8")
    if _ultimo_pedido is not None:
        espera = delay - (time.monotonic() - _ultimo_pedido)
        if espera > 0:
            time.sleep(espera)
    resp = requests.get(BASE_URL + sigla, headers=HEADERS, timeout=30)
    _ultimo_pedido = time.monotonic()
    resp.raise_for_status()
    resp.encoding = "utf-8"
    cache.write_text(resp.text, encoding="utf-8")
    return resp.text


def parse_resumen(html: str) -> dict:
    """Extrae el resumen de la pagina de un ramo. Campos sin datos quedan en None."""
    texto = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    total = _RE_TOTAL.search(texto)
    opinion = _RE_OPINION.search(texto)
    dificultad = _RE_DIFICULTAD.search(texto)
    asistencia = _RE_ASISTENCIA.search(texto)
    return {
        "resenas": int(total.group(1)) if total else 0,
        "positivas_pct": int(opinion.group(1)) if opinion else None,
        "dificultad": dificultad.group(1) if dificultad else None,
        "horas": float(dificultad.group(2).replace(",", ".")) if dificultad else None,
        "asistencia": asistencia.group(1) if asistencia else None,
        "votos_asistencia": int(asistencia.group(2)) if asistencia else 0,
    }


def todas_las_siglas(config: dict) -> list[str]:
    vistas: list[str] = []
    for ramo, cfg in config["ramos"].items():
        for s in solver.siglas_de(ramo, cfg):
            if s not in vistas:
                vistas.append(s)
    return vistas


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("siglas", nargs="*")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--data-dir", default=str(solver.DATA_DIR), help="carpeta de datos del semestre (para areas_fg)")
    ap.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--out", default=str(SALIDA))
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

    config = solver.resolver_areas_fg(solver.cargar_config(args.config), Path(args.data_dir))
    siglas = args.siglas or todas_las_siglas(config)
    out = Path(args.out)
    datos = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    hoy = dt.date.today().isoformat()
    errores_seguidos = 0
    for sigla in siglas:
        try:
            resumen = parse_resumen(fetch_html(sigla, args.delay, not args.no_cache))
        except requests.HTTPError as e:
            # BuscaRamos responde 503 para ramos que no tiene en su catalogo: se salta
            # ese ramo. Si pide bajar el ritmo (429) o fallan muchos seguidos (caida
            # real), se detiene para no insistir.
            codigo = e.response.status_code if e.response is not None else None
            errores_seguidos += 1
            print(f"{sigla}: sin pagina ({codigo})", file=sys.stderr)
            if codigo == 429 or errores_seguidos >= MAX_ERRORES_SEGUIDOS:
                print("BuscaRamos pide bajar el ritmo o parece caido; se detiene aqui. "
                      "Reintenta mas tarde (lo ya bajado queda en cache), idealmente con --delay 10.",
                      file=sys.stderr)
                break
            continue
        errores_seguidos = 0
        datos[sigla] = {**resumen, "url": BASE_URL + sigla, "fecha": hoy}
        r = resumen
        print(f"{sigla}: {r['resenas']} reseñas, {r['positivas_pct']}% positivas, "
              f"dificultad {r['dificultad']}, {r['horas']} h/sem, asistencia {r['asistencia']}", file=sys.stderr)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Escrito {out} ({len(datos)} ramos)", file=sys.stderr)


if __name__ == "__main__":
    main()
