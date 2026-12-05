"""Diagramas esquemáticos del manual, dibujados con QPainter con la paleta del tema activo.

Una escena es una lista de primitivas en un lienzo lógico de 1000 × 560. Se dibuja escalada al tamaño del
widget (manteniendo la proporción) y se repinta sola cuando cambia el tema.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui import icons, palette

W, H = 1000, 560
TEXT_SCALE = 1.18  # los textos de los esquemas se dibujan un 18 % más grandes que su tamaño lógico
Scene = list[tuple]

# ------------------------------------------------------------------ constructores de primitivas
def window(active: int = 0, title: str = "", nav: int = 8) -> Scene:
    """Ventana de la app: barra lateral (con un ítem activo) y área principal con título."""
    return [("window", active, title, nav)]


def rect(x, y, w, h, kind="card", text="", size=22) -> tuple:
    return ("rect", x, y, w, h, kind, text, size)


def text(x, y, s, size=22, token="TEXT_PRIMARY", bold=False, align="left", maxw=None) -> tuple:
    """Texto suelto. `maxw`: ancho máximo en px lógicos (si no entra, la letra se reduce); sin él, no pasa del borde derecho."""
    return ("text", x, y, s, size, token, bold, align, maxw)


def arrow(x1, y1, x2, y2, label="", label_at=0.5) -> tuple:
    return ("arrow", x1, y1, x2, y2, label, label_at)


def badge(x, y, n) -> tuple:
    return ("badge", x, y, n)


def hl(x, y, w, h, label="", lift=0, dx=0) -> tuple:
    """Caja resaltada (borde punteado del color de acento) con una etiqueta de acción encima.

    `lift`: px más arriba; `dx`: px a la derecha (deja lugar a un badge en la esquina superior izquierda).
    """
    return ("hl", x, y, w, h, label, lift, dx)


def pages(x, y, n, w=110, h=145, gap=22, selected=(), labels=()) -> tuple:
    return ("pages", x, y, n, w, h, gap, tuple(selected), tuple(labels))


def icon(x, y, size, name, role="text") -> tuple:
    return ("icon", x, y, size, name, role)


def dot(x, y, letter="A") -> tuple:
    """Punto de referencia (A, B…) para indicar el origen y el destino de una flecha."""
    return ("dot", x, y, letter)


def line(x1, y1, x2, y2, token="BORDER", width=3) -> tuple:
    return ("line", x1, y1, x2, y2, token, width)


def squiggle(x, y, w, h) -> tuple:
    return ("squiggle", x, y, w, h)


def diag_text(x, y, s, size, angle, token="TEXT_MUTED", alpha=90) -> tuple:
    return ("diag_text", x, y, s, size, angle, token, alpha)


# ------------------------------------------------------------------------------- widget
class ManualDiagram(QWidget):
    def __init__(self, scene: Scene | None = None, parent=None) -> None:
        super().__init__(parent)
        self._scene: Scene = scene or []
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumSize(560, 315)  # ancho generoso: el esquema no se achica aunque el texto sea más grande

    def set_scene(self, scene: Scene) -> None:
        self._scene = scene
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(760, 427)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return int(width * H / W)

    # ---- dibujo ----
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        s = min(self.width() / W, self.height() / H)
        p.translate((self.width() - W * s) / 2, (self.height() - H * s) / 2)
        p.scale(s, s)
        for prim in self._scene:
            getattr(self, "_draw_" + prim[0])(p, *prim[1:])

    # --- helpers ---
    @staticmethod
    def _font(size: float, bold: bool = False) -> QFont:
        f = QFont("Segoe UI")
        f.setPixelSize(max(6, int(round(size * TEXT_SCALE))))
        f.setBold(bold)
        return f

    @staticmethod
    def _c(token: str, alpha: int | None = None) -> QColor:
        return palette.color(token, alpha)

    def _draw_window(self, p: QPainter, active: int, title: str, nav: int) -> None:
        frame = QRectF(10, 10, W - 20, H - 20)
        p.setPen(QPen(self._c("BORDER"), 3))
        p.setBrush(self._c("BG_MAIN"))
        p.drawRoundedRect(frame, 22, 22)
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(frame, 22, 22)
        p.setClipPath(clip)
        p.fillRect(QRectF(10, 10, 190, H - 20), self._c("BG_SIDEBAR"))
        p.restore()
        # ítems de navegación (se reparten en el alto disponible)
        step = min(52.0, 440.0 / max(nav, 1))
        for i in range(nav):
            bar = QRectF(28, 56 + i * step, 154, step * 0.72)
            if i == active:
                p.setPen(QPen(self._c("SIDEBAR_ACTIVE_BORDER"), 2))
                p.setBrush(self._c("SIDEBAR_ACTIVE"))
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(self._c("SIDEBAR_HOVER"))
            p.drawRoundedRect(bar, 8, 8)
        p.setBrush(self._c("SIDEBAR_SUBTITLE"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(30, 30, 70, 8), 4, 4)
        if title:
            p.setFont(self._font(34, True))
            p.setPen(self._c("TEXT_PRIMARY"))
            p.drawText(QPointF(225, 82), title)

    def _fill_for(self, kind: str) -> tuple[QColor, QColor, QColor]:
        """(relleno, borde, texto) para cada tipo de caja."""
        if kind == "primary":
            return self._c("ACCENT"), self._c("ACCENT"), self._c("ACCENT_TEXT")
        if kind == "danger":
            return self._c("DANGER_BG"), self._c("ERROR"), self._c("ERROR")
        if kind == "input":
            return self._c("BG_INPUT"), self._c("BORDER"), self._c("TEXT_PRIMARY")
        if kind == "selected":
            return self._c("ACCENT_SOFT_BG"), self._c("ACCENT"), self._c("TEXT_PRIMARY")
        if kind == "dim":
            return self._c("BG_MAIN"), self._c("BORDER_SOFT"), self._c("TEXT_MUTED")
        return self._c("BG_CARD"), self._c("BORDER"), self._c("TEXT_PRIMARY")

    def _draw_rect(self, p: QPainter, x, y, w, h, kind, label, size) -> None:
        r = QRectF(x, y, w, h)
        if kind == "drop":
            p.setBrush(self._c("BG_CARD"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(r, 16, 16)
            pen = QPen(self._c("ACCENT"), 3, Qt.PenStyle.CustomDashLine)
            pen.setDashPattern([4, 3])
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r.adjusted(2, 2, -2, -2), 16, 16)
            fg = self._c("TEXT_PRIMARY")
        elif kind == "page":
            self._paper(p, r)
            return
        else:
            fill, border, fg = self._fill_for(kind)
            p.setBrush(fill)
            p.setPen(QPen(border, 3))
            p.drawRoundedRect(r, 12, 12)
        if label:
            bold = kind in ("primary", "danger")
            font = self._font(size, bold)
            pad = 12 if w >= 60 else 5
            flags = Qt.AlignmentFlag.AlignCenter
            while font.pixelSize() > 9:  # la caja manda: si el texto ampliado no entra, se reduce hasta que entre
                br = QFontMetricsF(font).boundingRect(QRectF(0, 0, 10000, 10000), flags, label)
                if br.width() <= w - 2 * pad and br.height() <= h - 8:
                    break
                font.setPixelSize(font.pixelSize() - 1)
            p.setFont(font)
            p.setPen(fg)
            p.drawText(r, flags, label)

    def _paper(self, p: QPainter, r: QRectF, rule_count: int = 5) -> None:
        p.setPen(QPen(self._c("BORDER"), 2.5))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(r, 6, 6)
        p.setPen(QPen(QColor("#CBD5E1"), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        step = (r.height() - 40) / max(rule_count, 1)
        for i in range(rule_count):
            yy = r.top() + 22 + i * step
            right = r.right() - 14 - (0 if i % 3 else r.width() * 0.25)
            p.drawLine(QPointF(r.left() + 14, yy), QPointF(right, yy))

    def _draw_pages(self, p: QPainter, x, y, n, w, h, gap, selected, labels) -> None:
        for i in range(n):
            r = QRectF(x + i * (w + gap), y, w, h)
            if i in selected:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(self._c("ACCENT", 70))
                p.drawRoundedRect(r.adjusted(-8, -8, 8, 8), 12, 12)
            self._paper(p, r)
            if i in selected:
                p.setPen(QPen(self._c("ACCENT"), 4))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(r, 6, 6)
            if i < len(labels) and labels[i]:
                p.setFont(self._font(20, True))
                p.setPen(self._c("TEXT_MUTED"))
                p.drawText(QRectF(r.left() - 40, r.bottom() + 4, r.width() + 80, 28),
                           Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextDontClip, labels[i])

    def _draw_text(self, p: QPainter, x, y, s, size, token, bold, align, maxw=None) -> None:
        font = self._font(size, bold)
        limit = maxw if maxw else (W - 35 - x if align == "left" else None)  # por defecto, no pasa del marco de la ventana
        if limit:
            while font.pixelSize() > 9 and QFontMetricsF(font).horizontalAdvance(s) > limit:
                font.setPixelSize(font.pixelSize() - 1)
        p.setFont(font)
        p.setPen(self._c(token))
        if align == "left":
            p.drawText(QPointF(x, y), s)
        else:
            w = QFontMetricsF(p.font()).horizontalAdvance(s)
            p.drawText(QPointF(x - (w / 2 if align == "center" else w), y), s)

    def _draw_icon(self, p: QPainter, x, y, size, name, role) -> None:
        pm = icons.pixmap(name, role, int(size))
        p.drawPixmap(QRectF(x, y, size, size), pm, QRectF(pm.rect()))

    def _draw_line(self, p: QPainter, x1, y1, x2, y2, token, width) -> None:
        p.setPen(QPen(self._c(token), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    def _draw_squiggle(self, p: QPainter, x, y, w, h) -> None:
        path = QPainterPath(QPointF(x, y + h * 0.7))
        path.cubicTo(x + w * 0.15, y - h * 0.2, x + w * 0.25, y + h * 1.1, x + w * 0.4, y + h * 0.4)
        path.cubicTo(x + w * 0.5, y - h * 0.2, x + w * 0.6, y + h * 1.1, x + w, y + h * 0.2)
        p.setPen(QPen(QColor("#1D4ED8"), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    def _draw_diag_text(self, p: QPainter, x, y, s, size, angle, token, alpha) -> None:
        p.save()
        p.translate(x, y)
        p.rotate(angle)
        p.setFont(self._font(size, True))
        p.setPen(self._c(token, alpha))
        w = QFontMetricsF(p.font()).horizontalAdvance(s)
        p.drawText(QPointF(-w / 2, size * 0.3), s)
        p.restore()

    @staticmethod
    def _centered(p: QPainter, cx: float, cy: float, label: str) -> None:
        """Dibuja `label` con el centro de su silueta exactamente en (cx, cy).

        Centrar la caja de texto (AlignCenter) deja los números un poco altos o bajos porque incluye ascendentes y
        descendentes; acá se centra el trazo real de los glifos.
        """
        br = QFontMetricsF(p.font()).tightBoundingRect(label)
        p.drawText(QPointF(cx - br.width() / 2 - br.left(), cy - br.height() / 2 - br.top()), label)

    def _draw_dot(self, p: QPainter, x, y, letter) -> None:
        p.setPen(QPen(self._c("BG_MAIN"), 3))
        p.setBrush(self._c("ACCENT"))
        p.drawEllipse(QPointF(x, y), 15, 15)
        p.setFont(self._font(20, True))
        p.setPen(self._c("ACCENT_TEXT"))
        self._centered(p, x, y, str(letter))

    def _draw_badge(self, p: QPainter, x, y, n) -> None:
        p.setPen(QPen(self._c("BG_MAIN"), 3))
        p.setBrush(self._c("ACCENT"))
        p.drawEllipse(QPointF(x, y), 20, 20)
        p.setFont(self._font(24, True))
        p.setPen(self._c("ACCENT_TEXT"))
        self._centered(p, x, y, str(n))

    def _chip(self, p: QPainter, cx: float, cy: float, label: str) -> None:
        p.setFont(self._font(22, True))
        w = QFontMetricsF(p.font()).horizontalAdvance(label) + 28
        box = QRectF(cx - w / 2, cy - 18, w, 36)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._c("ACCENT"))
        p.drawRoundedRect(box, 18, 18)
        p.setPen(self._c("ACCENT_TEXT"))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, label)

    def _draw_hl(self, p: QPainter, x, y, w, h, label, lift=0, dx=0) -> None:
        r = QRectF(x, y, w, h)
        pen = QPen(self._c("ACCENT"), 4, Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(self._c("ACCENT", 28))
        p.drawRoundedRect(r, 14, 14)
        if label:
            chip_w = QFontMetricsF(self._font(22, True)).horizontalAdvance(label) + 28
            self._chip(p, x + chip_w / 2 + 4 + dx, y - 30 - lift, label)  # la píldora queda completa por encima del borde, con ~12 px de aire

    def _draw_arrow(self, p: QPainter, x1, y1, x2, y2, label, at) -> None:
        color = self._c("ACCENT")
        p.setPen(QPen(color, 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        ang = math.atan2(y2 - y1, x2 - x1)
        head = 22
        bx, by = x2 - math.cos(ang) * head * 0.8, y2 - math.sin(ang) * head * 0.8
        p.drawLine(QPointF(x1, y1), QPointF(bx, by))
        tri = QPolygonF([QPointF(x2, y2),
                         QPointF(x2 - head * math.cos(ang - 0.45), y2 - head * math.sin(ang - 0.45)),
                         QPointF(x2 - head * math.cos(ang + 0.45), y2 - head * math.sin(ang + 0.45))])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawPolygon(tri)
        if label:
            self._chip(p, x1 + (x2 - x1) * at, y1 + (y2 - y1) * at - 32 if abs(y2 - y1) < 40 else y1 + (y2 - y1) * at,
                       label)
