"""Barra de progreso temática, 100 % vectorial (QPainter).

- Sakura Lo-Fi: una rama que crece y de la que se abren flores de cerezo de 5 pétalos.
- Cyberpunk Street: barra angular tipo HUD con segmentos y un glitch sutil en el borde de avance.
- Resto de los temas: barra redondeada con degradé y un brillo suave en el borde de avance.

Es compatible con el uso básico de QProgressBar (setRange / setValue / value / maximum). Se anima a ~30 fps
sólo mientras está visible.
"""
from __future__ import annotations

import math
import random

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui import palette

SAKURA, CYBER, MECHA = "Sakura Lo-Fi", "Cyberpunk Street", "Mecha Violet"
M_PURPLE, M_GREEN, M_ORANGE = QColor("#7C4DFF"), QColor("#84E138"), QColor("#FF7A1A")
MAGENTA, CYAN, LIME = QColor("#FF007F"), QColor("#00F0FF"), QColor("#CCFF00")
BRANCH = QColor("#3A2323")
PINK, PINK_DEEP = QColor("#FF94B8"), QColor("#E61E7A")
NODES = (0.14, 0.34, 0.54, 0.74, 0.93)  # posiciones fijas (fracción) donde brotan las flores


def draw_blossom(p: QPainter, cx: float, cy: float, r: float, open_p: float = 1.0, deep: bool = False) -> None:
    """Flor de cerezo de 5 pétalos; `open_p` (0..1) controla cuánto se abrió."""
    if open_p <= 0:
        return
    petal = r * (0.35 + 0.65 * open_p)
    fill = PINK_DEEP if deep else PINK
    p.save()
    p.translate(cx, cy)
    p.rotate(-18 + 36 * (1 - open_p))  # gira apenas al abrirse
    p.setPen(QPen(PINK_DEEP if not deep else QColor("#FF94B8"), 0.8))
    p.setBrush(fill)
    for _ in range(5):
        p.drawEllipse(QPointF(0, -petal * 0.62), petal * 0.46, petal * 0.62)
        p.rotate(72)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#FFE08A") if not deep else QColor("#FFF3C4"))
    p.drawEllipse(QPointF(0, 0), r * 0.16 * open_p + 0.6, r * 0.16 * open_p + 0.6)
    p.restore()


