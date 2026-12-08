"""Herramienta «Markdown → PDF»: estudio editorial con entrada de texto, editor de estilo y vista previa real."""
from __future__ import annotations

import gc
import threading
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from PySide6.QtCore import QEvent, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core import md_pdf, output, themes
from core.md_pdf import Style
from core.pdf_engine import PdfError, render_page, unique_path
from ui import icons
from ui.text import plural
from ui.views.base import BaseView
from ui.widgets.centered_combo import CenteredComboBox
from ui.widgets.color_field import ColorField
from ui.widgets.drop_zone import DropZone
from ui.widgets.no_wheel_combo import NoWheelComboBox
from ui.widgets.page_preview import PagePreview
from ui.widgets.themed_loader import ThemedLoaderWidget
from ui.widgets.themed_progress import ThemedProgressBar
from ui.workers import TaskWorker

DEBOUNCE_MS = 400
PREVIEW_PX = 1800
TEXT_FILTER = "Markdown y texto (*.md *.markdown *.txt)"
EMPTY_PREVIEW = "Escribí o cargá texto Markdown\npara ver la vista previa."


@dataclass
class Entry:
    name: str
    path: str | None
    text: str


class _NoWheelSpin(QDoubleSpinBox):
    def wheelEvent(self, event) -> None:  # dentro de un scroll, la rueda no debe cambiar el valor sin querer
        event.ignore()


def _spin(lo: float, hi: float, step: float, decimals: int, suffix: str = "") -> _NoWheelSpin:
    s = _NoWheelSpin()
    s.setAlignment(Qt.AlignmentFlag.AlignCenter)
    s.setRange(lo, hi)
    s.setSingleStep(step)
    s.setDecimals(decimals)
    s.setSuffix(suffix)
    return s


