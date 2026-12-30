import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import solver


def bloque(dia, modulo, tipo, sala="A1"):
    return {"dia": dia, "modulo": modulo, "tipo": tipo, "sala": sala}


def seccion(sigla, num, bloques, vacantes_disp=10, profesores=None):
    return {
        "nrc": f"{sigla}-{num}",
        "sigla": sigla,
        "seccion": str(num),
        "nombre": sigla,
        "profesores": profesores or ["Profe Test"],
        "campus": "San Joaquin",
        "creditos": 10,
        "vacantes_total": 20,
        "vacantes_disp": vacantes_disp,
        "bloques": bloques,
    }


CONFIG_BASE = {
    "ramos": {
        "AAA1000": {"coordinado": False, "puede_topar": []},
        "BBB1000": {"coordinado": False, "puede_topar": []},
    },
    "restricciones": {"no_antes_de_modulo": 2, "dias_libres_deseados": ["V"]},
    "pesos": {
        "ventanas": -3,
        "catedras_pegadas": 2,
        "dia_libre": 5,
        "riesgo_cupos": -2,
        "facilidad": 3,
        "respaldo": 1,
        "profes_preferidos": 2,
        "profes_evitar": -2,
    },
    "profes_preferidos": [],
    "profes_evitar": [],
}


class TestHayTope(unittest.TestCase):
    def test_dos_clas_siempre_topan(self):
        b1 = bloque("L", 2, "CLAS")
        b2 = bloque("L", 2, "CLAS")
        self.assertTrue(solver.hay_tope(b1, {"CLAS"}, b2, {"CLAS"}))

    def test_sin_coincidencia_dia_modulo_no_topa(self):
        b1 = bloque("L", 2, "CLAS")
        b2 = bloque("L", 3, "CLAS")
        self.assertFalse(solver.hay_tope(b1, set(), b2, set()))

    def test_lab_excusado_no_topa(self):
        b1 = bloque("L", 2, "LAB")
        b2 = bloque("L", 2, "CLAS")
        # LAB esta en puede_topar del ramo de b1 -> se permite el tope
        self.assertFalse(solver.hay_tope(b1, {"LAB"}, b2, set()))

    def test_lab_sin_excusar_si_topa(self):
        b1 = bloque("L", 2, "LAB")
        b2 = bloque("L", 2, "CLAS")
        self.assertTrue(solver.hay_tope(b1, set(), b2, set()))


class TestBacktrackingTopes(unittest.TestCase):
    def test_tope_de_clas_excluye_combinacion(self):
        """Dos ramos con CLAS en el mismo bloque: no debe existir combinacion valida."""
        a = seccion("AAA1000", 1, [bloque("L", 2, "CLAS")])
        b = seccion("BBB1000", 1, [bloque("L", 2, "CLAS")])
        candidatos = {"AAA1000": [a], "BBB1000": [b]}

        combos = solver.backtracking(candidatos, CONFIG_BASE)
        self.assertEqual(combos, [])

    def test_puede_topar_permite_combinacion(self):
        """Si el LAB de un ramo esta en puede_topar, puede toparse con la CLAS del otro."""
        config = {
            **CONFIG_BASE,
            "ramos": {
                "AAA1000": {"coordinado": False, "puede_topar": ["LAB"]},
                "BBB1000": {"coordinado": False, "puede_topar": []},
            },
        }
        a = seccion("AAA1000", 1, [bloque("L", 2, "LAB")])
        b = seccion("BBB1000", 1, [bloque("L", 2, "CLAS")])
        candidatos = {"AAA1000": [a], "BBB1000": [b]}

        combos = solver.backtracking(candidatos, config)
        self.assertEqual(len(combos), 1)

    def test_clas_nunca_se_excusa_aunque_este_en_puede_topar(self):
        """Aunque CLAS este en puede_topar, dos CLAS nunca pueden toparse entre si."""
        config = {
            **CONFIG_BASE,
            "ramos": {
                "AAA1000": {"coordinado": False, "puede_topar": ["CLAS"]},
                "BBB1000": {"coordinado": False, "puede_topar": ["CLAS"]},
            },
        }
        a = seccion("AAA1000", 1, [bloque("L", 2, "CLAS")])
        b = seccion("BBB1000", 1, [bloque("L", 2, "CLAS")])
        candidatos = {"AAA1000": [a], "BBB1000": [b]}

        combos = solver.backtracking(candidatos, config)
        self.assertEqual(combos, [])


