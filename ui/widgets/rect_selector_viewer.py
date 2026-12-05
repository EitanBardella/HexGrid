"""Visor de página con rectángulos editables (8 manejadores + mover), en coordenadas normalizadas.

Las coordenadas son fracciones (0..1) de la página *tal como se ve* (origen arriba-izquierda), igual que
en la herramienta Firmar, por lo que son independientes de la resolución y de la rotación de la página.
Dos modos: caja única (Recortar, con el exterior oscurecido) y múltiples cajas (Censurar).
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget
from ui import palette

Rect4 = tuple[float, float, float, float]

HANDLE = 10  # lado de cada manejador (px)
GRAB = 8  # tolerancia de captura (px)
MIN_SIZE = 0.01  # lado mínimo de una caja (fracción de la página)
DRAG_THRESHOLD = 4  # px antes de empezar a dibujar una caja nueva

HANDLES = ("tl", "t", "tr", "l", "r", "bl", "b", "br")
CURSORS = {
    "tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
    "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
    "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
    "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
}


class RectSelectorViewer(QWidget):
    rects_changed = Signal()  # cambió alguna caja (mientras se arrastra y al soltar)
    selection_changed = Signal(int)  # índice de la caja seleccionada (-1 = ninguna)

    def __init__(self, multi: bool = False, color: str | None = None, dim_outside: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.multi = multi
        self._custom_color = QColor(color) if color else None  # None = acento del tema activo
        self._dim = dim_outside
        self.setMouseTracking(True)
        self.setMinimumSize(320, 300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._page: QPixmap | None = None
        self._rects: list[list[float]] = []
        self._sel = -1
        self._drag: dict | None = None

    # ------------------------------------------------------------------ API
    def set_page(self, image: QImage) -> None:
        self._page = QPixmap.fromImage(image)
        self.update()

    def clear_page(self) -> None:
        self._page = None
        self._rects.clear()
        self._sel = -1
        self._drag = None
        self.update()

    def has_page(self) -> bool:
        return self._page is not None

    def rects(self) -> list[Rect4]:
        return [tuple(r) for r in self._rects]  # type: ignore[misc]

    def set_rects(self, rects: list[Rect4], emit: bool = False) -> None:
        self._rects = [list(r) for r in rects]
        self._set_selected(0 if (not self.multi and self._rects) else -1)  # caja única: siempre editable
        self.update()
        if emit:
            self.rects_changed.emit()

    def box(self) -> Rect4 | None:
        """Modo caja única: la caja actual (o None). (No se llama rect() para no pisar QWidget.rect().)"""
        return tuple(self._rects[0]) if self._rects else None  # type: ignore[return-value]

    def set_box(self, rect: Rect4 | None, emit: bool = True) -> None:
        self.set_rects([rect] if rect else [], emit=emit)

    def selected(self) -> int:
        return self._sel

    def select(self, index: int) -> None:
        self._set_selected(index if 0 <= index < len(self._rects) else -1)
        self.update()

    def delete_selected(self) -> bool:
        if 0 <= self._sel < len(self._rects):
            del self._rects[self._sel]
            self._set_selected(-1)
            self.update()
            self.rects_changed.emit()
            return True
        return False

    def clear_rects(self) -> None:
        if self._rects:
            self._rects.clear()
            self._set_selected(-1)
            self.update()
            self.rects_changed.emit()

    # ------------------------------------------------------------ geometría
    def page_rect(self) -> QRectF:
        if self._page is None:
            return QRectF()
        area = QRectF(self.rect()).adjusted(10, 10, -10, -10)
        s = min(area.width() / self._page.width(), area.height() / self._page.height())
        w, h = self._page.width() * s, self._page.height() * s
        return QRectF(area.left() + (area.width() - w) / 2, area.top() + (area.height() - h) / 2, w, h)

    def _to_widget(self, r: list[float]) -> QRectF:
        pr = self.page_rect()
        return QRectF(pr.left() + r[0] * pr.width(), pr.top() + r[1] * pr.height(),
                      (r[2] - r[0]) * pr.width(), (r[3] - r[1]) * pr.height())

    def _to_norm(self, pos: QPointF, clamp: bool = True) -> tuple[float, float]:
        pr = self.page_rect()
        x, y = (pos.x() - pr.left()) / pr.width(), (pos.y() - pr.top()) / pr.height()
        return (min(1.0, max(0.0, x)), min(1.0, max(0.0, y))) if clamp else (x, y)

    @staticmethod
    def _handle_points(rect: QRectF) -> dict[str, QPointF]:
        c = rect.center()
        return {"tl": rect.topLeft(), "t": QPointF(c.x(), rect.top()), "tr": rect.topRight(),
                "l": QPointF(rect.left(), c.y()), "r": QPointF(rect.right(), c.y()),
                "bl": rect.bottomLeft(), "b": QPointF(c.x(), rect.bottom()), "br": rect.bottomRight()}

    def _set_selected(self, index: int) -> None:
        if index != self._sel:
            self._sel = index
            self.selection_changed.emit(index)

    def _handle_at(self, pos: QPointF) -> str | None:
        if not (0 <= self._sel < len(self._rects)):
            return None
        for name, pt in self._handle_points(self._to_widget(self._rects[self._sel])).items():
            if abs(pos.x() - pt.x()) <= GRAB and abs(pos.y() - pt.y()) <= GRAB:
                return name
        return None

    def _rect_at(self, pos: QPointF) -> int:
        for i in range(len(self._rects) - 1, -1, -1):  # la de arriba primero
            if self._to_widget(self._rects[i]).adjusted(-3, -3, 3, 3).contains(pos):
                return i
        return -1

    # ---------------------------------------------------------------- mouse
    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._page is None:
            return
        self.setFocus()
        pos = event.position()
        handle = self._handle_at(pos)
        if handle:
            self._drag = {"kind": "resize", "handle": handle, "idx": self._sel, "orig": list(self._rects[self._sel])}
            return
        idx = self._rect_at(pos)
        if idx >= 0:
            self._set_selected(idx)
            nx, ny = self._to_norm(pos)
            self._drag = {"kind": "move", "idx": idx, "orig": list(self._rects[idx]), "start": (nx, ny)}
            self.update()
            return
        # zona vacía: empieza una caja nueva (en modo caja única reemplaza a la anterior)
        self._drag = {"kind": "new", "press": pos, "start": self._to_norm(pos), "idx": -1}

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        d = self._drag
        if d is None:
            handle = self._handle_at(pos)
            if handle:
                self.setCursor(CURSORS[handle])
            elif self._rect_at(pos) >= 0:
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            elif self._page is not None and self.page_rect().contains(pos):
                self.setCursor(Qt.CursorShape.CrossCursor)
            else:
                self.unsetCursor()
            return
        nx, ny = self._to_norm(pos)
        if d["kind"] == "new":
            if d["idx"] < 0:
                if (pos - d["press"]).manhattanLength() < DRAG_THRESHOLD:
                    return
                if not self.multi:
                    self._rects.clear()
                self._rects.append([*d["start"], *d["start"]])
                d["idx"] = len(self._rects) - 1
                self._set_selected(d["idx"])
            sx, sy = d["start"]
            self._rects[d["idx"]] = [min(sx, nx), min(sy, ny), max(sx, nx), max(sy, ny)]
        elif d["kind"] == "move":
            ox0, oy0, ox1, oy1 = d["orig"]
            dx, dy = nx - d["start"][0], ny - d["start"][1]
            dx = min(max(dx, -ox0), 1.0 - ox1)
            dy = min(max(dy, -oy0), 1.0 - oy1)
            self._rects[d["idx"]] = [ox0 + dx, oy0 + dy, ox1 + dx, oy1 + dy]
        else:  # resize
            r = list(d["orig"])
            h = d["handle"]
            if "l" in h:
                r[0] = min(nx, r[2] - MIN_SIZE)
            if "r" in h:
                r[2] = max(nx, r[0] + MIN_SIZE)
            if "t" in h:
                r[1] = min(ny, r[3] - MIN_SIZE)
            if "b" in h:
                r[3] = max(ny, r[1] + MIN_SIZE)
            self._rects[d["idx"]] = r
        self.update()
        self.rects_changed.emit()

    def mouseReleaseEvent(self, event) -> None:
        d, self._drag = self._drag, None
        if d is None:
            return
        if d["kind"] == "new" and d["idx"] >= 0:
            x0, y0, x1, y1 = self._rects[d["idx"]]
            if x1 - x0 < MIN_SIZE or y1 - y0 < MIN_SIZE:  # un clic o un arrastre diminuto no crea nada
                del self._rects[d["idx"]]
                self._set_selected(-1)
        elif d["kind"] == "new" and not self.multi:
            pass
        elif d["kind"] == "new" and self.multi:
            self._set_selected(-1)  # clic en zona vacía: deselecciona
        self.update()
        self.rects_changed.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.delete_selected():
            return
        super().keyPressEvent(event)

    # --------------------------------------------------------------- dibujo
    @property
    def _color(self) -> QColor:
        return self._custom_color if self._custom_color is not None else palette.color("ACCENT")

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(self.rect(), palette.color("BG_VIEWER"))
        if self._page is None:
            return
        pr = self.page_rect()
        p.fillRect(pr, QColor("#ffffff"))
        p.drawPixmap(pr, self._page, QRectF(self._page.rect()))
        p.setPen(QPen(palette.color("BORDER"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(pr)

        if self._dim and self._rects:  # oscurece lo que quedará fuera del recorte
            inner = self._to_widget(self._rects[0])
            path = QPainterPath()
            path.addRect(pr)
            hole = QPainterPath()
            hole.addRect(inner)
            p.fillPath(path.subtracted(hole), QColor(0, 0, 0, 150))

        for i, r in enumerate(self._rects):
            wr = self._to_widget(r)
            selected = i == self._sel
            if self.multi:
                p.setBrush(QColor(self._color.red(), self._color.green(), self._color.blue(), 105 if selected else 80))
                p.setPen(QPen(self._color, 2 if selected else 1.2))
                p.drawRect(wr)
                tag = QRectF(wr.left(), wr.top() - 14, 18, 14) if wr.top() - 14 > pr.top() else QRectF(wr.left(), wr.top(), 18, 14)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(self._color)
                p.drawRect(tag)
                p.setPen(QColor("#ffffff"))
                p.drawText(tag, Qt.AlignmentFlag.AlignCenter, str(i + 1))
            else:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(self._color, 1.6, Qt.PenStyle.DashLine))
                p.drawRect(wr)
            if selected or not self.multi:
                p.setPen(QPen(QColor("#ffffff"), 1))
                p.setBrush(self._color)
                for pt in self._handle_points(wr).values():
                    p.drawRect(QRectF(pt.x() - HANDLE / 2, pt.y() - HANDLE / 2, HANDLE, HANDLE))
