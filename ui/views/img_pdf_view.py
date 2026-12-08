"""Herramienta «Imágenes ↔ PDF»: crear un PDF a partir de imágenes o exportar páginas como imágenes."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.img_pdf import (
    IMAGE_EXTENSIONS,
    MARGINS_MM,
    PAGE_A4_AUTO,
    PAGE_A4_LANDSCAPE,
    PAGE_A4_PORTRAIT,
    PAGE_FIT,
    images_to_pdf,
    pdf_to_images,
)
from core.pdf_engine import PdfError, PdfInfo, format_size, read_info, unique_path
from core import output
from core.split import expand_pages, parse_ranges
from ui import icons
from ui.text import plural
from ui.views.base import BaseView
from ui.widgets.fit_width import fit_width
from ui.widgets.elided_label import ElidedLabel, WrapLabel
from ui.widgets.drop_zone import DropZone
from ui.widgets.file_card import FileCard
from ui.widgets.image_grid import ImageGrid
from ui.workers import ImageThumbWorker, TaskWorker
from ui.widgets.themed_progress import ThemedProgressBar
from ui.widgets.no_wheel_combo import NoWheelComboBox

MODE_IMG2PDF, MODE_PDF2IMG = 0, 1
PAGE_SIZES = [("Ajustar a cada imagen", PAGE_FIT), ("A4 · automático (según la imagen)", PAGE_A4_AUTO),
              ("A4 · vertical", PAGE_A4_PORTRAIT), ("A4 · horizontal", PAGE_A4_LANDSCAPE)]
MARGINS = [("Sin margen (0 mm)", MARGINS_MM["none"]), ("Pequeño (10 mm)", MARGINS_MM["small"]),
           ("Normal (20 mm)", MARGINS_MM["normal"])]
FORMATS = [("PNG (sin pérdida)", "png"), ("JPG", "jpg"), ("WEBP", "webp")]
DPIS = [("72 DPI · pantalla", 72), ("150 DPI · estándar", 150), ("300 DPI · impresión", 300)]
IMG_FILTER = "Imágenes (*.jpg *.jpeg *.png *.webp *.bmp)"


class ImgPdfView(BaseView):
    tool_key = "imgpdf"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Imágenes ↔ PDF",
            "Convertí imágenes en un PDF o exportá las páginas de un PDF como imágenes.",
            parent,
        )
        self._thumb_workers: set[ImageThumbWorker] = set()
        self._task: TaskWorker | None = None
        self._pdf: PdfInfo | None = None
        self._pages: list[int] | None = []  # páginas a exportar (modo B); None = rango inválido
        self._open_dir: str | None = None

        # selector de modo
        self.mode_group = QButtonGroup(self)
        seg = QHBoxLayout()
        seg.setSpacing(6)
        for i, text in enumerate(("Imágenes → PDF", "PDF → Imágenes")):
            b = QPushButton(text)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setMinimumWidth(150)
            self.mode_group.addButton(b, i)
            seg.addWidget(b)
        seg.addStretch(1)
        self.root.addLayout(seg)

        self.mode_stack = QStackedWidget()
        self.mode_stack.addWidget(self._build_img2pdf())
        self.mode_stack.addWidget(self._build_pdf2img())
        self.mode_group.idClicked.connect(self._on_mode)
        self.root.addWidget(self.mode_stack, 1)

        self.progress = ThemedProgressBar()
        self.progress.setVisible(False)
        self.root.addWidget(self.progress)
        self.status = WrapLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.open_btn = QPushButton("Mostrar en carpeta")
        self.open_btn.setIcon(icons.icon("folder", "#e2e8f0"))
        self.open_btn.setVisible(False)
        self.open_btn.clicked.connect(self._open_folder)
        self.run_btn = QPushButton("Crear PDF")
        self.run_btn.setObjectName("primary")
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)
        self._apply_pdf_defaults()
        self._on_mode(MODE_IMG2PDF)

    # ------------------------------------------------------------------ UI
    def _build_img2pdf(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)

        left = QVBoxLayout()
        left.setSpacing(10)
        self.drop_zone = DropZone("Soltá tus imágenes acá", "JPG, PNG, WEBP o BMP · o hacé clic para elegirlas",
                                  extensions=IMAGE_EXTENSIONS, filter_text=IMG_FILTER)
        self.drop_zone.setFixedHeight(88)
        self.drop_zone.files_dropped.connect(self.add_images)
        left.addWidget(self.drop_zone)
        self.summary = QLabel("Sin imágenes")
        self.summary.setObjectName("summary")
        self.add_btn = QPushButton("Agregar imágenes")
        self.add_btn.setIcon(icons.icon("plus", "#e2e8f0"))
        self.add_btn.clicked.connect(self.drop_zone.browse)
        self.remove_btn = self.danger_button("Quitar selección")
        self.remove_btn.setIcon(icons.icon("trash", "#e2e8f0"))
        self.remove_btn.clicked.connect(lambda: self.grid.remove_selected())
        self.clear_btn = QPushButton("Limpiar todo")
        self.clear_btn.clicked.connect(self.reset)
        bar = QHBoxLayout()
        bar.addWidget(self.summary, 1)
        bar.addWidget(self.add_btn)
        bar.addWidget(self.remove_btn)
        bar.addWidget(self.clear_btn)
        left.addLayout(bar)
        self.grid = ImageGrid()
        self.grid.files_dropped.connect(self.add_images)
        self.grid.itemSelectionChanged.connect(self._refresh)
        self.grid.model().rowsInserted.connect(self._refresh)
        self.grid.model().rowsRemoved.connect(self._refresh)
        left.addWidget(self.grid, 1)
        row.addLayout(left, 1)

        panel = QFrame()
        panel.setObjectName("panel")
        fit_width(panel, 290)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        title = QLabel("Opciones del PDF")
        title.setObjectName("panelTitle")
        lay.addWidget(title)
        lay.addWidget(self._small("Tamaño de página"))
        self.size_combo = NoWheelComboBox()
        for label, value in PAGE_SIZES:
            self.size_combo.addItem(label, value)
        lay.addWidget(self.size_combo)
        lay.addWidget(self._small("Márgenes"))
        self.margin_combo = NoWheelComboBox()
        for label, value in MARGINS:
            self.margin_combo.addItem(label, value)
        lay.addWidget(self.margin_combo)
        hint = self._small("La orientación EXIF de las fotos se respeta automáticamente. "
                           "Arrastrá las tarjetas para cambiar el orden de las páginas.")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addStretch(1)
        row.addWidget(panel)
        return page

    def _build_pdf2img(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)

        self.pdf_drop = DropZone("Soltá un PDF acá", "o hacé clic para elegirlo", multiple=False)
        self.pdf_drop.files_dropped.connect(lambda paths: self.load_pdf(paths[0]))
        self.pdf_card = FileCard()
        self.pdf_card.closed.connect(self.reset)
        self.pdf_stack = QStackedWidget()
        self.pdf_stack.addWidget(self.pdf_drop)
        self.pdf_stack.addWidget(self.pdf_card)
        self.pdf_stack.setFixedHeight(96)
        lay.addWidget(self.pdf_stack)

        panel = QFrame()
        panel.setObjectName("panel")
        form = QVBoxLayout(panel)
        form.setContentsMargins(18, 14, 18, 14)
        form.setSpacing(10)
        title = QLabel("Opciones de exportación")
        title.setObjectName("panelTitle")
        form.addWidget(title)

        self.all_radio = QRadioButton("Todas las páginas")
        self.range_radio = QRadioButton("Rango:")
        self.all_radio.setChecked(True)
        self.range_edit = QLineEdit()
        self.range_edit.setPlaceholderText("ej. 1-3, 5")
        self.range_edit.setMaximumWidth(200)
        rng = QHBoxLayout()
        rng.addWidget(self.all_radio)
        rng.addSpacing(16)
        rng.addWidget(self.range_radio)
        rng.addWidget(self.range_edit)
        rng.addStretch(1)
        form.addWidget(self._small("Páginas"))
        form.addLayout(rng)

        self.fmt_combo = NoWheelComboBox()
        for label, value in FORMATS:
            self.fmt_combo.addItem(label, value)
        self.dpi_combo = NoWheelComboBox()
        for label, value in DPIS:
            self.dpi_combo.addItem(label, value)
        self.quality = QSlider(Qt.Orientation.Horizontal)
        self.quality.setRange(60, 95)
        self.quality_label = QLabel("")
        self.quality_label.setMinimumWidth(44)
        opts = QHBoxLayout()
        opts.setSpacing(24)
        for caption, widget in (("Formato", self.fmt_combo), ("Resolución", self.dpi_combo)):
            col = QVBoxLayout()
            col.addWidget(self._small(caption))
            col.addWidget(widget)
            opts.addLayout(col)
        qcol = QVBoxLayout()
        qcol.addWidget(self._small("Calidad JPG / WEBP"))
        qrow = QHBoxLayout()
        qrow.addWidget(self.quality, 1)
        qrow.addWidget(self.quality_label)
        qcol.addLayout(qrow)
        opts.addLayout(qcol, 1)
        form.addLayout(opts)
        self.out_hint = self._small("")
        form.addWidget(self.out_hint)
        lay.addWidget(panel)
        lay.addStretch(1)

        self.all_radio.toggled.connect(self._on_pdf_options)
        self.range_edit.textChanged.connect(self._on_pdf_options)
        self.fmt_combo.currentIndexChanged.connect(self._on_pdf_options)
        self.quality.valueChanged.connect(self._on_pdf_options)
        self.dpi_combo.currentIndexChanged.connect(self._on_pdf_options)
        return page

    @staticmethod
    def _small(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("summary")
        return lbl

    # --------------------------------------------------------------- modos
    def _mode(self) -> int:
        return self.mode_group.checkedId()

    def _on_mode(self, mode: int) -> None:
        self.mode_stack.setCurrentIndex(mode)
        self.run_btn.setText("Crear PDF" if mode == MODE_IMG2PDF else "Convertir a imágenes")
        self.run_btn.setIcon(icons.icon("image" if mode == MODE_IMG2PDF else "file", "#ffffff"))
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("")
        self._refresh()

    def _set_mode(self, mode: int) -> None:
        self.mode_group.button(mode).setChecked(True)
        self._on_mode(mode)

    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    # ------------------------------------------------- A: imágenes -> PDF
    def add_images(self, paths: list[str]) -> None:
        if self._task is not None:
            return
        self._set_mode(MODE_IMG2PDF)
        jobs = [(self.grid.add_placeholder(p), p) for p in paths if p.lower().endswith(IMAGE_EXTENSIONS)]
        if not jobs:
            return
        worker = ImageThumbWorker(jobs, self)
        worker.loaded.connect(self._on_image_loaded)
        worker.failed.connect(self._on_image_failed)
        worker.finished.connect(lambda w=worker: self._thumb_done(w))
        self._thumb_workers.add(worker)
        worker.start()

    def _on_image_loaded(self, item_id: int, image, w: int, h: int) -> None:
        self.grid.set_image(item_id, image, w, h)
        self._refresh()

    def _on_image_failed(self, item_id: int, message: str) -> None:
        self.grid.remove_by_id(item_id)
        self._set_status(message, "error")
        self._refresh()

    def _thumb_done(self, worker: ImageThumbWorker) -> None:
        self._thumb_workers.discard(worker)
        worker.deleteLater()
        self._refresh()

    # ------------------------------------------------- B: PDF -> imágenes
    def load_pdf(self, path: str) -> None:
        if self._task is not None:
            return
        try:
            info = read_info(path)
        except PdfError as exc:
            self._set_status(str(exc), "error")
            return
        self._set_mode(MODE_PDF2IMG)
        self._pdf = info
        self.pdf_card.set_file(info.name, f"{info.pages} páginas · {format_size(info.size_bytes)}", "file")
        self.pdf_stack.setCurrentIndex(1)
        self._on_pdf_options()

    def _apply_pdf_defaults(self) -> None:
        for w in (self.all_radio, self.range_radio, self.range_edit, self.fmt_combo, self.dpi_combo, self.quality):
            w.blockSignals(True)
        self.all_radio.setChecked(True)
        self.range_edit.clear()
        self.fmt_combo.setCurrentIndex(0)
        self.dpi_combo.setCurrentIndex(1)
        self.quality.setValue(85)
        for w in (self.all_radio, self.range_radio, self.range_edit, self.fmt_combo, self.dpi_combo, self.quality):
            w.blockSignals(False)
        self._on_pdf_options()

    def _on_pdf_options(self, *_args) -> None:
        use_range = self.range_radio.isChecked()
        self.range_edit.setEnabled(use_range and self._task is None)
        lossy = self.fmt_combo.currentData() != "png"
        self.quality.setEnabled(lossy)
        self.quality_label.setText(f"{self.quality.value()} %" if lossy else "—")
        # páginas elegidas
        self._pages, invalid = [], False
        if self._pdf is not None:
            if not use_range:
                self._pages = list(range(1, self._pdf.pages + 1))
            elif self.range_edit.text().strip():
                try:
                    self._pages = expand_pages(parse_ranges(self.range_edit.text(), self._pdf.pages))
                except ValueError as exc:
                    self._pages, invalid = None, True
                    self.out_hint.setText(str(exc))
        self.range_edit.setProperty("invalid", invalid)
        self.range_edit.style().unpolish(self.range_edit)
        self.range_edit.style().polish(self.range_edit)
        if not invalid:
            n = len(self._pages or [])
            self.out_hint.setText(
                f"Se {'creará' if n == 1 else 'crearán'} {plural(n, 'imagen', 'imágenes')} en una carpeta nueva junto al PDF." if n
                else ("Escribí un rango de páginas." if self._pdf is not None else ""))
        self._refresh()

    # ----------------------------------------------------------- estado
    def load_path(self, path: str) -> None:
        if path.lower().endswith(".pdf"):
            self.load_pdf(path)
        else:
            self.add_images([path])

    def reset(self) -> None:
        """Cancela cargas en curso y vuelve al estado inicial (modo Imágenes → PDF, todo vacío)."""
        if self._task is not None:
            return
        for w in list(self._thumb_workers):
            w.loaded.disconnect()
            w.failed.disconnect()
            w.requestInterruption()
        self.grid.clear()
        self._pdf = None
        self.pdf_stack.setCurrentIndex(0)
        self.size_combo.setCurrentIndex(0)
        self.margin_combo.setCurrentIndex(0)
        self._apply_pdf_defaults()
        self.progress.setVisible(False)
        self._set_mode(MODE_IMG2PDF)

    def _refresh(self, *_args) -> None:
        idle, mode = self._task is None, self._mode()
        n, pending = self.grid.count(), self.grid.pending_count()
        if n == 0:
            self.summary.setText("Sin imágenes")
        else:
            self.summary.setText(plural(n, "imagen", "imágenes") + (f" · cargando {pending}…" if pending else ""))
        if mode == MODE_IMG2PDF:
            self.run_btn.setEnabled(idle and n > 0 and pending == 0)
        else:
            self.run_btn.setEnabled(idle and self._pdf is not None and bool(self._pages))
        self.add_btn.setEnabled(idle)
        self.remove_btn.setEnabled(idle and bool(self.grid.selectedItems()))
        self.clear_btn.setEnabled(idle and (n > 0 or self._pdf is not None))
        self.pdf_card.close_btn.setEnabled(idle)
        for b in self.mode_group.buttons():
            b.setEnabled(idle)
        for w in (self.drop_zone, self.pdf_drop, self.size_combo, self.margin_combo, self.fmt_combo, self.dpi_combo,
                  self.all_radio, self.range_radio):
            w.setEnabled(idle)

    # -------------------------------------------------------- exportación
    def _start(self) -> None:
        if self._task is not None:
            return
        if self._mode() == MODE_IMG2PDF:
            paths = self.grid.paths()
            if not paths:
                return
            default = str(unique_path(output.beside(paths[0], "imagenes_unidas.pdf")))
            out_path, _ = QFileDialog.getSaveFileName(self, "Guardar PDF", default, "Archivos PDF (*.pdf)")
            if not out_path:
                return
            if not out_path.lower().endswith(".pdf"):
                out_path += ".pdf"
            page_mode, margin = self.size_combo.currentData(), self.margin_combo.currentData()
            self._open_dir = str(Path(out_path).parent)

            def job(progress):
                return "pdf", out_path, images_to_pdf(paths, out_path, page_mode, margin, progress)
        else:
            if self._pdf is None or not self._pages:
                return
            src, pages = self._pdf.path, list(self._pages)
            fmt, dpi, quality = self.fmt_combo.currentData(), self.dpi_combo.currentData(), self.quality.value()
            out_dir = unique_path(output.beside(src, f"{Path(src).stem}_paginas"))
            self._open_dir = str(out_dir)

            def job(progress):
                return "images", str(out_dir), pdf_to_images(src, out_dir, pages, fmt, dpi, quality, progress)

        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Convirtiendo…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(job, self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)))
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo convertir: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    def _on_done(self, result) -> None:
        kind, target, detail = result
        if kind == "pdf":
            self._set_status(f"✔ Listo: «{Path(target).name}» ({detail} páginas)", "success")
            self.set_chain_path(target)  # el PDF resultante se puede seguir editando
        else:
            n = len(detail)
            self._set_status(f"✔ {plural(n, 'imagen guardada', 'imágenes guardadas')} en «{Path(target).name}»",
                             "success")
        self.open_btn.setVisible(True)

    def _task_finished(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.deleteLater()
        self.progress.setVisible(False)
        self._on_pdf_options()

    def _open_folder(self) -> None:
        if self._open_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._open_dir))

    def shutdown(self) -> None:
        for w in list(self._thumb_workers):
            w.requestInterruption()
            w.wait(3000)
        if self._task is not None:
            self._task.wait(60000)