class TestFiltrosDuros(unittest.TestCase):
    def test_vacantes_cero_excluida(self):
        restricciones = {"no_antes_de_modulo": 2}
        con_cupo = seccion("AAA1000", 1, [bloque("L", 2, "CLAS")], vacantes_disp=5)
        sin_cupo = seccion("AAA1000", 2, [bloque("L", 3, "CLAS")], vacantes_disp=0)

        filtradas = solver.filtrar_candidatos({"AAA1000": [con_cupo, sin_cupo]}, restricciones)
        self.assertEqual([s["nrc"] for s in filtradas["AAA1000"]], ["AAA1000-1"])

    def test_no_antes_de_modulo_excluye_seccion_temprana(self):
        restricciones = {"no_antes_de_modulo": 2}
        temprana = seccion("AAA1000", 1, [bloque("L", 1, "CLAS")])
        normal = seccion("AAA1000", 2, [bloque("L", 2, "CLAS")])

        filtradas = solver.filtrar_candidatos({"AAA1000": [temprana, normal]}, restricciones)
        self.assertEqual([s["nrc"] for s in filtradas["AAA1000"]], ["AAA1000-2"])


class TestPuntajeBlando(unittest.TestCase):
    def test_ventanas_cuenta_huecos_entre_clases(self):
        combo = {
            "AAA1000": seccion("AAA1000", 1, [bloque("L", 2, "CLAS"), bloque("L", 4, "CLAS")]),
        }
        # Ocupados modulos 2 y 4 en L -> hueco de 1 modulo (el 3)
        self.assertEqual(solver.contar_ventanas(combo), 1)

    def test_sin_ventana_cuando_son_consecutivas(self):
        combo = {
            "AAA1000": seccion("AAA1000", 1, [bloque("L", 2, "CLAS"), bloque("L", 3, "CLAS")]),
        }
        self.assertEqual(solver.contar_ventanas(combo), 0)

    def test_dias_libres_deseados_se_cumple(self):
        combo = {
            "AAA1000": seccion("AAA1000", 1, [bloque("L", 2, "CLAS")]),
        }
        self.assertEqual(solver.contar_dias_libres(combo, ["V"]), 1)

    def test_dias_libres_deseados_no_se_cumple_si_hay_clase(self):
        combo = {
            "AAA1000": seccion("AAA1000", 1, [bloque("V", 2, "CLAS")]),
        }
        self.assertEqual(solver.contar_dias_libres(combo, ["V"]), 0)

    def test_puntaje_total_combina_pesos(self):
        config = {
            **CONFIG_BASE,
            "ramos": {"AAA1000": {"coordinado": False, "puede_topar": []}},
        }
        combo = {
            "AAA1000": seccion("AAA1000", 1, [bloque("L", 2, "CLAS"), bloque("L", 3, "CLAS")]),
        }
        candidatos = {"AAA1000": [combo["AAA1000"]]}
        total, desglose, extra = solver.puntaje(combo, candidatos, config)
        # 1 cátedra pegada (+2), dia libre V (+5), sin ventanas, sin riesgo
        self.assertEqual(desglose["catedras_pegadas"], 2)
        self.assertEqual(desglose["dia_libre"], 5)
        self.assertEqual(desglose["ventanas"], 0)
        self.assertEqual(total, 7)


