"""Visor de una página renderizada (vista previa de solo lectura): ajustada al panel o con zoom y desplazamiento."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QScrollArea, QSizePolicy, QWidget

from ui import palette

PX_PER_PT = 96 / 72  # 100 % = tamaño real de la hoja en pantalla (96 ppp)
MARGIN = 12


class PagePreview(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(240, 300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._pixmap: QPixmap | None = None
        self._page_pts: tuple[float, float] | None = None
        self._message = ""
        self._zoom: float | None = None  # None = ajustar al panel; 1.0 = 100 %
        self._scroll: QScrollArea | None = None
        self._drag: tuple[int, int, int, int] | None = None

    def attach_scroll(self, scroll: QScrollArea) -> None:
        self._scroll = scroll

    def sizeHint(self) -> QSize:
        return QSize(420, 560)

    # ---- API ----
    def set_image(self, image: QImage | None, page_pts: tuple[float, float] | None = None) -> None:
        self._pixmap = None if image is None or image.isNull() else QPixmap.fromImage(image)
        self._page_pts = page_pts if self._pixmap is not None else None
        if self._pixmap is not None:
            self._message = ""
        self._apply_zoom_size()
        self.update()

    def set_message(self, text: str, keep_image: bool = False) -> None:
        self._message = text
        if not keep_image:
            self._pixmap = None
            self._page_pts = None
            self._apply_zoom_size()
        self.update()

    def set_zoom(self, zoom: float | None) -> None:
        self._zoom = zoom
        self._apply_zoom_size()
        self.setCursor(Qt.CursorShape.OpenHandCursor if zoom else Qt.CursorShape.ArrowCursor)
        self.update()

    def zoom(self) -> float | None:
        return self._zoom

    def _target_size(self) -> tuple[float, float] | None:
        if self._zoom and self._page_pts:
            return self._page_pts[0] * PX_PER_PT * self._zoom, self._page_pts[1] * PX_PER_PT * self._zoom
        return None

    def _apply_zoom_size(self) -> None:
        t = self._target_size()
        if t is None:
            self.setMinimumSize(240, 300)
        else:  # el contenedor con scroll muestra barras cuando la hoja es más grande que el panel
            self.setMinimumSize(int(t[0]) + 2 * MARGIN, int(t[1]) + 2 * MARGIN)

    # ---- arrastrar para desplazar ----
    def mousePressEvent(self, event) -> None:
        if self._zoom and self._scroll is not None and event.button() == Qt.MouseButton.LeftButton:
            hb, vb = self._scroll.horizontalScrollBar(), self._scroll.verticalScrollBar()
            self._drag = (int(event.globalPosition().x()), int(event.globalPosition().y()), hb.value(), vb.value())
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:
        if self._drag and self._scroll is not None:
            gx, gy, h0, v0 = self._drag
            self._scroll.horizontalScrollBar().setValue(h0 - (int(event.globalPosition().x()) - gx))
            self._scroll.verticalScrollBar().setValue(v0 - (int(event.globalPosition().y()) - gy))

    def mouseReleaseEvent(self, _event) -> None:
        if self._drag:
            self._drag = None
            self.setCursor(Qt.CursorShape.OpenHandCursor if self._zoom else Qt.CursorShape.ArrowCursor)

    # ---- dibujo ----
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(MARGIN, MARGIN, -MARGIN, -MARGIN)
        if self._pixmap is not None:
            t = self._target_size()
            if t is not None:
                w, h = t
            else:
                s = min(area.width() / self._pixmap.width(), area.height() / self._pixmap.height())
                w, h = self._pixmap.width() * s, self._pixmap.height() * s
            r = QRectF(area.left() + (area.width() - w) / 2, area.top() + (area.height() - h) / 2, w, h)
            for i, alpha in enumerate((14, 10, 6)):  # sombra suave
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(0, 0, 0, alpha))
                p.drawRoundedRect(r.adjusted(-i - 1, -i, i + 1, i + 3), 3, 3)
            p.drawPixmap(r, self._pixmap, QRectF(self._pixmap.rect()))
            p.setPen(QPen(palette.color("BORDER"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(r)
        if self._message:
            vis = self.visibleRegion().boundingRect()
            if self._pixmap is not None:  # aviso sobre la última vista válida
                p.fillRect(vis, palette.color("BG_CARD", 215))
            p.setPen(palette.color("TEXT_MUTED"))
            p.drawText(QRectF(vis).adjusted(24, 24, -24, -24),
                       Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._message)