class ThemedProgressBar(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._min, self._max, self._value = 0, 100, 0
        self._display = 0.0
        self._frame = 0
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._timer = QTimer(self)
        self._timer.setInterval(33)  # ~30 fps
        self._timer.timeout.connect(self._tick)
        self.refresh_theme()

    # ---- API compatible con QProgressBar ----
    def setRange(self, minimum: int, maximum: int) -> None:
        self._min, self._max = minimum, maximum
        if self._max > self._min:
            self._value = max(self._min, min(self._value, self._max))
        self.update()

    def setValue(self, value: int) -> None:
        self._value = value
        self.update()

    def value(self) -> int:
        return self._value

    def minimum(self) -> int:
        return self._min

    def maximum(self) -> int:
        return self._max

    def setTextVisible(self, _visible: bool) -> None:  # compatibilidad
        pass

    def indeterminate(self) -> bool:
        return self._max <= self._min

    def fraction(self) -> float:
        if self.indeterminate():
            return self._display
        return (self._value - self._min) / (self._max - self._min)

    # ---- tema ----
    def refresh_theme(self) -> None:
        name = palette.current().name
        self.setFixedHeight(38 if name == SAKURA else 28 if name == MECHA else 20 if name == CYBER else 12)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(240, self.height())

    # ---- animación ----
    def showEvent(self, event) -> None:
        self._display = 0.0 if self.indeterminate() else self._display
        self.refresh_theme()
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def _tick(self) -> None:
        self._frame += 1
        if self.indeterminate():
            self._display = (self._frame / 100.0) % 1.0  # vuelta completa cada ~3 s
        else:
            target = self.fraction()
            self._display += (target - self._display) * 0.16
            if abs(target - self._display) < 0.002:
                self._display = target
        self.update()

    def _animating(self) -> bool:
        return self.indeterminate() or self._display < 0.999

    # ---- dibujo ----
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        name = palette.current().name
        if name == SAKURA:
            self._paint_sakura(p)
        elif name == CYBER:
            self._paint_cyber(p)
        elif name == MECHA:
            self._paint_mecha(p)
        else:
            self._paint_modern(p)

    @staticmethod
    def _hexagon(cx: float, cy: float, r: float) -> QPolygonF:
        """Hexágono de punta plana (flat-top) de radio r."""
        return QPolygonF([QPointF(cx + r * math.cos(math.radians(60 * k)), cy + r * math.sin(math.radians(60 * k)))
                          for k in range(6)])

    def _paint_mecha(self, p: QPainter) -> None:
        """Onda de sincronización: celdas hexagonales que se energizan (púrpura -> verde) y pulsan naranja al final."""
        w, h = float(self.width()), float(self.height())
        r = 9.5
        step = r * 1.62  # separación horizontal entre centros (los hexágonos se enlazan en fila)
        n = max(2, int((w - 2 * r) // step) + 1)
        x0 = (w - ((n - 1) * step + 2 * r)) / 2 + r
        frac = self._display
        t = self._frame / 30.0  # segundos
        energized = n * frac
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(n):
            wave = math.sin(i * 0.55 - t * 7.0)  # onda senoidal que recorre la fila
            cx = x0 + i * step
            on = (i < energized) if not self.indeterminate() else ((i - frac * (n + 6)) % (n + 6)) < 6 and i < n
            tail = i >= int(n * 0.85) and not self.indeterminate()  # tramo final: pulso naranja
            if not on:
                p.setPen(QPen(palette.color("BORDER"), 1.4))
                p.setBrush(palette.color("BG_CARD"))
                p.drawPolygon(self._hexagon(cx, h / 2, r * 0.82))
                continue
            cy = h / 2 + wave * 2.2
            if tail:
                pulse = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(t * 9.0 + i * 0.4))
                fill = QColor(M_ORANGE)
                fill.setAlphaF(pulse)
                edge = QColor("#FFB066")
            else:
                lead = energized - i  # las 3 celdas más recientes brillan en verde neón
                fill = QColor(M_GREEN) if lead < 3 and not self.indeterminate() else QColor(M_PURPLE)
                if self.indeterminate():
                    fill = QColor(M_GREEN) if i % 2 else QColor(M_PURPLE)
                fill.setAlphaF(0.78 + 0.22 * (0.5 + 0.5 * wave))
                edge = QColor("#C9B8FF") if fill.green() < 150 else QColor("#D8FFA8")
            p.setPen(QPen(edge, 1.3))
            p.setBrush(fill)
            p.drawPolygon(self._hexagon(cx, cy, r))

    def _paint_modern(self, p: QPainter) -> None:
        w, h = float(self.width()), 10.0
        track = QRectF(0, (self.height() - h) / 2, w, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(palette.color("BORDER_SOFT"))
        p.drawRoundedRect(track, h / 2, h / 2)
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(track, h / 2, h / 2)
        p.setClipPath(clip)
        frac = self._display
        accent, hover = palette.color("ACCENT"), palette.color("ACCENT_HOVER")
        if self.indeterminate():
            cw = w * 0.32
            x = -cw + frac * (w + cw)
            fill = QRectF(x, track.top(), cw, h)
            edge = x + cw
        else:
            fill = QRectF(0, track.top(), max(h, w * frac) if frac > 0 else 0, h)
            edge = fill.right()
        if fill.width() > 0:
            grad = QLinearGradient(fill.left(), 0, fill.right(), 0)
            grad.setColorAt(0, accent)
            grad.setColorAt(1, hover)
            p.setBrush(QBrush(grad))
            p.drawRoundedRect(fill, h / 2, h / 2)
            glow = QRadialGradient(QPointF(edge - 2, track.center().y()), h * 1.4)  # brillo en el borde de avance
            c = QColor(hover)
            c.setAlpha(190)
            glow.setColorAt(0, QColor(255, 255, 255, 150))
            glow.setColorAt(0.35, c)
            glow.setColorAt(1, QColor(c.red(), c.green(), c.blue(), 0))
            p.setBrush(QBrush(glow))
            p.drawEllipse(QPointF(edge - 2, track.center().y()), h * 1.4, h * 1.4)
        p.restore()

    def _paint_cyber(self, p: QPainter) -> None:
        w, h = float(self.width()), float(self.height())
        cut = 6.0
        poly = QPolygonF([QPointF(cut, 0), QPointF(w, 0), QPointF(w - cut, h), QPointF(0, h)])
        p.setPen(QPen(palette.color("BORDER"), 1.4))
        p.setBrush(palette.color("BG_CARD"))
        p.drawPolygon(poly)
        seg_w, gap, skew = 12.0, 3.0, 5.0
        inner_l, inner_r = 8.0, w - 8.0
        n = max(1, int((inner_r - inner_l) // (seg_w + gap)))
        frac = self._display
        if self.indeterminate():  # un bloque de segmentos que recorre la barra
            start = int(frac * n)
            filled = {(start + k) % n for k in range(4)}
        else:
            count = frac * n
            filled = set(range(int(count)))
        edge_x = inner_l
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(n):
            x = inner_l + i * (seg_w + gap)
            on = i in filled
            partial = (not self.indeterminate()) and i == int(frac * n) and frac < 1.0
            if not (on or partial):
                p.setBrush(QColor(palette.current().BORDER_SOFT))
            elif partial:
                p.setBrush(LIME)
            else:
                p.setBrush(MAGENTA)
            seg = QPolygonF([QPointF(x + skew, 3), QPointF(x + seg_w + skew, 3), QPointF(x + seg_w, h - 3), QPointF(x, h - 3)])
            p.drawPolygon(seg)
            if on or partial:
                edge_x = x + seg_w + skew
        if self._animating():  # glitch sutil: cambia cada 2 cuadros (~15 veces por segundo)
            rng = random.Random(self._frame // 2)
            palette_cols = (MAGENTA, CYAN, LIME)
            for _ in range(3):
                dx = rng.choice((-7, -4, 3, 6, 9))
                y = rng.uniform(2, h - 6)
                width = rng.uniform(4, 11)
                p.setBrush(rng.choice(palette_cols))
                p.drawRect(QRectF(edge_x + dx, y, width, 2.2))

    def _paint_sakura(self, p: QPainter) -> None:
        w, h = float(self.width()), float(self.height())
        x0, x1 = 8.0, w - 10.0
        y0 = h * 0.62

        def branch_y(x: float) -> float:
            return y0 + math.sin((x - x0) / 34.0) * 2.6

        # guía tenue de todo el recorrido (aún sin brotar)
        p.setPen(QPen(palette.color("BORDER", 110), 1.5, Qt.PenStyle.DotLine))
        p.drawLine(QPointF(x0, y0), QPointF(x1, y0))
        frac = self._display
        tip = x0 + (x1 - x0) * frac
        if tip > x0 + 0.5:
            path = QPainterPath(QPointF(x0, branch_y(x0)))
            x = x0
            while x < tip:
                x = min(x + 3, tip)
                path.lineTo(QPointF(x, branch_y(x)))
            p.setPen(QPen(BRANCH, 4.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        for i, node in enumerate(NODES):
            nx = x0 + (x1 - x0) * node
            ny = branch_y(nx) - 9
            bloom = max(0.0, min(1.0, (frac - node) / 0.07 + 0.0))
            reached = frac >= node
            if reached:
                p.setPen(QPen(BRANCH, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(nx, branch_y(nx)), QPointF(nx, ny + 3))  # ramita que sostiene la flor
                draw_blossom(p, nx, ny, 8.0, max(bloom, 0.18), deep=bool(i % 2))
            else:  # pimpollo cerrado, apenas insinuado
                p.setPen(QPen(PINK_DEEP, 0.8))
                c = QColor(PINK)
                c.setAlpha(120)
                p.setBrush(c)
                p.drawEllipse(QPointF(nx, y0 - 7), 2.6, 3.4)
