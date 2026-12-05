"""Visor de una página con la firma como overlay arrastrable y redimensionable."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget
from ui import palette

HANDLE = 12  # lado del manejador de escala (px)
MIN_W = 0.04  # ancho mínimo de la firma (fracción del ancho de página)


class PageViewer(QWidget):
    signature_changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(320, 300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._page: QPixmap | None = None
        self._sig: QPixmap | None = None
        self._ratio = 1.0  # alto/ancho de la imagen de la firma
        self._nx, self._ny, self._nw = 0.55, 0.78, 0.25  # posición/ancho normalizados (0..1)
        self._mode: str | None = None  # "move" | "resize"
        self._grab = QPointF()

    # ---- API ----
    def set_page(self, image: QImage) -> None:
        self._page = QPixmap.fromImage(image)
        self._clamp()
        self.update()

    def set_signature(self, image: QImage | None) -> None:
        if image is None or image.isNull():
            self._sig = None
        else:
            first = self._sig is None
            self._sig = QPixmap.fromImage(image)
            self._ratio = image.height() / image.width()
            if first:
                self._nx, self._ny, self._nw = 0.55, 0.78, 0.25
            self._clamp()
        self.update()
        self.signature_changed.emit()

    def clear(self) -> None:
        """Quita página y firma y restablece la posición inicial."""
        self._page = None
        self._sig = None
        self._nx, self._ny, self._nw = 0.55, 0.78, 0.25
        self._mode = None
        self.update()
        self.signature_changed.emit()

    def has_signature(self) -> bool:
        return self._sig is not None

    def signature_rect_norm(self) -> tuple[float, float, float, float] | None:
        """(x0, y0, x1, y1) en 0..1 relativo a la página visible, origen arriba-izquierda."""
        if self._sig is None or self._page is None:
            return None
        return (self._nx, self._ny, self._nx + self._nw, self._ny + self._nh())

    # ---- geometría ----
    def _page_aspect(self) -> float:
        return self._page.width() / self._page.height() if self._page else 1.0

    def _nh(self, nw: float | None = None) -> float:
        """Alto normalizado: conserva la proporción de la firma sobre la página real."""
        return (self._nw if nw is None else nw) * self._ratio * self._page_aspect()

    def page_rect(self) -> QRectF:
        if self._page is None:
            return QRectF()
        area = QRectF(self.rect()).adjusted(10, 10, -10, -10)
        s = min(area.width() / self._page.width(), area.height() / self._page.height())
        w, h = self._page.width() * s, self._page.height() * s
        return QRectF(area.left() + (area.width() - w) / 2, area.top() + (area.height() - h) / 2, w, h)

    def _sig_rect(self) -> QRectF:
        pr = self.page_rect()
        return QRectF(pr.left() + self._nx * pr.width(), pr.top() + self._ny * pr.height(),
                      self._nw * pr.width(), self._nh() * pr.height())

    def _handle_rect(self) -> QRectF:
        r = self._sig_rect()
        return QRectF(r.right() - HANDLE / 2, r.bottom() - HANDLE / 2, HANDLE, HANDLE)

    def _max_nw(self) -> float:
        per = self._ratio * self._page_aspect()  # alto normalizado por unidad de ancho
        return min(1.0 - self._nx, (1.0 - self._ny) / per) if per else 1.0

    def _clamp(self) -> None:
        if self._page is None:
            return
        per = self._ratio * self._page_aspect()
        self._nw = max(MIN_W, min(self._nw, 1.0, 1.0 / per if per else 1.0))
        self._nx = max(0.0, min(self._nx, 1.0 - self._nw))
        self._ny = max(0.0, min(self._ny, 1.0 - self._nh()))

    # ---- mouse ----
    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._sig is None:
            return
        pos = event.position()
        if self._handle_rect().adjusted(-4, -4, 4, 4).contains(pos):
            self._mode = "resize"
        elif self._sig_rect().contains(pos):
            self._mode = "move"
            self._grab = pos - self._sig_rect().topLeft()

    def mouseMoveEvent(self, event) -> None:
        pos, pr = event.position(), self.page_rect()
        if self._sig is None or pr.isEmpty():
            return
        if self._mode == "move":
            self._nx = (pos.x() - self._grab.x() - pr.left()) / pr.width()
            self._ny = (pos.y() - self._grab.y() - pr.top()) / pr.height()
            self._clamp()
        elif self._mode == "resize":
            r = self._sig_rect()
            nw = (pos.x() - r.left()) / pr.width()
            self._nw = max(MIN_W, min(nw, self._max_nw()))
        else:
            if self._handle_rect().adjusted(-4, -4, 4, 4).contains(pos):
                self.setCursor(Qt.CursorShape.SizeFDiagCursor)
            elif self._sig_rect().contains(pos):
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            else:
                self.unsetCursor()
            return
        self.update()
        self.signature_changed.emit()

    def mouseReleaseEvent(self, event) -> None:
        self._mode = None

    # ---- dibujo ----
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), palette.color("BG_VIEWER"))
        if self._page is None:
            return
        pr = self.page_rect()
        p.fillRect(pr, QColor("#ffffff"))
        p.drawPixmap(pr, self._page, QRectF(self._page.rect()))
        p.setPen(QPen(palette.color("BORDER"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(pr)
        if self._sig is not None:
            r = self._sig_rect()
            p.drawPixmap(r, self._sig, QRectF(self._sig.rect()))
            pen = QPen(palette.color("ACCENT"), 1.5, Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawRect(r)
            p.setPen(QPen(QColor("#ffffff"), 1))
            p.setBrush(palette.color("ACCENT"))
            p.drawRect(self._handle_rect())
