"""Visor de una página con anotaciones rápidas: texto libre, resaltados y marcas ✓ / ✗ (clic para colocar).

Trabaja con las mismas `Annot` de `core.forms` (posiciones en fracciones de la página visible), así que lo que se ve acá
es lo que se guarda. Herramientas: «move» (seleccionar, mover, doble clic para editar texto), «text», «highlight»,
«check» y «cross». Supr borra lo seleccionado y Ctrl + Z deshace.
"""
from __future__ import annotations

import dataclasses

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QKeyEvent, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QPlainTextEdit, QSizePolicy, QWidget

from core import forms
from core.forms import Annot
from ui import palette

TOOL_MOVE, TOOL_TEXT, TOOL_HIGHLIGHT, TOOL_CHECK, TOOL_CROSS = "move", "text", "highlight", "check", "cross"
DRAG_MIN = 0.004  # lado mínimo (fracción) de un resaltado para crearlo
UNDO_LIMIT = 60
FONT_FAMILY = "Arial"  # lo más parecido a la Helvetica estándar con la que se guarda el texto


class _TextBox(QPlainTextEdit):
    """Caja de texto sobre la página: Enter confirma, Mayús + Enter agrega una línea, Esc cancela."""

    committed = Signal()
    cancelled = Signal()

    def keyPressEvent(self, e: QKeyEvent) -> None:
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.committed.emit()
            return
        if e.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e) -> None:
        super().focusOutEvent(e)
        self.committed.emit()


