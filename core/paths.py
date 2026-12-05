"""Rutas a recursos internos (estilos, íconos), también cuando la app corre empaquetada con PyInstaller.

Los datos del usuario (configuración, plantillas, recetas) no pasan por acá: viven en `%APPDATA%\\HexGrid\\`
(ver `core.themes.config_dir`).
"""
from __future__ import annotations

import sys
from pathlib import Path


def resource_path(relative_path: str | Path) -> Path:
    """Ruta absoluta de un recurso empaquetado: junto al código en desarrollo, o dentro de `sys._MEIPASS` en el .exe."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / relative_path
