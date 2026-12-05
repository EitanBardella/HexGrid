"""Herramienta «Estudio y Escaneos»: varias páginas por hoja, lectura nocturna y fotocopia limpia."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.pdf_engine import PdfError, read_info, unique_path
from core import output
from core.metrics import RunMetrics
from core.ocr import OcrCancelled
from core.study_scan import (
    IMAGE_EXTENSIONS,
    MODE_BW,
    MODE_GRAY,
    clean_scan_pdf,
    count_inputs,
    dark_mode_pdf,
    nup_pdf,
)
from ui import icons
from ui.text import plural
from ui.views.base import BaseView
from ui.widgets.drop_zone import DropZone
from ui.widgets.no_wheel_combo import NoWheelComboBox
from ui.widgets.pdf_source import PdfSource
from ui.widgets.themed_progress import ThemedProgressBar
from ui.workers import TaskWorker

MODE_NUP, MODE_DARK, MODE_CLEAN = 0, 1, 2
PATH_ROLE = Qt.ItemDataRole.UserRole
SCAN_EXTENSIONS = (".pdf",) + IMAGE_EXTENSIONS
SCAN_FILTER = "PDFs e imágenes (*.pdf *.jpg *.jpeg *.png *.webp *.bmp)"


class StudyScanView(BaseView):
    tool_key = "study"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Estudio y Escaneos",
            "Imprimí varias páginas por hoja, pasá un PDF a modo lectura nocturna o limpiá fotos de documentos.",
            parent,
        )
        self._pdf = None
        self._task: TaskWorker | None = None
        self._open_dir: str | None = None
        self._count_cache: dict[str, int] = {}

        # selector de modo
        self.mode_group = QButtonGroup(self)
        seg = QHBoxLayout()
        seg.setSpacing(6)
        for i, text in enumerate(("Varias páginas por hoja", "Lectura nocturna", "Fotocopia limpia")):
            b = QPushButton(text)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setMinimumWidth(150)
            self.mode_group.addButton(b, i)
            seg.addWidget(b)
        seg.addStretch(1)
        self.root.addLayout(seg)

        # origen: un PDF (N-up y nocturno) o varios archivos (fotocopia limpia)
        self.pdf_source = PdfSource(show_range=False)
        self.pdf_source.file_chosen.connect(self.load_pdf)
        self.pdf_source.closed.connect(self.reset)
        self.root.addWidget(self.pdf_source)
        self.clean_box = self._build_clean_source()
        self.root.addWidget(self.clean_box)

        self.options = QStackedWidget()
        self.options.addWidget(self._build_nup_page())
        self.options.addWidget(self._build_dark_page())
        self.options.addWidget(self._build_clean_page())
        self.root.addWidget(self.options)
        self.root.addStretch(1)
        self.mode_group.idClicked.connect(self._on_mode)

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
        self._cancel: threading.Event | None = None
        self.run_btn = QPushButton("Crear PDF")
        self.run_btn.setObjectName("primary")
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.cancel_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)
        self._on_mode(MODE_NUP)

    # ------------------------------------------------------------------ UI
    @staticmethod
    def _small(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("summary")
        lbl.setWordWrap(True)
        return lbl

    @staticmethod
    def _panel(title: str) -> tuple[QFrame, QVBoxLayout]:
        panel = QFrame()
        panel.setObjectName("panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(8)
        head = QLabel(title)
        head.setObjectName("panelTitle")
        lay.addWidget(head)
        return panel, lay

    def _build_clean_source(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.clean_drop = DropZone("Soltá tus fotos o PDFs escaneados acá", "JPG, PNG o PDF · o hacé clic para elegirlos",
                                   extensions=SCAN_EXTENSIONS, filter_text=SCAN_FILTER)
        self.clean_drop.setFixedHeight(88)
        self.clean_drop.files_dropped.connect(self.add_clean_files)
        lay.addWidget(self.clean_drop)
        self.summary = self._small("Sin archivos")
        self.remove_btn = self.danger_button("Quitar selección")
        self.remove_btn.setIcon(icons.icon("trash", "#e2e8f0"))
        self.remove_btn.clicked.connect(self._remove_selected)
        self.clear_btn = QPushButton("Limpiar todo")
        self.clear_btn.clicked.connect(self.reset)
        bar = QHBoxLayout()
        bar.addWidget(self.summary, 1)
        bar.addWidget(self.remove_btn)
        bar.addWidget(self.clear_btn)
        lay.addLayout(bar)
        self.files = QListWidget()
        self.files.setObjectName("fileList")
        self.files.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.files.setMaximumHeight(150)
        self.files.itemSelectionChanged.connect(self._refresh)
        lay.addWidget(self.files)
        return box

    def _build_nup_page(self) -> QWidget:
        panel, lay = self._panel("Varias páginas por hoja")
        lay.addWidget(self._small("Ahorrá papel al imprimir o armá un resumen: el PDF resultante tiene hojas A4 con "
                                  "varias páginas del original reducidas, en orden de lectura."))
        self.nup_group = QButtonGroup(self)
        row = QHBoxLayout()
        for n, text in ((2, "2 por hoja (A4 apaisado)"), (4, "4 por hoja (grilla de 2 × 2)")):
            rb = QRadioButton(text)
            rb.setChecked(n == 2)
            self.nup_group.addButton(rb, n)
            row.addWidget(rb)
        row.addStretch(1)
        lay.addLayout(row)
        self.border_check = QCheckBox("Dibujar un borde fino alrededor de cada página")
        lay.addWidget(self.border_check)
        self.nup_group.idClicked.connect(self._refresh)
        return panel

    def _build_dark_page(self) -> QWidget:
        panel, lay = self._panel("Lectura nocturna")
        lay.addWidget(self._small("Fondo gris oscuro (#1E1E1E) y texto gris claro (#E5E5E5) para leer de noche con menos "
                                  "cansancio. El texto sigue siendo buscable. El PDF resultante es de imágenes, por lo que "
                                  "puede pesar más que el original."))
        self.keep_images_check = QCheckBox("Mantener los colores de las fotos e imágenes (no invertirlas)")
        self.keep_images_check.setChecked(True)
        lay.addWidget(self.keep_images_check)
        row = QHBoxLayout()
        row.addWidget(self._small("Calidad"))
        self.dpi_combo = NoWheelComboBox()
        self.dpi_combo.addItem("Liviana (110 ppp)", 110)
        self.dpi_combo.addItem("Equilibrada (150 ppp)", 150)
        self.dpi_combo.addItem("Alta (200 ppp)", 200)
        self.dpi_combo.setCurrentIndex(1)
        self.dpi_combo.setMaximumWidth(220)
        row.addWidget(self.dpi_combo)
        row.addStretch(1)
        lay.addLayout(row)
        return panel

    def _slider(self, lo: int, hi: int, value: int) -> QSlider:
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(lo, hi)
        s.setValue(value)
        s.setFixedWidth(220)
        return s

    def _build_clean_page(self) -> QWidget:
        panel, lay = self._panel("Fotocopia limpia")
        lay.addWidget(self._small("Convierte fotos de hojas en un PDF liviano: el fondo queda parejo (sin sombras), "
                                  "con más contraste y listo para imprimir o enviar. Una página A4 por foto."))
        self.clean_group = QButtonGroup(self)
        row = QHBoxLayout()
        for key, text in ((MODE_GRAY, "Escala de grises"), (MODE_BW, "Blanco y negro puro (más liviano)")):
            rb = QRadioButton(text)
            rb.setChecked(key == MODE_GRAY)
            rb.setProperty("scan_mode", key)
            self.clean_group.addButton(rb)
            row.addWidget(rb)
        row.addStretch(1)
        lay.addLayout(row)

        self.contrast_slider = self._slider(10, 25, 14)  # 1,0 … 2,5
        self.bright_slider = self._slider(7, 14, 10)  # 0,7 … 1,4
        self.contrast_label, self.bright_label = QLabel(""), QLabel("")
        for name, slider, label in (("Contraste", self.contrast_slider, self.contrast_label),
                                    ("Brillo", self.bright_slider, self.bright_label)):
            r = QHBoxLayout()
            cap = self._small(name)
            cap.setMinimumWidth(70)
            label.setObjectName("summary")
            label.setMinimumWidth(44)
            r.addWidget(cap)
            r.addWidget(slider)
            r.addWidget(label)
            r.addStretch(1)
            lay.addLayout(r)
            slider.valueChanged.connect(self._on_sliders)
        self.shadow_check = QCheckBox("Limpiar el fondo y las sombras")
        self.shadow_check.setChecked(True)
        lay.addWidget(self.shadow_check)
        self._on_sliders()
        return panel

    def _on_sliders(self, *_args) -> None:
        self.contrast_label.setText(f"{self.contrast_slider.value() / 10:.1f}×".replace(".", ","))
        self.bright_label.setText(f"{self.bright_slider.value() / 10:.1f}×".replace(".", ","))

    # -------------------------------------------------------------- modos
    def _mode(self) -> int:
        return self.mode_group.checkedId()

    def _on_mode(self, mode: int) -> None:
        self.options.setCurrentIndex(mode)
        self.pdf_source.setVisible(mode != MODE_CLEAN)
        self.clean_box.setVisible(mode == MODE_CLEAN)
        self.run_btn.setText(("Crear PDF por hojas", "Crear versión nocturna", "Crear fotocopia limpia")[mode])
        self.run_btn.setIcon(icons.icon("study", "#ffffff"))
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

    # -------------------------------------------------------------- archivos
    def load_pdf(self, path: str) -> None:
        if self._task is not None:
            return
        try:
            info = read_info(path)
        except PdfError as exc:
            self._set_status(str(exc), "error")
            return
        self._pdf = info
        self.pdf_source.set_info(info, "file-text")
        if self._mode() == MODE_CLEAN:
            self._set_mode(MODE_NUP)
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("")
        self._refresh()

    def load_path(self, path: str) -> None:
        if path.lower().endswith(IMAGE_EXTENSIONS):
            self.add_clean_files([path])
        elif self._mode() == MODE_CLEAN:
            self.add_clean_files([path])
        else:
            self.load_pdf(path)

    def add_clean_files(self, paths: list[str]) -> None:
        if self._task is not None:
            return
        self._set_mode(MODE_CLEAN)
        errors = []
        existing = {self.files.item(i).data(PATH_ROLE) for i in range(self.files.count())}
        for path in paths:
            if path in existing or not path.lower().endswith(SCAN_EXTENSIONS):
                continue
            try:
                n = count_inputs([path])
            except PdfError as exc:
                errors.append(str(exc))
                continue
            self._count_cache[path] = n
            detail = plural(n, "página", "páginas") if path.lower().endswith(".pdf") else "imagen"
            item = QListWidgetItem(f"{Path(path).name}\n{detail}")
            item.setData(PATH_ROLE, path)
            item.setToolTip(path)
            self.files.addItem(item)
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("\n".join(errors), "error" if errors else "info")
        self._refresh()

    def _remove_selected(self) -> None:
        for item in self.files.selectedItems():
            self._count_cache.pop(item.data(PATH_ROLE), None)
            self.files.takeItem(self.files.row(item))
        self._refresh()

    def reset(self) -> None:
        if self._task is not None:
            return
        self.files.clear()
        self._count_cache.clear()
        self._pdf = None
        self.pdf_source.set_info(None)
        self.nup_group.button(2).setChecked(True)
        self.border_check.setChecked(False)
        self.keep_images_check.setChecked(True)
        self.dpi_combo.setCurrentIndex(1)
        for b in self.clean_group.buttons():
            b.setChecked(b.property("scan_mode") == MODE_GRAY)
        self.contrast_slider.setValue(14)
        self.bright_slider.setValue(10)
        self.shadow_check.setChecked(True)
        self.progress.setVisible(False)
        self._set_mode(MODE_NUP)

    def _refresh(self, *_args) -> None:
        idle, mode = self._task is None, self._mode()
        n = self.files.count()
        pages = sum(self._count_cache.get(self.files.item(i).data(PATH_ROLE), 1) for i in range(n))
        self.summary.setText("Sin archivos" if not n else f"{plural(n, 'archivo', 'archivos')} · {plural(pages, 'página', 'páginas')} en total")
        if mode == MODE_CLEAN:
            self.run_btn.setEnabled(idle and n > 0)
        else:
            self.run_btn.setEnabled(idle and self._pdf is not None)
        self.remove_btn.setEnabled(idle and bool(self.files.selectedItems()))
        self.clear_btn.setEnabled(idle and (n > 0 or self._pdf is not None))
        self.clean_drop.setEnabled(idle)
        self.cancel_btn.setVisible(not idle and self._mode() != MODE_NUP)
        self.pdf_source.set_busy(not idle)
        self.options.setEnabled(idle)
        for b in self.mode_group.buttons():
            b.setEnabled(idle)

    # ------------------------------------------------------------ proceso
    def _start(self) -> None:
        if self._task is not None:
            return
        mode = self._mode()
        if mode == MODE_CLEAN:
            sources = [self.files.item(i).data(PATH_ROLE) for i in range(self.files.count())]
            if not sources:
                return
            checked = self.clean_group.checkedButton()
            scan_mode = checked.property("scan_mode") if checked else MODE_GRAY
            contrast, bright = self.contrast_slider.value() / 10, self.bright_slider.value() / 10
            shadows = self.shadow_check.isChecked()
            first = Path(sources[0])
            stem = first.stem if len(sources) == 1 else f"{first.stem}_y_otros"
            dst = str(unique_path(output.beside(first, f"{stem}_fotocopia.pdf")))

            def job(progress, on_phase):
                m = RunMetrics()
                try:
                    n = clean_scan_pdf(sources, dst, scan_mode, contrast, bright, shadows, progress=progress,
                                       cancel_event=cancel, metrics=m, on_phase=on_phase)
                except OcrCancelled:
                    return None, 0, m
                return dst, n, m
            label = "Limpiando"
        else:
            if self._pdf is None:
                return
            src = self._pdf.path
            if mode == MODE_NUP:
                per = self.nup_group.checkedId()
                border = self.border_check.isChecked()
                dst = str(unique_path(output.beside(src, f"{Path(src).stem}_{per}_por_hoja.pdf")))

                def job(progress, on_phase):
                    return dst, nup_pdf(src, dst, per, border, progress), None
                label = "Armando las hojas"
            else:
                dpi, keep = self.dpi_combo.currentData(), self.keep_images_check.isChecked()
                dst = str(unique_path(output.beside(src, f"{Path(src).stem}_nocturno.pdf")))

                def job(progress, on_phase):
                    m = RunMetrics()
                    try:
                        n = dark_mode_pdf(src, dst, dpi, keep, progress, cancel, m, on_phase)
                    except OcrCancelled:
                        return None, 0, m
                    return dst, n, m
                label = "Oscureciendo las páginas"
        self._open_dir = str(Path(dst).parent)
        self._current_mode = mode
        cancel = self._cancel = threading.Event()
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status(f"{label}…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(job, self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)))
        task.phase.connect(self._on_phase)
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo crear el PDF: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    def _on_phase(self, text: str) -> None:
        """Fase final (guardar y optimizar): barra indeterminada y aviso de que no es un cuelgue."""
        self.progress.setRange(0, 0)
        self.cancel_btn.setEnabled(False)
        self._set_status(text)

    def _cancel_run(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            self.cancel_btn.setEnabled(False)
            self._set_status("Cancelando…")

    def _on_done(self, result) -> None:
        out, count, metrics = result
        if out is None:
            self._set_status("Cancelado: no se guardó ningún archivo.")
            return
        size = Path(out).stat().st_size
        kb = f"{size / 1024:.0f} KB" if size < 1024 * 1024 else f"{size / 1024 / 1024:.1f} MB".replace(".", ",")
        mode = getattr(self, "_current_mode", self._mode())
        if mode == MODE_NUP:
            what = f"{plural(count, 'hoja', 'hojas')}"
        else:
            what = f"{plural(count, 'página', 'páginas')}"
        timing = f"Completado: {metrics.summary('hoja' if mode == MODE_NUP else 'página', 'hojas' if mode == MODE_NUP else 'páginas')} · " if metrics else "Listo: "
        self._set_status(f"✔ {timing}«{Path(out).name}» · {what} · {kb}", "success")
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
            self._task.wait(120000)
