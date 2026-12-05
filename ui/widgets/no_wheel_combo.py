"""QComboBox que ignora la rueda del mouse: girarla encima del desplegable cerrado no cambia la selección."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QListView


class NoWheelComboBox(QComboBox):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setView(QListView())  # lista estilizable por QSS con los tokens del tema (fondo claro en temas claros)

    def wheelEvent(self, event) -> None:
        # Se ignora: el evento sube al contenedor (p. ej. un panel con scroll) y no cambia el valor.
        # Con la lista abierta la rueda actúa sobre la lista, que es otro widget, así que sigue funcionando.
        event.ignore()
