"""Grilla de miniaturas reordenables (arrastrar para cambiar el orden)."""
from __future__ import annotations

import itertools

from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListView,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
)

from core.pdf_engine import PdfInfo, format_size
from ui.widgets.drop_zone import pdf_paths_from_mime
from ui import palette

DATA_ROLE = Qt.ItemDataRole.UserRole
CARD_W, CARD_H = 188, 268
THUMB_W, THUMB_H = 156, 176


class FileCardDelegate(QStyledItemDelegate):
    """Dibuja cada archivo como una tarjeta: número de orden, miniatura, nombre y datos."""

    def sizeHint(self, option, index) -> QSize:
        return QSize(CARD_W, CARD_H)

    def paint(self, painter: QPainter, option, index) -> None:
        data = index.data(DATA_ROLE) or {}
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        card = QRectF(option.rect).adjusted(6, 6, -6, -6)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        border = palette.color("ACCENT") if selected else palette.color("ACCENT_HOVER" if hovered else "BORDER")
        painter.setBrush(palette.color("BG_CARD"))
        painter.setPen(QPen(border, 2 if selected else 1))
        painter.drawRoundedRect(card, 8, 8)

        # Miniatura (o placeholder mientras carga)
        thumb_area = QRect(int(card.left()) + 16, int(card.top()) + 14, THUMB_W, THUMB_H)
        pm: QPixmap | None = data.get("pixmap")
        if pm is not None:
            w = int(pm.width() / pm.devicePixelRatio())
            h = int(pm.height() / pm.devicePixelRatio())
            x = thumb_area.left() + (thumb_area.width() - w) // 2
            y = thumb_area.top() + (thumb_area.height() - h) // 2
            painter.setPen(QPen(palette.color("BORDER"), 1))
            painter.setBrush(QColor("#ffffff"))
            painter.drawRect(x, y, w, h)
            painter.drawPixmap(x, y, pm)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(palette.color("BG_MAIN"))
            painter.drawRoundedRect(thumb_area, 6, 6)
            painter.setPen(palette.color("TEXT_MUTED"))
            painter.drawText(thumb_area, Qt.AlignmentFlag.AlignCenter, "Cargando…")

        # Insignia con el número de orden
        badge = QRectF(card.left() + 8, card.top() + 8, 24, 24)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(palette.color("ACCENT"))
        painter.drawEllipse(badge)
        painter.setPen(palette.color("ACCENT_TEXT"))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(index.row() + 1))

        # Texto
        fm: QFontMetrics = option.fontMetrics
        text_w = int(card.width()) - 24
        name = fm.elidedText(data.get("name", ""), Qt.TextElideMode.ElideMiddle, text_w)
        painter.setPen(palette.color("TEXT_PRIMARY"))
        painter.drawText(
            QRect(int(card.left()) + 12, int(card.top()) + THUMB_H + 24, text_w, 20),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            name,
        )
        info: PdfInfo | None = data.get("info")
        if info:
            pages = f"{info.pages} pág." if info.pages == 1 else f"{info.pages} págs."
            meta = f"{pages} · {format_size(info.size_bytes)}"
            painter.setPen(palette.color("TEXT_MUTED"))
            painter.drawText(
                QRect(int(card.left()) + 12, int(card.top()) + THUMB_H + 46, text_w, 20),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                meta,
            )
        painter.restore()


