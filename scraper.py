"""
Scraper de buscacursos.uc.cl: baja y parsea las secciones de una sigla a JSON normalizado.

Uso:
    python scraper.py MAT1620 FIS1514 --semestre 2026-2
    python scraper.py MAT1620 --no-cache   # fuerza re-descarga
    # todos los cursos de una o varias areas de FG (una consulta por area),
    # sin deportes:
    python scraper.py --area-fg EISU HUMS --excluir-prefijo DPT

Cachea el HTML crudo en cache/<semestre>_<sigla>.html y respeta un delay
minimo entre requests reales (no pega al cache).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://buscacursos.uc.cl/"
DEFAULT_DELAY = 2.5
TIMEOUT = 60          # segundos por pedido (app.py usa menos en vivo: buscacursos a veces se queda pegado)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) horario-uc-scraper/0.1 (uso personal, no comercial)"
}

CACHE_DIR = Path("cache")
DATA_DIR = Path("data")

_last_request_ts: float | None = None


class SitioBloqueado(RuntimeError):
    """buscacursos pidio una verificacion de seguridad: hay que detenerse, no insistir."""


def revisar_bloqueo(status: int, texto: str) -> None:
    if status in (403, 429) or "Verificación de Seguridad" in texto[:5000]:
        raise SitioBloqueado(f"buscacursos pidió una verificación de seguridad (HTTP {status})")


class ScraperWarning:
    """Anomalia detectada al parsear, para reportar sin romper el JSON."""

    def __init__(self, nrc: str, seccion: str, mensaje: str):
        self.nrc = nrc
        self.seccion = seccion
        self.mensaje = mensaje

    def __str__(self) -> str:
        return f"[NRC {self.nrc} sec {self.seccion}] {self.mensaje}"


def fetch_busqueda(params: dict, cache_name: str, cache_dir: Path = CACHE_DIR,
                   delay: float = DEFAULT_DELAY, use_cache: bool = True, timeout: float | None = None) -> str:
    """GET a buscacursos con `params`, usando cache en disco (cache_dir/cache_name) si existe."""
    global _last_request_ts

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = cache_dir / cache_name

    if use_cache and cache_path.exists():
        return cache_path.read_text(encoding="utf-8")

    if _last_request_ts is not None:
        elapsed = time.monotonic() - _last_request_ts
        if elapsed < delay:
            time.sleep(delay - elapsed)

    resp = requests.get(BASE_URL, params=params, headers=HEADERS, timeout=timeout or TIMEOUT)
    _last_request_ts = time.monotonic()
    resp.encoding = "utf-8"
    revisar_bloqueo(resp.status_code, resp.text)
    resp.raise_for_status()

    cache_path.write_text(resp.text, encoding="utf-8")
    return resp.text


def fetch_html(sigla: str, semestre: str, cache_dir: Path = CACHE_DIR,
                delay: float = DEFAULT_DELAY, use_cache: bool = True, timeout: float | None = None) -> str:
    """Devuelve el HTML de resultados para una sigla, usando cache en disco si existe."""
    return fetch_busqueda({"cxml_semestre": semestre, "cxml_sigla": sigla}, f"{semestre}_{sigla}.html",
                          cache_dir, delay, use_cache, timeout)


def siglas_en_html(html: str) -> list[str]:
    """Siglas (en orden de aparicion, sin repetir) de una pagina de resultados."""
    soup = BeautifulSoup(html, "html.parser")
    siglas: list[str] = []
    for fila in soup.select("tr.resultadosRowPar, tr.resultadosRowImpar"):
        tds = fila.find_all("td", recursive=False)
        if len(tds) < 18:
            continue
        rel = tds[1].get("rel", "")
        sigla = urllib.parse.parse_qs(urllib.parse.urlparse(rel).query).get("sigla", [""])[0]
        if sigla and sigla not in siglas:
            siglas.append(sigla)
    return siglas


def scrape_area_fg(area: str, semestre: str, excluir_prefijos: tuple = (), cache_dir: Path = CACHE_DIR,
                   delay: float = DEFAULT_DELAY, use_cache: bool = True, timeout: float | None = None) -> dict:
    """sigla -> (secciones, warnings) de todos los cursos de un area de FG, con UNA consulta."""
    html = fetch_busqueda({"cxml_semestre": semestre, "cxml_area_fg": area}, f"{semestre}_FG_{area}.html",
                          cache_dir, delay, use_cache, timeout)
    return {s: parse_secciones(html, s) for s in siglas_en_html(html) if not s.startswith(tuple(excluir_prefijos))}


def parse_horario_cell(td, nrc: str, seccion: str, warnings: list[ScraperWarning]) -> list[dict]:
    """Convierte la tabla interna de horario en una lista de bloques (dia, modulo, tipo, sala)."""
    bloques: list[dict] = []
    tabla = td.find("table")
    if tabla is None:
        return bloques

    for fila in tabla.find_all("tr"):
        celdas = fila.find_all("td")
        if len(celdas) < 3:
            continue
        dia_mod_raw = celdas[0].get_text(strip=True)
        tipo = celdas[1].get_text(strip=True)
        sala = celdas[2].get_text(strip=True)

        if ":" not in dia_mod_raw:
            warnings.append(ScraperWarning(nrc, seccion, f"fila de horario sin ':': {dia_mod_raw!r}"))
            continue

        dias_part, modulos_part = dia_mod_raw.split(":", 1)
        dias = [d.strip() for d in dias_part.split("-") if d.strip()]
        modulos_raw = [m.strip() for m in modulos_part.split(",") if m.strip()]

        for dia in dias:
            if dia not in ("L", "M", "W", "J", "V", "S"):
                warnings.append(ScraperWarning(nrc, seccion, f"dia fuera de L-M-W-J-V-S: {dia!r}"))
            for modulo_raw in modulos_raw:
                try:
                    modulo = int(modulo_raw)
                except ValueError:
                    warnings.append(ScraperWarning(nrc, seccion, f"modulo no numerico: {modulo_raw!r}"))
                    modulo = modulo_raw
                else:
                    if not (1 <= modulo <= 9):
                        warnings.append(ScraperWarning(nrc, seccion, f"modulo fuera de 1-9: {modulo}"))
                if sala == "" or sala.upper() == "SIN SALA":
                    sala_norm = None
                else:
                    sala_norm = sala
                bloques.append({"dia": dia, "modulo": modulo, "tipo": tipo, "sala": sala_norm})

    return bloques


def _texto_a_bool(texto: str) -> bool:
    return texto.strip().upper() == "SI"


def parse_por_sigla(html: str) -> dict:
    """sigla -> secciones de una pagina con muchos cursos (la lee una sola vez)."""
    por_sigla: dict = {}
    for s in parse_secciones(html, None)[0]:
        if s["sigla"]:
            por_sigla.setdefault(s["sigla"], []).append(s)
    return por_sigla


def parse_secciones(html: str, sigla_exacta: str | None) -> tuple[list[dict], list[ScraperWarning]]:
    """Parsea el HTML de resultados y devuelve solo las secciones con sigla exacta (None = todas)."""
    soup = BeautifulSoup(html, "html.parser")
    filas = soup.select("tr.resultadosRowPar, tr.resultadosRowImpar")

    secciones: list[dict] = []
    warnings: list[ScraperWarning] = []

    for fila in filas:
        tds = fila.find_all("td", recursive=False)
        if len(tds) < 18:
            warnings.append(ScraperWarning("?", "?", f"fila con {len(tds)} columnas (se esperaban 18), se omite"))
            continue

        celda_sigla = tds[1]
        rel = celda_sigla.get("rel", "")
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(rel).query)
        sigla = qs.get("sigla", [""])[0]

        if sigla_exacta is not None and sigla != sigla_exacta:
            continue

        nrc = tds[0].get_text(strip=True)
        seccion_txt = tds[4].get_text(strip=True)

        profesores = [a.get_text(strip=True) for a in tds[10].find_all("a")]
        if not profesores:
            texto_prof = tds[10].get_text(strip=True)
            if texto_prof:
                profesores = [texto_prof]

        bloques = parse_horario_cell(tds[16], nrc, seccion_txt, warnings)

        def to_int(texto: str, campo: str) -> int | None:
            texto = texto.strip()
            try:
                return int(texto)
            except ValueError:
                warnings.append(ScraperWarning(nrc, seccion_txt, f"campo {campo!r} no numerico: {texto!r}"))
                return None

        seccion = {
            "nrc": nrc,
            "sigla": sigla,
            "seccion": seccion_txt,
            "permite_retiro": _texto_a_bool(tds[2].get_text(strip=True)),
            "ingles": _texto_a_bool(tds[3].get_text(strip=True)),
            "aprob_especial": _texto_a_bool(tds[5].get_text(strip=True)),
            "area_fg": tds[6].get_text(strip=True) or None,
            "formato": tds[7].get_text(strip=True) or None,
            "categoria": tds[8].get_text(strip=True) or None,
            "nombre": tds[9].get_text(strip=True),
            "profesores": profesores,
            "campus": tds[11].get_text(strip=True) or None,
            "creditos": to_int(tds[12].get_text(strip=True), "creditos"),
            "vacantes_total": to_int(tds[13].get_text(strip=True), "vacantes_total"),
            "vacantes_disp": to_int(tds[14].get_text(strip=True), "vacantes_disp"),
            "bloques": bloques,
        }
        secciones.append(seccion)

    return secciones, warnings


def scrape_sigla(sigla: str, semestre: str, cache_dir: Path = CACHE_DIR,
                  delay: float = DEFAULT_DELAY, use_cache: bool = True,
                  timeout: float | None = None) -> tuple[list[dict], list[ScraperWarning]]:
    html = fetch_html(sigla, semestre, cache_dir=cache_dir, delay=delay, use_cache=use_cache, timeout=timeout)
    return parse_secciones(html, sigla)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("siglas", nargs="*", help="Siglas a buscar, ej: MAT1620 FIS1514")
    parser.add_argument("--area-fg", nargs="+", default=[],
                        help="Areas de FG a bajar completas (ARTS CSOC CTEC EISU HUMS PMAT SBIE FFIL FTEO)")
    parser.add_argument("--excluir-prefijo", action="append", default=[],
                        help="Con --area-fg: descarta siglas con este prefijo (ej. DPT = deportes)")
    parser.add_argument("--semestre", default="2026-2")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    parser.add_argument("--no-cache", action="store_true", help="Fuerza re-descarga ignorando el cache")
    parser.add_argument("--out-dir", default=str(DATA_DIR))
    args = parser.parse_args()

    sys.stderr.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    if not args.siglas and not args.area_fg:
        parser.error("indica siglas o --area-fg")


    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    trabajos = [(s, None) for s in args.siglas]
    for area in args.area_fg:
        por_sigla = scrape_area_fg(area, args.semestre, tuple(args.excluir_prefijo),
                                   delay=args.delay, use_cache=not args.no_cache)
        print(f"== FG {area} ({args.semestre}): {len(por_sigla)} siglas ==", file=sys.stderr)
        print(f"{area}: [{', '.join(por_sigla)}]")  # lista lista para pegar en config.yaml
        trabajos += [(s, r) for s, r in por_sigla.items()]
        # indice area -> siglas, para que config.yaml pueda usar `areas_fg: [...]`
        indice_path = out_dir / "areas_fg.json"
        indice = json.loads(indice_path.read_text(encoding="utf-8")) if indice_path.exists() else {}
        indice[area] = list(por_sigla)
        indice_path.write_text(json.dumps(indice, ensure_ascii=False, indent=2), encoding="utf-8")

    for sigla, ya_parseado in trabajos:
        print(f"== {sigla} ({args.semestre}) ==", file=sys.stderr)
        secciones, warnings = ya_parseado or scrape_sigla(
            sigla, args.semestre, delay=args.delay, use_cache=not args.no_cache
        )

        out_path = out_dir / f"{sigla}.json"
        out_path.write_text(
            json.dumps(secciones, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"  {len(secciones)} secciones -> {out_path}", file=sys.stderr)

        if warnings:
            print(f"  {len(warnings)} anomalias detectadas:", file=sys.stderr)
            for w in warnings:
                print(f"    - {w}", file=sys.stderr)


if __name__ == "__main__":
    main()