class PageAnnotViewer(QWidget):
    annots_changed = Signal()  # se agregó, movió, editó o quitó algo
    selection_changed = Signal(int)  # índice (en `annots`) de lo seleccionado, -1 = nada

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(320, 300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.annots: list[Annot] = []
        self._page: QPixmap | None = None
        self._page_index = 0
        self._pt_w = self._pt_h = 1.0  # tamaño de la página visible en puntos
        self._tool = TOOL_MOVE
        self.text_size = 12.0
        self.text_color = forms.DEFAULT_TEXT_COLOR
        self.mark_color = forms.DEFAULT_MARK_COLOR
        self.highlight_color = forms.DEFAULT_HIGHLIGHT_COLOR
        self.mark_size = 18.0
        self._sel = -1
        self._drag: dict | None = None
        self._focus_rect: tuple[float, float, float, float] | None = None
        self._undo: list[list[Annot]] = []
        self._editor: _TextBox | None = None
        self._editing: int = -1  # índice del texto que se está reeditando (-1 = uno nuevo)
        self._edit_at: tuple[float, float] = (0.0, 0.0)
        self._update_cursor()

    # ------------------------------------------------------------------------------------------------ API
    def set_page(self, image: QImage, page_index: int, pt_w: float, pt_h: float) -> None:
        self._commit_editor()
        self._page = QPixmap.fromImage(image)
        self._page_index, self._pt_w, self._pt_h = page_index, max(pt_w, 1.0), max(pt_h, 1.0)
        self._select(-1)
        self.update()

    def clear(self) -> None:
        self._cancel_editor()
        self._page = None
        self.annots.clear()
        self._undo.clear()
        self._sel = -1
        self._focus_rect = None
        self.update()

    def has_page(self) -> bool:
        return self._page is not None

    def set_tool(self, tool: str) -> None:
        self._commit_editor()
        self._tool = tool
        self._update_cursor()

    def set_focus_rect(self, rect: tuple[float, float, float, float] | None) -> None:
        """Marca un campo del formulario (fracciones de la página actual) con un contorno de color."""
        self._focus_rect = rect
        self.update()

    def selected(self) -> int:
        return self._sel

    def delete_selected(self) -> bool:
        if 0 <= self._sel < len(self.annots):
            self._push_undo()
            del self.annots[self._sel]
            self._select(-1)
            self.annots_changed.emit()
            self.update()
            return True
        return False

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._cancel_editor()
        self.annots[:] = self._undo.pop()
        self._select(-1)
        self.annots_changed.emit()
        self.update()
        return True

    def can_undo(self) -> bool:
        return bool(self._undo)

    def apply_to_selected(self, size: float | None = None, color: str | None = None) -> None:
        """Cambia el tamaño y/o el color de lo seleccionado (el resaltado sólo toma el color)."""
        if not 0 <= self._sel < len(self.annots):
            return
        a = self.annots[self._sel]
        before = dataclasses.replace(a)
        if color is not None:
            a.color = color
        if size is not None and a.kind != forms.KIND_HIGHLIGHT:
            if a.kind == forms.KIND_TEXT:
                a.size = size
            else:  # marca: se agranda alrededor de su centro
                cx, cy = a.x + a.w / 2, a.y + a.h / 2
                a.size, a.w, a.h = size, size / self._pt_w, size / self._pt_h
                a.x, a.y = cx - a.w / 2, cy - a.h / 2
        if a != before:
            self._undo_snapshot_with(before)
            self.annots_changed.emit()
            self.update()

    def page_annots(self) -> list[int]:
        return [i for i, a in enumerate(self.annots) if a.page == self._page_index]

    # ------------------------------------------------------------------------------------------ geometría
    def page_rect(self) -> QRectF:
        if self._page is None:
            return QRectF()
        area = QRectF(self.rect()).adjusted(10, 10, -10, -10)
        s = min(area.width() / self._page.width(), area.height() / self._page.height())
        w, h = self._page.width() * s, self._page.height() * s
        return QRectF(area.left() + (area.width() - w) / 2, area.top() + (area.height() - h) / 2, w, h)

    def _scale(self) -> float:
        """Píxeles de pantalla por punto de la página."""
        pr = self.page_rect()
        return pr.height() / self._pt_h if pr.height() else 1.0

    def _to_norm(self, pos: QPointF, clamp: bool = True) -> tuple[float, float]:
        pr = self.page_rect()
        x, y = (pos.x() - pr.left()) / max(pr.width(), 1), (pos.y() - pr.top()) / max(pr.height(), 1)
        return (min(1.0, max(0.0, x)), min(1.0, max(0.0, y))) if clamp else (x, y)

    def _font(self, size_pt: float) -> QFont:
        f = QFont(FONT_FAMILY)
        f.setPixelSize(max(4, round(size_pt * self._scale())))
        return f

    def _bbox(self, a: Annot) -> QRectF:
        """Caja de pantalla de una anotación."""
        pr = self.page_rect()
        if a.kind == forms.KIND_TEXT:
            fm = QFontMetricsF(self._font(a.size))
            lines = a.text.split("\n") or [""]
            w = max((fm.horizontalAdvance(t) for t in lines), default=0.0)
            h = a.size * self._scale() * forms.LINE_HEIGHT * len(lines)
            return QRectF(pr.left() + a.x * pr.width(), pr.top() + a.y * pr.height(), max(w, 6.0), h)
        return QRectF(pr.left() + a.x * pr.width(), pr.top() + a.y * pr.height(), a.w * pr.width(), a.h * pr.height())

    def _hit(self, pos: QPointF) -> int:
        for i in reversed(self.page_annots()):  # lo de arriba primero
            if self._bbox(self.annots[i]).adjusted(-3, -3, 3, 3).contains(pos):
                return i
        return -1

    # ---------------------------------------------------------------------------------------- historial
    def _push_undo(self) -> None:
        self._undo.append([dataclasses.replace(a) for a in self.annots])
        del self._undo[:-UNDO_LIMIT]

    def _undo_snapshot_with(self, before: Annot) -> None:
        """Historial de un cambio de estilo: el estado anterior de la anotación seleccionada."""
        snap = [dataclasses.replace(a) for a in self.annots]
        snap[self._sel] = before
        self._undo.append(snap)
        del self._undo[:-UNDO_LIMIT]

    def _select(self, index: int) -> None:
        if index != self._sel:
            self._sel = index
            self.selection_changed.emit(index)
        self.update()

    def _update_cursor(self) -> None:
        self.setCursor(Qt.CursorShape.ArrowCursor if self._tool == TOOL_MOVE else Qt.CursorShape.CrossCursor)

    # ---------------------------------------------------------------------------------- caja de texto
    def _open_editor(self, norm: tuple[float, float], text: str = "", editing: int = -1) -> None:
        self._cancel_editor()
        pr = self.page_rect()
        self._edit_at, self._editing = norm, editing
        size = self.annots[editing].size if editing >= 0 else self.text_size
        color = self.annots[editing].color if editing >= 0 else self.text_color
        box = _TextBox(self)
        box.setFont(self._font(size))
        box.setStyleSheet(f"QPlainTextEdit {{ background: rgba(255,255,255,235); color: {color}; border: 1px solid "
                          f"{palette.color('ACCENT').name()}; padding: 0px; }}")
        box.setPlainText(text)
        box.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        px = max(10.0, size * self._scale())
        w = max(160.0, min(pr.right() - (pr.left() + norm[0] * pr.width()) - 4, 360.0))
        box.setGeometry(round(pr.left() + norm[0] * pr.width()), round(pr.top() + norm[1] * pr.height()),
                        round(w), round(px * forms.LINE_HEIGHT * 3 + 4))
        box.committed.connect(self._commit_editor)
        box.cancelled.connect(self._cancel_editor)
        box.show()
        box.setFocus()
        self._editor = box

    def _commit_editor(self) -> None:
        box = self._editor
        if box is None:
            return
        self._editor = None
        text = box.toPlainText().rstrip()
        editing, at = self._editing, self._edit_at
        box.blockSignals(True)
        box.hide()
        box.deleteLater()
        if text.strip():
            self._push_undo()
            if 0 <= editing < len(self.annots):
                self.annots[editing].text = text
            else:
                self.annots.append(Annot(forms.KIND_TEXT, self._page_index, at[0], at[1], text=text,
                                         size=self.text_size, color=self.text_color))
                self._select(len(self.annots) - 1)
            self.annots_changed.emit()
        elif 0 <= editing < len(self.annots):  # se vació un texto existente: se quita
            self._push_undo()
            del self.annots[editing]
            self._select(-1)
            self.annots_changed.emit()
        self.setFocus()
        self.update()

    def _cancel_editor(self) -> None:
        box, self._editor = self._editor, None
        if box is not None:
            box.blockSignals(True)
            box.hide()
            box.deleteLater()
        self.update()

    # ---------------------------------------------------------------------------------------------- ratón
    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._page is None:
            return
        self.setFocus()
        pos = event.position()
        if self._editor is not None:
            self._commit_editor()
        pr = self.page_rect()
        if not pr.contains(pos):
            self._select(-1)
            return
        nx, ny = self._to_norm(pos)
        if self._tool == TOOL_MOVE:
            idx = self._hit(pos)
            self._select(idx)
            if idx >= 0:
                a = self.annots[idx]
                self._drag = {"kind": "move", "index": idx, "dx": nx - a.x, "dy": ny - a.y, "undo": False}
            return
        if self._tool == TOOL_TEXT:
            self._open_editor((nx, ny))
        elif self._tool == TOOL_HIGHLIGHT:
            self._drag = {"kind": "rect", "x0": nx, "y0": ny, "x1": nx, "y1": ny}
        else:
            w, h = self.mark_size / self._pt_w, self.mark_size / self._pt_h
            self._push_undo()
            x, y = min(max(nx - w / 2, 0.0), 1.0 - w), min(max(ny - h / 2, 0.0), 1.0 - h)
            self.annots.append(Annot(self._tool, self._page_index, x, y, w, h, size=self.mark_size, color=self.mark_color))
            self._select(len(self.annots) - 1)
            self.annots_changed.emit()
        self.update()

    def mouseMoveEvent(self, event) -> None:
        d = self._drag
        if d is None:
            if self._tool == TOOL_MOVE and self._page is not None:
                self.setCursor(Qt.CursorShape.SizeAllCursor if self._hit(event.position()) >= 0
                               else Qt.CursorShape.ArrowCursor)
            return
        nx, ny = self._to_norm(event.position())
        if d["kind"] == "rect":
            d["x1"], d["y1"] = nx, ny
        else:
            a = self.annots[d["index"]]
            if not d["undo"]:
                self._push_undo()
                d["undo"] = True
            bw, bh = (a.w, a.h) if a.kind != forms.KIND_TEXT else self._norm_size(a)
            a.x = min(max(nx - d["dx"], 0.0), max(0.0, 1.0 - bw))
            a.y = min(max(ny - d["dy"], 0.0), max(0.0, 1.0 - bh))
        self.update()

    def _norm_size(self, a: Annot) -> tuple[float, float]:
        r, pr = self._bbox(a), self.page_rect()
        return r.width() / max(pr.width(), 1), r.height() / max(pr.height(), 1)

    def mouseReleaseEvent(self, event) -> None:
        d, self._drag = self._drag, None
        if d is None:
            return
        if d["kind"] == "rect":
            x0, x1 = sorted((d["x0"], d["x1"]))
            y0, y1 = sorted((d["y0"], d["y1"]))
            if x1 - x0 >= DRAG_MIN and y1 - y0 >= DRAG_MIN:
                self._push_undo()
                self.annots.append(Annot(forms.KIND_HIGHLIGHT, self._page_index, x0, y0, x1 - x0, y1 - y0,
                                         color=self.highlight_color))
                self._select(len(self.annots) - 1)
                self.annots_changed.emit()
        elif d["undo"]:
            self.annots_changed.emit()
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:
        if self._tool == TOOL_MOVE and self._page is not None:
            idx = self._hit(event.position())
            if idx >= 0 and self.annots[idx].kind == forms.KIND_TEXT:
                a = self.annots[idx]
                self._open_editor((a.x, a.y), a.text, idx)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_selected()
        elif event.key() == Qt.Key.Key_Z and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.undo()
        elif event.key() == Qt.Key.Key_Escape:
            self._select(-1)
        else:
            super().keyPressEvent(event)

    # ----------------------------------------------------------------------------------------------- dibujo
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
        if self._focus_rect is not None:
            x0, y0, x1, y1 = self._focus_rect
            r = QRectF(pr.left() + x0 * pr.width(), pr.top() + y0 * pr.height(), (x1 - x0) * pr.width(), (y1 - y0) * pr.height())
            p.setPen(QPen(palette.color("ACCENT"), 2))
            p.setBrush(palette.color("ACCENT", 40))
            p.drawRoundedRect(r.adjusted(-2, -2, 2, 2), 3, 3)
        for i in self.page_annots():
            self._paint_annot(p, self.annots[i], pr)
        d = self._drag
        if d is not None and d["kind"] == "rect":
            x0, x1 = sorted((d["x0"], d["x1"]))
            y0, y1 = sorted((d["y0"], d["y1"]))
            col = QColor(self.highlight_color)
            col.setAlphaF(forms.HIGHLIGHT_OPACITY)
            p.setPen(QPen(palette.color("ACCENT"), 1, Qt.PenStyle.DashLine))
            p.setBrush(col)
            p.drawRect(QRectF(pr.left() + x0 * pr.width(), pr.top() + y0 * pr.height(), (x1 - x0) * pr.width(), (y1 - y0) * pr.height()))
        if 0 <= self._sel < len(self.annots) and self.annots[self._sel].page == self._page_index:
            p.setPen(QPen(palette.color("ACCENT"), 1.5, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(self._bbox(self.annots[self._sel]).adjusted(-3, -3, 3, 3))

    def _paint_annot(self, p: QPainter, a: Annot, pr: QRectF) -> None:
        box = self._bbox(a)
        if a.kind == forms.KIND_HIGHLIGHT:
            col = QColor(a.color)
            col.setAlphaF(forms.HIGHLIGHT_OPACITY)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawRect(box)
        elif a.kind == forms.KIND_TEXT:
            sc = self._scale()
            p.setFont(self._font(a.size))
            p.setPen(QColor(a.color))
            for k, line in enumerate(a.text.split("\n")):
                p.drawText(QPointF(box.left(), box.top() + a.size * sc * (forms.TEXT_BASELINE + forms.LINE_HEIGHT * k)), line)
        else:
            pen = QPen(QColor(a.color), max(1.0, forms.MARK_STROKE * min(box.width(), box.height())))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for seg in forms.MARK_SEGMENTS[a.kind]:
                p.drawPolyline(QPolygonF([QPointF(box.left() + u * box.width(), box.top() + v * box.height()) for u, v in seg]))
