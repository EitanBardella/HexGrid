"""Lienzo para dibujar una firma con el mouse."""
from __future__ import annotations

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

INK_BLACK = "#111827"
INK_BLUE = "#1d4ed8"


def qimage_to_png(image: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, "PNG")
    return bytes(buf.data())


class SignaturePad(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(130)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._strokes: list[dict] = []
        self._color = QColor(INK_BLACK)
        self._width = 3.0

    # ---- configuración ----
    def set_color(self, color: str) -> None:
        self._color = QColor(color)

    def set_pen_width(self, width: float) -> None:
        self._width = float(width)

    def is_empty(self) -> bool:
        return not self._strokes

    def clear(self) -> None:
        self._strokes.clear()
        self.update()
        self.changed.emit()

    # ---- entrada ----
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._strokes.append({"color": QColor(self._color), "width": self._width, "pts": [event.position()]})
            self.update()

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton and self._strokes:
            self._strokes[-1]["pts"].append(event.position())
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._strokes:
            self.changed.emit()

    # ---- dibujo ----
    @staticmethod
    def _draw_stroke(p: QPainter, stroke: dict) -> None:
        pts: list[QPointF] = stroke["pts"]
        pen = QPen(stroke["color"], stroke["width"], Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        if len(pts) == 1:
            p.drawPoint(pts[0])
            return
        path = QPainterPath(pts[0])
        for a, b in zip(pts[1:], pts[2:]):  # curva suave por puntos medios
            path.quadTo(a, (a + b) / 2)
        path.lineTo(pts[-1])
        p.drawPath(path)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("#cbd5e1"), 1))
        p.setBrush(QColor("#f8fafc"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        y = self.height() * 0.72  # línea de base
        p.setPen(QPen(QColor("#e2e8f0"), 1, Qt.PenStyle.DashLine))
        p.drawLine(16, int(y), self.width() - 16, int(y))
        if not self._strokes:
            p.setPen(QColor("#94a3b8"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Firmá acá con el mouse")
        for s in self._strokes:
            self._draw_stroke(p, s)

    # ---- salida ----
    def to_image(self, scale: int = 3) -> QImage | None:
        """Trazos sobre fondo transparente, recortados al bounding box del dibujo."""
        if not self._strokes:
            return None
        xs = [pt.x() for s in self._strokes for pt in s["pts"]]
        ys = [pt.y() for s in self._strokes for pt in s["pts"]]
        pad = max(s["width"] for s in self._strokes) / 2 + 2
        box = QRectF(min(xs) - pad, min(ys) - pad, max(xs) - min(xs) + 2 * pad, max(ys) - min(ys) + 2 * pad)
        img = QImage(int(box.width() * scale) + 1, int(box.height() * scale) + 1, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(scale, scale)
        p.translate(-box.topLeft())
        for s in self._strokes:
            self._draw_stroke(p, s)
        p.end()
        return img
