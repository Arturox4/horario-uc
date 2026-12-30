import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import scraper


def fila(nrc: str, sigla: str, seccion: str, clase: str) -> str:
    """Fila sintetica con la estructura real de buscacursos.uc.cl (18 columnas)."""
    return f"""
<tr class="{clase}">
<td>{nrc}</td>
<td class="tooltipInfoCurso" rel="informacionCurso.ajax.php?semestre=2026-2&amp;sigla={sigla}&amp;seccion={seccion}&amp;nrc={nrc}">
<div> {sigla}</div></td>
<td> SI </td>
<td>NO</td>
<td>{seccion}</td>
<td>NO</td>
<td></td>
<td>Presencial</td>
<td></td>
<td>Curso de prueba</td>
<td><a href="#">Profe Test</a></td>
<td>San Joaquin</td>
<td>10</td>
<td>20</td>
<td>5</td>
<td><a href="javascript:;"></a></td>
<td>
<table>
<tr><td>L:2</td><td>CLAS</td><td>A1</td></tr>
</table>
</td>
<td><a href="#"></a></td>
</tr>
"""


class TestFiltroSiglaExacta(unittest.TestCase):
    def test_no_confunde_sigla_con_sufijo(self):
        """MAT1620X no debe aparecer al buscar MAT1620 exacto.

        Caso sintetico: no se probo contra una respuesta real de
        buscacursos.uc.cl, porque las 5 siglas de prueba no trajeron
        ninguna variante con sufijo (ej. no aparecio MAT1620X).
        """
        html = "<table><tbody>" + fila("111", "MAT1620", "1", "resultadosRowPar") + fila(
            "222", "MAT1620X", "1", "resultadosRowImpar"
        ) + "</tbody></table>"

        secciones, warnings = scraper.parse_secciones(html, "MAT1620")

        self.assertEqual(len(secciones), 1)
        self.assertEqual(secciones[0]["nrc"], "111")
        self.assertEqual(secciones[0]["sigla"], "MAT1620")
        self.assertEqual(warnings, [])

    def test_sigla_con_sufijo_se_encuentra_si_se_busca_exacta(self):
        html = "<table><tbody>" + fila("111", "MAT1620", "1", "resultadosRowPar") + fila(
            "222", "MAT1620X", "1", "resultadosRowImpar"
        ) + "</tbody></table>"

        secciones, warnings = scraper.parse_secciones(html, "MAT1620X")

        self.assertEqual(len(secciones), 1)
        self.assertEqual(secciones[0]["nrc"], "222")


if __name__ == "__main__":
    unittest.main()
