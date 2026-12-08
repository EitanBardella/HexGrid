"""Herramienta «Numerar y Marca»: numeración de páginas y marca de agua de texto, con vista previa en vivo."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.pdf_engine import PdfError, format_size, info_from_doc, open_pdf, unique_path
from core import output
from core.stamp import (
    COLORS,
    POSITION_NAMES,
    POSITIONS,
    NumberingSpec,
    WatermarkSpec,
    apply_stamps,
    render_preview,
    validate,
)
from ui import icons
from ui.views.base import BaseView
from ui.widgets.fit_width import fit_width
from ui.widgets.elided_label import ElidedLabel
from ui.widgets.drop_zone import DropZone, pdf_paths_from_mime
from ui.widgets.page_viewer import PageViewer
from ui.workers import TaskWorker
from ui.widgets.themed_progress import ThemedProgressBar
from ui.widgets.no_wheel_combo import NoWheelComboBox

NUMBER_FORMATS = ["{n}", "Página {n} de {total}", "{n} / {total}"]
WATERMARKS = ["CONFIDENCIAL", "BORRADOR", "COPIA"]
ANGLES = [("Diagonal (-45°)", -45), ("Horizontal (0°)", 0), ("Diagonal inversa (45°)", 45), ("Vertical (-90°)", -90)]
COLOR_HEX = {"Negro": "#111827", "Gris oscuro": "#404040", "Gris": "#808080", "Azul": "#1d4ed8", "Rojo": "#cc1a1a"}


def color_combo(default: str) -> NoWheelComboBox:
    box = NoWheelComboBox()
    for name in COLORS:
        box.addItem(icons.dot_icon(COLOR_HEX[name]), name)
    box.setCurrentText(default)
    return box


class StampView(BaseView):
    tool_key = "stamp"
    VIEW_RES = 1400

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Numerar y Marca de agua",
            "Agregá numeración de páginas y/o una marca de agua de texto, con vista previa antes de exportar.",
            parent,
        )
        self.setAcceptDrops(True)
        self._doc = None
        self._path: str | None = None
        self._page = 0
        self._task: TaskWorker | None = None
        self._open_dir: str | None = None
        self._position = "br"
        self._error = ""

        self._timer = QTimer(self)  # agrupa cambios rápidos antes de redibujar la vista previa
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._render_preview)

        self.file_label = ElidedLabel("Ningún archivo cargado", keep_meta=True)
        self.file_label.setObjectName("summary")
        self.open_pdf_btn = QPushButton("Abrir otro PDF")
        self.open_pdf_btn.clicked.connect(lambda: self.drop_zone.browse())
        self.close_btn = self.close_file_button()
        self.close_btn.clicked.connect(self.reset)
        top = QHBoxLayout()
        top.addWidget(self.file_label, 1)
        top.addWidget(self.open_pdf_btn)
        top.addWidget(self.close_btn)
        self.root.addLayout(top)

        body = QHBoxLayout()
        body.setSpacing(16)
        body.addLayout(self._build_viewer_column(), 1)
        body.addWidget(self._build_options())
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
        self.run_btn = QPushButton("Estampar y guardar")
        self.run_btn.setObjectName("primary")
        self.run_btn.setIcon(icons.icon("stamp", "#ffffff"))
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)
        self._apply_defaults()
        self._refresh()

    # ------------------------------------------------------------------ UI
    def _build_viewer_column(self) -> QVBoxLayout:
        self.drop_zone = DropZone("Soltá un PDF acá", "o hacé clic para elegirlo", multiple=False)
        self.drop_zone.files_dropped.connect(lambda paths: self.load_file(paths[0]))
        self.viewer = PageViewer()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.drop_zone)
        self.stack.addWidget(self.viewer)

        self.prev_btn = QPushButton("‹  Anterior")
        self.prev_btn.clicked.connect(lambda: self._go(-1))
        self.next_btn = QPushButton("Siguiente  ›")
        self.next_btn.clicked.connect(lambda: self._go(1))
        self.page_label = QLabel("—")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_label.setMinimumWidth(110)
        nav = QHBoxLayout()
        nav.setSpacing(8)
        nav.addStretch(1)
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.page_label)
        nav.addWidget(self.next_btn)
        nav.addStretch(1)
        col = QVBoxLayout()
        col.setSpacing(10)
        col.addWidget(self.stack, 1)
        col.addLayout(nav)
        return col

    def _build_options(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setObjectName("optionsScroll")
        scroll.setWidgetResizable(True)
        fit_width(scroll, 356)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        holder.setObjectName("optionsHolder")
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(12)
        lay.addWidget(self._build_numbering_section())
        lay.addWidget(self._build_watermark_section())
        lay.addStretch(1)
        scroll.setWidget(holder)
        return scroll

    @staticmethod
    def _row(label: str, widget: QWidget) -> QHBoxLayout:
        row = QHBoxLayout()
        text = QLabel(label)
        text.setObjectName("summary")
        text.setWordWrap(True)  # una etiqueta larga se parte en vez de ensanchar (y recortar) el panel
        row.addWidget(text, 1)
        row.addWidget(widget)
        return row

    def _build_numbering_section(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(16, 12, 16, 14)
        lay.setSpacing(8)
        self.num_check = QCheckBox("Numerar páginas")
        self.num_check.setObjectName("sectionCheck")
        lay.addWidget(self.num_check)

        self.num_body = QWidget()
        body = QVBoxLayout(self.num_body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)
        body.addWidget(self._small("Formato  ({n} = número, {total} = total)"))
        self.fmt_combo = NoWheelComboBox()
        self.fmt_combo.setEditable(True)
        self.fmt_combo.addItems(NUMBER_FORMATS)
        body.addWidget(self.fmt_combo)

        body.addWidget(self._small("Posición"))
        grid = QGridLayout()
        grid.setSpacing(4)
        self.pos_group = QButtonGroup(self)
        self.pos_group.setExclusive(True)
        for i, code in enumerate(POSITIONS):
            b = QPushButton("")
            b.setObjectName("gridCell")
            b.setCheckable(True)
            b.setToolTip(POSITION_NAMES[code])
            b.setFixedHeight(24)
            b.clicked.connect(lambda _=False, c=code: self._set_position(c))
            self.pos_group.addButton(b, i)
            grid.addWidget(b, i // 3, i % 3)
        grid_box = QWidget()
        grid_box.setFixedSize(150, 84)
        grid_box.setLayout(grid)
        body.addWidget(grid_box, alignment=Qt.AlignmentFlag.AlignLeft)

        self.start_spin = QSpinBox()
        self.start_spin.setRange(1, 9999)
        self.start_spin.setToolTip("Primera página que lleva número")
        self.first_spin = QSpinBox()
        self.first_spin.setRange(0, 9999)
        self.first_spin.setToolTip("Número que se muestra en esa primera página")
        self.num_size = QSpinBox()
        self.num_size.setRange(6, 48)
        self.num_color = color_combo("Gris oscuro")
        body.addLayout(self._row("Empezar desde la página", self.start_spin))
        body.addLayout(self._row("Primer número", self.first_spin))
        body.addLayout(self._row("Tamaño de fuente", self.num_size))
        body.addLayout(self._row("Color", self.num_color))
        lay.addWidget(self.num_body)

        self.num_check.toggled.connect(self._on_options_changed)
        self.fmt_combo.currentTextChanged.connect(self._on_options_changed)
        for w in (self.start_spin, self.first_spin, self.num_size):
            w.valueChanged.connect(self._on_options_changed)
        self.num_color.currentIndexChanged.connect(self._on_options_changed)
        return panel

    def _build_watermark_section(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(16, 12, 16, 14)
        lay.setSpacing(8)
        self.wm_check = QCheckBox("Marca de agua de texto")
        self.wm_check.setObjectName("sectionCheck")
        lay.addWidget(self.wm_check)

        self.wm_body = QWidget()
        body = QVBoxLayout(self.wm_body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)
        body.addWidget(self._small("Texto"))
        self.wm_text = NoWheelComboBox()
        self.wm_text.setEditable(True)
        self.wm_text.addItems(WATERMARKS)
        body.addWidget(self.wm_text)
        self.angle_combo = NoWheelComboBox()
        for label, value in ANGLES:
            self.angle_combo.addItem(label, value)
        self.wm_size = QSpinBox()
        self.wm_size.setRange(12, 300)
        self.wm_color = color_combo("Gris")
        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(10, 80)
        self.opacity_label = QLabel("")
        self.opacity_label.setMinimumWidth(40)
        body.addLayout(self._row("Rotación", self.angle_combo))
        body.addLayout(self._row("Tamaño de fuente", self.wm_size))
        body.addLayout(self._row("Color", self.wm_color))
        op = QHBoxLayout()
        op.addWidget(self._small("Opacidad"))
        op.addWidget(self.opacity, 1)
        op.addWidget(self.opacity_label)
        body.addLayout(op)
        lay.addWidget(self.wm_body)

        self.wm_check.toggled.connect(self._on_options_changed)
        self.wm_text.currentTextChanged.connect(self._on_options_changed)
        self.angle_combo.currentIndexChanged.connect(self._on_options_changed)
        self.wm_size.valueChanged.connect(self._on_options_changed)
        self.wm_color.currentIndexChanged.connect(self._on_options_changed)
        self.opacity.valueChanged.connect(self._on_options_changed)
        return panel

    @staticmethod
    def _small(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("summary")
        lbl.setWordWrap(True)
        return lbl

    # ------------------------------------------------------------- opciones
    def _apply_defaults(self) -> None:
        widgets = [self.num_check, self.wm_check, self.fmt_combo, self.start_spin, self.first_spin, self.num_size,
                   self.num_color, self.wm_text, self.angle_combo, self.wm_size, self.wm_color, self.opacity]
        for w in widgets:
            w.blockSignals(True)
        self.num_check.setChecked(True)
        self.wm_check.setChecked(False)
        self.fmt_combo.setCurrentText(NUMBER_FORMATS[0])
        self.start_spin.setValue(1)
        self.first_spin.setValue(1)
        self.num_size.setValue(11)
        self.num_color.setCurrentText("Gris oscuro")
        self.wm_text.setCurrentText(WATERMARKS[0])
        self.angle_combo.setCurrentIndex(0)
        self.wm_size.setValue(72)
        self.wm_color.setCurrentText("Gris")
        self.opacity.setValue(30)
        for w in widgets:
            w.blockSignals(False)
        self._set_position("br", update=False)
        self._sync_enabled()

    def _set_position(self, code: str, update: bool = True) -> None:
        self._position = code
        self.pos_group.button(POSITIONS.index(code)).setChecked(True)
        if update:
            self._on_options_changed()

    def _sync_enabled(self) -> None:
        self.num_body.setEnabled(self.num_check.isChecked())
        self.wm_body.setEnabled(self.wm_check.isChecked())
        self.opacity_label.setText(f"{self.opacity.value()} %")

    def _on_options_changed(self, *_args) -> None:
        self._sync_enabled()
        self._timer.start()
        self._refresh()

    def numbering_spec(self) -> NumberingSpec | None:
        if not self.num_check.isChecked():
            return None
        return NumberingSpec(
            fmt=self.fmt_combo.currentText(), position=self._position, start_page=self.start_spin.value(),
            first_number=self.first_spin.value(), font_size=float(self.num_size.value()),
            color=COLORS[self.num_color.currentText()],
        )

    def watermark_spec(self) -> WatermarkSpec | None:
        if not self.wm_check.isChecked():
            return None
        return WatermarkSpec(
            text=self.wm_text.currentText(), angle=float(self.angle_combo.currentData()),
            font_size=float(self.wm_size.value()), color=COLORS[self.wm_color.currentText()],
            opacity=self.opacity.value() / 100,
        )

    def _problem(self) -> str:
        try:
            validate(self.numbering_spec(), self.watermark_spec())
        except ValueError as exc:
            return str(exc)
        return ""

    # ------------------------------------------------------------ documento
    def dragEnterEvent(self, event) -> None:
        if pdf_paths_from_mime(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = pdf_paths_from_mime(event.mimeData())
        if paths:
            event.acceptProposedAction()
            self.load_file(paths[0])

    def load_path(self, path: str) -> None:
        self.load_file(path)

    def load_file(self, path: str) -> None:
        if self._task is not None:
            return
        try:
            doc = open_pdf(path)
        except PdfError as exc:
            self._set_status(str(exc), "error")
            return
        self._close_doc()
        self._doc, self._path, self._page = doc, path, 0
        info = info_from_doc(doc, path)
        self.file_label.setText(f"{info.name} · {info.pages} páginas · {format_size(info.size_bytes)}")
        self.start_spin.setMaximum(info.pages)
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("")
        self.stack.setCurrentWidget(self.viewer)
        self._render_preview()
        self._refresh()

    def _close_doc(self) -> None:
        if self._doc is not None:
            self._doc.close()
            self._doc = None

    def reset(self) -> None:
        if self._task is not None:
            return
        self._timer.stop()
        self._close_doc()
        self._path, self._page = None, 0
        self.viewer.clear()
        self.stack.setCurrentWidget(self.drop_zone)
        self._apply_defaults()
        self.start_spin.setMaximum(9999)
        self.page_label.setText("—")
        self.file_label.setText("Ningún archivo cargado")
        self._set_status("")
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self.progress.setVisible(False)
        self._refresh()

    def _go(self, delta: int) -> None:
        if self._doc is None:
            return
        self._page = max(0, min(self._doc.page_count - 1, self._page + delta))
        self._render_preview()
        self._refresh()

    def _render_preview(self) -> None:
        """Dibuja la página actual con la numeración / marca de agua tal como se exportarán."""
        if self._doc is None:
            return
        self._error = self._problem()
        try:
            n, w = (None, None) if self._error else (self.numbering_spec(), self.watermark_spec())
            t = render_preview(self._doc, self._page, n, w, self.VIEW_RES)
        except Exception as exc:  # noqa: BLE001
            self._error = str(exc)
            return
        self.viewer.set_page(QImage(t.samples, t.width, t.height, t.stride, QImage.Format.Format_RGB888).copy())
        self.page_label.setText(f"Página {self._page + 1} de {self._doc.page_count}")
        if self._error:
            self._set_status(self._error, "error")
        elif self.status.property("kind") == "error":
            self._set_status("")

    # ---------------------------------------------------------------- estado
    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _refresh(self, *_args) -> None:
        idle, loaded = self._task is None, self._doc is not None
        self.run_btn.setEnabled(idle and loaded and not self._problem())
        self.open_pdf_btn.setEnabled(idle)
        self.close_btn.setEnabled(idle and loaded)
        self.prev_btn.setEnabled(idle and loaded and self._page > 0)
        self.next_btn.setEnabled(idle and loaded and self._doc is not None and self._page < self._doc.page_count - 1)

    # ------------------------------------------------------------- exportar
    def _start(self) -> None:
        if self._task is not None or not self._path or self._problem():
            return
        src, numbering, watermark = self._path, self.numbering_spec(), self.watermark_spec()
        dst = unique_path(output.beside(src, f"{Path(src).stem}_estampado.pdf"))
        self._open_dir = str(dst.parent)

        def job(progress):
            pages = apply_stamps(src, dst, numbering, watermark, progress)
            return str(dst), pages

        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Estampando…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(job, self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)))
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo estampar: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    def _on_done(self, result) -> None:
        out, pages = result
        self._set_status(f"✔ Listo: «{Path(out).name}» ({pages} páginas)", "success")
        self.open_btn.setVisible(True)
        self.set_chain_path(out)

    def _task_finished(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.deleteLater()
        self.progress.setVisible(False)
        self._refresh()

    def _open_folder(self) -> None:
        if self._open_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._open_dir))

    def shutdown(self) -> None:
        self._timer.stop()
        if self._task is not None:
            self._task.wait(30000)
        self._close_doc()
