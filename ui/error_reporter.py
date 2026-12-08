"""Aviso visible de errores inesperados: lleva el mensaje al hilo de la interfaz y muestra un único diálogo a la vez."""
from __future__ import annotations

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QMessageBox

from core import logs


class ErrorReporter(QObject):
    """`report(texto)` se puede llamar desde cualquier hilo: la señal en cola lo entrega al hilo principal."""

    _raised = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._showing = False
        self._raised.connect(self._show, Qt.ConnectionType.QueuedConnection)

    def report(self, summary: str) -> None:
        self._raised.emit(summary)

    def _show(self, summary: str) -> None:
        if self._showing:  # una ráfaga de errores no abre una cascada de ventanas
            return
        self._showing = True
        try:
            path = logs.log_path()
            box = QMessageBox(QApplication.activeWindow())
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("HexGrid · Error inesperado")
            box.setText("Ocurrió un error inesperado. Podés seguir usando la aplicación, "
                        "pero la última acción puede no haberse completado.")
            detail = f"Detalle: {summary[:300]}"
            if path is not None:
                detail += f"\n\nEl registro completo quedó guardado en:\n{path}"
            box.setInformativeText(detail)
            open_btn = box.addButton("Abrir carpeta de registros", QMessageBox.ButtonRole.ActionRole) if path else None
            box.addButton("Aceptar", QMessageBox.ButtonRole.AcceptRole)
            box.exec()
            if open_btn is not None and box.clickedButton() is open_btn:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
        finally:
            self._showing = False