class MdPdfView(BaseView):
    tool_key = "md_pdf"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Markdown → PDF",
            "Convertí texto Markdown en un PDF editorial: elegí una plantilla, ajustá el estilo y mirá cómo queda antes de exportar.",
            parent,
        )
        self._entries: list[Entry] = [Entry("Texto pegado", None, "")]
        self._current = 0
        self._loading_editor = False
        self._syncing = False
        self._style: Style = md_pdf.PRESETS[md_pdf.DEFAULT_PRESET]
        self._base_name = md_pdf.DEFAULT_PRESET
        self._modified = False
        self._doc: pymupdf.Document | None = None
        self._page = 0
        self._gen: TaskWorker | None = None
        self._gen_dirty = False
        self._gen_cancel: threading.Event | None = None  # señal de «render obsoleto» del trabajo en curso
        self._task: TaskWorker | None = None
        self._load: TaskWorker | None = None  # lectura de archivos .md/.txt desde disco
        self._open_dir: str | None = None

        self._timer = QTimer(self)  # agrupa cambios rápidos antes de regenerar la vista previa
        self._timer.setSingleShot(True)
        self._timer.setInterval(DEBOUNCE_MS)
        self._timer.timeout.connect(self._generate_preview)

        self.root.addLayout(self._build_template_bar())

        body = QHBoxLayout()
        body.setSpacing(16)
        body.addWidget(self._build_left(), 5)
        body.addWidget(self._build_preview(), 6)
        self.root.addLayout(body, 1)

        self.progress = ThemedProgressBar()
        self.progress.setVisible(False)
        self.root.addWidget(self.progress)
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.open_btn = QPushButton("Mostrar en carpeta")
        self.open_btn.setIcon(icons.icon("folder", "#e2e8f0"))
        self.open_btn.setVisible(False)
        self.open_btn.clicked.connect(self._open_folder)
        self.run_btn = QPushButton("Exportar PDF")
        self.run_btn.setObjectName("primary")
        self.run_btn.setIcon(icons.icon("markdown", "#ffffff"))
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)

        last = themes.load_config().get("md_template")
        start = last if last in md_pdf.all_styles() else md_pdf.DEFAULT_PRESET
        self._style = md_pdf.get_style(start)
        self._reload_template_combo(start)
        self._apply_style_to_controls(self._style)
        self._refresh()
        self.preview.set_message(EMPTY_PREVIEW)
        self._update_nav()

    # ================================================================== construcción
    def _build_template_bar(self) -> QGridLayout:
        bar = QGridLayout()
        bar.setHorizontalSpacing(8)
        bar.setVerticalSpacing(8)
        label = QLabel("Plantilla:")
        label.setObjectName("summary")
        self._tpl_label = label
        self.template_combo = NoWheelComboBox()
        self.template_combo.setMinimumWidth(130)
        self.template_combo.setMaximumWidth(340)
        self.template_combo.setSizeAdjustPolicy(NoWheelComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.template_combo.setMinimumContentsLength(20)
        self.template_combo.activated.connect(self._on_template_chosen)
        self.save_tpl_btn = QPushButton("Guardar como plantilla nueva")
        self.save_tpl_btn.clicked.connect(self._save_template)
        self.copy_btn = QPushButton("Copiar estilo de…")
        self.copy_menu = QMenu(self)
        self.copy_btn.setMenu(self.copy_menu)
        self.copy_menu.aboutToShow.connect(self._fill_copy_menu)
        self.share_btn = QPushButton("Exportar / Importar")
        self.share_menu = QMenu(self)
        self.share_btn.setMenu(self.share_menu)
        self.share_menu.aboutToShow.connect(self._fill_share_menu)
        self._tpl_bar = bar
        self._tpl_narrow: bool | None = None
        self._place_template_bar(False)
        return bar

    def _place_template_bar(self, narrow: bool) -> None:
        """Una sola fila en ventanas anchas; en las angostas los botones pasan a una segunda fila."""
        if narrow == self._tpl_narrow:
            return
        self._tpl_narrow = narrow
        bar = self._tpl_bar
        for w in (self._tpl_label, self.template_combo, self.save_tpl_btn, self.copy_btn, self.share_btn):
            bar.removeWidget(w)
        for c in range(6):
            bar.setColumnStretch(c, 0)
        bar.addWidget(self._tpl_label, 0, 0)
        if narrow:
            bar.addWidget(self.template_combo, 0, 1, 1, 4)
            bar.addWidget(self.save_tpl_btn, 1, 0, 1, 2)
            bar.addWidget(self.copy_btn, 1, 2)
            bar.addWidget(self.share_btn, 1, 3)
            bar.setColumnStretch(4, 1)
        else:
            bar.addWidget(self.template_combo, 0, 1)
            bar.addWidget(self.save_tpl_btn, 0, 2)
            bar.addWidget(self.copy_btn, 0, 3)
            bar.addWidget(self.share_btn, 0, 4)
            bar.setColumnStretch(5, 1)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Una fila sólo si entra completa con la letra actual (el ancho depende de la escala del texto)
        row = (self._tpl_label, self.template_combo, self.save_tpl_btn, self.copy_btn, self.share_btn)
        needed = sum(w.sizeHint().width() for w in row) + self._tpl_bar.horizontalSpacing() * (len(row) - 1)
        margins = self.root.contentsMargins()
        self._place_template_bar(self.width() - margins.left() - margins.right() < needed)

    def _build_left(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        seg = QHBoxLayout()
        seg.setSpacing(6)
        self.seg_group = QButtonGroup(self)
        self.seg_group.setExclusive(True)
        for i, text in enumerate(("1 · Contenido", "2 · Estilo")):
            b = QPushButton(text)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setChecked(i == 0)
            self.seg_group.addButton(b, i)
            seg.addWidget(b)
        seg.addStretch(1)
        lay.addLayout(seg)

        self.left_stack = QStackedWidget()
        self.left_stack.setStyleSheet("QStackedWidget { background: transparent; }")  # el QSS global lo pintaba con el fondo principal
        self.left_stack.addWidget(self._build_input_tab())
        self.left_stack.addWidget(self._build_style_tab())
        self.seg_group.idClicked.connect(self.left_stack.setCurrentIndex)
        lay.addWidget(self.left_stack, 1)
        return panel

    def _build_input_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self.drop_zone = DropZone("Soltá archivos .md o .txt acá", "o hacé clic para elegirlos", multiple=True,
                                  extensions=md_pdf.TEXT_EXTENSIONS, filter_text=TEXT_FILTER)
        self.drop_zone.setMinimumHeight(64)
        self.drop_zone.setFixedHeight(68)
        self.drop_zone.files_dropped.connect(self.add_files)
        lay.addWidget(self.drop_zone)

        self.entry_list = QListWidget()
        self.entry_list.setObjectName("fileList")
        self.entry_list.setMaximumHeight(96)
        self.entry_list.currentRowChanged.connect(self._on_entry_changed)
        lay.addWidget(self.entry_list)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.example_btn = QPushButton("Cargar ejemplo")
        self.example_btn.clicked.connect(self._load_example)
        self.remove_btn = QPushButton("Quitar archivo")
        self.remove_btn.clicked.connect(self._remove_entry)
        self.clear_btn = self.danger_button("Limpiar todo")
        self.clear_btn.clicked.connect(self.reset)
        row.addWidget(self.example_btn)
        row.addWidget(self.remove_btn)
        row.addStretch(1)
        row.addWidget(self.clear_btn)
        lay.addLayout(row)

        self.editor = QPlainTextEdit()
        self.editor.setObjectName("previewText")
        self.editor.setPlaceholderText("Pegá o escribí tu texto Markdown acá…\n\n# Título\n\nUn párrafo con **negrita**.")
        self.editor.setTabStopDistance(32)
        self.editor.textChanged.connect(self._on_text_changed)
        lay.addWidget(self.editor, 1)
        self._rebuild_entry_list()
        return tab

    def _build_style_tab(self) -> QWidget:
        self.style_note = QLabel("")
        self.style_note.setObjectName("summary")
        self.style_note.setWordWrap(True)

        holder = QWidget()
        holder.setObjectName("optionsHolder")
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 0, 14, 0)
        lay.setSpacing(10)
        lay.addWidget(self.style_note)

        # --- Tipografía
        self.font_combo = CenteredComboBox()
        for key, label in md_pdf.FONTS.items():
            self.font_combo.addItem(label, key)
        self.size_spin = _spin(*md_pdf.BASE_PT_RANGE, 0.5, 1, " pt")
        self.lh_spin = _spin(*md_pdf.LINE_HEIGHT_RANGE, 0.05, 2)
        lay.addWidget(self._section("Tipografía", [("Familia", self.font_combo), ("Tamaño base", self.size_spin),
                                                  ("Interlineado", self.lh_spin)]))

        # --- Colores
        self.accent_field = ColorField(md_pdf.ACCENT_PRESETS, self._style.accent)
        self.text_field = ColorField(md_pdf.TEXT_PRESETS, self._style.text_color)
        self.heading_combo = CenteredComboBox()
        for key, label in md_pdf.HEADINGS.items():
            self.heading_combo.addItem(label, key)
        lay.addWidget(self._section("Colores y títulos", [("Títulos / acento", self.accent_field),
                                                         ("Color del texto", self.text_field),
                                                         ("Estilo de títulos", self.heading_combo)]))

        # --- Página
        self.size_combo = CenteredComboBox()
        for name in md_pdf.PAGE_SIZES:
            self.size_combo.addItem(name, name)
        self.margin_combo = CenteredComboBox()
        for label, (mv, mh) in md_pdf.MARGINS.items():
            self.margin_combo.addItem(label, f"{mv},{mh}")
        self.header_edit = QLineEdit()
        self.header_edit.setPlaceholderText("Encabezado (opcional; {titulo} = título del documento)")
        self.footer_edit = QLineEdit()
        self.footer_edit.setPlaceholderText("Pie de página (opcional)")
        self.numbers_check = QCheckBox("Numerar páginas («Página X de Y»)")
        self.rule_check = QCheckBox("Línea divisoria en encabezado y pie")
        lay.addWidget(self._section("Página", [("Tamaño", self.size_combo), ("Márgenes", self.margin_combo),
                                              ("Encabezado", self.header_edit), ("Pie", self.footer_edit)],
                                    extra=[self.numbers_check, self.rule_check]))

        # --- Bloques
        self.code_check = QCheckBox("Bloques de código en caja resaltada")
        self.zebra_check = QCheckBox("Tablas con filas alternadas (cebra)")
        self.compact_check = QCheckBox("Listas con sangría reducida")
        lay.addWidget(self._section("Bloques", [], extra=[self.code_check, self.zebra_check, self.compact_check]))
        lay.addStretch(1)

        for sig in (self.font_combo.currentIndexChanged, self.heading_combo.currentIndexChanged,
                    self.size_combo.currentIndexChanged, self.margin_combo.currentIndexChanged,
                    self.size_spin.valueChanged, self.lh_spin.valueChanged, self.header_edit.textChanged,
                    self.footer_edit.textChanged, self.numbers_check.toggled, self.rule_check.toggled,
                    self.code_check.toggled, self.zebra_check.toggled, self.compact_check.toggled, self.accent_field.changed,
                    self.text_field.changed):
            sig.connect(self._on_style_edited)

        scroll = QScrollArea()
        scroll.setObjectName("optionsScroll")
        scroll.viewport().setAutoFillBackground(False)  # sin el bloque de fondo desalineado detrás de «Plantilla base»
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } "
                             "QScrollArea > QWidget > QWidget { background: transparent; }")
        holder.setStyleSheet("background: transparent;")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(holder)
        return scroll

    @staticmethod
    def _section(title: str, rows: list[tuple[str, QWidget]], extra: list[QWidget] | None = None) -> QFrame:
        box = QFrame()
        box.setObjectName("panel")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(8)
        head = QLabel(title)
        head.setObjectName("panelTitle")
        lay.addWidget(head)
        if rows:
            grid = QGridLayout()
            grid.setHorizontalSpacing(12)
            grid.setVerticalSpacing(8)
            r = 0
            for label, widget in rows:
                name = QLabel(label)
                name.setObjectName("summary")
                if isinstance(widget, ColorField):  # demasiado ancho para ir al costado: etiqueta arriba
                    grid.addWidget(name, r, 0, 1, 2)
                    grid.addWidget(widget, r + 1, 0, 1, 2)
                    r += 2
                elif isinstance(widget, (QComboBox, QDoubleSpinBox)):  # selectores: ancho equilibrado, no estirados
                    widget.setMinimumWidth(210)
                    grid.addWidget(name, r, 0)
                    grid.addWidget(widget, r, 1, Qt.AlignmentFlag.AlignLeft)
                    r += 1
                else:
                    grid.addWidget(name, r, 0)
                    grid.addWidget(widget, r, 1)
                    r += 1
            grid.setColumnStretch(1, 1)
            lay.addLayout(grid)
        for w in extra or []:
            lay.addWidget(w)
        return box

    def _build_preview(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        head = QLabel("Vista previa")
        head.setObjectName("panelTitle")
        top = QHBoxLayout()
        top.setSpacing(4)
        top.addWidget(head)
        top.addStretch(1)
        self.zoom_group = QButtonGroup(self)
        self.zoom_group.setExclusive(True)
        for i, (text, zoom) in enumerate((("Ajustar", None), ("100 %", 1.0), ("130 %", 1.3))):
            b = QPushButton(text)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setChecked(zoom is None)
            b.setToolTip("Hoja completa en el panel" if zoom is None
                         else f"Tamaño real al {text}: desplazá con la rueda o arrastrando la hoja")
            self.zoom_group.addButton(b, i)
            top.addWidget(b)
        self._zoom_values = [None, 1.0, 1.3]
        self.zoom_group.idClicked.connect(self._on_zoom)
        lay.addLayout(top)
        self.preview = PagePreview()
        self.preview_scroll = QScrollArea()
        self.preview_scroll.setObjectName("optionsScroll")
        self.preview_scroll.viewport().setAutoFillBackground(False)
        self.preview_scroll.setWidgetResizable(True)
        self.preview_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.preview_scroll.setWidget(self.preview)
        self.preview.attach_scroll(self.preview_scroll)
        self.loader = ThemedLoaderWidget("Procesando documento…", self.preview_scroll)
        self.preview_scroll.installEventFilter(self)  # el overlay acompaña el tamaño del panel
        self._loader_timer = QTimer(self)  # evita parpadeos en renders cortos: aparece si tarda más de ~250 ms
        self._loader_timer.setSingleShot(True)
        self._loader_timer.setInterval(250)
        self._loader_timer.timeout.connect(self._show_loader)
        lay.addWidget(self.preview_scroll, 1)
        self.prev_btn = QPushButton("‹ Anterior")
        self.prev_btn.clicked.connect(lambda: self._go(-1))
        self.next_btn = QPushButton("Siguiente ›")
        self.next_btn.clicked.connect(lambda: self._go(1))
        for b in (self.prev_btn, self.next_btn):
            b.setStyleSheet("padding: 8px 10px;")
        self.page_label = QLabel("—")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nav = QHBoxLayout()
        nav.setSpacing(8)
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.page_label, 1)
        nav.addWidget(self.next_btn)
        lay.addLayout(nav)
        return panel

    # ================================================================== indicador de carga
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.preview_scroll and event.type() == QEvent.Type.Resize:
            self.loader.setGeometry(self.preview_scroll.rect())
        return super().eventFilter(obj, event)

    def _busy_text(self) -> str | None:
        if self._load is not None:
            return "Leyendo el archivo…"
        if self._task is not None:
            return "Exportando el PDF…"
        if self._gen is not None:
            return "Procesando documento…"
        return None

    def _update_loader(self) -> None:
        text = self._busy_text()
        if text is None:
            self._loader_timer.stop()
            self.loader.hide()
        elif self.loader.isVisible():
            self.loader.set_text(text)
        elif not self._loader_timer.isActive():
            self._loader_timer.start()

    def _show_loader(self) -> None:
        text = self._busy_text()
        if text is not None:
            self.loader.setGeometry(self.preview_scroll.rect())
            self.loader.set_text(text)
            self.loader.raise_()
            self.loader.show()

    # ================================================================== estilo ⇄ controles
    def _style_from_controls(self) -> Style:
        return Style(
            font=self.font_combo.currentData(),
            base_pt=self.size_spin.value(),
            line_height=self.lh_spin.value(),
            accent=self.accent_field.value(),
            text_color=self.text_field.value(),
            heading_style=self.heading_combo.currentData(),
            page_size=self.size_combo.currentData(),
            margin_mm=int(str(self.margin_combo.currentData()).split(",")[0]),
            margin_h_mm=(lambda p: 0 if p[0] == p[1] else int(p[1]))(str(self.margin_combo.currentData()).split(",")),
            header_text=self.header_edit.text().strip(),
            footer_text=self.footer_edit.text().strip(),
            page_numbers=self.numbers_check.isChecked(),
            header_rule=self.rule_check.isChecked(),
            code_box=self.code_check.isChecked(),
            table_zebra=self.zebra_check.isChecked(),
            compact=self.compact_check.isChecked(),
        )

    def _apply_style_to_controls(self, s: Style) -> None:
        self._syncing = True
        try:
            self.font_combo.setCurrentIndex(max(0, self.font_combo.findData(s.font)))
            self.size_spin.setValue(s.base_pt)
            self.lh_spin.setValue(s.line_height)
            self.accent_field.set_value(s.accent)
            self.text_field.set_value(s.text_color)
            self.heading_combo.setCurrentIndex(max(0, self.heading_combo.findData(s.heading_style)))
            self.size_combo.setCurrentIndex(max(0, self.size_combo.findData(s.page_size)))
            i = self.margin_combo.findData(f"{s.margin_mm},{s.mx_mm}")
            if i < 0:  # margen personalizado (de una plantilla importada): se muestra el más cercano
                def dist(k: int) -> int:
                    mv, mh = (int(x) for x in str(self.margin_combo.itemData(k)).split(","))
                    return abs(mv - s.margin_mm) + abs(mh - s.mx_mm)

                i = min(range(self.margin_combo.count()), key=dist)
            self.margin_combo.setCurrentIndex(i)
            self.header_edit.setText(s.header_text)
            self.footer_edit.setText(s.footer_text)
            self.numbers_check.setChecked(s.page_numbers)
            self.rule_check.setChecked(s.header_rule)
            self.code_check.setChecked(s.code_box)
            self.zebra_check.setChecked(s.table_zebra)
            self.compact_check.setChecked(s.compact)
        finally:
            self._syncing = False
        self._style = self._style_from_controls()

    def _on_style_edited(self, *_args) -> None:
        if self._syncing:
            return
        self._style = self._style_from_controls()
        self._modified = self._style != md_pdf.all_styles().get(self._base_name)
        self._update_note()
        self._schedule_preview()

    def _update_note(self) -> None:
        extra = " · con cambios sin guardar (usá «Guardar como plantilla nueva»)" if self._modified else ""
        self.style_note.setText(f"Plantilla base: {self._base_name}{extra}")

    # ================================================================== plantillas
    def _reload_template_combo(self, select: str | None = None) -> None:
        names = list(md_pdf.all_styles())
        user = set(md_pdf.list_user_templates())
        self.template_combo.blockSignals(True)
        self.template_combo.clear()
        for n in names:
            self.template_combo.addItem(n if n not in user else f"★ {n}", n)
        i = self.template_combo.findData(select or self._base_name)
        self.template_combo.setCurrentIndex(max(0, i))
        self.template_combo.blockSignals(False)
        self._base_name = self.template_combo.currentData()
        self._modified = self._style != md_pdf.all_styles().get(self._base_name)
        self._update_note()

    def _on_template_chosen(self, _index: int) -> None:
        name = self.template_combo.currentData()
        try:
            style = md_pdf.get_style(name)
        except PdfError as exc:
            self._set_status(str(exc), "error")
            self._reload_template_combo()
            return
        self._base_name = name
        self._apply_style_to_controls(style)
        self._modified = False
        self._update_note()
        self._schedule_preview(immediate=True)
        try:  # recuerda la última plantilla elegida (sólo ante una acción del usuario)
            themes.save_config(md_template=name)
        except OSError:
            pass

    def _save_template(self) -> None:
        suggested = "" if self._base_name in md_pdf.PRESETS else self._base_name
        name, ok = QInputDialog.getText(self, "Guardar plantilla", "Nombre de la plantilla:", text=suggested)
        if not ok:
            return
        name = md_pdf.clean_template_name(name)
        if not name:
            self._set_status("Escribí un nombre para la plantilla.", "error")
            return
        if name in md_pdf.PRESETS:
            self._set_status(f"«{name}» es un estilo incorporado: elegí otro nombre.", "error")
            return
        if name in md_pdf.list_user_templates():
            r = QMessageBox.question(self, "Reemplazar plantilla", f"Ya existe la plantilla «{name}». ¿Reemplazarla?")
            if r != QMessageBox.StandardButton.Yes:
                return
        try:
            saved = md_pdf.save_template(name, self._style_from_controls())
        except (OSError, ValueError) as exc:
            self._set_status(f"No se pudo guardar la plantilla: {exc}", "error")
            return
        self._reload_template_combo(saved)
        self._style = self._style_from_controls()
        self._modified = False
        self._update_note()
        self._set_status(f"✔ Plantilla «{saved}» guardada: ya está disponible en el selector.", "success")

    def _fill_copy_menu(self) -> None:
        self.copy_menu.clear()
        user = set(md_pdf.list_user_templates())
        for n in md_pdf.all_styles():
            act = self.copy_menu.addAction(n if n not in user else f"★ {n}")
            act.triggered.connect(lambda _=False, name=n: self._copy_style_from(name))

    def _copy_style_from(self, name: str) -> None:
        try:
            style = md_pdf.get_style(name)
        except PdfError as exc:
            self._set_status(str(exc), "error")
            return
        self._apply_style_to_controls(style)
        self._on_style_edited()
        self._schedule_preview(immediate=True)
        self._set_status(f"Se copiaron los parámetros de «{name}» como base de tu estilo.", "info")

    def _fill_share_menu(self) -> None:
        self.share_menu.clear()
        self.share_menu.addAction("Exportar plantilla actual (.json)…").triggered.connect(self._export_template)
        self.share_menu.addAction("Importar plantilla (.json)…").triggered.connect(self._import_template)
        self.share_menu.addSeparator()
        user = md_pdf.list_user_templates()
        act = self.share_menu.addAction(f"Eliminar plantilla «{self._base_name}»")
        act.setEnabled(self._base_name in user)
        act.triggered.connect(self._delete_template)

    def _export_template(self) -> None:
        name = self._base_name
        path, _ = QFileDialog.getSaveFileName(self, "Exportar plantilla", f"{name}.json", "Plantilla (*.json)")
        if not path:
            return
        try:
            md_pdf.export_template(name, self._style_from_controls(), path)
        except OSError as exc:
            self._set_status(f"No se pudo exportar: {exc}", "error")
            return
        self._set_status(f"✔ Plantilla exportada a «{Path(path).name}».", "success")

    def _import_template(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Importar plantilla", "", "Plantilla (*.json)")
        if not path:
            return
        try:
            name, style = md_pdf.import_template(path)
        except PdfError as exc:
            self._set_status(str(exc), "error")
            return
        existing = md_pdf.list_user_templates()
        if name in md_pdf.PRESETS or name in existing:
            if name in existing:
                r = QMessageBox.question(self, "Plantilla existente",
                                         f"Ya existe «{name}». ¿Reemplazarla? (No = guardarla con otro nombre)",
                                         QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                                         | QMessageBox.StandardButton.Cancel)
                if r == QMessageBox.StandardButton.Cancel:
                    return
                rename = r == QMessageBox.StandardButton.No
            else:
                rename = True
            if rename:
                new, ok = QInputDialog.getText(self, "Importar plantilla", "Nombre para la plantilla importada:",
                                               text=f"{name} (importada)")
                new = md_pdf.clean_template_name(new)
                if not ok or not new:
                    return
                name = new
        try:
            saved = md_pdf.save_template(name, style)
        except (OSError, ValueError) as exc:
            self._set_status(f"No se pudo importar: {exc}", "error")
            return
        self._reload_template_combo(saved)
        self._apply_style_to_controls(style)
        self._modified = False
        self._update_note()
        self._schedule_preview(immediate=True)
        self._set_status(f"✔ Plantilla «{saved}» importada.", "success")

    def _delete_template(self) -> None:
        name = self._base_name
        if name not in md_pdf.list_user_templates():
            return
        r = QMessageBox.question(self, "Eliminar plantilla", f"¿Eliminar la plantilla «{name}»? No se puede deshacer.")
        if r != QMessageBox.StandardButton.Yes:
            return
        md_pdf.delete_template(name)
        self._reload_template_combo(md_pdf.DEFAULT_PRESET)
        self._apply_style_to_controls(md_pdf.PRESETS[md_pdf.DEFAULT_PRESET])
        self._modified = False
        self._update_note()
        self._schedule_preview(immediate=True)
        self._set_status(f"Plantilla «{name}» eliminada.", "info")

    # ================================================================== contenido
    def _rebuild_entry_list(self) -> None:
        self.entry_list.blockSignals(True)
        self.entry_list.clear()
        for e in self._entries:
            self.entry_list.addItem(QListWidgetItem(e.name))
        self.entry_list.setCurrentRow(self._current)
        self.entry_list.blockSignals(False)
        self._set_editor_text(self._entries[self._current].text)

    def _set_editor_text(self, text: str) -> None:
        self._loading_editor = True
        self.editor.setPlainText(text)
        self._loading_editor = False

    def _on_entry_changed(self, row: int) -> None:
        if row < 0 or row >= len(self._entries):
            return
        self._current = row
        self._set_editor_text(self._entries[row].text)
        self._schedule_preview(immediate=True)
        self._refresh()

    def _on_text_changed(self) -> None:
        if self._loading_editor:
            return
        self._entries[self._current].text = self.editor.toPlainText()
        self._clear_result()
        self._schedule_preview()
        self._refresh()

    def add_files(self, paths: list[str]) -> None:
        """Lee los archivos en un hilo (los .md enormes no congelan la ventana) y luego los agrega a la lista."""
        if self._task is not None or self._load is not None:
            return
        errors: list[str] = []
        todo: list[Path] = []
        known = {e.path for e in self._entries}
        for path in paths:
            p = Path(path)
            if p.suffix.lower() not in md_pdf.TEXT_EXTENSIONS:
                errors.append(f"«{p.name}» no es un archivo .md ni .txt.")
            elif str(p) not in known:
                todo.append(p)
        if not todo:
            self._clear_result()
            self._set_status(chr(10).join(errors), "error" if errors else "info")
            return

        def job(_cb):
            loaded: list[tuple[str, str, str]] = []
            errs: list[str] = []
            for p in todo:
                try:
                    loaded.append((p.name, str(p), md_pdf.read_text_file(p)))
                except OSError as exc:
                    errs.append(f"No se pudo leer «{p.name}»: {exc}")
            return loaded, errs

        worker = TaskWorker(job, self)
        worker.succeeded.connect(lambda res, e=errors: self._on_files_loaded(res, e))
        worker.failed.connect(lambda m: self._set_status(f"No se pudo leer el archivo: {m}", "error"))
        worker.finished.connect(lambda w=worker: self._load_finished(w))
        self._load = worker
        self._set_status("Leyendo archivos…")
        self._refresh()
        worker.start()
        self._update_loader()

    def _load_finished(self, worker: TaskWorker) -> None:
        if self._load is worker:
            self._load = None
        worker.deleteLater()
        self._refresh()
        self._update_loader()

    def _on_files_loaded(self, result, errors: list[str]) -> None:
        loaded, errs = result
        errors = errors + errs
        only_blank = len(self._entries) == 1 and self._entries[0].path is None and not self._entries[0].text.strip()
        added = 0
        for name, path, text in loaded:
            if any(e.path == path for e in self._entries):
                continue
            if only_blank:
                self._entries.clear()
                only_blank = False
            self._entries.append(Entry(name, path, text))
            added += 1
        if added:
            self._current = len(self._entries) - added  # muestra el primero de los agregados
            self._rebuild_entry_list()
            self._schedule_preview(immediate=True)
        self._clear_result()
        self._set_status(chr(10).join(errors), "error" if errors else "info")

    def _load_example(self) -> None:
        if self._task is not None:
            return
        entry = self._entries[self._current]
        if entry.text.strip() and entry.text != md_pdf.EXAMPLE_MARKDOWN:
            r = QMessageBox.question(self, "Cargar ejemplo", "Esto reemplaza el texto actual. ¿Continuar?")
            if r != QMessageBox.StandardButton.Yes:
                return
        entry.text = md_pdf.EXAMPLE_MARKDOWN
        self._set_editor_text(entry.text)
        self._clear_result()
        self._schedule_preview(immediate=True)
        self._refresh()

    def _remove_entry(self) -> None:
        if self._task is not None or len(self._entries) <= 1:
            return
        del self._entries[self._current]
        self._current = max(0, min(self._current, len(self._entries) - 1))
        self._rebuild_entry_list()
        self._schedule_preview(immediate=True)
        self._refresh()

    # ================================================================== vista previa
    def _schedule_preview(self, immediate: bool = False) -> None:
        if immediate:
            self._timer.stop()
            self._generate_preview()
        else:
            self._timer.start()

    def _generate_preview(self) -> None:
        entry = self._entries[self._current]
        if not entry.text.strip():
            self._close_doc()
            self.preview.set_message(EMPTY_PREVIEW)
            self._update_nav()
            return
        if self._gen is not None:  # ya hay una generación en curso: se aborta y se repite al terminar con lo último
            self._gen_dirty = True
            if self._gen_cancel is not None:
                self._gen_cancel.set()
            return
        text, style = entry.text, self._style
        base = Path(entry.path).parent if entry.path else None
        cancel = threading.Event()
        stem, from_file = Path(entry.name).stem, entry.path is not None
        worker = TaskWorker(lambda _cb: md_pdf.render_pdf_bytes(text, style, base, stem, from_file, cancel.is_set), self)
        worker.succeeded.connect(lambda data, c=cancel: self._on_preview_ready(data, c))
        worker.failed.connect(lambda msg, c=cancel: self._on_preview_failed(msg, c))
        worker.finished.connect(lambda w=worker: self._gen_finished(w))
        self._gen, self._gen_cancel = worker, cancel
        self._gen_dirty = False
        worker.start()
        self._update_loader()

    def _gen_finished(self, worker: TaskWorker) -> None:
        if self._gen is worker:
            self._gen, self._gen_cancel = None, None
        worker.deleteLater()
        if self._gen_dirty:
            self._gen_dirty = False
            self._generate_preview()
        self._update_loader()

    def _on_preview_ready(self, data: bytes, cancel: threading.Event | None = None) -> None:
        if self._gen_dirty or (cancel is not None and cancel.is_set()) or not self._entries[self._current].text.strip():
            return  # quedó vieja: se descarta
        page = self._page
        self._close_doc()
        try:
            self._doc = pymupdf.open("pdf", data)
        except Exception as exc:  # noqa: BLE001
            self.preview.set_message(f"No se pudo mostrar la vista previa: {exc}")
            return
        self._page = max(0, min(page, self._doc.page_count - 1))
        self._render_page()

    def _on_preview_failed(self, message: str, cancel: threading.Event | None = None) -> None:
        if self._gen_dirty or (cancel is not None and cancel.is_set()):
            return  # render abortado a propósito (o error de una versión vieja): lo que vale es el siguiente
        self.preview.set_message(f"No se pudo generar la vista previa:\n{message}", keep_image=True)

    def _close_doc(self) -> None:
        if self._doc is not None:
            self._doc.close()
            self._doc = None
        self._page = 0

    def _on_zoom(self, index: int) -> None:
        self.preview.set_zoom(self._zoom_values[index])

    def _render_page(self) -> None:
        if self._doc is None:
            self.preview.set_image(None)
        else:
            t = render_page(self._doc, self._page, PREVIEW_PX)
            r = self._doc[self._page].rect
            image = QImage(t.samples, t.width, t.height, t.stride, QImage.Format.Format_RGB888).copy()
            self.preview.set_image(image, (r.width, r.height))  # reemplaza (y libera) el pixmap anterior
            del image, t
            gc.collect()
        self._update_nav()

    def _go(self, delta: int) -> None:
        if self._doc is None:
            return
        self._page = max(0, min(self._doc.page_count - 1, self._page + delta))
        self._render_page()

    def _update_nav(self) -> None:
        n = self._doc.page_count if self._doc is not None else 0
        self.page_label.setText(f"Página {self._page + 1} de {n}" if n else "—")
        self.prev_btn.setEnabled(n > 0 and self._page > 0)
        self.next_btn.setEnabled(n > 0 and self._page < n - 1)

    # ================================================================== exportación
    def _start(self) -> None:
        if self._task is not None:
            return
        items = [e for e in self._entries if e.text.strip()]
        if not items:
            self._set_status("No hay texto para convertir.", "error")
            return
        style = self._style_from_controls()
        if len(items) == 1:
            e = items[0]
            stem = Path(e.name).stem if e.path else "documento"
            start_dir = str(output.resolve(Path(e.path).parent if e.path else Path.home() / "Documents"))
            dst, _ = QFileDialog.getSaveFileName(self, "Guardar PDF", str(Path(start_dir) / f"{stem}.pdf"),
                                                 "PDF (*.pdf)")
            if not dst:
                return
            targets = [(e, Path(dst))]
            self._open_dir = str(Path(dst).parent)
        else:
            folder = QFileDialog.getExistingDirectory(self, "Carpeta de destino",
                                                      str(output.resolve(Path(items[0].path).parent if items[0].path else Path.home() / "Documents")))
            if not folder:
                return
            targets, used = [], set()
            for e in items:
                stem = Path(e.name).stem if e.path else "documento"
                dst = unique_path(Path(folder) / f"{stem}.pdf")
                n = 1
                while str(dst) in used:  # dos entradas con el mismo nombre dentro del mismo lote
                    dst = unique_path(Path(folder) / f"{stem} ({n}).pdf")
                    n += 1
                used.add(str(dst))
                targets.append((e, dst))
            self._open_dir = folder

        def job(progress):
            results = []
            for i, (e, dst) in enumerate(targets, start=1):
                try:
                    base = Path(e.path).parent if e.path else None
                    pages = md_pdf.export_pdf(e.text, dst, style, base, Path(e.name).stem, e.path is not None)
                    results.append((str(dst), pages, None))
                except Exception as exc:  # noqa: BLE001 - un archivo malo no frena el lote
                    results.append((None, 0, f"{e.name}: {exc}"))
                progress(i, len(targets))
            return results

        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Generando PDF…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(job, self)
        task.progress.connect(lambda done, total: (self.progress.setRange(0, total), self.progress.setValue(done)))
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo exportar: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()
        self._update_loader()

    def _on_done(self, results: list) -> None:
        ok = [r for r in results if r[2] is None]
        bad = [r[2] for r in results if r[2] is not None]
        if ok:
            pages = sum(r[1] for r in ok)
            msg = (f"✔ «{Path(ok[0][0]).name}» · {plural(pages, 'página', 'páginas')}" if len(ok) == 1
                   else f"✔ {plural(len(ok), 'PDF creado', 'PDF creados')} · {plural(pages, 'página', 'páginas')}")
            if bad:
                msg += f" · {len(bad)} con error: " + "; ".join(bad)
            self._set_status(msg, "success" if not bad else "info")
            self.open_btn.setVisible(True)
            if len(ok) == 1:
                self.set_chain_path(ok[0][0])
        else:
            self._set_status("No se pudo exportar: " + "; ".join(bad), "error")

    def _task_finished(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.deleteLater()
        self.progress.setVisible(False)
        self._refresh()
        self._update_loader()

    def _open_folder(self) -> None:
        if self._open_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._open_dir))

    # ================================================================== estado
    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _clear_result(self) -> None:
        self.open_btn.setVisible(False)
        self.set_chain_path(None)

    def _refresh(self) -> None:
        idle = self._task is None and self._load is None
        has_text = any(e.text.strip() for e in self._entries)
        self.run_btn.setEnabled(idle and has_text)
        self.run_btn.setText("Exportar PDF" if sum(bool(e.text.strip()) for e in self._entries) <= 1
                             else f"Exportar {sum(bool(e.text.strip()) for e in self._entries)} PDF")
        self.remove_btn.setEnabled(idle and len(self._entries) > 1)
        self.clear_btn.setEnabled(idle)
        self.example_btn.setEnabled(idle)
        self.drop_zone.setEnabled(idle)
        self.entry_list.setEnabled(idle)
        self.entry_list.setVisible(len(self._entries) > 1)

    # ================================================================== BaseView
    def load_path(self, path: str) -> None:
        if Path(path).suffix.lower() in md_pdf.TEXT_EXTENSIONS:
            self.add_files([path])
        else:
            self._set_status("Esta herramienta convierte archivos .md o .txt; para PDF usá las demás herramientas.",
                             "error")

    def reset(self) -> None:
        if self._task is not None or self._load is not None:
            return
        self._timer.stop()
        self._entries = [Entry("Texto pegado", None, "")]
        self._current = 0
        self._rebuild_entry_list()
        self._reload_template_combo(md_pdf.DEFAULT_PRESET)
        self._apply_style_to_controls(md_pdf.PRESETS[md_pdf.DEFAULT_PRESET])
        self._modified = False
        self._update_note()
        self.seg_group.button(0).setChecked(True)
        self.left_stack.setCurrentIndex(0)
        self._close_doc()
        self.preview.set_message(EMPTY_PREVIEW)
        self._update_nav()
        self._set_status("")
        self._clear_result()
        self.progress.setVisible(False)
        self._refresh()

    def on_theme_changed(self, theme) -> None:
        self.preview.update()
        for sw in self.accent_field.findChildren(QWidget) + self.text_field.findChildren(QWidget):
            sw.update()

    def shutdown(self) -> None:
        self._timer.stop()
        self._gen_dirty = False
        if self._gen_cancel is not None:
            self._gen_cancel.set()  # aborta el render de la vista previa: el cierre no espera a que termine
        if self._gen is not None:
            try:
                self._gen.succeeded.disconnect()
                self._gen.failed.disconnect()
            except (TypeError, RuntimeError):
                pass
            self._gen.wait(5000)
        if self._task is not None:
            self._task.wait(30000)
        if self._load is not None:
            self._load.wait(30000)
        self.loader.hide()
        self._close_doc()
        self.preview.set_image(None)
        gc.collect()
