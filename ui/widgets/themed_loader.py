"""Indicador de carga con animación temática, dibujado 100 % con QPainter a ~30 FPS (sin imágenes ni WebEngine).

- Sakura Lo-Fi: flor de cerezo que florece en ondas con pétalos sueltos cayendo en espiral.
- Cyberpunk Street: HUD glitch neón con scanlines, aberración cromática y «RECONECTANDO...».
- Mecha Violet: visor hexagonal con barras de sincronización pulsantes.
- Resto de los temas: isotipo de HexGrid que gira/pulsa con un anillo de progreso en el color de acento.

El timer sólo corre mientras el widget está visible, así que en reposo no consume CPU.
"""
from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from core.themes import mix
from ui import palette
from ui.widgets.hexgrid_logo import draw_logo, hex_points

SAKURA, CYBER, MECHA = "Sakura Lo-Fi", "Cyberpunk Street", "Mecha Violet"
FPS = 30
GLYPHS = "01ABCDEF789ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾀﾁﾂﾃﾄ"


def _c(hex_color: str, alpha: int = 255) -> QColor:
    c = QColor(hex_color)
    c.setAlpha(max(0, min(255, alpha)))
    return c


class ThemedLoaderWidget(QWidget):
    def __init__(self, text: str = "Procesando documento…", parent=None) -> None:
        super().__init__(parent)
        self._text = text
        self._t0 = time.monotonic()
        self._cols: list[dict] = []
        self._rng = random.Random(7)
        self._timer = QTimer(self)
        self._timer.setInterval(1000 // FPS)
        self._timer.timeout.connect(self.update)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.hide()

    def set_text(self, text: str) -> None:
        self._text = text
        self.update()

    # ---- ciclo de vida: el timer sólo corre visible ----
    def showEvent(self, event) -> None:
        self._t0 = time.monotonic()
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    # ---- dibujo ----
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = time.monotonic() - self._t0
        p.fillRect(self.rect(), palette.color("BG_CARD", 232))
        side = min(self.width(), self.height())
        size = max(60.0, min(150.0, side * 0.42))
        cx, cy = self.width() / 2, self.height() / 2 - 14
        name = palette.current().name
        if name == SAKURA:
            self._sakura(p, cx, cy, size, t)
        elif name == CYBER:
            self._matrix(p, cx, cy, size, t)
        elif name == MECHA:
            self._mecha(p, cx, cy, size, t)
        else:
            self._logo(p, cx, cy, size, t)
        p.setPen(palette.color("TEXT_MUTED"))
        f = QFont(self.font())
        f.setPointSizeF(max(9.0, f.pointSizeF()))
        p.setFont(f)
        dots = "." * (int(t * 2) % 4)
        text = self._text.rstrip("….") + dots if self._text.endswith(("…", "...")) else self._text
        p.drawText(QRectF(10, cy + size / 2 + 14, self.width() - 20, 40),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, text)
        p.end()

    # ---- Sakura: flor que florece en ondas + pétalos sueltos cayendo en espiral ----
    def _petal_path(self, r: float) -> QPainterPath:
        petal = QPainterPath()
        petal.moveTo(0, 0)
        petal.cubicTo(-r * 0.70, -r * 0.25, -r * 0.62, -r * 0.92, -r * 0.15, -r)
        petal.lineTo(0, -r * 0.87)  # muesca característica del pétalo de cerezo
        petal.lineTo(r * 0.15, -r)
        petal.cubicTo(r * 0.62, -r * 0.92, r * 0.70, -r * 0.25, 0, 0)
        return petal

    def _draw_petal(self, p: QPainter, r: float, alpha: int, deep: str) -> None:
        grad = QLinearGradient(0, 0, 0, -r)
        grad.setColorAt(0.0, _c(mix("#FFB6CF", deep, 0.25), alpha))
        grad.setColorAt(0.55, _c("#FFD3E2", alpha))
        grad.setColorAt(1.0, _c("#FFFFFF", alpha))
        p.setPen(QPen(_c(mix(deep, "#FFFFFF", 0.35), int(alpha * 0.8)), 1.0))
        p.setBrush(QBrush(grad))
        p.drawPath(self._petal_path(r))

    def _sakura(self, p: QPainter, cx: float, cy: float, size: float, t: float) -> None:
        deep = palette.current().tokens["ACCENT"]
        R = size / 2
        cycle = 5.0
        ph = (t % cycle) / cycle
        grow = min(1.0, ph / 0.7)  # 0..1 florece, luego se mantiene abierta
        grow = grow * grow * (3 - 2 * grow)
        fade = 1.0 if ph < 0.88 else max(0.0, (1 - ph) / 0.12)
        p.setPen(Qt.PenStyle.NoPen)  # halo suave
        p.setBrush(_c("#FFB6CF", int(40 * fade)))
        p.drawEllipse(QPointF(cx, cy), R * (0.55 + 0.4 * grow), R * (0.55 + 0.4 * grow))
        p.save()
        p.translate(cx, cy)
        p.rotate(math.sin(t * 0.8) * 6)
        for layer, off in enumerate((0.0, 36.0)):  # dos corolas: la trasera abre un poco después
            for i in range(5):
                delay = 0.12 * i + 0.18 * layer  # onda: cada pétalo abre tras el anterior
                k = max(0.0, min(1.0, grow * 1.5 - delay))
                k = k * k * (3 - 2 * k)
                if k <= 0.02:
                    continue
                r = R * (0.62 if layer else 0.8) * (0.30 + 0.70 * k)
                p.save()
                p.rotate(off + i * 72 + (1 - k) * 18)
                self._draw_petal(p, r, int((200 if layer else 235) * fade * (0.4 + 0.6 * k)), deep)
                p.restore()
        p.setPen(Qt.PenStyle.NoPen)  # centro y estambres dorados finos
        p.setBrush(_c(mix("#FF7FAE", deep, 0.4), int(255 * fade)))
        p.drawEllipse(QPointF(0, 0), R * 0.07, R * 0.07)
        stam = R * (0.12 + 0.30 * grow)
        for i in range(8):
            a = math.radians(i * 45 + 20)
            ex, ey = math.cos(a) * stam, math.sin(a) * stam
            p.setPen(QPen(_c("#E8B84A", int(220 * fade)), 0.9))
            p.drawLine(QPointF(0, 0), QPointF(ex, ey))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_c("#FFD86B", int(255 * fade)))
            p.drawEllipse(QPointF(ex, ey), R * 0.026, R * 0.026)
        p.restore()
        for j in range(3):  # 3 pétalos sueltos que caen en espiral alrededor de la flor
            u = ((t * 0.22) + j / 3) % 1.0
            ang = u * math.tau * 1.5 + j * 2.1
            rad = R * (1.05 + 0.35 * math.sin(u * math.pi)) * (0.85 + 0.15 * math.sin(t + j))
            px = cx + math.cos(ang) * rad
            py = cy - R * 1.0 + u * R * 2.4 + math.sin(ang) * rad * 0.25
            a = int(230 * math.sin(u * math.pi) ** 0.6)
            p.save()
            p.translate(px, py)
            p.rotate(math.degrees(ang) * 0.8 + t * 50)
            p.scale(1.0, 0.55 + 0.45 * abs(math.cos(t * 2 + j)))  # vuelco 3D
            self._draw_petal(p, R * 0.26, a, deep)
            p.restore()

    # ---- Cyberpunk: HUD glitch con marco biselado, scanlines y «RECONECTANDO...» ----
    def _matrix(self, p: QPainter, cx: float, cy: float, size: float, t: float) -> None:
        cyan, mag = "#00F5D4", "#FF2A85"
        w, h = max(180.0, size * 2.0), max(86.0, size * 0.95)
        x0, y0 = cx - w / 2, cy - h / 2
        cut = 14.0

        def frame(dx: float = 0.0) -> QPolygonF:
            return QPolygonF([QPointF(x0 + cut + dx, y0), QPointF(x0 + w + dx, y0), QPointF(x0 + w + dx, y0 + h - cut),
                              QPointF(x0 + w - cut + dx, y0 + h), QPointF(x0 + dx, y0 + h), QPointF(x0 + dx, y0 + cut)])

        glitch = (t % 2.4) > 2.2 or (t % 5.3) > 5.2  # ráfagas periódicas
        gx = math.sin(t * 90) * 3.0 if glitch else 0.0
        poly = frame()
        path = QPainterPath()
        path.addPolygon(poly)
        path.closeSubpath()
        p.save()
        p.fillPath(path, _c("#05080C", 238))
        p.setClipPath(path)
        p.setPen(QPen(_c(cyan, 22), 1))  # scanlines que se desplazan
        y = y0 + (t * 18) % 4
        while y < y0 + h:
            p.drawLine(QPointF(x0, y), QPointF(x0 + w, y))
            y += 4
        sy = y0 + ((t * 0.6) % 1.0) * h  # barrido brillante
        p.fillRect(QRectF(x0, sy - 5, w, 10), _c(cyan, 28))
        for side in (0, 1):  # barras laterales de señal
            bx = x0 + 10 if side == 0 else x0 + w - 18
            for i in range(5):
                lvl = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(t * 4 + i * 0.9 + side * 2))
                bh = (h - 36) / 5 - 3
                by = y0 + 18 + i * ((h - 36) / 5)
                p.fillRect(QRectF(bx, by, 8, bh), _c(mag if side else cyan, int(60 + 180 * lvl)))
        f = QFont("Consolas", 1)  # texto con aberración cromática
        f.setPixelSize(int(max(14, min(22, h * 0.2))))
        f.setBold(True)
        p.setFont(f)
        text = "RECONECTANDO..."
        if glitch and int(t * 30) % 2:
            text = text.replace("O", "0", 1) if int(t * 7) % 2 else text[:-3] + "###"
        trect = QRectF(x0 + 30, y0 + h * 0.18, w - 60, h * 0.34)
        ab = 2.0 if glitch else 0.8
        flick = 1.0 if (int(t * 12) % 9) else 0.55
        for dx, col in ((-ab, mag), (ab, cyan)):
            p.setPen(_c(col, int(150 * flick)))
            p.drawText(trect.translated(dx + gx, 0), Qt.AlignmentFlag.AlignCenter, text)
        p.setPen(_c("#FFFFFF", int(240 * flick)))
        p.drawText(trect.translated(gx * 0.5, 0), Qt.AlignmentFlag.AlignCenter, text)
        segs = 14  # barra segmentada de sincronización
        sw = (w - 70) / segs
        filled = int(((t * 0.45) % 1.0) * (segs + 1))
        by = y0 + h * 0.66
        for i in range(segs):
            col = mag if i >= segs - 3 else cyan
            p.fillRect(QRectF(x0 + 35 + i * sw, by, sw - 3, 9), _c(col, 235 if i < filled else 45))
        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)  # marco biselado: capa magenta desfasada + capa cian
        p.setPen(QPen(_c(mag, 200), 1.8))
        p.drawPolygon(frame(1.8 + gx))
        p.setPen(QPen(_c(cyan, 230), 1.8))
        p.drawPolygon(poly)
        p.setPen(QPen(_c("#FFFFFF", 200), 2.2))  # esquinas de acento
        p.drawLine(QPointF(x0 + cut, y0), QPointF(x0 + cut + 22, y0))
        p.drawLine(QPointF(x0 + w - cut - 22, y0 + h), QPointF(x0 + w - cut, y0 + h))

    # Mecha: visor hexagonal con barras de sincronización
    def _mecha(self, p: QPainter, cx: float, cy: float, size: float, t: float) -> None:
        tk = palette.current().tokens
        violet, acid = tk["ACCENT"], tk.get("SIDEBAR_SUBTITLE", "#B6FF3B")
        r = size / 2
        pulse = 0.5 + 0.5 * math.sin(t * 3)
        outer = QPolygonF(hex_points(cx, cy, r))
        p.setPen(QPen(_c(violet), 3))
        p.setBrush(_c(violet, 40 + int(30 * pulse)))
        p.drawPolygon(outer)
        p.setPen(QPen(_c(acid, 150), 1.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolygon(QPolygonF(hex_points(cx, cy, r * 0.82)))
        p.save()  # arcos de «escaneo» girando alrededor del visor
        p.translate(cx, cy)
        p.rotate(t * 90)
        p.setPen(QPen(_c(acid), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for a in (0, 120, 240):
            p.drawArc(QRectF(-r * 0.95, -r * 0.95, r * 1.9, r * 1.9), a * 16, 30 * 16)
        p.restore()
        bars, bw, gap = 7, r * 0.12, r * 0.07
        total = bars * bw + (bars - 1) * gap
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(bars):
            hgt = r * (0.18 + 0.62 * (0.5 + 0.5 * math.sin(t * 5 + i * 0.9)))
            x = cx - total / 2 + i * (bw + gap)
            p.setBrush(_c(acid if i % 2 == 0 else mix(violet, "#FFFFFF", 0.35)))
            p.drawRoundedRect(QRectF(x, cy + r * 0.4 - hgt, bw, hgt), 1.5, 1.5)

    # Resto: isotipo girando/pulsando + anillo de progreso en el acento
    def _logo(self, p: QPainter, cx: float, cy: float, size: float, t: float) -> None:
        accent = palette.current().tokens["ACCENT"]
        r = size / 2
        track = QRectF(cx - r, cy - r, 2 * r, 2 * r)
        p.setPen(QPen(palette.color("BORDER", 120), 5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(track)
        p.setPen(QPen(_c(accent), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        span = 70 + 90 * (0.5 + 0.5 * math.sin(t * 2.2))
        p.drawArc(track, int(-t * 220 * 16), int(span * 16))
        pulse = 0.78 + 0.08 * math.sin(t * 3)
        p.save()
        p.translate(cx, cy)
        p.rotate(math.sin(t * 1.5) * 18)
        p.translate(-cx, -cy)
        draw_logo(p, cx, cy, r * pulse)
        p.restore()
