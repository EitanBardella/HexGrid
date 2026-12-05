"""Selector de color modal propio, estilizado 100 % con los tokens del tema activo (sin diálogos nativos)."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core import themes
from ui import palette

QUICK_COLORS = [
    "#000000", "#3F3F46", "#71717A", "#A1A1AA", "#D4D4D8", "#F4F4F5", "#FFFFFF", "#7F1D1D",
    "#B91C1C", "#EF4444", "#F97316", "#FB923C", "#F59E0B", "#EAB308", "#FDE047", "#A3E635",
    "#65A30D", "#16A34A", "#10B981", "#0D9488", "#06B6D4", "#38BDF8", "#2563EB", "#1E3A8A",
    "#4F46E5", "#7C3AED", "#A855F7", "#C026D3", "#EC4899", "#F9A8D4", "#92400E", "#334155",
]


class _SVPicker(QWidget):
    """Cuadrado Saturación (X) / Brillo (Y) para el matiz actual."""
    changed = Signal(float, float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(220, 170)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.h, self.s, self.v = 0.0, 1.0, 1.0

    def sizeHint(self) -> QSize:
        return QSize(240, 180)

    def set_hsv(self, h: float, s: float, v: float) -> None:
        self.h, self.s, self.v = h, s, v
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor.fromHsvF(self.h, 1, 1))
        p.drawRoundedRect(r, 6, 6)
        white = QLinearGradient(r.left(), 0, r.right(), 0)
        white.setColorAt(0, QColor(255, 255, 255, 255))
        white.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(white)
        p.drawRoundedRect(r, 6, 6)
        black = QLinearGradient(0, r.top(), 0, r.bottom())
        black.setColorAt(0, QColor(0, 0, 0, 0))
        black.setColorAt(1, QColor(0, 0, 0, 255))
        p.setBrush(black)
        p.drawRoundedRect(r, 6, 6)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(palette.color("BORDER"), 1.5))
        p.drawRoundedRect(r, 6, 6)
        pt = QPointF(r.left() + self.s * r.width(), r.top() + (1 - self.v) * r.height())
        p.setPen(QPen(QColor("#000000"), 3))
        p.drawEllipse(pt, 7, 7)
        p.setPen(QPen(QColor("#FFFFFF"), 1.8))
        p.drawEllipse(pt, 7, 7)

    def _pick(self, pos) -> None:
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        self.s = max(0.0, min(1.0, (pos.x() - r.left()) / r.width()))
        self.v = max(0.0, min(1.0, 1 - (pos.y() - r.top()) / r.height()))
        self.update()
        self.changed.emit(self.s, self.v)

    def mousePressEvent(self, e) -> None:
        self._pick(e.position())

    def mouseMoveEvent(self, e) -> None:
        if e.buttons() & Qt.MouseButton.LeftButton:
            self._pick(e.position())


class _HuePicker(QWidget):
    """Barra vertical de Matiz."""
    changed = Signal(float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedWidth(26)
        self.setMinimumHeight(170)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.h = 0.0

    def set_hue(self, h: float) -> None:
        self.h = h
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(3, 1, -3, -1)
        g = QLinearGradient(0, r.top(), 0, r.bottom())
        for i in range(7):
            g.setColorAt(i / 6, QColor.fromHsvF(min(i / 6, 0.999), 1, 1))
        p.setPen(QPen(palette.color("BORDER"), 1.5))
        p.setBrush(g)
        p.drawRoundedRect(r, 5, 5)
        y = r.top() + self.h * r.height()
        p.setBrush(QColor.fromHsvF(self.h, 1, 1))
        p.setPen(QPen(QColor("#000000"), 3))
        p.drawRoundedRect(QRectF(1, y - 4, self.width() - 2, 8), 3, 3)
        p.setPen(QPen(QColor("#FFFFFF"), 1.5))
        p.drawRoundedRect(QRectF(1, y - 4, self.width() - 2, 8), 3, 3)

    def _pick(self, pos) -> None:
        r = QRectF(self.rect()).adjusted(3, 1, -3, -1)
        self.h = max(0.0, min(0.999, (pos.y() - r.top()) / r.height()))
        self.update()
        self.changed.emit(self.h)

    def mousePressEvent(self, e) -> None:
        self._pick(e.position())

    def mouseMoveEvent(self, e) -> None:
        if e.buttons() & Qt.MouseButton.LeftButton:
            self._pick(e.position())


NEUTRAL_BORDER = "rgba(128, 128, 128, 0.45)"  # fijo: el borde de las muestras nunca toma el color del tema
SLOTS = 8


class _Chip(QPushButton):
    """Muestra de color (predefinida o guardada) con borde neutro fijo, vía objectName propio."""

    def __init__(self, color: str, parent=None, name: str = "colorChip") -> None:
        super().__init__(parent)
        self.setObjectName(name)
        self.setFixedSize(26, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set_color(color)

    def set_color(self, color: str) -> None:
        self.color = color
        self.setToolTip(color or "Ranura vacía")
        bg = color if color else "transparent"
        style = "solid" if color else "dashed"
        self.setStyleSheet(f"QPushButton#{self.objectName()} {{ background-color: {bg}; padding: 0px; "
                           f"border: 1px {style} {NEUTRAL_BORDER}; border-radius: 6px; }}"
                           f"QPushButton#{self.objectName()}:hover {{ border: 1px {style} {NEUTRAL_BORDER}; }}")

    def set_selected(self, on: bool) -> None:  # el aro de selección es un contorno exterior, no el borde de la muestra
        self.setProperty("sel", on)
        self.setFlat(True)
        self.update()

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        if self.property("sel"):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(128, 128, 128, 230), 2))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)


def _on_color(c: QColor) -> str:
    return "#000000" if c.lightnessF() > 0.55 else "#FFFFFF"


class _Compare(QWidget):
    """Color actual → color nuevo: dos bloques simétricos de altura fija."""

    def __init__(self, old: QColor, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(46)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.old_box, self.new_box = QLabel("Actual"), QLabel("Nuevo")
        arrow = QLabel("→")
        arrow.setFixedWidth(18)
        arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
        for box, name in ((self.old_box, "cmpOld"), (self.new_box, "cmpNew")):
            box.setObjectName(name)
            box.setAlignment(Qt.AlignmentFlag.AlignCenter)
            box.setFixedHeight(46)
            box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row.addWidget(self.old_box, 1)
        row.addWidget(arrow)
        row.addWidget(self.new_box, 1)
        self._paint(self.old_box, old)
        self._paint(self.new_box, old)

    @staticmethod
    def _paint(box: QLabel, c: QColor) -> None:
        box.setStyleSheet(f"QLabel#{box.objectName()} {{ background-color: {c.name()}; color: {_on_color(c)}; "
                          f"border: 1px solid {NEUTRAL_BORDER}; border-radius: 8px; font-weight: 600; }}")

    def set_new(self, c: QColor) -> None:
        self._paint(self.new_box, c)


class ThemedColorDialog(QDialog):
    def __init__(self, initial: QColor | str, parent=None, title: str = "Elegir color") -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self._initial = QColor(initial) if QColor(initial).isValid() else QColor("#000000")
        self._color = QColor(self._initial)
        self._lock = False
        self._h = max(0.0, self._color.hsvHueF())
        self._saved = self._load_saved()
        self._slot = -1  # ranura seleccionada (-1: ninguna)
        self._apply_style()

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.sv = _SVPicker()
        self.hue = _HuePicker()
        row.addWidget(self.sv, 1)
        row.addWidget(self.hue)
        root.addLayout(row)

        grid = QGridLayout()  # 32 colores: 4 filas × 8 columnas
        grid.setSpacing(6)
        for i, c in enumerate(QUICK_COLORS):
            chip = _Chip(c)
            chip.clicked.connect(lambda _=False, col=c: self._pick_preset(col))
            grid.addWidget(chip, i // 8, i % 8)
        root.addLayout(grid)

        head = QHBoxLayout()
        title_lbl = QLabel("Colores guardados")
        self.save_btn = QPushButton("+ Guardar color")
        self.save_btn.clicked.connect(self._save_current)
        head.addWidget(title_lbl)
        head.addStretch(1)
        head.addWidget(self.save_btn)
        root.addLayout(head)
        saved_row = QHBoxLayout()
        saved_row.setSpacing(6)
        self.slots: list[_Chip] = []
        for i in range(SLOTS):
            chip = _Chip(self._saved[i], name="colorSlot")
            chip.clicked.connect(lambda _=False, k=i: self._click_slot(k))
            self.slots.append(chip)
            saved_row.addWidget(chip)
        saved_row.addStretch(1)
        root.addLayout(saved_row)

        inputs = QHBoxLayout()
        inputs.setSpacing(8)
        self.hex_edit = QLineEdit()
        self.hex_edit.setMaxLength(7)
        self.hex_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hex_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.hex_edit.setValidator(QRegularExpressionValidator(r"#?[0-9a-fA-F]{0,6}"))
        self.hex_edit.textEdited.connect(self._from_hex)
        inputs.addWidget(self.hex_edit, 3)
        self.spins: list[QSpinBox] = []
        for name in "RGB":
            lab = QLabel(name)
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sp = QSpinBox()
            sp.setRange(0, 255)
            sp.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sp.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            sp.valueChanged.connect(self._from_rgb)
            inputs.addWidget(lab)
            inputs.addWidget(sp, 2)
            self.spins.append(sp)
        root.addLayout(inputs)

        self.compare = _Compare(self._initial)
        root.addWidget(self.compare)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("Cancelar")
        ok = QPushButton("Aplicar color")
        ok.setDefault(True)
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self.accept)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        root.addLayout(btns)

        self.sv.changed.connect(self._on_sv)
        self.hue.changed.connect(self._on_hue)
        self._set_color(self._color)
        self.setMinimumWidth(360)
        self.setMaximumWidth(520)

    def _apply_style(self) -> None:
        tk = palette.current().tokens
        surf = tk.get("BG_SURFACE", tk.get("BG_INPUT", tk["BG_CARD"]))
        self.setStyleSheet(f"""
            QDialog {{ background-color: {tk['BG_CARD']}; color: {tk['TEXT_PRIMARY']}; }}
            QLabel {{ background: transparent; color: {tk['TEXT_PRIMARY']}; font-weight: 600; }}
            QLineEdit, QSpinBox {{ background-color: {surf}; color: {tk['TEXT_PRIMARY']};
                border: 2px solid {tk['BORDER']}; border-radius: 8px; padding: 5px 2px; min-width: 0px; qproperty-alignment: AlignCenter;
                selection-background-color: {tk['ACCENT']}; selection-color: {tk['ACCENT_TEXT']}; }}
            QSpinBox::up-button, QSpinBox::down-button {{ width: 0px; border: none; }}
            QLineEdit:focus, QSpinBox:focus {{ border-color: {tk['ACCENT']}; }}
            QPushButton {{ background-color: {surf}; color: {tk['TEXT_PRIMARY']}; border: 2px solid {tk['BORDER']};
                border-radius: 8px; padding: 7px 16px; }}
            QPushButton:hover {{ border-color: {tk['ACCENT']}; }}
            QPushButton:default {{ background-color: {tk['ACCENT']}; color: {tk['ACCENT_TEXT']}; border-color: {tk['ACCENT']}; }}
        """)

    # ---- colores guardados (config.json → "custom_colors") ----
    @staticmethod
    def _load_saved() -> list[str]:
        raw = themes.load_config().get("custom_colors")
        out = [c if isinstance(c, str) and QColor(c).isValid() and c.startswith("#") else "" for c in (raw or [])][:SLOTS]
        return [c.upper() for c in out] + [""] * (SLOTS - len(out))

    def _store_saved(self) -> None:
        try:
            themes.save_config(custom_colors=list(self._saved))
        except OSError:
            pass  # sin permisos de escritura: sigue funcionando en memoria

    def _select_slot(self, k: int) -> None:
        self._slot = k
        for i, chip in enumerate(self.slots):
            chip.set_selected(i == k)

    def _click_slot(self, k: int) -> None:
        self._select_slot(k)
        if self._saved[k]:
            self._set_color(QColor(self._saved[k]))

    def _pick_preset(self, col: str) -> None:
        self._select_slot(-1)
        self._set_color(QColor(col))

    def _save_current(self) -> None:
        if self._slot < 0:
            empty = [i for i, c in enumerate(self._saved) if not c]
            if empty:
                self._slot = empty[0]
            else:  # todas ocupadas: se descarta la más antigua y entra al final
                self._saved = self._saved[1:] + [""]
                self._slot = SLOTS - 1
        self._saved[self._slot] = self._color.name().upper()
        self.slots[self._slot].set_color(self._saved[self._slot])
        for i, chip in enumerate(self.slots):
            chip.set_color(self._saved[i])
        self._select_slot(self._slot)
        self._store_saved()

    # ---- estado ----
    def _set_color(self, c: QColor) -> None:
        self._color = QColor(c)
        if self._color.hsvHueF() >= 0:
            self._h = self._color.hsvHueF()
        self._refresh()

    def _on_sv(self, s: float, v: float) -> None:
        self._color = QColor.fromHsvF(self._h, s, v)
        self._refresh(skip_sv=True)

    def _on_hue(self, h: float) -> None:
        self._h = h
        self._color = QColor.fromHsvF(h, self.sv.s, self.sv.v)
        self._refresh(skip_hue=True)

    def _from_hex(self, text: str) -> None:
        text = text if text.startswith("#") else "#" + text
        if len(text) == 7 and QColor(text).isValid():
            self._set_color(QColor(text))
            self._refresh(skip_hex=True)

    def _from_rgb(self, _v: int) -> None:
        if self._lock:
            return
        self._set_color(QColor(*(s.value() for s in self.spins)))
        self._refresh(skip_rgb=True)

    def _refresh(self, skip_sv=False, skip_hue=False, skip_hex=False, skip_rgb=False) -> None:
        self._lock = True
        c = self._color
        if not skip_sv:
            self.sv.set_hsv(self._h, max(0.0, c.hsvSaturationF()), c.valueF())
        else:
            self.sv.h = self._h
            self.sv.update()
        if not skip_hue:
            self.hue.set_hue(self._h)
        if not skip_hex:
            self.hex_edit.setText(c.name().upper())
        if not skip_rgb:
            for sp, v in zip(self.spins, (c.red(), c.green(), c.blue())):
                sp.setValue(v)
        self.compare.set_new(c)
        self._lock = False

    def selected_color(self) -> QColor:
        return QColor(self._color)

    @staticmethod
    def get_color(initial: QColor | str, parent=None, title: str = "Elegir color") -> QColor | None:
        dlg = ThemedColorDialog(initial, parent, title)
        return dlg.selected_color() if dlg.exec() == QDialog.DialogCode.Accepted else None
