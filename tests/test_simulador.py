import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import simulador


def bloque(dia, modulo, tipo="CLAS"):
    return {"dia": dia, "modulo": modulo, "tipo": tipo, "sala": "A1"}


def seccion(sigla, num, bloques, disp, total=20):
    return {
        "nrc": f"{sigla}-{num}",
        "sigla": sigla,
        "seccion": str(num),
        "profesores": ["Profe Test"],
        "vacantes_total": total,
        "vacantes_disp": disp,
        "bloques": bloques,
    }


CONFIG = {
    "ramos": {
        "AAA1000": {"coordinado": False, "puede_topar": []},
        "BBB1000": {"coordinado": False, "puede_topar": []},
    },
    "restricciones": {"no_antes_de_modulo": 2, "dias_libres_deseados": []},
    "pesos": {"ventanas": -3, "catedras_pegadas": 2, "dia_libre": 5, "riesgo_cupos": -2},
}


def datos():
    return {
        "AAA1000": [
            seccion("AAA1000", 1, [bloque("L", 3)], disp=2),
            seccion("AAA1000", 2, [bloque("M", 3)], disp=10),
        ],
        "BBB1000": [seccion("BBB1000", 1, [bloque("L", 4)], disp=10)],
    }


class TestPopularidad(unittest.TestCase):
    def test_seccion_mas_llena_es_mas_popular(self):
        pop = simulador.calcular_popularidad(datos())
        self.assertGreater(pop["AAA1000-1"], 1.0)
        self.assertLess(pop["AAA1000-2"], 1.0)

    def test_ramo_con_una_seccion_tiene_popularidad_1(self):
        pop = simulador.calcular_popularidad(datos())
        self.assertAlmostEqual(pop["BBB1000-1"], 1.0)

    def test_popularidad_acotada(self):
        d = {"X": [seccion("X", 1, [], disp=1, total=1000), seccion("X", 2, [], disp=999, total=1000)]}
        pop = simulador.calcular_popularidad(d)
        self.assertLessEqual(pop["X-1"], simulador.POP_MAX)
        self.assertGreaterEqual(pop["X-2"], simulador.POP_MIN)

    def test_secciones_llenas_se_ignoran(self):
        d = {"X": [seccion("X", 1, [], disp=0), seccion("X", 2, [], disp=5)]}
        self.assertNotIn("X-1", simulador.calcular_popularidad(d))


class TestAvanzarPaso(unittest.TestCase):
    def test_vacantes_nunca_negativas_ni_suben(self):
        d = datos()
        antes = {s["nrc"]: s["vacantes_disp"] for secs in d.values() for s in secs}
        rng = random.Random(0)
        for _ in range(20):
            simulador.avanzar_paso(d, {}, 0.5, rng)
            for secs in d.values():
                for s in secs:
                    self.assertGreaterEqual(s["vacantes_disp"], 0)
                    self.assertLessEqual(s["vacantes_disp"], antes[s["nrc"]])

    def test_tasa_1_llena_todo_y_lo_reporta(self):
        d = datos()
        llenadas = simulador.avanzar_paso(d, {}, 1.0, random.Random(0))
        self.assertEqual(len(llenadas), 3)

    def test_tasa_0_no_cambia_nada(self):
        d = datos()
        simulador.avanzar_paso(d, {}, 0.0, random.Random(0))
        self.assertEqual(d, datos())


