import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests

import app
import scraper
import solver


def bloque(dia, modulo, tipo="CLAS"):
    return {"dia": dia, "modulo": modulo, "tipo": tipo, "sala": "A1"}


def seccion(sigla, num, bloques, disp=10, total=20):
    return {"nrc": f"{sigla}-{num}", "sigla": sigla, "seccion": str(num), "nombre": sigla,
            "profesores": ["Profe"], "campus": "San Joaquín", "formato": "Presencial",
            "vacantes_total": total, "vacantes_disp": disp, "bloques": bloques}


DATOS = {
    "AAA1000": [seccion("AAA1000", 1, [bloque("L", 2)]), seccion("AAA1000", 2, [bloque("M", 2)])],
    "BBB1000": [seccion("BBB1000", 1, [bloque("L", 3)]), seccion("BBB1000", 2, [bloque("L", 5)])],
}
CONFIG = """
ramos:
  AAA1000: {coordinado: true, puede_topar: []}
  BBB1000: {coordinado: false, puede_topar: []}
restricciones: {dias_libres_deseados: []}
pesos: {ventanas: -3, catedras_pegadas: 2, almuerzo_entremedio: -2}
"""


class TestApp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.data = d / "data"
        self.data.mkdir()
        for sigla, secs in DATOS.items():
            (self.data / f"{sigla}.json").write_text(json.dumps(secs), encoding="utf-8")
        self.cfg = d / "config.yaml"
        self.cfg.write_text(CONFIG, encoding="utf-8")
        self.e = app.Estado(self.cfg, self.data, "2026-1")

    def tearDown(self):
        self.tmp.cleanup()

    def ramo(self, sigla, **extra):
        return {"id": sigla, "nombre": sigla, "lista": None, "opciones": [sigla], "solo": [], **extra}

    def tomados(self):
        return {x["ramo"] for op in self.resolver()["opciones"] for x in op["secciones"]}

    def test_agregar_quitar_y_elegir_ramos(self):
        (self.data / "CCC1000.json").write_text(json.dumps([seccion("CCC1000", 1, [bloque("J", 3)])]), encoding="utf-8")
        self.e.cambiar_ramos([self.ramo("AAA1000", solo=["AAA1000-2"]), self.ramo("CCC1000")])
        self.assertEqual(self.tomados(), {"AAA1000", "CCC1000"})
        self.assertTrue(all(op["secciones"][0]["nrc"] == "AAA1000-2" for op in self.resolver()["opciones"]))
        otra = app.Estado(self.cfg, self.data, "2026-1")          # queda guardado al reabrir
        self.assertEqual([r["id"] for r in otra.mis_ramos], ["AAA1000", "CCC1000"])
        self.e.cambiar_ramos([])
        self.assertEqual(self.resolver()["opciones"], [])
        self.e.cambiar_ramos(None)
        self.assertEqual(self.tomados(), {"AAA1000", "BBB1000"})

    def test_ramos_invalidos_no_se_guardan(self):
        for malo in ("x", [self.ramo("AAA1000")] * 2, [self.ramo("../x")], [{"id": "L", "lista": "nada"}], [3]):
            with self.assertRaises(ValueError):
                self.e.cambiar_ramos(malo)
        self.assertEqual(self.tomados(), {"AAA1000", "BBB1000"})

    def test_datos_personales_quedan_aparte_y_cambian_el_modo(self):
        self.cfg.write_text(CONFIG + "banners: {total: 16, mio: null}\n", encoding="utf-8")
        self.e = app.Estado(self.cfg, self.data, "2026-1")
        self.assertEqual(self.e.info()["modos"], ["vivo"])
        self.e.guardar_personales(9, [{"fecha": "2030-01-02", "desde": "10:00", "hasta": "11:00"}])
        for e in (self.e, app.Estado(self.cfg, self.data, "2026-1")):
            i = e.info()
            self.assertEqual((i["banner"], i["modos"][0], len(i["ventanas"])), (9, "banners", 1))
            self.assertTrue(e.resolver({}, "banners", set(), set(), [])["opciones"])
        self.assertIn("mio: null", self.cfg.read_text(encoding="utf-8"))
        for banner, vs in ((17, []), (3, [{"fecha": "x", "desde": "1", "hasta": "2"}])):
            with self.assertRaises(ValueError):
                self.e.guardar_personales(banner, vs)

    def test_buscar_en_el_catalogo(self):
        sec = {**seccion("ICS1513", 1, [bloque("J", 3)]), "nombre": "Introducción a la Economía"}
        (self.data / "ICS1513.json").write_text(json.dumps([sec]), encoding="utf-8")
        for q in ("ics15", "economia", "intro econ"):
            self.assertEqual([c["sigla"] for c in self.e.buscar(q)["cursos"]], ["ICS1513"], q)
        self.assertEqual(self.e.buscar("")["total"], 0)
        self.assertEqual(self.e.buscar("aaa1000 zzz")["total"], 0)

    def test_dos_optativos_de_una_lista_no_repiten_curso(self):
        self.cfg.write_text(CONFIG + "listas:\n  opt: {nombre: Opt, opciones: [AAA1000, BBB1000, NOSEDICTA]}\n", encoding="utf-8")
        self.e = app.Estado(self.cfg, self.data, "2026-1")
        self.e.cambiar_ramos([{"id": "O1", "lista": "opt"}, {"id": "O2", "lista": "opt"}])
        r = self.resolver()
        planes = [frozenset(s["nrc"] for s in op["secciones"]) for op in r["opciones"]]
        self.assertEqual(len(planes), len(set(planes)))
        self.assertTrue(all({s["sigla"] for s in op["secciones"]} == {"AAA1000", "BBB1000"} for op in r["opciones"]))
        # si un curso ya va aparte, la lista no lo vuelve a ofrecer
        self.e.cambiar_ramos([self.ramo("AAA1000"), {"id": "O1", "lista": "opt"}])
        self.assertTrue(all(op["secciones"][1]["sigla"] == "BBB1000" for op in self.resolver()["opciones"]))

    def test_recorte_solo_cuando_hay_demasiadas(self):
        original = app.MAX_COMBINACIONES
        muchas = [seccion("AAA1000", i, [bloque("LMWJV"[i % 5], 1 + i % 4)]) for i in range(1, 60)]
        (self.data / "AAA1000.json").write_text(json.dumps(muchas), encoding="utf-8")
        self.e.cargar()
        self.assertEqual(self.resolver()["recorte"], {})
        try:
            app.MAX_COMBINACIONES = 40
            self.e._cache.clear()
            r = self.resolver()
        finally:
            app.MAX_COMBINACIONES = original
        self.assertTrue(r["opciones"])
        self.assertEqual(r["recorte"]["AAA1000"][1], 59)
        self.assertLessEqual(r["combinaciones"], 60)

    def resolver(self, pesos=None, llenas=(), fijas=()):
        return self.e.resolver(pesos or {}, "vivo", set(llenas), set(fijas), [])

    def test_mejor_plan_sin_ventanas(self):
        r = self.resolver()
        self.assertEqual([s["nrc"] for s in r["opciones"][0]["secciones"]], ["AAA1000-1", "BBB1000-1"])
        self.assertEqual(r["combinaciones"], 4)

    def test_reponderar_coincide_con_puntaje(self):
        r = self.resolver({"ventanas": -10})
        cfg, cand, med, _ = self.e.medidas("vivo", set(), set(), [])
        for op in r["opciones"]:
            combo = {s["ramo"]: next(x for x in cand[s["ramo"]] if x["nrc"] == s["nrc"]) for s in op["secciones"]}
            esperado = solver.puntaje(combo, cand, {**cfg, "pesos": {**cfg["pesos"], "ventanas": -10}})[0]
            self.assertAlmostEqual(op["total"], round(esperado, 2), places=2)

    def test_llena_saca_la_seccion(self):
        r = self.resolver(llenas={"AAA1000-1"})
        self.assertTrue(all(op["secciones"][0]["nrc"] == "AAA1000-2" for op in r["opciones"]))

    def test_fija_obliga_la_seccion_aunque_no_tenga_cupo(self):
        self.e.secciones["BBB1000"][1]["vacantes_disp"] = 0   # inscrita: tu propio cupo la dejo en 0
        self.e._cache.clear()
        r = self.resolver(fijas={"BBB1000-2"})
        self.assertTrue(all(op["secciones"][1]["nrc"] == "BBB1000-2" for op in r["opciones"]))

    def test_plan_b_es_otra_seccion_del_mismo_ramo(self):
        op = self.resolver()["opciones"][0]
        self.assertEqual(op["plan_b"]["AAA1000"]["nrc"], "AAA1000-2")
        self.assertEqual(op["plan_b"]["BBB1000"]["nrc"], "BBB1000-2")

    def test_actualizar_detecta_secciones_que_se_llenan(self):
        nuevos = {"AAA1000": [seccion("AAA1000", 1, [bloque("L", 2)], disp=0), seccion("AAA1000", 2, [bloque("M", 2)], disp=4)],
                  "BBB1000": DATOS["BBB1000"]}
        original = scraper.scrape_sigla
        scraper.scrape_sigla = lambda sigla, semestre, **kw: (nuevos[sigla], [])
        try:
            self.assertTrue(self.e.actualizar()["ok"])
            for _ in range(100):
                if not self.e.actualizando:
                    break
                time.sleep(0.05)
        finally:
            scraper.scrape_sigla = original
        self.assertIsNone(self.e.error)
        tipos = {(ev["nrc"], ev["tipo"]) for ev in self.e.eventos}
        self.assertIn(("AAA1000-1", "se_lleno"), tipos)
        self.assertIn(("AAA1000-2", "bajo"), tipos)
        self.assertEqual(self.e.version, 2)
        # la seccion llena ya no aparece en los planes
        r = self.resolver()
        self.assertTrue(all(op["secciones"][0]["nrc"] != "AAA1000-1" for op in r["opciones"]))

    def test_orden_de_toma(self):
        op = self.resolver()["opciones"][0]
        orden = op["orden"]
        self.assertEqual({f["ramo"] for f in orden}, {"AAA1000", "BBB1000"})
        for f in orden:
            self.assertGreaterEqual(f["perdida"], 0)
            # el plan alternativo ya no usa esa seccion
            self.assertTrue(any(c["ramo"] == f["ramo"] and c["nrc"] != f["nrc"] for c in f["cambios"]))
        self.assertEqual([f["prioridad"] for f in orden], sorted((f["prioridad"] for f in orden), reverse=True))

    def test_orden_pone_primero_lo_riesgoso(self):
        # BBB1000-1 casi llena y sin buen reemplazo (la s2 deja ventana): va primero
        self.e.secciones["BBB1000"][0]["vacantes_disp"] = 1
        self.e.secciones["AAA1000"][0]["vacantes_disp"] = 30
        self.e._cache.clear()
        orden = self.resolver({"ventanas": -10})["opciones"][0]["orden"]
        self.assertEqual(orden[0]["nrc"], "BBB1000-1")
        self.assertGreater(orden[0]["p_llena"], orden[1]["p_llena"])

    def test_orden_sin_inscritas_y_sin_reemplazo(self):
        orden = self.resolver(fijas={"AAA1000-1"}, llenas={"BBB1000-2"})["opciones"][0]["orden"]
        self.assertEqual([f["nrc"] for f in orden], ["BBB1000-1"])
        self.assertIsNone(orden[0]["perdida"])

    def test_recargar_sin_cambios_no_invalida(self):
        v = self.e.version
        self.e.cargar()
        self.assertEqual(self.e.version, v)

    def test_vuelta_corta_pide_solo_el_foco(self):
        pedidas = []
        original = scraper.scrape_sigla
        scraper.scrape_sigla = lambda sigla, semestre, **kw: (pedidas.append(sigla), (DATOS[sigla], []))[1]
        try:
            self.e.foco = ["BBB1000"]
            self.e.ultimo_completo = time.time()       # la completa se hizo recien
            self.e._actualizar()
            self.assertEqual(pedidas, ["BBB1000"])
            pedidas.clear()
            self.e.forzar_completa = True              # boton "actualizar ahora": pide todo
            self.e._actualizar()
            self.assertEqual(sorted(pedidas), ["AAA1000", "BBB1000"])
        finally:
            scraper.scrape_sigla = original

    def test_sigla_que_no_responde_se_salta(self):
        def falsa(sigla, semestre, **kw):
            if sigla == "AAA1000":
                raise requests.Timeout("pegado")
            return DATOS[sigla], []
        original = scraper.scrape_sigla
        scraper.scrape_sigla = falsa
        try:
            self.e._actualizar()
        finally:
            scraper.scrape_sigla = original
        self.assertIsNone(self.e.error)
        self.assertEqual(self.e.ultima_vuelta["sin_respuesta"], ["AAA1000"])
        self.assertEqual(len(self.e.secciones["AAA1000"]), 2)   # queda el dato anterior

    def test_no_actualiza_dos_veces_seguidas(self):
        self.e.ultimo_pedido = time.time()
        r = self.e.actualizar()
        self.assertFalse(r["ok"])
        self.assertIn("Espera", r["motivo"])


if __name__ == "__main__":
    unittest.main()
