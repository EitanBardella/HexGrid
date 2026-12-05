"""Pequeñas utilidades de texto para la interfaz."""
from __future__ import annotations


def plural(n: int, one: str, many: str) -> str:
    """plural(1, 'imagen', 'imágenes') -> '1 imagen'; plural(3, ...) -> '3 imágenes'."""
    return f"{n} {one if n == 1 else many}"