class TestSimulaciones(unittest.TestCase):
    def test_trayectoria_reproducible_con_seed(self):
        a = simulador.simular_trayectoria(datos(), CONFIG, pasos=5, tasa=0.3, seed=7)
        b = simulador.simular_trayectoria(datos(), CONFIG, pasos=5, tasa=0.3, seed=7)
        self.assertEqual(a, b)

    def test_trayectoria_no_muta_los_datos_originales(self):
        d = datos()
        simulador.simular_trayectoria(d, CONFIG, pasos=5, tasa=0.5, seed=1)
        self.assertEqual(d, datos())

    def test_paso_0_guarda_vacantes_iniciales(self):
        eventos = simulador.simular_trayectoria(datos(), CONFIG, pasos=5, tasa=0.9, seed=1)
        combo0 = eventos[0]["top"][3]
        self.assertEqual(combo0["BBB1000"]["vacantes_disp"], 10)

    def test_trayectoria_cambia_cuando_se_llena_la_elegida(self):
        # AAA1000-1 (L3) pega con BBB1000 (L4): es la elegida al inicio.
        # Con popularidad forzada solo esa seccion se llena y el top debe cambiar a la 2.
        d = datos()
        rng = random.Random(0)
        top0 = simulador.resolver(d, CONFIG)
        self.assertEqual(top0[3]["AAA1000"]["nrc"], "AAA1000-1")
        simulador.avanzar_paso(d, {"AAA1000-1": 1000, "AAA1000-2": 0, "BBB1000-1": 0}, 1.0, rng)
        top1 = simulador.resolver(d, CONFIG)
        self.assertEqual(top1[3]["AAA1000"]["nrc"], "AAA1000-2")

    def test_trayectoria_se_corta_sin_combinacion(self):
        eventos = simulador.simular_trayectoria(datos(), CONFIG, pasos=10, tasa=1.0, seed=0)
        self.assertIsNone(eventos[-1]["top"])
        self.assertEqual(len(eventos), 2)

    def test_monte_carlo_probabilidades_no_crecen(self):
        res = simulador.monte_carlo(datos(), CONFIG, pasos=6, tasa=0.3, corridas=30, seed=3)
        self.assertEqual(res["prob_opcion1"][0], 1.0)
        for serie in (res["prob_opcion1"], res["prob_alguna"]):
            for a, b in zip(serie, serie[1:]):
                self.assertGreaterEqual(a, b)
        for p1, pa in zip(res["prob_opcion1"], res["prob_alguna"]):
            self.assertLessEqual(p1, pa)


class TestBacktest(unittest.TestCase):
    def test_hay_alguna_combinacion_coincide_con_backtracking(self):
        import solver
        d = datos()
        for _ in range(6):
            cand = solver.filtrar_candidatos(d, CONFIG["restricciones"])
            esperado = all(cand.values()) and bool(solver.backtracking(cand, CONFIG))
            self.assertEqual(simulador.hay_alguna_combinacion(d, CONFIG), esperado)
            simulador.avanzar_paso(d, {}, 0.4, random.Random(5))

    def test_monte_carlo_sigue_varias_combinaciones(self):
        seguir = [{"AAA1000": "AAA1000-1", "BBB1000": "BBB1000-1"},
                  {"AAA1000": "AAA1000-2", "BBB1000": "BBB1000-1"}]
        res = simulador.monte_carlo(datos(), CONFIG, pasos=4, tasa=0.3, corridas=40, seed=2, seguir=seguir)
        self.assertEqual(len(res["prob_combos"]), 2)
        # AAA1000-1 tiene 2 cupos y AAA1000-2 tiene 10: la segunda debe sobrevivir al menos igual
        self.assertGreaterEqual(res["prob_combos"][1][4], res["prob_combos"][0][4])


class TestMonteCarloBanners(unittest.TestCase):
    def test_probabilidades_por_banner(self):
        import solver
        cfg = {**CONFIG, "banners": {"total": 4, "mio": 3, "sobredemanda": 2.0}}
        d = {
            "AAA1000": [seccion("AAA1000", 1, [bloque("L", 3)], disp=0, total=10)],   # termino llena
            "BBB1000": [seccion("BBB1000", 1, [bloque("L", 4)], disp=5, total=10)],   # termino con cupos
        }
        solver.anotar_banners(d, cfg)
        res = simulador.monte_carlo_banners(d, cfg, corridas=300, seed=1,
                                            seguir=[{"AAA1000": "AAA1000-1", "BBB1000": "BBB1000-1"}])
        serie = res["prob_combos"][0]
        self.assertEqual(len(serie), 4)
        self.assertEqual(serie[0], 1.0)                 # banner 1: nadie ha inscrito
        for a, b in zip(serie, serie[1:]):
            self.assertGreaterEqual(a, b)
        self.assertLess(serie[-1], 1.0)                 # la llena se agota en algun momento
        # la de BBB nunca se llena (termino con 5 libres), asi que "alguna" = la de AAA
        self.assertEqual(res["prob_alguna"], serie)

    def test_trayectoria_banners(self):
        import solver
        cfg = {**CONFIG, "banners": {"total": 4, "mio": 3}}
        d = datos()
        solver.anotar_banners(d, cfg)
        ev = simulador.trayectoria_banners(d, cfg)
        self.assertEqual([e["paso"] for e in ev], [1, 2, 3, 4])
        self.assertIsNotNone(ev[0]["top"])


if __name__ == "__main__":
    unittest.main()