class PageGrid(QListWidget):
    """Lista de archivos en grilla. Reordenable con drag & drop interno; acepta PDFs externos."""

    files_dropped = Signal(list)  # list[str] — PDFs soltados desde el explorador

    _ids = itertools.count(1)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("fileGrid")
        self.setViewMode(QListView.ViewMode.ListMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setItemDelegate(FileCardDelegate(self))

    # ---- modelo ----
    def add_placeholder(self, path: str) -> int:
        item_id = next(self._ids)
        item = QListWidgetItem()
        item.setSizeHint(QSize(CARD_W, CARD_H))
        item.setData(DATA_ROLE, {"id": item_id, "path": path, "name": path.replace("\\", "/").rsplit("/", 1)[-1]})
        self.addItem(item)
        return item_id

    def _find(self, item_id: int) -> QListWidgetItem | None:
        for i in range(self.count()):
            it = self.item(i)
            if (it.data(DATA_ROLE) or {}).get("id") == item_id:
                return it
        return None

    def set_loaded(self, item_id: int, info: PdfInfo, image: QImage) -> None:
        item = self._find(item_id)
        if item is None:
            return  # el usuario lo quitó mientras cargaba
        pm = QPixmap.fromImage(image).scaled(
            THUMB_W, THUMB_H, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        data = dict(item.data(DATA_ROLE))
        data.update(info=info, pixmap=pm)
        item.setData(DATA_ROLE, data)
        self.viewport().update()

    def remove_by_id(self, item_id: int) -> None:
        item = self._find(item_id)
        if item is not None:
            self.takeItem(self.row(item))

    def remove_selected(self) -> None:
        for item in self.selectedItems():
            self.takeItem(self.row(item))

    def loaded_infos(self) -> list[PdfInfo]:
        """Infos de los archivos ya cargados, en el orden visible."""
        out = []
        for i in range(self.count()):
            info = (self.item(i).data(DATA_ROLE) or {}).get("info")
            if info:
                out.append(info)
        return out

    def pending_count(self) -> int:
        return sum(1 for i in range(self.count()) if "info" not in (self.item(i).data(DATA_ROLE) or {}))

    # ---- eventos ----
    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.remove_selected()
        else:
            super().keyPressEvent(event)

    def dragEnterEvent(self, event) -> None:
        if pdf_paths_from_mime(event.mimeData()):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if pdf_paths_from_mime(event.mimeData()):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        paths = pdf_paths_from_mime(event.mimeData())
        if paths and event.source() is not self:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)
        else:
            super().dropEvent(event)


# ---------------------------------------------------------------------------
# Grilla de páginas de un único PDF (selección por clic / Ctrl / Shift)
# ---------------------------------------------------------------------------
PAGE_CARD_W, PAGE_CARD_H = 132, 178
PAGE_THUMB_W, PAGE_THUMB_H = 108, 138


class PageCardDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index) -> QSize:
        return QSize(PAGE_CARD_W, PAGE_CARD_H)

    def paint(self, painter: QPainter, option, index) -> None:
        data = index.data(DATA_ROLE) or {}
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(option.rect).adjusted(5, 5, -5, -5)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.setBrush(palette.color("ACCENT_SOFT_BG") if selected else palette.color("BG_CARD"))
        border = palette.color("ACCENT") if selected else palette.color("ACCENT_HOVER" if hovered else "BORDER")
        painter.setPen(QPen(border, 2 if selected else 1))
        painter.drawRoundedRect(card, 8, 8)

        area = QRect(int(card.left()) + 9, int(card.top()) + 9, PAGE_THUMB_W, PAGE_THUMB_H)
        pm: QPixmap | None = data.get("pixmap")
        if pm is not None:
            w = int(pm.width() / pm.devicePixelRatio())
            h = int(pm.height() / pm.devicePixelRatio())
            x = area.left() + (area.width() - w) // 2
            y = area.top() + (area.height() - h) // 2
            painter.setBrush(QColor("#ffffff"))
            painter.setPen(QPen(palette.color("BORDER"), 1))
            painter.drawRect(x, y, w, h)
            painter.drawPixmap(x, y, pm)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(palette.color("BG_MAIN"))
            painter.drawRoundedRect(area, 4, 4)

        painter.setPen(palette.color("TEXT_PRIMARY") if selected else palette.color("TEXT_MUTED"))
        painter.drawText(
            QRect(int(card.left()), int(card.bottom()) - 26, int(card.width()), 22),
            Qt.AlignmentFlag.AlignCenter,
            str(data.get("n", index.row() + 1)),
        )
        painter.restore()


class PageSelectGrid(QListWidget):
    """Miniaturas de todas las páginas de un PDF; la selección es la de la lista (Ctrl/Shift)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("fileGrid")
        self.setViewMode(QListView.ViewMode.ListMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setItemDelegate(PageCardDelegate(self))

    def set_page_count(self, count: int) -> None:
        self.clear()
        for n in range(1, count + 1):
            item = QListWidgetItem()
            item.setSizeHint(QSize(PAGE_CARD_W, PAGE_CARD_H))
            item.setData(DATA_ROLE, {"n": n})
            self.addItem(item)

    def set_thumbnail(self, index: int, image: QImage) -> None:
        item = self.item(index)
        if item is None:
            return
        pm = QPixmap.fromImage(image).scaled(
            PAGE_THUMB_W, PAGE_THUMB_H, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        data = dict(item.data(DATA_ROLE))
        data["pixmap"] = pm
        item.setData(DATA_ROLE, data)

    def selected_pages(self) -> list[int]:
        """Páginas seleccionadas (base 1), ordenadas."""
        return sorted(self.row(i) + 1 for i in self.selectedItems())

    def select_pages(self, pages: list[int]) -> None:
        """Selecciona por programa sin disparar itemSelectionChanged."""
        self.blockSignals(True)
        try:
            self.clearSelection()
            for p in pages:
                item = self.item(p - 1)
                if item is not None:
                    item.setSelected(True)
        finally:
            self.blockSignals(False)
        self.viewport().update()
