"""Selector de color compacto: muestras predefinidas + campo hex + diálogo de color del sistema."""
from __future__ import annotations

import re

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui import palette
from ui.widgets.themed_color_dialog import ThemedColorDialog

NEUTRAL_PEN = QColor("#7A828E")  # borde sólido neutro: se distingue en temas claros y oscuros
NEUTRAL_BORDER = "#7A828E"
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


class Swatch(QAbstractButton):
    """Círculo de color; el aro de selección usa el acento del tema activo."""

    def __init__(self, color: str, parent=None) -> None:
        super().__init__(parent)
        self.color = color.upper()
        self.setCheckable(True)
        self.setFixedSize(22, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(self.color)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(22, 22)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        p.setPen(QPen(NEUTRAL_PEN, 1))  # borde neutro fijo: el tema no tiñe las muestras
        p.setBrush(QColor(self.color))
        p.drawEllipse(r)
        if self.isChecked() or self.underMouse():
            p.setBrush(Qt.BrushStyle.NoBrush)
            if self.isChecked():  # anillo neutro: blanco en temas oscuros, casi negro en claros (nunca el acento)
                dark = palette.color("BG_CARD").lightnessF() < 0.5
                p.setPen(QPen(QColor("#FFFFFF" if dark else "#111827"), 2))
            else:
                p.setPen(QPen(NEUTRAL_PEN, 2))
            p.drawEllipse(QRectF(self.rect()).adjusted(1, 1, -1, -1))


class ColorField(QWidget):
    changed = Signal(str)  # '#RRGGBB' (sólo por acción del usuario; set_value no emite)

    def __init__(self, presets: list[str], value: str, parent=None) -> None:
        super().__init__(parent)
        self._value = value.upper()
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(2)
        self._swatches: list[Swatch] = []
        for c in presets:
            s = Swatch(c)
            s.clicked.connect(lambda _=False, col=c: self._user_set(col))
            self._swatches.append(s)
            row.addWidget(s)
        row.addStretch(1)
        col.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.edit = QLineEdit(self._value)
        self.edit.setMaxLength(7)
        self.edit.setFixedWidth(112)
        self.edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.edit.setStyleSheet("padding: 7px 6px;")
        self.edit.setValidator(QRegularExpressionValidator(r"#?[0-9a-fA-F]{0,6}"))
        self.edit.editingFinished.connect(self._from_edit)
        self.edit.textEdited.connect(self._live_edit)
        row.addWidget(self.edit)
        self.pick = QPushButton("…")
        self.pick.setObjectName("colorPick")
        self.pick.setToolTip("Elegir otro color")
        self.pick.setFixedWidth(34)
        self.pick.clicked.connect(self._open_dialog)
        row.addWidget(self.pick)
        row.addStretch(1)
        col.addLayout(row)
        self._sync()

    def value(self) -> str:
        return self._value

    def set_value(self, color: str) -> None:
        self._value = color.upper()
        self._sync()

    def _sync(self) -> None:
        for s in self._swatches:
            s.setChecked(s.color == self._value)
        if self.edit.text().upper() != self._value and not self.edit.hasFocus():
            self.edit.setText(self._value)
        self.edit.setProperty("invalid", False)
        c = QColor(self._value)  # el botón muestra siempre el color actual (el QSS global de QPushButton no lo pisa)
        fg = "#000000" if c.lightnessF() > 0.55 else "#FFFFFF"
        self.pick.setStyleSheet(f"QPushButton#colorPick {{ background-color: {self._value}; color: {fg}; "
                                f"border: 1px solid {NEUTRAL_BORDER}; border-radius: 8px; padding: 6px 0px; }}"
                                f"QPushButton#colorPick:hover {{ background-color: {self._value}; "
                                f"border: 1px solid {NEUTRAL_BORDER}; }}")

    def _user_set(self, color: str) -> None:
        color = color.upper()
        if color == self._value:
            self._sync()
            return
        self._value = color
        self.edit.setText(color)
        self._sync()
        self.changed.emit(color)

    def _live_edit(self, text: str) -> None:
        text = text if text.startswith("#") else "#" + text
        if HEX_RE.match(text):
            self._user_set(text)
        self.edit.setProperty("invalid", not HEX_RE.match(text) and len(text) >= 7)
        self.edit.style().unpolish(self.edit)
        self.edit.style().polish(self.edit)

    def _from_edit(self) -> None:
        text = self.edit.text()
        text = text if text.startswith("#") else "#" + text
        if HEX_RE.match(text):
            self._user_set(text)
        else:  # valor incompleto: vuelve al último válido
            self.edit.setText(self._value)
        self._sync()

    def _open_dialog(self) -> None:
        c = ThemedColorDialog.get_color(QColor(self._value), self)  # selector propio con los tokens del tema
        if c is not None and c.isValid():
            self._user_set(c.name().upper())
