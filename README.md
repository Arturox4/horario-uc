# Horario UC

Arma tu horario para la toma de ramos de la UC. Eliges los ramos, dices qué te importa (días libres, ventanas, clases a las 08:20) y la app compara las combinaciones sin topes, te muestra las mejores y en qué orden inscribirlas.

Corre en tu computador. No inscribe ramos por ti ni te pide la clave UC. No es una herramienta oficial de la universidad.

## Abrirla

Necesitas Python 3.10 o más nuevo.

**Mac o Linux**

```bash
git clone https://github.com/Arturox4/horario-uc.git
cd horario-uc
./abrir_app.sh
```

**Windows** (PowerShell)

```powershell
git clone https://github.com/Arturox4/horario-uc.git
cd horario-uc
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python app.py --config config_sem3.yaml --data-dir data/2027-1 --semestre 2027-1 --referencia data/2026-1
```

Se abre en <http://127.0.0.1:8800>.

## Usarla

1. En **Plan**, quita los ramos que no tomas (✕) y agrega los tuyos con **Agregar ramo**: busca por sigla, nombre, área o profesor.
2. Haz clic en un ramo para marcar los cursos o secciones que te sirven. Si no marcas nada, se comparan todos.
3. En **Ajustes**, pon tu banner y tus ventanas de inscripción, y qué tanto te importa cada cosa.
4. El día de la toma, sigue el orden de la derecha. Marca "Inscrita" o "Se llenó" y el plan se recalcula.

Parte con ramos de tercer semestre de Ingeniería como ejemplo.

## Qué queda en tu computador

Tus ramos, pesos, banner y ventanas se guardan en archivos que git ignora (`*.ramos.json`, `*.pesos.json`, `datos_personales.json`) y en tu navegador. La app no los envía a ninguna parte.

Lo que sí sale a internet: las consultas a Buscacursos cuando actualizas cupos o usas "En vivo" (solo las siglas), el botón "Abrir en buscacursos" (tus secciones) y la tipografía, que se carga desde Google Fonts.

## Ojo con los datos

- Los cupos son una foto del día en que se bajaron. Buscacursos suele rechazar las consultas automáticas (error 403), así que "En vivo" puede no funcionar. Cómo refrescarlos: [DIA_DE_DESCARGA.md](DIA_DE_DESCARGA.md).
- Los cupos incluyen vacantes reservadas para otras carreras. Confirma siempre en Banner.
- La app no revisa prerrequisitos.
- La lista de exploratorios viene de [Mallas Ingeniería](https://mallas.ing.uc.cl), leída el 29 de diciembre de 2026.
- Los topes siguen las reglas de la Escuela de Ingeniería.

## Pruebas

```bash
.venv/bin/python -m unittest discover -s tests
```
