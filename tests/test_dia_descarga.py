"""Pruebas sin internet: requests.get siempre esta reemplazado."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app
import dia_descarga as dd
import scraper
import solver

SEM = "2027-1"
CONFIG = {
    "ramos": {"MAT1630": {}, "TERMO": {"opciones": ["FIS1523", "ICM1003"]},
              "OPT_FG": {"areas_fg": ["ARTS"], "excluir_prefijos": ["DPT"]}},
    "banners": {"total": 16, "mio": 15, "sobredemanda": 1.25},
}


def fila(sigla, num, disp=20, total=20, semestre=SEM, profe="Profe"):
    return f"""<tr class="resultadosRowPar"><td>{sigla}{num}</td>
<td class="tooltipInfoCurso" rel="informacionCurso.ajax.php?semestre={semestre}&amp;sigla={sigla}&amp;seccion={num}">{sigla}</td>
<td>SI</td><td>NO</td><td>{num}</td><td>NO</td><td></td><td>Presencial</td><td></td><td>Curso</td>
<td><a>{profe}</a></td><td>San Joaquín</td><td>10</td><td>{total}</td><td>{disp}</td><td></td>
<td><table><tr><td>L:{num}</td><td>CLAS</td><td>A1</td></tr></table></td><td></td></tr>"""


def pagina(filas="", menu=(SEM, "2026-2"), area="TODOS"):
    ops = "".join(f'<option value="{m}">{m}</option>' for m in menu)
    areas = "".join(f'<option value="{a}"{" selected" if a == area else ""}>{a}</option>' for a in ("TODOS", "ARTS", "FTEO"))
    return f"<html><select>{ops}</select><select>{areas}</select><table>{filas}</table></html>"


PAGINAS = {"MAT1630": pagina(fila("MAT1630", 1) + fila("MAT1630", 2)), "FIS1523": pagina(fila("FIS1523", 3)),
           "ICM1003": pagina(), "ARTS": pagina(fila("ART1", 4) + fila("DPT1", 5), area="ARTS")}


def respuesta(texto, status=200):
    r = mock.Mock(status_code=status, text=texto)
    r.raise_for_status = lambda: None
    return r


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.data, self.carpeta = self.d / "data", self.d / "paginas"
        self.carpeta.mkdir()
        self.salida = io.StringIO()
        antes = os.getcwd()
        os.chdir(self.d)                       # el cache del scraper cae en la carpeta temporal
        self.addCleanup(os.chdir, antes)

    def correr(self, f, *a):
        with contextlib.redirect_stdout(self.salida):
            return f(*a)

    def leer(self, nombre):
        return json.loads((self.data / nombre).read_text(encoding="utf-8"))


class TestDescargar(Base):
    def bajar(self, responder):
        with mock.patch.object(scraper.requests, "get", side_effect=responder) as get:
            return self.correr(dd.descargar, CONFIG, SEM, self.data, 0), get.call_count

    def test_completa(self):
        codigo, n = self.bajar(lambda url, params, **k: respuesta(
            PAGINAS[params.get("cxml_sigla") or params["cxml_area_fg"]]))
        self.assertEqual((codigo, n), (0, 4))
        self.assertEqual(len(self.leer("MAT1630.json")), 2)
        self.assertEqual(self.leer("areas_fg.json"), {"ARTS": ["ART1"]})
        self.assertTrue((self.data / "descarga.json").exists())

    def test_no_publicado_hace_una_sola_consulta_y_no_escribe(self):
        codigo, n = self.bajar(lambda *a, **k: respuesta(pagina(menu=("2026-3", "2026-2"))))
        self.assertEqual((codigo, n), (2, 1))
        self.assertFalse(self.data.exists())

    def test_se_detiene_ante_la_verificacion(self):
        for r in (respuesta("x", 403), respuesta("<title>Verificación de Seguridad</title>")):
            codigo, n = self.bajar(lambda *a, r=r, **k: r)
            self.assertEqual((codigo, n), (3, 1))
        self.assertEqual(list(self.d.glob("cache/*")), [])


class TestImportar(Base):
    def test_paginas_guardadas(self):
        for i, (n, h) in enumerate(PAGINAS.items()):
            (self.carpeta / f"{n}.html").write_text(h, encoding="utf-8")
        (self.carpeta / "vieja.html").write_text(pagina(fila("MAT1630", 9, semestre="2026-1")), encoding="utf-8")
        self.assertEqual(self.correr(dd.importar, CONFIG, SEM, self.data, dd.leer_carpeta(self.carpeta)), 0)
        self.assertEqual([s["seccion"] for s in self.leer("MAT1630.json")], ["1", "2"])
        self.assertEqual(self.leer("areas_fg.json"), {"ARTS": ["ART1"]})
        self.assertIn("es de 2026-1", self.salida.getvalue())

    def test_manda_la_mas_nueva(self):
        for nombre, disp, t in (("a.html", 3, 2000), ("b.html", 15, 1000)):
            p = self.carpeta / nombre
            p.write_text(pagina(fila("MAT1630", 1, disp=disp)), encoding="utf-8")
            os.utime(p, (t, t))
        self.correr(dd.importar, CONFIG, SEM, self.data, dd.leer_carpeta(self.carpeta))
        self.assertEqual(self.leer("MAT1630.json")[0]["vacantes_disp"], 3)

    def test_paquete_de_chrome(self):
        p = self.d / "p.json"
        p.write_text(json.dumps([{"area": "TODOS", "filas": [fila("MAT1630", 1)]},
                                 {"area": "ARTS", "filas": [fila("ART1", 4), fila("DPT1", 5)]}]), encoding="utf-8")
        self.assertEqual(self.correr(dd.importar, CONFIG, SEM, self.data, dd.leer_paquete(p)), 0)
        self.assertEqual(len(self.leer("MAT1630.json")), 1)
        self.assertEqual(self.leer("areas_fg.json"), {"ARTS": ["ART1"]})

    def test_receptor_exige_la_clave(self):
        import socket
        import threading
        import time
        import urllib.error
        import urllib.parse
        import urllib.request
        with socket.socket() as x:
            x.bind(("127.0.0.1", 0))
            puerto = x.getsockname()[1]
        destino, res = self.d / "r" / "paquete.json", []
        hilo = threading.Thread(target=lambda: res.append(dd.recibir(destino, "abc", puerto, 10)))
        hilo.start()
        paquete = json.dumps([{"area": "TODOS", "filas": ["<tr>ñ</tr>"]}])

        def enviar(clave):
            cuerpo = urllib.parse.urlencode({"clave": clave, "paquete": paquete}).encode()
            pedido = urllib.request.Request(f"http://127.0.0.1:{puerto}/", cuerpo)
            for _ in range(50):
                try:
                    with urllib.request.urlopen(pedido, timeout=5) as r:
                        return r.status
                except urllib.error.HTTPError as e:
                    return e.code
                except urllib.error.URLError:
                    time.sleep(0.05)

        self.assertEqual(enviar("otra"), 400)
        vacia = socket.create_connection(("127.0.0.1", puerto))   # como las que abre Chrome por adelantado
        self.addCleanup(vacia.close)
        self.assertFalse(destino.exists())
        self.assertEqual(enviar("abc"), 200)
        hilo.join(10)
        self.assertEqual(res, [True])
        self.assertEqual(dd.leer_paquete(destino)[0][0], "página 1")

    def test_vacia_no_pisa(self):
        dd.guardar(self.data, {"X": [{"nrc": "1"}]})
        self.assertTrue(dd.guardar(self.data, {"X": []}))
        self.assertEqual(self.leer("X.json"), [{"nrc": "1"}])


class TestDemanda(Base):
    def test_estima_por_profesor_sigla_o_promedio(self):
        ref = self.d / "ref"
        dd.guardar(ref, {"MAT1630": [
            {"sigla": "MAT1630", "profesores": ["A"], "vacantes_total": 100, "vacantes_disp": 0},
            {"sigla": "MAT1630", "profesores": ["B"], "vacantes_total": 100, "vacantes_disp": 75}]})
        f = solver.fracciones_demanda(ref, CONFIG)
        s = {"sigla": "MAT1630", "vacantes_total": 80}
        self.assertEqual(solver.demanda_estimada({**s, "profesores": ["A"]}, f), 100)
        self.assertEqual(solver.demanda_estimada({**s, "profesores": ["B"]}, f), 20)
        self.assertEqual(solver.demanda_estimada({**s, "profesores": ["Nuevo"]}, f), 60)
        self.assertEqual(solver.demanda_estimada({"sigla": "Z", "vacantes_total": 80}, f), 60)
        nueva = {**s, "profesores": ["A"], "vacantes_disp": 80}
        solver.anotar_banners({"MAT1630": [nueva]}, CONFIG)
        self.assertEqual(nueva["_demanda"], 0)                 # sin referencia: el problema original
        solver.anotar_banners({"MAT1630": [nueva]}, CONFIG, f)
        self.assertEqual(nueva["_demanda"], 100)


class TestApp(Base):
    def setUp(self):
        super().setUp()
        dd.guardar(self.data, {"MAT1630": scraper.parse_secciones(PAGINAS["MAT1630"], "MAT1630")[0]})
        cfg = self.d / "c.yaml"
        cfg.write_text("ramos: {MAT1630: {}}\npesos: {}\n", encoding="utf-8")
        self.e = app.Estado(cfg, self.data, SEM)

    def test_bloqueo_apaga_el_modo_en_vivo(self):
        self.e.auto = {"activo": True, "segundos": 5}
        with mock.patch.object(scraper.requests, "get", return_value=respuesta("x", 403)):
            self.e._actualizar()
        self.assertFalse(self.e.auto["activo"])
        self.assertIn("verificación", self.e.error)

    def test_recarga_al_importar(self):
        self.assertFalse(self.e.revisar_importacion())
        dd.guardar(self.data, {"MAT1630": scraper.parse_secciones(pagina(fila("MAT1630", 1, disp=0)), "MAT1630")[0]})
        dd.marcar(self.data, "paginas")
        self.assertTrue(self.e.revisar_importacion())
        self.assertEqual(self.e.eventos[0]["tipo"], "se_lleno")


if __name__ == "__main__":
    unittest.main()
