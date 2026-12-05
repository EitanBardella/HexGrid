"""Visor simple de una imagen ajustada al espacio disponible."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget
from ui import palette


class ImageViewer(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._pixmap: QPixmap | None = None
        self._message = ""

    def set_image(self, image: QImage | None, message: str = "") -> None:
        self._pixmap = None if image is None else QPixmap.fromImage(image)
        self._message = message
        self.update()

    def has_image(self) -> bool:
        return self._pixmap is not None

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(self.rect(), palette.color("BG_VIEWER"))
        if self._pixmap is None:
            if self._message:
                p.setPen(palette.color("TEXT_MUTED"))
                p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._message)
            return
        area = QRectF(self.rect()).adjusted(8, 8, -8, -8)
        s = min(area.width() / self._pixmap.width(), area.height() / self._pixmap.height())
        w, h = self._pixmap.width() * s, self._pixmap.height() * s
        target = QRectF(area.left() + (area.width() - w) / 2, area.top() + (area.height() - h) / 2, w, h)
        p.drawPixmap(target, self._pixmap, QRectF(self._pixmap.rect()))
