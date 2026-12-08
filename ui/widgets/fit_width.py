"""Ancho de paneles laterales que se adapta a la letra.

Antes cada panel tenía un ancho fijo en píxeles (p. ej. 300 px), pensado para una letra más chica que la real: con
la escala de la interfaz (y más aún con «Texto extra grande») los botones quedaban cortados («uardar firm»).
`fit_width(panel, base)` mantiene `base` como ancho de diseño, pero lo agranda hasta lo que pida su contenido, y lo
recalcula cada vez que cambia el estilo o la letra.
"""
from __future__ import annotations

import html
import re

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QComboBox, QLabel, QScrollArea, QWidget

_WATCHED = (QEvent.Type.Show, QEvent.Type.StyleChange, QEvent.Type.FontChange)


class _WidthFitter(QObject):
    def __init__(self, panel: QWidget, base: int, cap: int | None) -> None:
        super().__init__(panel)
        self._panel, self._base, self._cap = panel, base, cap
        self._pending = False
        panel.installEventFilter(self)
        self.refit()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - nombre de Qt
        if event.type() in _WATCHED and not self._pending:
            self._pending = True  # los hijos se re-estilan después del panel: se mide en la próxima vuelta
            QTimer.singleShot(0, self.refit)
        return False

    def needed(self) -> int:
        panel = self._panel
        if isinstance(panel, QScrollArea) and panel.widget() is not None:
            inner = panel.widget()
            inner.ensurePolished()
            bar = panel.verticalScrollBar().sizeHint().width()
            need = inner.minimumSizeHint().width() + bar + 2 * panel.frameWidth()
        else:
            panel.ensurePolished()
            need = panel.minimumSizeHint().width()
        # Los desplegables se dejan achicar (su mínimo de Qt es casi nada) y cortarían la opción elegida: se pide el
        # ancho de su opción más larga más el espacio que hoy ocupa lo que los rodea (márgenes, etiqueta de la fila).
        for combo in panel.findChildren(QComboBox):
            if combo.isVisibleTo(panel) and combo.width() > 1:
                need = max(need, combo.sizeHint().width() + panel.width() - combo.width())
        return need

    def refit(self) -> None:
        self._pending = False
        width = max(self._base, self.needed())
        if self._cap is not None:
            width = min(width, self._cap)
        if self._panel.width() != width or self._panel.minimumWidth() != width:
            self._panel.setFixedWidth(width)


def fit_width(panel: QWidget, base: int, cap: int | None = None) -> QWidget:
    """Ancho fijo = máx(`base`, lo que necesita el contenido), con tope opcional. Devuelve `panel`."""
    panel._width_fitter = _WidthFitter(panel, base, cap)  # noqa: SLF001 - vive lo mismo que el panel
    return panel


class _HeightLock(QObject):
    """Alto = una línea de la fuente propia del widget (+ `extra`), recalculado al cambiar estilo o letra."""

    def __init__(self, widget: QWidget, extra: int) -> None:
        super().__init__(widget)
        self._widget, self._extra = widget, extra
        widget.installEventFilter(self)
        self.apply()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - nombre de Qt
        if event.type() in _WATCHED:
            QTimer.singleShot(0, self.apply)
        return False

    def apply(self) -> None:
        if isinstance(self._widget, QLabel):
            _shrink_symbols(self._widget)
        m = self._widget.contentsMargins()
        h = QFontMetrics(self._widget.font()).height() + m.top() + m.bottom() + self._extra
        if self._widget.height() != h or self._widget.minimumHeight() != h:
            self._widget.setFixedHeight(h)


_SYMBOLS = re.compile("([←-⇿])")  # flechas: la fuente de la interfaz no las trae


def _shrink_symbols(label: QLabel) -> None:
    """Dibuja las flechas un poco más chicas: así la fuente de respaldo no agranda el interlineado y el texto del
    título queda exactamente a la misma altura que en los títulos sin flechas."""
    plain = label.property("plainText")
    if plain is None:
        plain = label.text()
        if not _SYMBOLS.search(plain):
            return
        label.setProperty("plainText", plain)
    size = max(6.0, label.font().pointSizeF() * 0.7)
    body = _SYMBOLS.sub(lambda m: f'<span style="font-size:{size:.1f}pt">{m.group(1)}</span>', html.escape(plain))
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setText(body)


def lock_text_height(widget: QWidget, extra: int = 2) -> QWidget:
    """Evita que un título «salte» de alto según su texto.

    Los símbolos que la fuente de la interfaz no trae (↔, →) se dibujan con otra fuente de interlineado mayor, y los
    títulos que los usan quedaban más altos que el resto: el contenido de esas herramientas arrancaba más abajo.
    """
    widget._height_lock = _HeightLock(widget, extra)  # noqa: SLF001
    return widget
