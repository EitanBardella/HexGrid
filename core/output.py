"""Carpeta predeterminada para guardar resultados (opcional, elegida en la bienvenida o en Ayuda / Manual).

Si `default_output_dir` está configurada y la carpeta existe, los archivos nuevos se guardan ahí (y los diálogos de
guardado arrancan ahí). Si no, cada herramienta sigue como siempre: junto al archivo original.
"""
from __future__ import annotations

from pathlib import Path

from . import themes

ASK_TEXT = "Automático (junto al original o preguntar)"


def default_dir() -> Path | None:
    """Carpeta elegida por el usuario, o None si no hay una válida (no configurada o ya no existe)."""
    raw = str(themes.load_config().get("default_output_dir") or "").strip()
    if not raw:
        return None
    folder = Path(raw)
    return folder if folder.is_dir() else None


def resolve(fallback: str | Path) -> Path:
    """Carpeta de salida: la predeterminada si hay una válida; si no, `fallback` (normalmente la del archivo original)."""
    return default_dir() or Path(fallback)


def beside(source: str | Path, new_name: str) -> Path:
    """Ruta de un archivo nuevo derivado de `source`: en la carpeta predeterminada o, si no hay, junto al original."""
    return resolve(Path(source).parent) / new_name


def set_default_dir(folder: str | Path | None) -> None:
    """Guarda la carpeta predeterminada (None o vacío = volver a preguntar / guardar junto al original)."""
    themes.save_config(default_output_dir=str(folder) if folder else "")


def describe() -> str:
    """Texto para mostrar la elección actual."""
    folder = default_dir()
    if folder is not None:
        return str(folder)
    raw = str(themes.load_config().get("default_output_dir") or "").strip()
    return f"{raw} (la carpeta ya no existe: se vuelve a preguntar)" if raw else ASK_TEXT
