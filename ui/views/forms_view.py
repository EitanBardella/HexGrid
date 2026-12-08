"""Herramienta «Rellenar y Anotar»: completar campos de formulario (AcroForm) y anotar a mano cualquier PDF."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core import forms, output
from core.forms import Annot, FormField
from core.metrics import RunMetrics
from core.ocr import OcrCancelled
from core.pdf_engine import PdfError, format_size, info_from_doc, open_pdf, render_page, unique_path
from ui import icons
from ui.text import plural
from ui.views.base import BaseView
from ui.widgets.fit_width import fit_width
from ui.widgets.color_field import ColorField
from ui.widgets.drop_zone import DropZone
from ui.widgets.elided_label import ElidedLabel
from ui.widgets.no_wheel_combo import NoWheelComboBox
from ui.widgets.page_annot_viewer import (
    TOOL_CHECK,
    TOOL_CROSS,
    TOOL_HIGHLIGHT,
    TOOL_MOVE,
    TOOL_TEXT,
    PageAnnotViewer,
)
from ui.widgets.themed_progress import ThemedProgressBar
from ui.workers import TaskWorker

VIEW_RES = 1800  # lado mayor (px) con el que se renderiza la página en el visor
TOOLS = [(TOOL_MOVE, "Mover"), (TOOL_TEXT, "Texto"), (TOOL_HIGHLIGHT, "Resaltar"), (TOOL_CHECK, "✓  Tilde"), (TOOL_CROSS, "✗  Cruz")]
TOOL_HINTS = {
    TOOL_MOVE: "Hacé clic en una anotación para seleccionarla y arrastrala para moverla. Doble clic en un texto lo edita. "
               "Supr la quita y Ctrl + Z deshace.",
    TOOL_TEXT: "Hacé clic en la página donde va el texto y escribí. Enter lo confirma; Mayús + Enter agrega otra línea.",
    TOOL_HIGHLIGHT: "Arrastrá sobre la página para resaltar una zona.",
    TOOL_CHECK: "Hacé clic en la página para poner un tilde.",
    TOOL_CROSS: "Hacé clic en la página para poner una cruz.",
}
TEXT_PRESETS = ["#000000", "#1D4ED8", "#C62828", "#15803D", "#6D28D9"]
HIGHLIGHT_PRESETS = ["#FFEB3B", "#A5F3A5", "#FF9ECF", "#8EE0FF", "#FFB066"]
MARK_PRESETS = ["#C62828", "#15803D", "#000000", "#1D4ED8", "#6D28D9"]


class FormsView(BaseView):
    tool_key = "forms"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Rellenar y Anotar",
            "Completá los campos de un formulario o escribí, resaltá y tildá sobre cualquier PDF, incluso un escaneo.",
            parent,
        )
        self._doc = None
        self._path: str | None = None
        self._page = 0
        self._fields: list[FormField] = []
        self._orig: dict[str, str | bool] = {}
        self._editors: dict[str, tuple[QWidget, object]] = {}  # clave → (editor, función que lee su valor)
        self._focus_editor_key: dict[int, str] = {}
        self._task: TaskWorker | None = None
        self._cancel: threading.Event | None = None
        self._open_dir: str | None = None
        self._tool_color = {TOOL_TEXT: forms.DEFAULT_TEXT_COLOR, TOOL_HIGHLIGHT: forms.DEFAULT_HIGHLIGHT_COLOR,
                            TOOL_CHECK: forms.DEFAULT_MARK_COLOR, TOOL_CROSS: forms.DEFAULT_MARK_COLOR}
        self._tool = TOOL_MOVE
        self._syncing = False

        body = QHBoxLayout()
        body.setSpacing(16)
        body.addLayout(self._build_viewer_column(), 1)
        body.addWidget(self._build_panel())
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
        self.cancel_btn = QPushButton("Cancelar")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self._cancel_run)
        self.run_btn = QPushButton("Guardar PDF")
        self.run_btn.setObjectName("primary")
        self.run_btn.setIcon(icons.icon("forms", "#ffffff"))
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.cancel_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)
        self._set_tool(TOOL_MOVE)
        self._refresh()

    # ------------------------------------------------------------------------------------------ construcción
    def _build_viewer_column(self) -> QVBoxLayout:
        self.drop_zone = DropZone("Soltá un PDF acá", "o hacé clic para elegirlo", multiple=False)
        self.drop_zone.files_dropped.connect(lambda paths: self.load_file(paths[0]))
        self.viewer = PageAnnotViewer()
        self.viewer.annots_changed.connect(self._on_annots_changed)
        self.viewer.selection_changed.connect(self._on_selection)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.drop_zone)
        self.stack.addWidget(self.viewer)

        self.prev_btn = QPushButton("‹  Anterior")
        self.prev_btn.clicked.connect(lambda: self._go(-1))
        self.next_btn = QPushButton("Siguiente  ›")
        self.next_btn.clicked.connect(lambda: self._go(1))
        self.page_label = QLabel("—")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_label.setMinimumWidth(136)
        self.file_label = ElidedLabel("Ningún archivo cargado", keep_meta=True)  # nunca ensancha la vista
        self.file_label.setObjectName("summary")
        self.close_btn = self.close_file_button()
        self.close_btn.clicked.connect(self.reset)
        nav = QHBoxLayout()
        nav.setSpacing(8)
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.page_label)
        nav.addWidget(self.next_btn)
        nav.addStretch(1)
        info = QHBoxLayout()  # archivo y «Cerrar» en su propia fila: la columna del visor no se ensancha
        info.setSpacing(8)
        info.addWidget(self.file_label, 1)
        info.addWidget(self.close_btn)
        col = QVBoxLayout()
        col.setSpacing(10)
        col.addWidget(self.stack, 1)
        col.addLayout(nav)
        col.addLayout(info)
        return col

    def _build_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        fit_width(panel, 324)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        tabs = QHBoxLayout()
        tabs.setSpacing(6)
        self.tab_group = QButtonGroup(self)
        self.tab_group.setExclusive(True)
        for i, label in enumerate(("Campos", "Anotaciones")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setObjectName("segment")
            self.tab_group.addButton(b, i)
            tabs.addWidget(b)
        self.tab_group.button(1).setChecked(True)
        self.tab_group.idClicked.connect(self._on_tab)
        lay.addLayout(tabs)
        self.panel_stack = QStackedWidget()
        self.panel_stack.setStyleSheet("QStackedWidget { background: transparent; }")  # que se vea el fondo del panel
        self.panel_stack.addWidget(self._build_fields_page())
        self.panel_stack.addWidget(self._build_annot_page())
        self.panel_stack.setCurrentIndex(1)
        lay.addWidget(self.panel_stack, 1)
        return panel

    def _on_tab(self, index: int) -> None:
        self.panel_stack.setCurrentIndex(index)
        if index == 1:
            self.viewer.set_focus_rect(None)  # el contorno de un campo sólo se muestra en la pestaña de campos

    def _build_fields_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(8)
        self.fields_hint = QLabel("")
        self.fields_hint.setObjectName("summary")
        self.fields_hint.setWordWrap(True)
        lay.addWidget(self.fields_hint)
        self.fields_host = QWidget()
        self.fields_host.setObjectName("optionsHolder")
        self.fields_lay = QVBoxLayout(self.fields_host)
        self.fields_lay.setContentsMargins(0, 0, 6, 0)
        self.fields_lay.setSpacing(8)
        self.fields_lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setObjectName("optionsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self.fields_host)
        lay.addWidget(scroll, 1)
        self.flatten_check = QCheckBox("Aplanar formulario al guardar")
        self.flatten_check.setToolTip("Los datos quedan como contenido fijo de la página: ya no se pueden alterar.")
        self.flatten_hint = QLabel("Los datos quedan fijos en la página y los campos dejan de ser editables.")
        self.flatten_hint.setObjectName("summary")
        self.flatten_hint.setWordWrap(True)
        self.flatten_hint.setContentsMargins(24, 0, 0, 0)
        lay.addWidget(self.flatten_check)
        lay.addWidget(self.flatten_hint)
        return page

    def _build_annot_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(10)
        title = QLabel("Herramienta")
        title.setObjectName("panelTitle")
        lay.addWidget(title)
        self.tool_group = QButtonGroup(self)
        self.tool_group.setExclusive(True)
        row = QHBoxLayout()
        row.setSpacing(6)
        for key, label in TOOLS:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setObjectName("segment")
            b.setProperty("tool", key)
            self.tool_group.addButton(b)
            row.addWidget(b)
            b.clicked.connect(lambda _=False, k=key: self._set_tool(k))
            if len(self.tool_group.buttons()) == 3:  # dos filas: 3 + 2
                lay.addLayout(row)
                row = QHBoxLayout()
                row.setSpacing(6)
        lay.addLayout(row)
        self.tool_hint = QLabel("")
        self.tool_hint.setObjectName("summary")
        self.tool_hint.setWordWrap(True)
        lay.addWidget(self.tool_hint)

        size_row = QHBoxLayout()
        self.size_label = QLabel("Tamaño")
        self.size_spin = QSpinBox()
        self.size_spin.setRange(6, 72)
        self.size_spin.setSuffix(" pt")
        self.size_spin.setValue(12)
        self.size_spin.valueChanged.connect(self._on_size)
        size_row.addWidget(self.size_label)
        size_row.addWidget(self.size_spin)
        size_row.addStretch(1)
        lay.addLayout(size_row)
        self.color_label = QLabel("Color")
        lay.addWidget(self.color_label)
        self.color_field = ColorField(TEXT_PRESETS, forms.DEFAULT_TEXT_COLOR)
        self.color_field.changed.connect(self._on_color)
        lay.addWidget(self.color_field)

        btns = QHBoxLayout()
        self.delete_btn = QPushButton("Quitar")
        self.delete_btn.setIcon(icons.icon("trash", "#e2e8f0"))
        self.delete_btn.clicked.connect(lambda: self.viewer.delete_selected())
        self.undo_btn = QPushButton("Deshacer")
        self.undo_btn.clicked.connect(lambda: self.viewer.undo())
        btns.addWidget(self.delete_btn)
        btns.addWidget(self.undo_btn)
        lay.addLayout(btns)
        self.annot_summary = QLabel("Todavía no hay anotaciones.")
        self.annot_summary.setObjectName("summary")
        self.annot_summary.setWordWrap(True)
        lay.addWidget(self.annot_summary)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------------------------------ herramientas
    def _set_tool(self, tool: str) -> None:
        self._tool = tool
        for b in self.tool_group.buttons():
            b.setChecked(b.property("tool") == tool)
        self.viewer.set_tool(tool)
        self._push_colors()
        self.tool_hint.setText(TOOL_HINTS[tool])
        self._sync_style_controls()

    def _push_colors(self) -> None:
        """Los colores de cada tipo de anotación (el de ✓ y ✗ se recuerda por separado) pasan al visor."""
        self.viewer.text_color = self._tool_color[TOOL_TEXT]
        self.viewer.highlight_color = self._tool_color[TOOL_HIGHLIGHT]
        self.viewer.mark_color = self._tool_color[TOOL_CROSS if self._tool == TOOL_CROSS else TOOL_CHECK]

    def _sync_style_controls(self, annot: Annot | None = None) -> None:
        """Pone el tamaño y el color del panel al día con la herramienta activa o con lo seleccionado."""
        self._syncing = True
        try:
            kind = annot.kind if annot is not None else self._tool
            is_move_empty = annot is None and self._tool == TOOL_MOVE
            presets = HIGHLIGHT_PRESETS if kind == TOOL_HIGHLIGHT else MARK_PRESETS if kind in (TOOL_CHECK, TOOL_CROSS) else TEXT_PRESETS
            color = annot.color if annot is not None else self._tool_color.get(self._tool, forms.DEFAULT_TEXT_COLOR)
            self.color_field.setVisible(not is_move_empty)
            self.color_label.setVisible(not is_move_empty)
            self._rebuild_color_presets(presets, color)
            has_size = kind != TOOL_HIGHLIGHT and not is_move_empty
            self.size_spin.setEnabled(has_size)
            self.size_label.setEnabled(has_size)
            self.size_spin.setVisible(not is_move_empty)
            self.size_label.setVisible(not is_move_empty)
            if annot is not None and annot.kind != TOOL_HIGHLIGHT:
                self.size_spin.setValue(round(annot.size))
            elif kind == TOOL_TEXT:
                self.size_spin.setValue(round(self.viewer.text_size))
            elif kind in (TOOL_CHECK, TOOL_CROSS):
                self.size_spin.setValue(round(self.viewer.mark_size))
        finally:
            self._syncing = False

    def _rebuild_color_presets(self, presets: list[str], value: str) -> None:
        """El selector de color es de muestras fijas: se recrea con las del tipo de anotación activo."""
        lay = self.color_field.parentWidget().layout()
        idx = lay.indexOf(self.color_field)
        self.color_field.setParent(None)
        self.color_field.deleteLater()
        self.color_field = ColorField(presets, value)
        self.color_field.changed.connect(self._on_color)
        lay.insertWidget(idx, self.color_field)

    def _on_color(self, color: str) -> None:
        if self._syncing:
            return
        sel = self.viewer.selected()
        kind = self.viewer.annots[sel].kind if 0 <= sel < len(self.viewer.annots) else self._tool
        if kind in self._tool_color:
            self._tool_color[kind] = color
        self._push_colors()
        self.viewer.apply_to_selected(color=color)

    def _on_size(self, value: int) -> None:
        if self._syncing:
            return
        sel = self.viewer.selected()
        kind = self.viewer.annots[sel].kind if 0 <= sel < len(self.viewer.annots) else self._tool
        if kind == TOOL_TEXT:
            self.viewer.text_size = float(value)
        elif kind in (TOOL_CHECK, TOOL_CROSS):
            self.viewer.mark_size = float(value)
        self.viewer.apply_to_selected(size=float(value))

    def _on_selection(self, index: int) -> None:
        if 0 <= index < len(self.viewer.annots):
            self._sync_style_controls(self.viewer.annots[index])
        else:
            self._sync_style_controls()
        self._refresh()

    def _on_annots_changed(self) -> None:
        n = len(self.viewer.annots)
        if n == 0:
            self.annot_summary.setText("Todavía no hay anotaciones.")
        else:
            texts = sum(1 for a in self.viewer.annots if a.kind == forms.KIND_TEXT)
            marks = sum(1 for a in self.viewer.annots if a.kind in (forms.KIND_CHECK, forms.KIND_CROSS))
            marcs = sum(1 for a in self.viewer.annots if a.kind == forms.KIND_HIGHLIGHT)
            self.annot_summary.setText(f"{plural(n, 'anotación', 'anotaciones')}: {plural(texts, 'texto', 'textos')}, "
                                       f"{plural(marcs, 'resaltado', 'resaltados')}, {plural(marks, 'marca', 'marcas')}. "
                                       "Se aplican al guardar.")
        self._refresh()

    # --------------------------------------------------------------------------------------------- campos
    def _clear_fields(self) -> None:
        self._editors.clear()
        self._focus_editor_key.clear()
        while self.fields_lay.count() > 1:
            item = self.fields_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _fill_fields(self) -> None:
        self._clear_fields()
        self._orig = {f.key: f.value for f in self._fields}
        if not self._fields:
            self.fields_hint.setText("Este PDF no tiene campos de formulario. Usá la pestaña «Anotaciones» para escribir, "
                                     "resaltar o tildar sobre la página (sirve para formularios escaneados).")
            self.flatten_check.setVisible(False)
            self.flatten_hint.setVisible(False)
            return
        self.fields_hint.setText(f"{plural(len(self._fields), 'campo detectado', 'campos detectados')}. "
                                 "Hacé clic en uno para verlo en la página.")
        self.flatten_check.setVisible(True)
        self.flatten_hint.setVisible(True)
        for n, f in enumerate(self._fields):
            row = QWidget()
            rl = QVBoxLayout(row)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(3)
            title = QLabel(f"{f.name}  ·  pág. {f.page + 1}")
            title.setObjectName("summary")
            title.setWordWrap(True)
            editor, getter = self._make_editor(f)
            editor.setEnabled(not f.read_only)
            if f.read_only:
                title.setText(title.text() + "  (solo lectura)")
            if f.kind != "check":
                rl.addWidget(title)
            rl.addWidget(editor)
            self.fields_lay.insertWidget(n, row)
            self._editors[f.key] = (editor, getter)
            for w in (editor, *editor.findChildren(QLineEdit)):
                w.installEventFilter(self)
                self._focus_editor_key[id(w)] = f.key

    def _make_editor(self, f: FormField):
        if f.kind == "check":
            c = QCheckBox(f"{f.name}  ·  pág. {f.page + 1}")
            c.setChecked(bool(f.value))
            c.toggled.connect(self._refresh)
            return c, c.isChecked
        if f.kind in ("combo", "list", "radio"):
            combo = NoWheelComboBox()
            options = ([""] if (f.kind == "radio" or not f.value) else []) + list(f.options)  # sin valor: opción en blanco (no la 1.ª)
            if f.value and f.value not in options:
                options.append(str(f.value))
            combo.addItems(options)
            combo.setCurrentText(str(f.value))
            if f.editable_choice:
                combo.setEditable(True)
                combo.setCurrentText(str(f.value))
            combo.currentTextChanged.connect(self._refresh)
            return combo, combo.currentText
        if f.multiline:
            box = QPlainTextEdit(str(f.value))
            box.setFixedHeight(76)
            box.textChanged.connect(self._refresh)
            return box, box.toPlainText
        line = QLineEdit(str(f.value))
        if f.max_len:
            line.setMaxLength(f.max_len)
        line.textChanged.connect(self._refresh)
        return line, line.text

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FocusIn:
            key = self._focus_editor_key.get(id(obj))
            if key is not None:
                self._focus_field(key)
        return False

    def _focus_field(self, key: str) -> None:
        f = next((x for x in self._fields if x.key == key), None)
        if f is None or self._doc is None:
            return
        if f.page != self._page:
            self._page = f.page
            self._show_page()
        self.viewer.set_focus_rect(f.rect)

    def _changed_values(self) -> dict[str, str | bool]:
        out: dict[str, str | bool] = {}
        for key, (_editor, getter) in self._editors.items():
            value = getter()
            if value != self._orig.get(key):
                out[key] = value
        return out

    # ---------------------------------------------------------------------------------------- carga / páginas
    def load_path(self, path: str) -> None:
        self.load_file(path)

    def load_file(self, path: str) -> None:
        if self._task is not None:
            return
        try:
            doc = open_pdf(path)
            fields = forms.fields_from_doc(doc) if doc.is_form_pdf else []
        except PdfError as exc:
            self._set_status(str(exc), "error")
            return
        self.reset(keep_status=False)
        self._doc, self._path, self._page = doc, path, 0
        self._fields = fields
        info = info_from_doc(doc, path)
        self.file_label.setText(f"{info.name} · {plural(info.pages, 'página', 'páginas')} · {format_size(info.size_bytes)}")
        self.stack.setCurrentWidget(self.viewer)
        self._fill_fields()
        self.tab_group.button(0 if fields else 1).setChecked(True)
        self.panel_stack.setCurrentIndex(0 if fields else 1)
        self._show_page()
        self._set_status(f"{plural(len(fields), 'campo detectado', 'campos detectados')} en el formulario." if fields
                         else "No tiene campos de formulario: usá las anotaciones para completarlo.")
        self._refresh()

    def _show_page(self) -> None:
        if self._doc is None:
            return
        t = render_page(self._doc, self._page, VIEW_RES)
        img = QImage(t.samples, t.width, t.height, t.stride, QImage.Format.Format_RGB888).copy()
        rect = self._doc[self._page].rect
        self.viewer.set_page(img, self._page, rect.width, rect.height)
        self.viewer.set_focus_rect(None)
        self.page_label.setText(f"Página {self._page + 1} de {self._doc.page_count}")
        self._refresh()

    def _go(self, delta: int) -> None:
        if self._doc is None:
            return
        self._page = max(0, min(self._doc.page_count - 1, self._page + delta))
        self._show_page()

    def reset(self, keep_status: bool = False) -> None:
        if self._task is not None:
            return
        if self._doc is not None:
            self._doc.close()
            self._doc = None
        self._path, self._page, self._fields = None, 0, []
        self._orig = {}
        self._clear_fields()
        self.viewer.clear()
        self.stack.setCurrentWidget(self.drop_zone)
        self.page_label.setText("—")
        self.file_label.setText("Ningún archivo cargado")
        self.fields_hint.setText("")
        self.flatten_check.setChecked(False)
        self._on_annots_changed()
        self._set_tool(TOOL_MOVE)
        self.tab_group.button(1).setChecked(True)
        self.panel_stack.setCurrentIndex(1)
        if not keep_status:
            self._set_status("")
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self.progress.setVisible(False)
        self._refresh()

    # ---------------------------------------------------------------------------------------------- estado
    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _has_changes(self) -> bool:
        return bool(self._changed_values() or self.viewer.annots or (self.flatten_check.isChecked() and self._fields))

    def _refresh(self, *_args) -> None:
        idle = self._task is None
        loaded = self._doc is not None
        self.run_btn.setEnabled(idle and loaded and self._has_changes())
        self.cancel_btn.setVisible(not idle)
        self.close_btn.setEnabled(idle and loaded)
        self.drop_zone.setEnabled(idle)
        self.prev_btn.setEnabled(idle and loaded and self._page > 0)
        self.next_btn.setEnabled(idle and loaded and self._doc is not None and self._page < self._doc.page_count - 1)
        self.delete_btn.setEnabled(idle and 0 <= self.viewer.selected() < len(self.viewer.annots))
        self.undo_btn.setEnabled(idle and self.viewer.can_undo())
        self.panel_stack.setEnabled(idle)
        self.viewer.setEnabled(idle)

    # -------------------------------------------------------------------------------------------- guardar
    def _start(self) -> None:
        src = self._path
        if src is None or self._task is not None or not self._has_changes():
            return
        values = self._changed_values()
        annots = [Annot(**vars(a)) for a in self.viewer.annots]
        flatten = self.flatten_check.isChecked() and bool(self._fields)
        dst = unique_path(output.beside(src, f"{Path(src).stem}_completado.pdf"))
        self._open_dir = str(dst.parent)
        cancel = self._cancel = threading.Event()
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Aplicando cambios…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)

        def job(progress, on_phase):
            metrics = RunMetrics()
            try:
                report = forms.apply_changes(src, dst, values, annots, flatten, progress, cancel, metrics, on_phase)
            except OcrCancelled:
                return None, None, metrics
            return str(dst), report, metrics

        task = TaskWorker(job, self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, max(t, 1)), self.progress.setValue(d)))
        task.phase.connect(self._on_phase)
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo guardar: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    def _on_phase(self, text: str) -> None:
        self.progress.setRange(0, 0)
        self.cancel_btn.setEnabled(False)
        self._set_status(text)

    def _cancel_run(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            self.cancel_btn.setEnabled(False)
            self._set_status("Cancelando…")

    def _on_done(self, result) -> None:
        out, report, metrics = result
        if out is None:
            self._set_status("Cancelado: no se guardó ningún archivo.")
            return
        self._set_status(f"✔ Completado: {metrics.summary()} · «{Path(out).name}»: {report.summary()}", "success")
        self.open_btn.setVisible(True)
        self.set_chain_path(out)

    def _task_finished(self) -> None:
        task, self._task = self._task, None
        self._cancel = None
        if task is not None:
            task.deleteLater()
        self.progress.setVisible(False)
        self.cancel_btn.setEnabled(True)
        self._refresh()

    def _open_folder(self) -> None:
        if self._open_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._open_dir))

    def shutdown(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
        if self._task is not None:
            self._task.wait(60000)
        if self._doc is not None:
            self._doc.close()
            self._doc = None
