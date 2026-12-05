"""Paleta activa: los widgets que dibujan a mano leen sus colores de acá en cada repintado."""
from __future__ import annotations

from PySide6.QtGui import QColor

from core.themes import Theme, get_theme

_current: Theme = get_theme(None)


def current() -> Theme:
    return _current


def set_current(theme: Theme) -> None:
    global _current
    _current = theme


def color(token: str, alpha: int | None = None) -> QColor:
    """QColor de un token de la paleta activa (p. ej. 'BG_CARD')."""
    c = QColor(_current.tokens[token])
    if alpha is not None:
        c.setAlpha(alpha)
    return c
