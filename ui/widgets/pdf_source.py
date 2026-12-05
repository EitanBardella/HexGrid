"""Zona de carga de un PDF (arrastrar o elegir) con tarjeta del archivo y selector de páginas."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QRadioButton, QStackedWidget, QVBoxLayout, QWidget

from core.pdf_engine import PdfInfo, format_size
from core.split import expand_pages, parse_ranges
from ui.widgets.drop_zone import DropZone
from ui.widgets.file_card import FileCard


class PdfSource(QWidget):
    file_chosen = Signal(str)
    closed = Signal()
    range_changed = Signal()

    def __init__(self, show_range: bool = True, parent=None) -> None:
        super().__init__(parent)
        self._info: PdfInfo | None = None
        self.drop_zone = DropZone("Soltá un PDF acá", "o hacé clic para elegirlo", multiple=False)
        self.drop_zone.files_dropped.connect(lambda paths: self.file_chosen.emit(paths[0]))
        self.card = FileCard()
        self.card.closed.connect(self.closed)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.drop_zone)
        self.stack.addWidget(self.card)
        self.stack.setFixedHeight(96)

        self.all_radio = QRadioButton("Todas las páginas")
        self.range_radio = QRadioButton("Rango:")
        self.all_radio.setChecked(True)
        self.range_edit = QLineEdit()
        self.range_edit.setPlaceholderText("ej. 1-3, 5")
        self.range_edit.setMaximumWidth(180)
        self.hint = QLabel("")
        self.hint.setObjectName("summary")
        self.range_box = QWidget()
        row = QHBoxLayout(self.range_box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        label = QLabel("Páginas")
        label.setObjectName("summary")
        for w in (label, self.all_radio, self.range_radio, self.range_edit, self.hint):
            row.addWidget(w)
        row.addStretch(1)
        self.range_box.setVisible(show_range)
        self.all_radio.toggled.connect(self._changed)
        self.range_edit.textChanged.connect(self._changed)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(self.stack)
        lay.addWidget(self.range_box)
        self._changed()

    # ---- API ----
    def set_info(self, info: PdfInfo | None, icon: str = "file") -> None:
        self._info = info
        if info is None:
            self.stack.setCurrentIndex(0)
        else:
            self.card.set_file(info.name, f"{info.pages} páginas · {format_size(info.size_bytes)}", icon)
            self.stack.setCurrentIndex(1)
        self._changed()

    def pages(self) -> list[int] | None:
        """Páginas elegidas (base 1). [] si no hay archivo o rango vacío; None si el rango es inválido."""
        if self._info is None:
            return []
        if self.all_radio.isChecked():
            return list(range(1, self._info.pages + 1))
        text = self.range_edit.text().strip()
        if not text:
            return []
        try:
            return expand_pages(parse_ranges(text, self._info.pages))
        except ValueError:
            return None

    def reset_range(self) -> None:
        for w in (self.all_radio, self.range_radio, self.range_edit):
            w.blockSignals(True)
        self.all_radio.setChecked(True)
        self.range_edit.clear()
        for w in (self.all_radio, self.range_radio, self.range_edit):
            w.blockSignals(False)
        self._changed()

    def set_busy(self, busy: bool) -> None:
        self.drop_zone.setEnabled(not busy)
        self.card.close_btn.setEnabled(not busy)
        for w in (self.all_radio, self.range_radio):
            w.setEnabled(not busy)
        self._sync_range_edit(busy)

    # ---- interno ----
    def _sync_range_edit(self, busy: bool = False) -> None:
        self.range_edit.setEnabled(self.range_radio.isChecked() and not busy)

    def _changed(self, *_args) -> None:
        self._sync_range_edit()
        pages = self.pages()
        invalid = pages is None
        self.range_edit.setProperty("invalid", invalid)
        self.range_edit.style().unpolish(self.range_edit)
        self.range_edit.style().polish(self.range_edit)
        if self._info is None:
            self.hint.setText("")
        elif invalid:
            self.hint.setText("Rango inválido")
        else:
            n = len(pages or [])
            self.hint.setText(f"{n} de {self._info.pages}")
        self.range_changed.emit()
