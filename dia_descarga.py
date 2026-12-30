"""
Deja listos los datos de un semestre nuevo (por defecto 2027-1) con un solo comando.

    python dia_descarga.py --revisar    # sin internet: que ramos hay y cuales faltan
    python dia_descarga.py              # baja todo de buscacursos (13 consultas, con pausas)

Si buscacursos pide una verificacion de seguridad se detiene (no se la salta). Plan B, a mano:

    python dia_descarga.py --lista      # abre una pagina con los enlaces que hay que guardar
    python dia_descarga.py --paginas    # importa lo guardado en paginas/<semestre>/

--paginas se puede repetir durante la toma para refrescar cupos: la app abierta se recarga sola.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html as html_lib
import json
import socketserver
import sys
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests
from bs4 import BeautifulSoup

import mis_ramos
import scraper
import solver

AQUI = Path(__file__).resolve().parent
PUERTO_RECEPTOR = 8801


def fuentes(config: dict) -> tuple[list, list, tuple]:
    """(siglas sueltas, areas de FG, prefijos a excluir) que necesita el config."""
    siglas, areas, excluir = [], [], []
    for ramo, rc in config["ramos"].items():
        rc = rc or {}
        if rc.get("areas_fg"):
            areas += [a for a in rc["areas_fg"] if a not in areas]
            excluir += rc.get("excluir_prefijos") or []
        else:
            siglas += [s for s in solver.siglas_de(ramo, rc) if s not in siglas]
    return siglas, areas, tuple(excluir)


def url_de(semestre: str, **params) -> str:
    return scraper.BASE_URL + "?" + urllib.parse.urlencode({"cxml_semestre": semestre, **params})


def info_pagina(html: str) -> dict:
    """Semestres de las filas, semestres que ofrece el menu y area de FG buscada."""
    soup = BeautifulSoup(html, "html.parser")
    en_filas = set()
    for td in soup.select("tr.resultadosRowPar td[rel], tr.resultadosRowImpar td[rel]"):
        rel = td.get("rel")
        rel = " ".join(rel) if isinstance(rel, list) else rel
        en_filas.update(urllib.parse.parse_qs(urllib.parse.urlparse(rel).query).get("semestre", []))
    menu, area = set(), None
    for select in soup.find_all("select"):
        valores = {o.get("value") for o in select.find_all("option")}
        if "FTEO" in valores:
            elegida = select.find("option", selected=True)
            area = elegida.get("value") if elegida else None
        elif any(v and len(v) == 6 and v[:4].isdigit() and v[4] == "-" for v in valores):
            menu = valores
    return {"filas": en_filas, "menu": menu, "area": None if area == "TODOS" else area}


def guardar(data_dir: Path, por_sigla: dict) -> list[str]:
    """Escribe sigla -> secciones. No pisa datos buenos con una respuesta vacia."""
    data_dir.mkdir(parents=True, exist_ok=True)
    avisos = []
    for sigla, secs in por_sigla.items():
        path = data_dir / f"{sigla}.json"
        if not secs and path.exists() and json.loads(path.read_text(encoding="utf-8")):
            avisos.append(f"{sigla}: vino vacía, se conservan los datos anteriores")
            continue
        path.write_text(json.dumps(secs, ensure_ascii=False, indent=2), encoding="utf-8")
    return avisos


def guardar_area(data_dir: Path, area: str, siglas: list) -> None:
    path = data_dir / "areas_fg.json"
    indice = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    indice[area] = siglas
    path.write_text(json.dumps(indice, ensure_ascii=False, indent=2), encoding="utf-8")


def marcar(data_dir: Path, origen: str) -> None:
    """Va al final: es la señal con la que la app abierta recarga."""
    (data_dir / "descarga.json").write_text(json.dumps(
        {"fecha": dt.datetime.now().isoformat(timespec="seconds"), "origen": origen}), encoding="utf-8")


def descargar(config: dict, semestre: str, data_dir: Path, delay: float) -> int:
    siglas, areas, excluir = fuentes(config)
    guardado = False
    try:
        for i, sigla in enumerate(siglas):
            html = scraper.fetch_html(sigla, semestre, delay=delay, use_cache=False)
            info = info_pagina(html)
            if semestre not in info["menu"] and semestre not in info["filas"]:
                print(f"{semestre} todavía no está publicado en buscacursos. No se siguió consultando.")
                return 2
            if info["filas"] - {semestre}:
                print(f"{sigla}: buscacursos devolvió otro semestre {sorted(info['filas'])}. Me detengo.")
                return 1
            secs, avisos = scraper.parse_secciones(html, sigla)
            for a in [*guardar(data_dir, {sigla: secs}), *avisos]:
                print(f"  aviso: {a}")
            guardado = True
            print(f"[{i + 1}/{len(siglas) + len(areas)}] {sigla}: {len(secs)} secciones", flush=True)
        for i, area in enumerate(areas):
            por_sigla = scraper.scrape_area_fg(area, semestre, excluir, delay=delay, use_cache=False)
            if por_sigla:
                guardar(data_dir, {s: secs for s, (secs, _) in por_sigla.items()})
                guardar_area(data_dir, area, list(por_sigla))
            print(f"[{len(siglas) + i + 1}/{len(siglas) + len(areas)}] FG {area}: {len(por_sigla)} ramos", flush=True)
    except scraper.SitioBloqueado as e:
        print(f"\n{e}.\nMe detengo. Sigue a mano desde Chrome:\n"
              "  1) python dia_descarga.py --lista\n  2) python dia_descarga.py --paginas")
        return 3
    except requests.RequestException as e:
        print(f"\nbuscacursos no respondió: {e}\nVuelve a intentarlo en unos minutos; lo ya bajado quedó guardado.")
        return 1
    finally:
        if guardado:
            marcar(data_dir, "descarga")
    return 0


def leer_carpeta(carpeta: Path) -> list[tuple]:
    """(nombre, html) de las páginas guardadas a mano; la más nueva al final, para que mande."""
    paginas = [p for p in carpeta.glob("*") if p.suffix.lower() in (".html", ".htm") and not p.name.startswith("_")]
    paginas.sort(key=lambda p: p.stat().st_mtime)
    return [(p.name, p.read_text(encoding="utf-8", errors="replace")) for p in paginas]


def leer_paquete(path: Path) -> list[tuple]:
    """(nombre, html) de un paquete juntado desde Chrome: [{area, menu, filas: [<tr>...]}, ...]."""
    paginas = []
    for i, p in enumerate(json.loads(path.read_text(encoding="utf-8")), 1):
        area = html_lib.escape(p.get("area") or "TODOS")
        paginas.append((f"página {i}", f'<select><option value="FTEO"></option><option value="{area}" selected></option>'
                                       f'</select><table>{"".join(p["filas"])}</table>'))
    return paginas


def recibir(path: Path, clave: str, puerto: int = PUERTO_RECEPTOR, espera: float = 600) -> bool:
    """Espera UN paquete enviado por un formulario desde Chrome (solo 127.0.0.1) y lo guarda en `path`.

    `clave` evita que otra pagina abierta mande datos: el formulario debe repetirla.
    """
    listo = []

    class Receptor(BaseHTTPRequestHandler):
        timeout = 30

        def log_message(self, fmt, *args):
            pass

        def do_POST(self):
            largo = int(self.headers.get("Content-Length") or 0)
            codigo, texto = 400, "Paquete invalido"
            if 0 < largo < 50_000_000:
                try:
                    campos = urllib.parse.parse_qs(self.rfile.read(largo).decode("utf-8"))
                    datos = json.loads(campos["paquete"][0])
                    if campos["clave"] == [clave] and isinstance(datos, list) and all(isinstance(p.get("filas"), list) for p in datos):
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
                        codigo, texto = 200, f"Paquete recibido: {len(datos)} paginas"
                except (ValueError, KeyError, AttributeError):
                    pass
            self.send_response(codigo)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(texto.encode("utf-8"))
            if codigo == 200:
                listo.append(True)

    class Servidor(ThreadingHTTPServer):       # Chrome abre conexiones vacias de mas: no deben bloquear
        block_on_close = False

        def server_bind(self):
            socketserver.TCPServer.server_bind(self)     # sin getfqdn(): en macOS puede tardar 30 s o mas
            self.server_name, self.server_port = self.server_address[:2]

    fin = time.monotonic() + espera
    with Servidor(("127.0.0.1", puerto), Receptor) as servidor:
        servidor.timeout = 1
        while not listo and time.monotonic() < fin:
            servidor.handle_request()
    return bool(listo)


def importar(config: dict, semestre: str, data_dir: Path, paginas: list[tuple]) -> int:
    _, _, excluir = fuentes(config)
    if not paginas:
        print("No hay páginas para importar")
        return 1
    importadas, juntas = 0, {}
    for nombre, html in paginas:
        info = info_pagina(html)
        if not info["filas"]:
            print(f"  omitida {nombre}: no tiene resultados")
            continue
        if info["filas"] != {semestre}:
            print(f"  omitida {nombre}: es de {', '.join(sorted(info['filas']))}, no de {semestre}")
            continue
        por_sigla = scraper.parse_por_sigla(html)
        siglas = list(por_sigla)
        if info["area"]:
            siglas = [s for s in siglas if not (excluir and s.startswith(excluir))]
        for s in siglas:      # una sigla puede venir repartida o repetida entre paginas: manda la ultima
            juntas.setdefault(s, {}).update({x["nrc"]: x for x in por_sigla[s]})
        guardar(data_dir, {s: list(juntas[s].values()) for s in siglas})
        if info["area"]:
            guardar_area(data_dir, info["area"], siglas)
        importadas += 1
        print(f"  {nombre}: " + (f"FG {info['area']}, {len(siglas)} ramos" if info["area"]
                                   else ", ".join(siglas) if len(siglas) <= 5 else f"{len(siglas)} ramos"))
    if importadas:
        marcar(data_dir, "paginas")
    return 0 if importadas else 1


def lista(config: dict, semestre: str, carpeta: Path) -> Path:
    siglas, areas, _ = fuentes(config)
    enlaces = [(s, url_de(semestre, cxml_sigla=s)) for s in siglas]
    enlaces += [(f"FG {a}", url_de(semestre, cxml_area_fg=a)) for a in areas]
    filas = "".join(f'<li><label><input type="checkbox"> <a target="_blank" href="{html_lib.escape(u)}">{n}</a></label>'
                    for n, u in enlaces)
    carpeta.mkdir(parents=True, exist_ok=True)
    path = carpeta / "_abrir.html"
    path.write_text(f"""<!doctype html><html lang="es"><meta charset="utf-8"><title>Páginas {semestre}</title>
