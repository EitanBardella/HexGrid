"""Selector de la carpeta predeterminada para guardar resultados (bienvenida y Ayuda / Manual)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core import output


class OutputFolderPicker(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        title = QLabel("Carpeta para guardar resultados (opcional)")
        title.setObjectName("manualH2")
        self.path_label = QLabel(output.describe())
        self.path_label.setObjectName("summary")
        self.path_label.setWordWrap(True)
        self.choose_btn = QPushButton("Elegir carpeta...")
        self.choose_btn.clicked.connect(self._choose)
        self.reset_btn = QPushButton("Restablecer")
        self.reset_btn.setObjectName("ghost")
        self.reset_btn.setToolTip("Volver al modo automático: junto al archivo original o preguntando")
        self.reset_btn.clicked.connect(self._reset)
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(self.choose_btn)
        buttons.addWidget(self.reset_btn)
        buttons.addStretch(1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(title)
        lay.addWidget(self.path_label)
        lay.addLayout(buttons)
        lay.addWidget(self.status)
        self._refresh()

    def _refresh(self) -> None:
        self.path_label.setText(output.describe())
        self.reset_btn.setEnabled(output.default_dir() is not None or output.describe() != output.ASK_TEXT)

    def _say(self, text: str, kind: str) -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _choose(self) -> None:
        start = str(output.default_dir() or Path.home() / "Documents")
        folder = QFileDialog.getExistingDirectory(self, "Carpeta para guardar resultados", start)
        if not folder:
            return
        try:
            output.set_default_dir(folder)
        except OSError as exc:
            self._say(f"No se pudo guardar la preferencia: {exc}", "error")
            return
        self._refresh()
        self._say("✓ Los resultados nuevos se guardarán en esa carpeta.", "success")

    def _reset(self) -> None:
        try:
            output.set_default_dir(None)
        except OSError as exc:
            self._say(f"No se pudo guardar la preferencia: {exc}", "error")
            return
        self._refresh()
        self._say("Listo: vuelve el modo automático (junto al original o preguntando).", "info")
