"""Grilla de páginas para organizar: reordenar arrastrando, rotar y eliminar con botones al pasar el mouse."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListView,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
)

from ui import icons
from ui import palette

DATA_ROLE = Qt.ItemDataRole.UserRole
CARD_W, CARD_H = 150, 196
THUMB_W, THUMB_H = 120, 148
BTN = 26  # lado de cada botón de acción

ACTIONS = ("rotate-left", "rotate-right", "close")


def card_rect(item_rect: QRect) -> QRectF:
    return QRectF(item_rect).adjusted(5, 5, -5, -5)


def button_rects(card: QRectF) -> dict[str, QRectF]:
    """Tres botones centrados sobre la parte superior de la tarjeta."""
    gap = 6
    total = len(ACTIONS) * BTN + (len(ACTIONS) - 1) * gap
    x = card.center().x() - total / 2
    y = card.top() + 8
    return {name: QRectF(x + i * (BTN + gap), y, BTN, BTN) for i, name in enumerate(ACTIONS)}


class OrganizeDelegate(QStyledItemDelegate):
    def __init__(self, view: "OrganizeGrid") -> None:
        super().__init__(view)
        self._view = view

    def sizeHint(self, option, index) -> QSize:
        return QSize(CARD_W, CARD_H)

    def paint(self, painter: QPainter, option, index) -> None:
        data = index.data(DATA_ROLE) or {}
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        card = card_rect(option.rect)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.setBrush(palette.color("ACCENT_SOFT_BG") if selected else palette.color("BG_CARD"))
        painter.setPen(QPen(palette.color("ACCENT") if selected else palette.color("ACCENT_HOVER" if hovered else "BORDER"),
                            2 if selected else 1))
        painter.drawRoundedRect(card, 8, 8)

        area = QRectF(card.left() + (card.width() - THUMB_W) / 2, card.top() + 10, THUMB_W, THUMB_H)
        pm: QPixmap | None = data.get("pixmap")
        rot = data.get("rot", 0) % 360
        if pm is not None:
            w, h = pm.width() / pm.devicePixelRatio(), pm.height() / pm.devicePixelRatio()
            s = 1.0 if rot % 180 == 0 else min(area.width() / h, area.height() / w, 1.0)
            painter.save()
            painter.translate(area.center())
            painter.rotate(rot)
            painter.scale(s, s)
            painter.setBrush(QColor("#ffffff"))
            painter.setPen(QPen(palette.color("BORDER"), 1 / s))
            painter.drawRect(QRectF(-w / 2, -h / 2, w, h))
            painter.drawPixmap(QPointF(-w / 2, -h / 2), pm)
            painter.restore()
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(palette.color("BG_MAIN"))
            painter.drawRoundedRect(area, 4, 4)

        label = f"{index.row() + 1}"
        if rot:
            label += f"  ·  {rot}°"
        painter.setPen(palette.color("TEXT_PRIMARY") if selected else palette.color("TEXT_MUTED"))
        painter.drawText(QRectF(card.left(), card.bottom() - 28, card.width(), 24), Qt.AlignmentFlag.AlignCenter, label)

        if hovered:  # barra de acciones rápida
            hot = self._view.hot_button
            for name, r in button_rects(card).items():
                is_hot = hot == (index.row(), name)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#f43f5e") if (name == "close" and is_hot) else palette.color("ACCENT") if is_hot else QColor(15, 23, 42, 215))
                painter.drawRoundedRect(r, 6, 6)
                painter.drawPixmap(r.adjusted(5, 5, -5, -5).toRect(), icons.pixmap(name, "!#ffffff", 16))
        painter.restore()


class OrganizeGrid(QListWidget):
    changed = Signal()  # orden, rotación o cantidad de páginas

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
        self.hot_button: tuple[int, str] | None = None
        self._pages: list[dict] = []  # estado original, para «Restablecer»
        self.setItemDelegate(OrganizeDelegate(self))
        self.model().rowsMoved.connect(lambda *_: self.changed.emit())

    # ---- carga ----
    def set_page_count(self, count: int) -> None:
        self._pages = [{"orig": i, "rot": 0} for i in range(count)]
        self._rebuild()

    def set_thumbnail(self, orig_index: int, image: QImage) -> None:
        pm = QPixmap.fromImage(image).scaled(
            THUMB_W, THUMB_H, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        if 0 <= orig_index < len(self._pages):
            self._pages[orig_index]["pixmap"] = pm
        for i in range(self.count()):
            d = self.item(i).data(DATA_ROLE)
            if d["orig"] == orig_index:
                d["pixmap"] = pm
                self.item(i).setData(DATA_ROLE, d)
        self.viewport().update()

    def _rebuild(self) -> None:
        self.clear()
        for p in self._pages:
            item = QListWidgetItem()
            item.setSizeHint(QSize(CARD_W, CARD_H))
            item.setData(DATA_ROLE, {"orig": p["orig"], "rot": 0, "pixmap": p.get("pixmap")})
            self.addItem(item)
        self.changed.emit()

    def restore(self) -> None:
        """Vuelve al orden original, sin rotaciones y con todas las páginas."""
        self._rebuild()

    # ---- operaciones ----
    def ops(self) -> list[tuple[int, int]]:
        """[(índice original, rotación)] en el orden actual."""
        out = []
        for i in range(self.count()):
            d = self.item(i).data(DATA_ROLE)
            out.append((d["orig"], d["rot"] % 360))
        return out

    def rotate_row(self, row: int, degrees: int) -> None:
        item = self.item(row)
        if item is None:
            return
        d = dict(item.data(DATA_ROLE))
        d["rot"] = (d["rot"] + degrees) % 360
        item.setData(DATA_ROLE, d)
        self.viewport().update()
        self.changed.emit()

    def delete_row(self, row: int) -> None:
        if self.takeItem(row) is not None:
            self.changed.emit()

    def delete_originals(self, originals: set[int]) -> int:
        """Elimina las páginas cuyo índice original (base 0) esté en `originals`. Devuelve cuántas quitó."""
        rows = [i for i in range(self.count()) if self.item(i).data(DATA_ROLE)["orig"] in originals]
        for row in reversed(rows):
            self.takeItem(row)
        if rows:
            self.changed.emit()
        return len(rows)

    def delete_selected(self) -> None:
        for item in self.selectedItems():
            self.takeItem(self.row(item))
        self.changed.emit()

    def move_row(self, row: int, new_row: int) -> None:
        item = self.takeItem(row)
        if item is not None:
            self.insertItem(max(0, min(new_row, self.count())), item)
            self.changed.emit()

    def stats(self) -> tuple[int, int, int]:
        """(total original, eliminadas, rotadas)."""
        ops = self.ops()
        return len(self._pages), len(self._pages) - len(ops), sum(1 for _, r in ops if r)

    def is_modified(self) -> bool:
        ops = self.ops()
        return len(ops) != len(self._pages) or any(o != i or r for i, (o, r) in enumerate(ops))

    # ---- mouse / teclado ----
    def _button_at(self, pos) -> tuple[int, str] | None:
        idx = self.indexAt(pos.toPoint())
        if not idx.isValid():
            return None
        card = card_rect(self.visualRect(idx))
        for name, r in button_rects(card).items():
            if r.contains(pos):
                return idx.row(), name
        return None

    def mouseMoveEvent(self, event) -> None:
        hot = self._button_at(event.position())
        if hot != self.hot_button:
            self.hot_button = hot
            self.viewport().update()
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if hot else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self.hot_button = None
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            hit = self._button_at(event.position())
            if hit:
                row, name = hit
                self.hot_button = None
                if name == "rotate-left":
                    self.rotate_row(row, -90)
                elif name == "rotate-right":
                    self.rotate_row(row, 90)
                else:
                    self.delete_row(row)
                event.accept()
                return
        super().mousePressEvent(event)

    def dropEvent(self, event) -> None:
        super().dropEvent(event)
        self.changed.emit()
        self.viewport().update()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_selected()
        else:
            super().keyPressEvent(event)
