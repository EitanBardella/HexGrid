"""Etiquetas que nunca ensanchan la vista: una con elisión central y otra con ajuste de línea flexible."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QLabel, QSizePolicy

_BREAKS = "_-./\\"
_ZWSP = "​"


def soft_breaks(text: str) -> str:
    """Agrega puntos de corte invisibles tras `_ - . /` para que un nombre largo sin espacios pueda partirse."""
    return "".join(c + _ZWSP if c in _BREAKS else c for c in text)


class ElidedLabel(QLabel):
    """Una línea; si el texto no entra, lo recorta en el medio («informe…final.pdf») en vez de ensanchar el layout."""

    def __init__(self, text: str = "", parent=None, keep_meta: bool = False) -> None:
        super().__init__(parent)
        self._full = ""
        self._keep_meta = keep_meta  # «nombre · 12 páginas · 3 MB»: se recorta sólo el nombre y lo demás queda a la vista
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 (API de Qt)
        self._full = text
        self.setToolTip(text)
        self._apply()

    def text(self) -> str:  # noqa: D401
        return self._full

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._apply()

    def _apply(self) -> None:
        width = max(0, self.width() - 2 * self.margin() - 2)
        fm = self.fontMetrics()
        shown = fm.elidedText(self._full, Qt.TextElideMode.ElideMiddle, width) if width > 0 else self._full
        if self._keep_meta and width > 0 and " · " in self._full and fm.horizontalAdvance(self._full) > width:
            name, rest = self._full.split(" · ", 1)
            tail = " · " + rest
            room = width - fm.horizontalAdvance(tail)
            if room >= 90:  # si el nombre queda con muy poco lugar se elide todo junto, como antes
                shown = fm.elidedText(name, Qt.TextElideMode.ElideMiddle, room) + tail
        QLabel.setText(self, shown)


class WrapLabel(QLabel):
    """Texto con ajuste de línea que se adapta al ancho disponible (no impone un ancho mínimo por palabra larga)."""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802
        QLabel.setText(self, soft_breaks(text))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        return QSize(min(hint.width(), 480), hint.height())