class TestReglasIngenieria(unittest.TestCase):
    """Reglas de tope de la Escuela de Ingenieria UC."""

    def topa(self, sig1, tipo1, sig2, tipo2):
        return solver.hay_tope(bloque("L", 3, tipo1), set(), bloque("L", 3, tipo2), set(), sig1, sig2)

    def test_catedra_lab_taller_se_controlan_entre_si(self):
        for t1, t2 in [("CLAS", "CLAS"), ("CLAS", "LAB"), ("CLAS", "TAL"), ("LAB", "LAB"), ("LAB", "TAL"), ("TAL", "TAL")]:
            self.assertTrue(self.topa("FIS1514", t1, "BIO141C", t2), (t1, t2))

    def test_ayudantia_no_mat_no_se_controla(self):
        self.assertFalse(self.topa("FIS1514", "AYU", "BIO141C", "CLAS"))
        self.assertFalse(self.topa("IIC1103", "AYU", "FIS1514", "AYU"))

    def test_ayudantia_mat_si_se_controla(self):
        self.assertTrue(self.topa("MAT1620", "AYU", "FIS1514", "CLAS"))
        self.assertTrue(self.topa("MAT1620", "AYU", "BIO141C", "TAL"))

    def test_ayudantia_mat_con_ayudantia_no_mat_no_topa(self):
        self.assertFalse(self.topa("MAT1620", "AYU", "FIS1514", "AYU"))

    def test_terreno_no_se_controla(self):
        self.assertFalse(self.topa("BIO110C", "TER", "MAT1620", "CLAS"))

    def test_lab_iic1103_no_se_controla(self):
        self.assertFalse(self.topa("IIC1103", "LAB", "MAT1620", "CLAS"))
        self.assertTrue(self.topa("FIS1514", "LAB", "MAT1620", "CLAS"))

    def test_dpt_cuenta_como_catedra_aunque_sea_ayudantia(self):
        self.assertTrue(self.topa("DPT5000", "AYU", "FIS1514", "CLAS"))

    def test_puede_topar_no_excusa_clas(self):
        self.assertTrue(solver.hay_tope(bloque("L", 3, "CLAS"), {"CLAS"}, bloque("L", 3, "CLAS"), {"CLAS"}, "A", "B"))

    def test_tipo_desconocido_se_controla(self):
        self.assertTrue(self.topa("AAA1000", "XYZ", "BBB1000", "CLAS"))


