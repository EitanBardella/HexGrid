"""QComboBox con el texto centrado (editable de solo lectura con la línea centrada); un clic en cualquier parte abre la lista."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QLineEdit

from ui.widgets.no_wheel_combo import NoWheelComboBox


class CenteredComboBox(NoWheelComboBox):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setEditable(True)
        edit: QLineEdit = self.lineEdit()
        edit.setReadOnly(True)
        edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        edit.setCursor(Qt.CursorShape.PointingHandCursor)
        # el recuadro lo dibuja el combo: la línea interna va sin borde ni relleno propios
        edit.setStyleSheet("QLineEdit { border: none; background: transparent; padding: 0 0 0 0; }")
        edit.installEventFilter(self)
        self.setInsertPolicy(self.InsertPolicy.NoInsert)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.lineEdit() and event.type() == QEvent.Type.MouseButtonRelease and self.isEnabled():
            self.showPopup()
            return True
        return super().eventFilter(obj, event)
