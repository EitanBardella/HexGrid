"""Íconos SVG monocromáticos que se recolorean solos al cambiar de tema.

Los colores se piden por *rol* («text», «muted», «accent», «on_accent», «sidebar_text», «sidebar_muted»,
«sidebar_active_text») o, por compatibilidad, con los hex históricos del tema oscuro original. Un `!` al
principio fuerza un color literal («!#ffffff»).
"""
from __future__ import annotations

import weakref
from pathlib import Path

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from core.paths import resource_path
from ui import palette

ASSETS_DIR = resource_path("assets")
ICONS_DIR = ASSETS_DIR / "icons"

# Roles (con alias de los hex que usaban las vistas antes de los temas)
MUTED = "muted"
WHITE = "on_accent"
ACCENT = "accent"
ALIASES = {"#e2e8f0": "text", "#ffffff": "on_accent", "#94a3b8": "muted", "#818cf8": "accent"}


def resolve_color(spec: str) -> str:
    """Hex final para un rol, un hex histórico (se mapea a su rol) o un literal con prefijo «!»."""
    if spec.startswith("!"):
        return spec[1:]
    if spec.startswith("#"):
        spec = ALIASES.get(spec.lower(), spec)
        if spec.startswith("#"):
            return spec
    return palette.current().role(spec)


def _render(name: str, color_hex: str, w: int, h: int, alpha: float = 1.0) -> QPixmap:
    svg = (ICONS_DIR / f"{name}.svg").read_text(encoding="utf-8").replace("currentColor", color_hex)
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    scale = 2  # nitidez en pantallas HiDPI
    pm = QPixmap(w * scale, h * scale)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setOpacity(alpha)
    renderer.render(painter)
    painter.end()
    pm.setDevicePixelRatio(scale)
    return pm


def pixmap(name: str, color: str = MUTED, size: int = 24) -> QPixmap:
    """Pixmap con los colores del tema *actual* (para QLabel usar bind_label, que lo refresca al cambiar de tema)."""
    return _render(name, resolve_color(color), size, size)


class ThemedIconEngine(QIconEngine):
    """Dibuja el SVG con el color del tema activo cada vez que se pide: cambiar de tema no requiere recrear íconos."""

    def __init__(self, name: str, off: str, on: str) -> None:
        super().__init__()
        self.name, self.off, self.on = name, off, on

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        spec = self.on if state == QIcon.State.On else self.off
        alpha = 0.45 if mode == QIcon.Mode.Disabled else 1.0
        return _render(self.name, resolve_color(spec), max(size.width(), 1), max(size.height(), 1), alpha)

    def paint(self, painter: QPainter, rect, mode: QIcon.Mode, state: QIcon.State) -> None:
        pm = self.pixmap(rect.size(), mode, state)
        painter.drawPixmap(rect, pm)

    def actualSize(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QSize:
        return size

    def clone(self) -> "ThemedIconEngine":
        return ThemedIconEngine(self.name, self.off, self.on)


def icon(name: str, color: str = MUTED, checked_color: str | None = None, size: int = 24) -> QIcon:
    return QIcon(ThemedIconEngine(name, color, checked_color or color))


# --- QLabel con pixmap: se registran para repintarlos al cambiar de tema ---
_bound: dict[int, tuple[weakref.ref, str, str, int]] = {}


def bind_label(label, name: str, color: str = MUTED, size: int = 24) -> None:
    key = id(label)
    _bound[key] = (weakref.ref(label, lambda _r, k=key: _bound.pop(k, None)), name, color, size)
    label.setPixmap(pixmap(name, color, size))


def refresh_bound() -> None:
    for ref, name, color, size in list(_bound.values()):
        label = ref()
        if label is not None:
            label.setPixmap(pixmap(name, color, size))


def dot_icon(color: str, size: int = 14) -> QIcon:
    """Círculo de color (para selectores de color); el color es literal, no depende del tema."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(1, 1, size - 2, size - 2)
    p.end()
    return QIcon(pm)