class TestCriteriosNuevos(unittest.TestCase):
    """Invisibles, modulo 1, almuerzo, triviales en extremos, robustez y campus."""

    CONFIG = {
        "ramos": {
            "MAT1620": {"coordinado": False, "puede_topar": []},
            "TEO": {"coordinado": False, "puede_topar": [], "trivial": True},
        },
        "invisibles": [{"tipo": "AYU"}, {"sigla": "MAT1620", "tipo": "LAB"}],
        "restricciones": {"dias_libres_deseados": ["V"]},
        "pesos": {},
    }

    def combo(self, mat_bloques, teo_bloques=()):
        c = {"MAT1620": seccion("MAT1620", 1, list(mat_bloques))}
        if teo_bloques:
            c["TEO"] = seccion("TTF206", 1, list(teo_bloques))
        return c

    def test_ayudantia_invisible_no_crea_ventana(self):
        c = self.combo([bloque("L", 2, "CLAS"), bloque("L", 5, "AYU")])
        self.assertEqual(solver.contar_ventanas(c), 2)          # sin config: cuenta todo
        self.assertEqual(solver.contar_ventanas(c, self.CONFIG), 0)

    def test_lab_mat1620_invisible_no_ocupa_viernes(self):
        c = self.combo([bloque("L", 2, "CLAS"), bloque("V", 3, "LAB")])
        self.assertEqual(solver.contar_dias_libres(c, ["V"], self.CONFIG), 1)
        self.assertEqual(solver.contar_dias_libres(c, ["V"]), 0)

    def test_lab_de_otro_ramo_si_cuenta(self):
        c = {"FIS1514": seccion("FIS1514", 1, [bloque("V", 3, "LAB")])}
        self.assertEqual(solver.contar_dias_libres(c, ["V"], self.CONFIG), 0)

    def test_modulo_1_cuenta_dias(self):
        c = self.combo([bloque("L", 1, "CLAS"), bloque("W", 1, "CLAS"), bloque("J", 1, "AYU")])
        self.assertEqual(solver.contar_modulo_1(c, self.CONFIG), 2)

    def test_almuerzo_entremedio(self):
        c = self.combo([bloque("L", 3, "CLAS"), bloque("L", 5, "CLAS"),   # cruza
                        bloque("M", 2, "CLAS"), bloque("M", 4, "CLAS"),   # solo manana
                        bloque("W", 6, "CLAS"),                            # solo tarde
                        bloque("J", 3, "CLAS"), bloque("J", 6, "AYU")])    # la AYU es invisible
        self.assertEqual(solver.contar_almuerzo_entremedio(c, self.CONFIG), 1)

    def test_trivial_en_extremos(self):
        c = self.combo([bloque("L", 3, "CLAS"), bloque("M", 3, "CLAS"), bloque("M", 4, "CLAS")],
                       [bloque("L", 5, "CLAS"),   # ultimo del lunes -> +1
                        bloque("M", 2, "CLAS"),   # primero del martes -> +1
                        bloque("W", 4, "CLAS")])  # unico del miercoles: primero y ultimo a la vez -> +1
        self.assertEqual(solver.contar_trivial_extremos(c, self.CONFIG), 3)

    def test_trivial_al_medio_no_suma(self):
        c = self.combo([bloque("L", 2, "CLAS"), bloque("L", 6, "CLAS")], [bloque("L", 4, "CLAS")])
        self.assertEqual(solver.contar_trivial_extremos(c, self.CONFIG), 0)

    def test_trivial_extremo_ignora_invisibles(self):
        # la AYU de las 6 es invisible, asi que el teologico a las 5 es el ultimo del dia
        c = self.combo([bloque("L", 2, "CLAS"), bloque("L", 6, "AYU")], [bloque("L", 5, "CLAS")])
        self.assertEqual(solver.contar_trivial_extremos(c, self.CONFIG), 1)

    def test_prob_seccion_viable_coincide_con_montecarlo(self):
        import random
        disp, p, pasos = 5, 0.3, 3
        rng = random.Random(0)
        vivas = 0
        for _ in range(20000):
            d = disp
            for _ in range(pasos):
                d -= sum(1 for _ in range(d) if rng.random() < p)
            vivas += d > 0
        self.assertAlmostEqual(solver.prob_seccion_viable(disp, p, pasos), vivas / 20000, delta=0.02)

    def test_prob_seccion_sin_cupos_es_0(self):
        self.assertEqual(solver.prob_seccion_viable(0, 0.1, 3), 0.0)

    def test_robustez_premia_mas_cupos(self):
        cfg = {**self.CONFIG, "pesos": {"robustez": 10}, "robustez": {"paso": 3, "tasa": 0.3}}
        pocos = {"MAT1620": seccion("MAT1620", 1, [bloque("L", 2, "CLAS")], vacantes_disp=1)}
        muchos = {"MAT1620": seccion("MAT1620", 2, [bloque("L", 2, "CLAS")], vacantes_disp=15)}
        cand = {"MAT1620": [pocos["MAT1620"], muchos["MAT1620"]]}
        self.assertGreater(solver.puntaje(muchos, cand, cfg)[1]["robustez"],
                           solver.puntaje(pocos, cand, cfg)[1]["robustez"])

    def test_campus_permitidos(self):
        r = {"campus_permitidos": ["San Joaquín"]}
        sj = {**seccion("X", 1, []), "campus": "San Joaquín", "formato": "Presencial"}
        cc = {**seccion("X", 2, []), "campus": "Casa Central", "formato": "Presencial"}
        online = {**seccion("X", 3, []), "campus": "Villarrica", "formato": "Online Sincrónico"}
        self.assertTrue(solver.cumple_restricciones_individuales(sj, r))
        self.assertFalse(solver.cumple_restricciones_individuales(cc, r))
        self.assertTrue(solver.cumple_restricciones_individuales(online, r))

    def test_ranking_y_top_combos_coinciden(self):
        cfg = {**CONFIG_BASE, "pesos": {**CONFIG_BASE["pesos"], "modulo_1": -3, "robustez": 5}}
        cand = {
            "AAA1000": [seccion("AAA1000", i, [bloque("L", i, "CLAS")], vacantes_disp=i) for i in range(1, 5)],
            "BBB1000": [seccion("BBB1000", i, [bloque("L", i + 1, "CLAS")]) for i in range(1, 5)],
        }
        top = solver.top_combos(cand, cfg, n=10)
        rank = solver.ranking(cand, cfg)
        self.assertEqual([round(t[0], 9) for t in top], [round(t, 9) for t, _ in rank[:10]])
        for (t, _, _, c1), (t2, c2) in zip(top, rank):
            self.assertEqual({r: s["nrc"] for r, s in c1.items()}, {r: s["nrc"] for r, s in c2.items()})


