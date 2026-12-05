"""Tarjeta con el archivo cargado y su botón «Cerrar archivo»."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from ui import icons
from ui.widgets.elided_label import ElidedLabel


def close_file_button() -> QPushButton:
    """El botón «✕ Cerrar archivo» de todas las herramientas (mismo texto, estilo e ícono)."""
    btn = QPushButton("Cerrar archivo")
    btn.setObjectName("danger")
    btn.setIcon(icons.icon("close", "#e2e8f0"))
    return btn


class FileCard(QFrame):
    closed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("panel")
        self.icon_label = QLabel()
        self.name_label = ElidedLabel("")  # un nombre largo no ensancha la vista
        self.name_label.setObjectName("panelTitle")
        self.meta_label = ElidedLabel("")
        self.meta_label.setObjectName("summary")
        self.close_btn = close_file_button()
        self.close_btn.clicked.connect(self.closed)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(self.name_label)
        texts.addWidget(self.meta_label)
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 14, 20, 14)
        row.setSpacing(16)
        row.addWidget(self.icon_label)
        row.addLayout(texts, 1)
        row.addWidget(self.close_btn)

    def set_file(self, name: str, meta: str, icon_name: str = "file", color: str = "accent") -> None:
        self.name_label.setText(name)
        self.meta_label.setText(meta)
        icons.bind_label(self.icon_label, icon_name, color, 36)