<style>body{{font:18px system-ui;max-width:640px;margin:40px auto;padding:0 16px}}li{{margin:10px 0}}</style>
<h1>Guardar buscacursos {semestre}</h1>
<p>Abre cada enlace, pulsa Cmd+S y guárdalo en:</p><p><code>{html_lib.escape(str(carpeta))}</code></p>
<p>El nombre del archivo da lo mismo, pero no repitas uno en la misma carpeta si no quieres reemplazarlo.</p>
<ol>{filas}</ol><p>Al terminar: <code>python dia_descarga.py --paginas</code></p></html>""", encoding="utf-8")
    return path


def revisar(config: dict, semestre: str, data_dir: Path, referencia: Path) -> bool:
    """Resumen sin internet. True si se puede abrir la app con al menos una seccion por ramo."""
    print(f"\nDatos de {semestre} en {data_dir}")
    listo = True
    indice_path = data_dir / "areas_fg.json"
    indice = json.loads(indice_path.read_text(encoding="utf-8")) if indice_path.exists() else {}
    for ramo, rc in config["ramos"].items():
        rc = rc or {}
        if rc.get("areas_fg"):
            faltan = [a for a in rc["areas_fg"] if not indice.get(a)]
            siglas = [s for a in rc["areas_fg"] for s in indice.get(a, [])]
        else:
            siglas = solver.siglas_de(ramo, rc)
            faltan = [s for s in siglas if not (data_dir / f"{s}.json").exists()]
        n = 0
        for s in dict.fromkeys(siglas):
            path = data_dir / f"{s}.json"
            n += len(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else 0
        listo &= n > 0
        print(f"  {'OK   ' if n else 'FALTA'} {ramo}: {n} secciones" + (f" (sin datos: {', '.join(faltan)})" if faltan else ""))
    try:
        solver.fracciones_demanda(referencia, config)
        print(f"  OK    demanda estimada con {referencia}")
    except ValueError as e:
        listo = False
        print(f"  FALTA {e}")
    return listo


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modo = ap.add_mutually_exclusive_group()
    modo.add_argument("--revisar", action="store_true", help="solo revisa lo que hay, sin internet")
    modo.add_argument("--lista", action="store_true", help="abre los enlaces para guardar a mano desde Chrome")
    modo.add_argument("--paginas", action="store_true", help="importa las páginas guardadas a mano")
    modo.add_argument("--paquete", help="importa un paquete .json juntado desde Chrome")
    modo.add_argument("--recibir", metavar="CLAVE", help="espera un paquete enviado desde Chrome y lo importa")
    ap.add_argument("--semestre", default="2027-1")
    ap.add_argument("--config", default=str(AQUI / "config_sem3.yaml"))
    ap.add_argument("--data-dir", default=None)
    ap.add_argument("--carpeta", default=None, help="dónde están las páginas guardadas")
    ap.add_argument("--referencia", default=str(AQUI / "data" / "2026-1"))
    ap.add_argument("--delay", type=float, default=scraper.DEFAULT_DELAY)
    args = ap.parse_args()

    config = solver.cargar_config(args.config)
    data_dir = Path(args.data_dir) if args.data_dir else AQUI / "data" / args.semestre
    carpeta = Path(args.carpeta) if args.carpeta else AQUI / "paginas" / args.semestre
    if args.lista:
        config["ramos"] = mis_ramos.a_config(mis_ramos.leer(config, Path(args.config)), config, data_dir)
        path = lista(config, args.semestre, carpeta)
        print(f"Guarda las páginas en {carpeta}")
        webbrowser.open(path.as_uri())
        return 0
    codigo = 0
    if args.paginas:
        codigo = importar(config, args.semestre, data_dir, leer_carpeta(carpeta))
    elif args.recibir:
        paquete = carpeta / "paquete.json"
        if not recibir(paquete, args.recibir):
            print("No llegó ningún paquete.")
            return 1
        codigo = importar(config, args.semestre, data_dir, leer_paquete(paquete))
    elif args.paquete:
        codigo = importar(config, args.semestre, data_dir, leer_paquete(Path(args.paquete)))
    elif not args.revisar:
        codigo = descargar(config, args.semestre, data_dir, args.delay)
        if codigo == 2:
            return codigo
    if revisar(config, args.semestre, data_dir, Path(args.referencia)):
        print("\nListo. Para abrir la app:\n  ./abrir_app.sh")
        return codigo
    print("\nTodavía no está completo.")
    return codigo or 1


if __name__ == "__main__":
    sys.exit(main())