class TestResenas(unittest.TestCase):
    RESENAS = {
        "OPC": {"resenas": 30, "positivas_pct": 100, "dificultad": "Baja", "horas": 3.0,
                "asistencia": "Opcional", "votos_asistencia": 30},
        "OBL": {"resenas": 30, "positivas_pct": 50, "dificultad": "Alta", "horas": 9.0,
                "asistencia": "Obligatoria", "votos_asistencia": 30},
        "UNA": {"resenas": 1, "positivas_pct": 0, "dificultad": "Alta", "horas": 20.0,
                "asistencia": "Obligatoria", "votos_asistencia": 1},
        "NADA": {"resenas": 0, "positivas_pct": None, "dificultad": None, "horas": None,
                 "asistencia": None, "votos_asistencia": 0},
    }

    def test_signos(self):
        v = solver.vector_resenas(self.RESENAS)
        asis, carga, dif, opin = v["OPC"]
        self.assertGreater(asis, 0.85)
        self.assertLess(carga, 0)
        self.assertGreater(dif, 0)
        self.assertLess(v["OBL"][0], -0.85)
        self.assertGreater(v["OBL"][1], v["OPC"][1])  # mas horas que OPC (la mediana aqui es 9)
        self.assertLess(v["OBL"][3], v["OPC"][3])

    def test_una_resena_pesa_poco(self):
        v = solver.vector_resenas(self.RESENAS)
        self.assertLess(abs(v["UNA"][0]), abs(v["OBL"][0]) / 2)

    def test_sin_datos_es_neutro(self):
        self.assertEqual(solver.vector_resenas(self.RESENAS)["NADA"], (0, 0.0, 0, 0.0))

    def test_puntaje_prefiere_asistencia_opcional(self):
        cfg = {**CONFIG_BASE, "pesos": {"asistencia": 2}, "_resenas": self.RESENAS,
               "ramos": {"OPT": {"opciones": ["OPC", "OBL"], "coordinado": False}}}
        a = {"OPT": seccion("OPC", 1, [bloque("L", 3, "CLAS")])}
        b = {"OPT": seccion("OBL", 1, [bloque("L", 3, "CLAS")])}
        cand = {"OPT": [a["OPT"], b["OPT"]]}
        self.assertGreater(solver.puntaje(a, cand, cfg)[0], solver.puntaje(b, cand, cfg)[0])

    def test_parse_resumen_buscaramos(self):
        import buscaramos
        html = ("<main><p>Opinión General</p><p>Sumamente positivas</p><p>100 % positivas de 8 reseñas</p>"
                "<p>Nivel de Dificultad</p><p>Baja</p><p>4 horas semanales</p><p>Asistencia</p><p>Obligatoria</p>"
                "<p>Basado en 8 votos</p><p>Total Reseñas</p><p>8</p></main>")
        r = buscaramos.parse_resumen(html)
        self.assertEqual(r, {"resenas": 8, "positivas_pct": 100, "dificultad": "Baja", "horas": 4.0,
                             "asistencia": "Obligatoria", "votos_asistencia": 8})

    def test_parse_resumen_sin_resenas(self):
        import buscaramos
        html = ("<main>Opinión General Sin reseñas Nivel de Dificultad Sin datos Sin datos semanales "
                "Asistencia Sin datos Basado en 0 votos Total Reseñas 0</main>")
        r = buscaramos.parse_resumen(html)
        self.assertEqual(r["resenas"], 0)
        self.assertIsNone(r["positivas_pct"])
        self.assertIsNone(r["horas"])


