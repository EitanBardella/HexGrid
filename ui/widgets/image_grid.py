"""Grilla reordenable de imágenes (miniatura, nombre y dimensiones)."""
from __future__ import annotations

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from ui.widgets.drop_zone import IMAGE_EXTENSIONS, pdf_paths_from_mime
from ui.widgets.page_grid import CARD_H, CARD_W, DATA_ROLE, THUMB_H, THUMB_W, PageGrid
from ui import palette


class ImageCardDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        from PySide6.QtCore import QSize

        return QSize(CARD_W, CARD_H)

    def paint(self, painter: QPainter, option, index) -> None:
        data = index.data(DATA_ROLE) or {}
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(option.rect).adjusted(6, 6, -6, -6)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.setBrush(palette.color("BG_CARD"))
        painter.setPen(QPen(palette.color("ACCENT") if selected else palette.color("ACCENT_HOVER" if hovered else "BORDER"),
                            2 if selected else 1))
        painter.drawRoundedRect(card, 8, 8)

        area = QRect(int(card.left()) + 16, int(card.top()) + 14, THUMB_W, THUMB_H)
        pm: QPixmap | None = data.get("pixmap")
        if pm is not None:
            w, h = int(pm.width() / pm.devicePixelRatio()), int(pm.height() / pm.devicePixelRatio())
            x, y = area.left() + (area.width() - w) // 2, area.top() + (area.height() - h) // 2
            painter.drawPixmap(x, y, pm)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(palette.color("BORDER"), 1))
            painter.drawRect(x, y, w, h)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(palette.color("BG_MAIN"))
            painter.drawRoundedRect(area, 6, 6)
            painter.setPen(palette.color("TEXT_MUTED"))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, "Cargando…")

        badge = QRectF(card.left() + 8, card.top() + 8, 24, 24)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(palette.color("ACCENT"))
        painter.drawEllipse(badge)
        painter.setPen(palette.color("ACCENT_TEXT"))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(index.row() + 1))

        text_w = int(card.width()) - 24
        name = option.fontMetrics.elidedText(data.get("name", ""), Qt.TextElideMode.ElideMiddle, text_w)
        painter.setPen(palette.color("TEXT_PRIMARY"))
        painter.drawText(QRect(int(card.left()) + 12, int(card.top()) + THUMB_H + 24, text_w, 20),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)
        size = data.get("info")
        if size:
            painter.setPen(palette.color("TEXT_MUTED"))
            painter.drawText(QRect(int(card.left()) + 12, int(card.top()) + THUMB_H + 46, text_w, 20),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             f"{size[0]} × {size[1]} px")
        painter.restore()


class ImageGrid(PageGrid):
    """PageGrid especializada en imágenes: el campo «info» guarda (ancho, alto)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setItemDelegate(ImageCardDelegate(self))

    def set_image(self, item_id: int, image: QImage, width: int, height: int) -> None:
        item = self._find(item_id)
        if item is None:
            return
        pm = QPixmap.fromImage(image).scaled(THUMB_W, THUMB_H, Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation)
        data = dict(item.data(DATA_ROLE))
        data.update(info=(width, height), pixmap=pm)
        item.setData(DATA_ROLE, data)
        self.viewport().update()

    def paths(self) -> list[str]:
        """Rutas en el orden visible."""
        return [(self.item(i).data(DATA_ROLE) or {}).get("path", "") for i in range(self.count())]

    # los drops externos son imágenes (no PDFs)
    def dragEnterEvent(self, event) -> None:
        if pdf_paths_from_mime(event.mimeData(), IMAGE_EXTENSIONS):
            event.acceptProposedAction()
        else:
            super(PageGrid, self).dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if pdf_paths_from_mime(event.mimeData(), IMAGE_EXTENSIONS):
            event.acceptProposedAction()
        else:
            super(PageGrid, self).dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        paths = pdf_paths_from_mime(event.mimeData(), IMAGE_EXTENSIONS)
        if paths and event.source() is not self:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)
        else:
            super(PageGrid, self).dropEvent(event)
