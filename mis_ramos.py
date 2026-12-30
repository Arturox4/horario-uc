"""
Los ramos que la persona armo en la pagina (se guardan en <config>.ramos.json).

Cada ramo es un dict:
    id        clave unica ("MAT1630", "OPT_FG", "ICS1513"...)
    nombre    lo que se muestra
    opciones  siglas posibles (vacio si viene de una lista)
    lista     "exploratorio" (config `listas`) o "ofg" (areas de FG), o None
    solo      siglas o NRC que interesan; vacio = se comparan todas
"""

from __future__ import annotations

import json
from pathlib import Path

import solver

MAX_RAMOS = 12


def ruta(config_path: Path) -> Path:
    return Path(config_path).with_suffix(".ramos.json")


def _areas(config: dict) -> dict:
    """La regla de FG del config (areas y prefijos a excluir), o {} si no hay."""
    for rc in config["ramos"].values():
        if (rc or {}).get("areas_fg"):
            return {k: rc[k] for k in ("areas_fg", "excluir_prefijos") if rc.get(k)}
    return {}


def listas(config: dict) -> dict:
    """lista -> {nombre, opciones | areas_fg}. Lo que se puede agregar como 'uno de estos'."""
    out = {k: dict(v) for k, v in (config.get("listas") or {}).items()}
    if _areas(config):
        out["ofg"] = {"nombre": "OFG", **_areas(config)}
    return out


def por_defecto(config: dict) -> list[dict]:
    out = []
    for ramo, rc in config["ramos"].items():
        rc = rc or {}
        lista = "ofg" if rc.get("areas_fg") else rc.get("lista")
        siglas = [] if rc.get("areas_fg") else solver.siglas_de(ramo, rc)
        out.append({"id": ramo, "nombre": rc.get("nombre") or ramo, "lista": lista,
                    "opciones": [] if lista else siglas, "solo": siglas if lista else []})
    return out


def leer(config: dict, config_path: Path) -> list[dict]:
    try:
        return validar(json.loads(ruta(config_path).read_text(encoding="utf-8")), config)
    except (FileNotFoundError, ValueError):
        return por_defecto(config)


def guardar(ramos: list[dict], config_path: Path) -> None:
    ruta(config_path).write_text(json.dumps(ramos, ensure_ascii=False, indent=2), encoding="utf-8")


def validar(ramos, config: dict) -> list[dict]:
    """Limpia lo que llega de la pagina. ValueError si no sirve."""
    if not isinstance(ramos, list):
        raise ValueError("la lista de ramos no es válida")
    if len(ramos) > MAX_RAMOS:
        raise ValueError(f"son demasiados ramos (máximo {MAX_RAMOS})")
    conocidas, vistos, out = listas(config), set(), []
    for r in ramos:
        if not isinstance(r, dict):
            raise ValueError("la lista de ramos no es válida")
        ident, lista = str(r.get("id") or ""), r.get("lista") or None
        opciones = [str(s) for s in r.get("opciones") or []]
        if not ident or ident in vistos:
            raise ValueError(f"ramo repetido o sin nombre: {ident or '?'}")
        # una sigla se usa como nombre de archivo: solo letras y numeros
        if (lista and lista not in conocidas) or (not lista and not opciones) or not all(s.isalnum() for s in opciones):
            raise ValueError(f"ramo desconocido: {ident}")
        vistos.add(ident)
        out.append({"id": ident, "nombre": str(r.get("nombre") or ident)[:80], "lista": lista,
                    "opciones": [] if lista else opciones, "solo": [str(s) for s in r.get("solo") or []]})
    return out


def a_config(ramos: list[dict], config: dict, data_dir: Path) -> dict:
    """Los ramos de la persona en el formato `ramos` que entiende solver.py."""
    conocidas, out = listas(config), {}
    for r in ramos:
        base = dict(config["ramos"].get(r["id"]) or {})
        for k in ("areas_fg", "excluir_prefijos", "opciones", "lista"):
            base.pop(k, None)
        base.setdefault("puede_topar", [])
        lista = conocidas.get(r["lista"]) if r["lista"] else None
        if lista and lista.get("areas_fg"):
            base.update({k: v for k, v in lista.items() if k != "nombre"}, trivial=True)
        elif lista:
            # la lista oficial mas lo que el config agregue; las que no se dictan no tienen archivo
            siglas = dict.fromkeys([*lista["opciones"], *((config["ramos"].get(r["id"]) or {}).get("opciones") or [])])
            base["opciones"] = [s for s in siglas if (Path(data_dir) / f"{s}.json").exists()]
        else:
            base["opciones"] = r["opciones"]
        out[r["id"]] = base
    return out
