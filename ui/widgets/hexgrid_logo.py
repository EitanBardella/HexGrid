"""Logo de HexGrid: hexágono isométrico de tres bloques entrelazados, dibujado en vectores con la paleta activa.

Las tres facetas visibles toman el color del tema: la cara superior usa el color de realce de la paleta
(`SIDEBAR_SUBTITLE`: verde neón en Mecha Violet, rosa en Sakura Lo-Fi…), la izquierda el acento y la derecha un tono
de la propia barra lateral. Un pequeño hueco hexagonal en el centro deja ver el fondo y "entrelaza" los bloques.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QSize
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from core.themes import mix
from ui import palette


def logo_colors() -> tuple[str, str, str, str]:
    """(cara superior, cara izquierda, cara derecha, hueco central) del tema activo."""
    t = palette.current().tokens
    top = t["SIDEBAR_SUBTITLE"]
    left = t["ACCENT"]
    right = mix(t["BG_SIDEBAR"], t["SIDEBAR_TEXT"], 0.30)
    return top, left, right, t["BG_SIDEBAR"]


def hex_points(cx: float, cy: float, r: float) -> list[QPointF]:
    """Vértices de un hexágono de punta hacia arriba, en el orden de las agujas del reloj desde arriba."""
    return [QPointF(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)))
            for a in (-90, -30, 30, 90, 150, 210)]


def draw_logo(p: QPainter, cx: float, cy: float, r: float) -> None:
    top, left, right, hole = logo_colors()
    v = hex_points(cx, cy, r)
    c = QPointF(cx, cy)
    faces = [([v[0], v[1], c, v[5]], top), ([v[5], c, v[3], v[4]], left), ([v[1], v[2], v[3], c], right)]
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    for pts, color in faces:
        mid = QPointF(sum(q.x() for q in pts) / 4, sum(q.y() for q in pts) / 4)
        shrunk = [QPointF(mid.x() + (q.x() - mid.x()) * 0.9, mid.y() + (q.y() - mid.y()) * 0.9) for q in pts]  # hueco entre bloques
        p.setPen(QPen(QColor(mix(color, "#000000", 0.25)), max(0.8, r * 0.04)))
        p.setBrush(QColor(color))
        p.drawPolygon(QPolygonF(shrunk))
    p.setPen(QPen(QColor(mix(hole, "#000000", 0.3)), max(0.6, r * 0.03)))
    p.setBrush(QColor(hole))
    p.drawPolygon(QPolygonF(hex_points(cx, cy, r * 0.27)))


class HexGridLogo(QWidget):
    def __init__(self, size: int = 40, parent=None) -> None:
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(self._size, self._size)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        r = self._size / 2 - 1.5
        draw_logo(p, self.width() / 2, self.height() / 2, r)
