"""Lista de archivos con un mensaje guía mientras está vacía (en lugar de una caja blanca sin nada)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QListWidget

from ui import palette


class EmptyHintList(QListWidget):
    def __init__(self, hint: str, parent=None) -> None:
        super().__init__(parent)
        self._hint = hint

    def set_hint(self, hint: str) -> None:
        self._hint = hint
        self.viewport().update()

    def paintEvent(self, event) -> None:  # noqa: N802 - nombre de Qt
        super().paintEvent(event)
        if self.count() or not self._hint:
            return
        painter = QPainter(self.viewport())
        painter.setPen(palette.color("TEXT_MUTED"))
        rect = self.viewport().rect().adjusted(24, 24, -24, -24)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._hint)
        painter.end()
