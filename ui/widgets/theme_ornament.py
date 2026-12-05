"""Ornamento vectorial opcional bajo el logo de la barra lateral (sólo en Sakura Lo-Fi y Cyberpunk Street)."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui import palette
from ui.widgets.themed_progress import (BRANCH, CYAN, CYBER, LIME, M_GREEN, M_ORANGE, M_PURPLE, MAGENTA, MECHA, PINK, PINK_DEEP,
                                        SAKURA, draw_blossom)


class ThemeOrnament(QWidget):
    HEIGHT = 40

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.refresh_theme()

    def refresh_theme(self) -> None:
        active = palette.current().name in (SAKURA, CYBER, MECHA)
        self.setFixedHeight(self.HEIGHT if active else 0)
        self.setVisible(active)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(180, self.HEIGHT)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        name = palette.current().name
        if name == SAKURA:
            self._sakura(p)
        elif name == CYBER:
            self._cyber(p)
        elif name == MECHA:
            self._mecha(p)

    def _sakura(self, p: QPainter) -> None:
        w = float(self.width())
        path = QPainterPath(QPointF(4, 31))
        path.cubicTo(w * 0.25, 38, w * 0.4, 14, w * 0.62, 22)
        path.cubicTo(w * 0.78, 28, w * 0.86, 12, w - 8, 12)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(BRANCH, 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(path)
        p.setPen(QPen(QColor("#6B4A4A"), 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))  # filo para que se lea sobre el fondo oscuro
        p.drawPath(path)
        for t, dy, r, deep in ((0.2, -9, 7.5, False), (0.42, 9, 6.5, True), (0.66, -10, 8.5, False), (0.9, -8, 7.0, True)):
            pt = path.pointAtPercent(t)
            p.setPen(QPen(BRANCH, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(pt, QPointF(pt.x() + 2, pt.y() + dy * 0.6))
            draw_blossom(p, pt.x() + 2, pt.y() + dy, r, 1.0, deep)
        p.setPen(QPen(PINK_DEEP, 0.8))  # un pimpollo sin abrir
        c = QColor(PINK)
        c.setAlpha(190)
        p.setBrush(c)
        pt = path.pointAtPercent(0.54)
        p.drawEllipse(QPointF(pt.x(), pt.y() + 7), 2.6, 3.4)

    def _mecha(self, p: QPainter) -> None:
        """Visor táctico geométrico: paneles angulares y hexágonos púrpura con diagonales verdes y naranjas."""
        w, h = float(self.width()), float(self.height())
        cy = h / 2
        # panel angular grande (esquinas cortadas)
        panel = QPolygonF([QPointF(6, cy), QPointF(18, 5), QPointF(w * 0.46, 5), QPointF(w * 0.46 + 10, 13),
                           QPointF(w * 0.46 + 10, h - 13), QPointF(w * 0.46, h - 5), QPointF(18, h - 5)])
        p.setPen(QPen(M_PURPLE.lighter(140), 1.4))
        c = QColor(M_PURPLE)
        c.setAlpha(190)
        p.setBrush(c)
        p.drawPolygon(panel)
        # dos hexágonos dentro del panel
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#EDE8F5"), 1.3))
        for k, rr in enumerate((9.0, 6.0)):
            cx = 34 + k * 20
            p.drawPolygon(QPolygonF([QPointF(cx + rr * math.cos(math.radians(60 * j)), cy + rr * math.sin(math.radians(60 * j)))
                                     for j in range(6)]))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(M_GREEN)
        p.drawEllipse(QPointF(34, cy), 2.2, 2.2)
        # diagonales paralelas: verde neón y naranja alerta
        x = w * 0.46 + 26
        for i, col in enumerate((M_GREEN, M_ORANGE, M_GREEN, M_GREEN, M_ORANGE)):
            p.setPen(QPen(col, 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            p.drawLine(QPointF(x + i * 11, h - 8), QPointF(x + i * 11 + 12, 8))
        p.setPen(QPen(M_PURPLE.lighter(150), 1.2))
        p.drawLine(QPointF(x, cy + 15), QPointF(w - 6, cy + 15))

    def _cyber(self, p: QPainter) -> None:
        w, h = float(self.width()), float(self.height())
        cy = h / 2
        # corchetes HUD en cian
        p.setPen(QPen(CYAN, 2.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for x, d in ((6.0, 1), (w - 6.0, -1)):
            p.drawPolyline(QPolygonF([QPointF(x + d * 8, 6), QPointF(x, 6), QPointF(x, h - 6), QPointF(x + d * 8, h - 6)]))
        # flechas en magenta
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(MAGENTA)
        for i in range(3):
            x = 26 + i * 15
            p.drawPolygon(QPolygonF([QPointF(x, cy - 8), QPointF(x + 9, cy), QPointF(x, cy + 8), QPointF(x + 4, cy)]))
        # línea y marcas en lima
        p.setPen(QPen(LIME, 1.4))
        p.drawLine(QPointF(80, cy), QPointF(w - 24, cy))
        for k in range(6):
            x = 84 + k * ((w - 112) / 5)
            p.drawLine(QPointF(x, cy - 4), QPointF(x, cy + 4))
        p.setPen(QPen(MAGENTA, 1.2))
        p.drawLine(QPointF(80, cy + 9), QPointF(w * 0.55, cy + 9))
