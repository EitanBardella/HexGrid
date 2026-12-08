"""Base común de las vistas: encabezado, encadenado de herramientas y contrato de reinicio."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from ui.widgets.chain_button import ChainButton
from ui.widgets.file_card import close_file_button
from ui.widgets.fit_width import lock_text_height


class BaseView(QWidget):
    open_in_tool = Signal(str, str)  # clave de la herramienta destino, ruta del archivo
    tool_key = ""

    def __init__(self, title: str, subtitle: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("viewPage")
        self._chain_path: str | None = None
        self.chain_btn = ChainButton(self.tool_key)
        self.chain_btn.setVisible(False)
        self.chain_btn.chosen.connect(self._send_to_tool)

        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(32, 28, 32, 24)
        self.root.setSpacing(14)

        title_label = QLabel(title)
        title_label.setObjectName("viewTitle")
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("viewSubtitle")
        subtitle_label.setWordWrap(True)
        title_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        lock_text_height(title_label)  # mismo alto en todas las herramientas, con o sin flechas en el título
        self.root.addWidget(title_label)
        self.root.addWidget(subtitle_label)
        self.root.addSpacing(6)

    # ---- encadenado ----
    def set_chain_path(self, path: str | None) -> None:
        """Muestra «Seguir editando» para `path` (o lo oculta si es None)."""
        self._chain_path = path
        self.chain_btn.setVisible(bool(path))

    def _send_to_tool(self, key: str) -> None:
        if self._chain_path:
            self.open_in_tool.emit(key, self._chain_path)

    def load_path(self, path: str) -> None:
        """Carga un archivo enviado desde otra herramienta."""
        raise NotImplementedError

    def reset(self) -> None:
        """Cancela cargas en curso y devuelve la vista a su estado inicial."""
        raise NotImplementedError

    def request_stop(self) -> None:
        """Pide cancelar lo que esté en curso sin esperar (los procesos con su propio aviso de cancelación lo reciben)."""
        for name in ("_cancel", "_gen_cancel"):  # threading.Event de OCR, escaneos, reparación, formularios, vista previa
            event = getattr(self, name, None)
            if event is not None and hasattr(event, "set"):
                event.set()

    def shutdown(self) -> None:
        """Detiene hilos en curso antes de cerrar la ventana."""

    def on_theme_changed(self, theme) -> None:
        """Se llama al cambiar de tema (para vistas con contenido generado con colores propios)."""

    # ---- util ----
    @staticmethod
    def close_file_button() -> QPushButton:
        """«✕ Cerrar archivo», igual en todas las vistas."""
        return close_file_button()

    @staticmethod
    def danger_button(text: str) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("danger")
        return b