class TestBanners(unittest.TestCase):
    CFG_B = {"total": 16, "mio": 15, "sobredemanda": 1.25,
             "perfiles": {"ing": {"prefijos": ["MAT"], "rango": [8, 16], "fraccion": 0.85}}}

    def test_pesos_perfil_ingenieria(self):
        w = solver.pesos_banners("MAT1630", self.CFG_B)
        self.assertEqual(len(w), 16)
        self.assertAlmostEqual(sum(w), 1.0)
        self.assertAlmostEqual(sum(w[7:]), 0.85)        # banners 8..16
        self.assertAlmostEqual(sum(w[:14]), 0.15 + 7 * 0.85 / 9)

    def test_pesos_parejos_sin_perfil(self):
        w = solver.pesos_banners("TTF206", self.CFG_B)
        self.assertTrue(all(abs(x - 1 / 16) < 1e-12 for x in w))

    def test_demanda(self):
        self.assertEqual(solver.demanda_seccion({"vacantes_total": 90, "vacantes_disp": 10}, 1.25), 80)
        self.assertEqual(solver.demanda_seccion({"vacantes_total": 80, "vacantes_disp": 0}, 1.25), 100)

    def test_prob_queda_cupo(self):
        self.assertEqual(solver.prob_queda_cupo(90, 80, 0.9), 1.0)   # termino con cupos: siempre queda
        self.assertEqual(solver.prob_queda_cupo(0, 5, 0.5), 0.0)
        # contra Monte Carlo
        import random
        rng = random.Random(1)
        total, demanda, p = 20, 25, 0.8
        ok = sum(sum(rng.random() < p for _ in range(demanda)) < total for _ in range(20000)) / 20000
        self.assertAlmostEqual(solver.prob_queda_cupo(total, demanda, p), ok, delta=0.02)

    def test_estado_en_banner(self):
        cfg = {"banners": self.CFG_B}
        llena = {**seccion("MAT1630", 1, []), "vacantes_total": 80, "vacantes_disp": 0}
        sobra = {**seccion("MAT1630", 2, []), "vacantes_total": 80, "vacantes_disp": 30}
        datos = {"MAT1630": [llena, sobra]}
        solver.anotar_banners(datos, cfg)
        b1 = solver.estado_en_banner(datos, 1)["MAT1630"]
        self.assertEqual([s["vacantes_disp"] for s in b1], [80, 80])   # al inicio todo libre
        b15 = solver.estado_en_banner(datos, 15)["MAT1630"]
        self.assertLess(b15[0]["prob_banner"], 1.0)
        self.assertEqual(b15[1]["prob_banner"], 1.0)
        self.assertGreater(b15[1]["vacantes_disp"], 30)                 # antes del final quedaban mas
        self.assertEqual(datos["MAT1630"][0]["vacantes_disp"], 0)       # no muta el original

    def test_filtro_usa_prob_en_modo_banners(self):
        s = {**seccion("X", 1, []), "vacantes_disp": 0, "prob_banner": 0.4}
        self.assertTrue(solver.cumple_restricciones_individuales(s, {}))
        self.assertFalse(solver.cumple_restricciones_individuales({**s, "prob_banner": 0.01}, {}))

    def test_resolver_areas_fg(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "areas_fg.json").write_text(json.dumps({"EISU": ["A1", "DPT1", "X"], "ARTS": ["X", "B2"]}))
            cfg = {"ramos": {"FG": {"areas_fg": ["EISU", "ARTS"], "excluir_prefijos": ["DPT"]}}}
            solver.resolver_areas_fg(cfg, Path(d))
            self.assertEqual(cfg["ramos"]["FG"]["opciones"], ["A1", "X", "B2"])


class TestRamoConOpciones(unittest.TestCase):
    """Un ramo tipo optativo: cualquier sigla de `opciones` lo cumple."""

    def setUp(self):
        import json
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        datos = {
            "AAA1000": [seccion("AAA1000", 1, [bloque("L", 3, "CLAS")])],
            "BIO1": [seccion("BIO1", 1, [bloque("L", 3, "CLAS")])],  # topa con AAA1000
            "BIO2": [seccion("BIO2", 1, [bloque("M", 3, "CLAS")])],  # no topa
        }
        for sigla, secs in datos.items():
            (self.dir / f"{sigla}.json").write_text(json.dumps(secs), encoding="utf-8")
        self.config = {
            **CONFIG_BASE,
            "ramos": {
                "AAA1000": {"coordinado": False, "puede_topar": []},
                "OPT_BIO": {"opciones": ["BIO1", "BIO2"], "coordinado": False, "puede_topar": []},
            },
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_siglas_de(self):
        self.assertEqual(solver.siglas_de("MAT1620", {"coordinado": True}), ["MAT1620"])
        self.assertEqual(solver.siglas_de("OPT", {"opciones": ["X", "Y"]}), ["X", "Y"])

    def test_cargar_todo_junta_las_opciones(self):
        todo = solver.cargar_todo(self.config, self.dir)
        self.assertEqual({s["sigla"] for s in todo["OPT_BIO"]}, {"BIO1", "BIO2"})

    def test_cargar_todo_salta_opcion_sin_datos(self):
        self.config["ramos"]["OPT_BIO"]["opciones"].append("NOEXISTE")
        todo = solver.cargar_todo(self.config, self.dir)
        self.assertEqual(len(todo["OPT_BIO"]), 2)

    def test_solver_elige_la_opcion_que_no_topa(self):
        todo = solver.cargar_todo(self.config, self.dir)
        cand = solver.filtrar_candidatos(todo, self.config["restricciones"])
        combos = solver.backtracking(cand, self.config)
        self.assertEqual([c["OPT_BIO"]["sigla"] for c in combos], ["BIO2"])

    def test_etiqueta(self):
        self.assertEqual(solver.etiqueta("OPT_BIO", {"sigla": "BIO2"}), "OPT_BIO=BIO2")
        self.assertEqual(solver.etiqueta("AAA1000", {"sigla": "AAA1000"}), "AAA1000")


if __name__ == "__main__":
    unittest.main()
