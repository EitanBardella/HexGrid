"""Bienvenida del primer inicio: qué es HexGrid y un botón para crear el acceso directo en el Escritorio.

También define `ShortcutButton`, que reutiliza la ficha «Cómo funciona HexGrid» del Manual.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from core import shortcut
from ui import icons
from ui.widgets.hexgrid_logo import HexGridLogo
from ui.widgets.output_folder_picker import OutputFolderPicker

BUTTON_TEXT = "Crear acceso directo en el Escritorio"
DONE_TEXT = "✓ Acceso directo creado"


class ShortcutButton(QPushButton):
    """Botón que crea `HexGrid.lnk` en el Escritorio; avisa el resultado y, si `disable_after`, queda deshabilitado."""

    def __init__(self, disable_after: bool = True, status_label: QLabel | None = None, parent=None) -> None:
        super().__init__(BUTTON_TEXT, parent)
        self._disable_after = disable_after
        self._status = status_label
        self.setObjectName("primary")
        self.setIcon(icons.icon("file", "on_accent"))
        self.clicked.connect(self._create)

    def _say(self, text: str, kind: str) -> None:
        if self._status is None:
            return
        self._status.setText(text)
        self._status.setProperty("kind", kind)
        self._status.style().unpolish(self._status)
        self._status.style().polish(self._status)

    def _create(self) -> None:
        try:
            path = shortcut.create_desktop_shortcut()
        except shortcut.ShortcutError as exc:
            self._say(str(exc), "error")
            return
        self._say(f"✓ Acceso directo creado: {path}", "success")
        if self._disable_after:
            self.setText(DONE_TEXT)
            self.setEnabled(False)


class FirstRunDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Bienvenido a HexGrid")
        self.setModal(True)
        self.setMinimumWidth(600)

        logo = HexGridLogo(56)
        title = QLabel("¡Bienvenido a HexGrid!")
        title.setObjectName("manualTitle")
        head = QHBoxLayout()
        head.setSpacing(14)
        head.addWidget(logo)
        head.addWidget(title, 1)

        body = QLabel(
            "Todas las herramientas procesan tus archivos <b>100 % de forma local</b>, en tu computadora: nada se sube a internet.<br><br>"
            "Podés guardar la carpeta del programa donde quieras (Documentos, un pendrive, etc.), siempre que mantengas "
            "<b>HexGrid.exe</b> junto con su carpeta <b>_internal</b>."
        )
        body.setObjectName("manualBody")
        body.setTextFormat(Qt.TextFormat.RichText)
        body.setWordWrap(True)

        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.shortcut_btn = ShortcutButton(disable_after=True, status_label=self.status)
        self.continue_btn = QPushButton("Continuar")
        self.continue_btn.setDefault(True)
        self.continue_btn.clicked.connect(self.accept)
        shortcut_row = QHBoxLayout()
        shortcut_row.addWidget(self.shortcut_btn)
        shortcut_row.addStretch(1)
        self.output_picker = OutputFolderPicker()
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.continue_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 22)
        lay.setSpacing(14)
        lay.addLayout(head)
        lay.addWidget(body)
        lay.addLayout(shortcut_row)
        lay.addWidget(self.status)
        lay.addWidget(self.output_picker)
        lay.addSpacing(4)
        lay.addLayout(buttons)
