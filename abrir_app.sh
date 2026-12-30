#!/bin/sh
# Abre la app con los datos de 2027-1, estimando la demanda con 2026-1.
# La primera vez crea .venv e instala lo de requirements.txt.
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
  # en Mac, `python3` a secas suele ser uno viejo de Apple aunque haya otro mas nuevo
  PY=
  for p in python3 python3.15 python3.14 python3.13 python3.12 python3.11 python3.10 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    if "$p" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then PY=$p; break; fi
  done
  [ -n "$PY" ] || { echo "Necesitas Python 3.10 o más nuevo: https://www.python.org/downloads/"; exit 1; }
  "$PY" -m venv .venv && .venv/bin/python -m pip install -q -r requirements.txt || { rm -rf .venv; exit 1; }
fi
.venv/bin/python dia_descarga.py --revisar || exit 1
exec .venv/bin/python app.py --config config_sem3.yaml --data-dir data/2027-1 --semestre 2027-1 --referencia data/2026-1 "$@"
