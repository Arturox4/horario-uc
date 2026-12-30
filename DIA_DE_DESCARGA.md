# Día de descarga 2027-1

Todo se corre desde esta carpeta (`~/Documents/horario-uc`).

## 1. Bajar los datos: automático

Hecho el 2026-12-29 con todo el catálogo, escuela por escuela, desde Chrome. ICM1003 e IIQ103H no se dictan en 2027-1.

Para repetirlo con Claude y su extensión de Chrome ("actualiza 2027-1"):

- Buscacursos corta en 500 filas por búsqueda. Si una escuela llega a 500 está incompleta: hay que dividirla por sigla (`cxml_sigla` busca por "contiene", así que EDU se divide en EDU0, EDU1...).
- Hay que esperar la página completa (hasta `</html>`) antes de leer las filas.
- El paquete se envía a `dia_descarga.py --recibir CLAVE`.

## 2. Si la tarea falla: a mano

`python dia_descarga.py` (sin Chrome) recibió un 403 el 2026-12-22, así que no cuentes con él.

```bash
.venv/bin/python dia_descarga.py --lista
```

Guarda cada página (Cmd+S) en `paginas/2027-1/`. Después:

```bash
.venv/bin/python dia_descarga.py --paginas
```

## 3. Abrir la app

```bash
./abrir_app.sh
```

Revisa que no falte ningún ramo y abre la app. La demanda se estima con 2026-1.

## Durante la toma

- "En vivo" probablemente no funcione por la misma verificación; si ocurre, se apaga solo.
- Para refrescar cupos, guarda de nuevo desde Chrome las páginas de los ramos que te faltan y repite `--paginas`. La app abierta se recarga sola.
- Los cupos incluyen vacantes reservadas para otras carreras: confirma en Banner.

Para ver qué falta, sin internet: `.venv/bin/python dia_descarga.py --revisar`
