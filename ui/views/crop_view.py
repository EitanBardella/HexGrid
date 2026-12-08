"""Herramienta «Recortar márgenes»: recorte visual de páginas con detección automática de márgenes."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
)

from core.crop import CROP_STANDARD, CROP_STRICT, crop_pdf, detect_margins
from core.pdf_engine import PdfError, format_size, info_from_doc, open_pdf, render_page, unique_path
from core import output
from core.split import expand_pages, parse_ranges
from ui import icons
from ui.views.base import BaseView
from ui.widgets.fit_width import fit_width
from ui.widgets.elided_label import ElidedLabel, WrapLabel
from ui.widgets.drop_zone import DropZone, pdf_paths_from_mime
from ui.widgets.rect_selector_viewer import RectSelectorViewer
from ui.workers import TaskWorker
from ui.widgets.themed_progress import ThemedProgressBar
from ui.widgets.no_wheel_combo import NoWheelComboBox

VIEW_RES = 1600
SCOPE_CURRENT, SCOPE_ALL, SCOPE_RANGE = 0, 1, 2
FULL_PAGE = (0.0, 0.0, 1.0, 1.0)
MM = 25.4 / 72


class CropView(BaseView):
    tool_key = "crop"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Recortar márgenes",
            "Arrastrá los bordes del recuadro para elegir qué conservar, o detectá los márgenes automáticamente.",
            parent,
        )
        self.setAcceptDrops(True)
        self._doc = None
        self._path: str | None = None
        self._page = 0
        self._task: TaskWorker | None = None
        self._detect: TaskWorker | None = None
        self._gen = 0
        self._open_dir: str | None = None
        self._pages: list[int] | None = []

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
        body.addWidget(self._build_panel())
        self.root.addLayout(body, 1)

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
        self.run_btn = QPushButton("Recortar y guardar")
        self.run_btn.setObjectName("primary")
        self.run_btn.setIcon(icons.icon("crop", "#ffffff"))
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)
        self._on_scope_changed()

    # ------------------------------------------------------------------ UI
    def _build_viewer_column(self) -> QVBoxLayout:
        self.drop_zone = DropZone("Soltá un PDF acá", "o hacé clic para elegirlo", multiple=False)
        self.drop_zone.files_dropped.connect(lambda paths: self.load_file(paths[0]))
        self.viewer = RectSelectorViewer(multi=False, dim_outside=True)
        self.viewer.rects_changed.connect(self._update_readout)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.drop_zone)
        self.stack.addWidget(self.viewer)
        self.prev_btn = QPushButton("‹  Anterior")
        self.prev_btn.clicked.connect(lambda: self._go(-1))
        self.next_btn = QPushButton("Siguiente  ›")
        self.next_btn.clicked.connect(lambda: self._go(1))
        for b in (self.prev_btn, self.next_btn):
            b.setStyleSheet("padding: 8px 8px;")  # compactos: la navegación no fuerza un ancho mínimo grande
        self.page_label = QLabel("—")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_label.setMinimumWidth(0)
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

    @staticmethod
    def _small(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("summary")
        return lbl

    def _build_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        fit_width(panel, 310)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        title = QLabel("Área a conservar")
        title.setObjectName("panelTitle")
        lay.addWidget(title)

        self.auto_btn = QPushButton("Detectar márgenes")
        self.auto_btn.setIcon(icons.icon("crop", "#e2e8f0"))
        self.auto_btn.clicked.connect(self._auto_detect)
        lay.addWidget(self.auto_btn)
        self.margin_spin = QDoubleSpinBox()
        self.margin_spin.setRange(0, 50)
        self.margin_spin.setValue(5)
        self.margin_spin.setDecimals(1)
        self.margin_spin.setSuffix(" mm")
        lay.addWidget(self._small("Margen de seguridad"))
        lay.addWidget(self.margin_spin)
        self.reset_rect_btn = QPushButton("Restablecer página")
        self.reset_rect_btn.clicked.connect(lambda: self.viewer.set_box(FULL_PAGE))
        lay.addWidget(self.reset_rect_btn)
        self.readout = self._small("")
        self.readout.setWordWrap(True)
        lay.addWidget(self.readout)

        lay.addSpacing(6)
        lay.addWidget(self._small("Aplicar a"))
        self.scope_combo = NoWheelComboBox()
        self.scope_combo.addItems(["Página actual", "Todas las páginas", "Rango específico"])
        self.scope_combo.currentIndexChanged.connect(self._on_scope_changed)
        lay.addWidget(self.scope_combo)
        self.range_edit = QLineEdit()
        self.range_edit.setPlaceholderText("ej. 1-3, 5")
        self.range_edit.textChanged.connect(self._on_scope_changed)
        lay.addWidget(self.range_edit)

        lay.addWidget(self._small("Modo de recorte"))
        self.mode_combo = NoWheelComboBox()
        self.mode_combo.addItem("Estándar (reversible)", CROP_STANDARD)
        self.mode_combo.addItem("Estricto (definitivo)", CROP_STRICT)
        self.mode_combo.currentIndexChanged.connect(self._update_mode_hint)
        lay.addWidget(self.mode_combo)
        self.mode_hint = self._small("")
        self.mode_hint.setWordWrap(True)
        lay.addWidget(self.mode_hint)
        lay.addStretch(1)
        self._update_mode_hint()
        return panel

    def _update_mode_hint(self, *_args) -> None:
        if self.mode_combo.currentData() == CROP_STANDARD:
            self.mode_hint.setText("Cambia el área visible; el contenido original sigue dentro del archivo "
                                   "y el recorte se puede revertir.")
        else:
            self.mode_hint.setText("También reduce el MediaBox, así ningún visor muestra lo recortado. "
                                   "El contenido no se borra del archivo: para eliminarlo usá «Censurar».")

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
        self.reset()
        self._doc, self._path, self._page = doc, path, 0
        info = info_from_doc(doc, path)
        self.file_label.setText(f"{info.name} · {info.pages} páginas · {format_size(info.size_bytes)}")
        self.stack.setCurrentWidget(self.viewer)
        self._show_page()
        self.viewer.set_box(FULL_PAGE)
        self._on_scope_changed()

    def _close_doc(self) -> None:
        if self._doc is not None:
            self._doc.close()
            self._doc = None

    def reset(self) -> None:
        if self._task is not None:
            return
        self._gen += 1  # descarta una detección en curso
        self._close_doc()
        self._path, self._page = None, 0
        self.viewer.clear_page()
        self.stack.setCurrentWidget(self.drop_zone)
        self.page_label.setText("—")
        self.file_label.setText("Ningún archivo cargado")
        self.scope_combo.setCurrentIndex(SCOPE_CURRENT)
        self.range_edit.clear()
        self.mode_combo.setCurrentIndex(0)
        self.margin_spin.setValue(5)
        self.readout.setText("")
        self._set_status("")
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self.progress.setVisible(False)
        self._on_scope_changed()

    def _show_page(self) -> None:
        t = render_page(self._doc, self._page, VIEW_RES)
        self.viewer.set_page(QImage(t.samples, t.width, t.height, t.stride, QImage.Format.Format_RGB888).copy())
        self.page_label.setText(f"{self._page + 1} / {self._doc.page_count}")
        self._update_readout()
        if self.scope_combo.currentIndex() == SCOPE_CURRENT:
            self._on_scope_changed()

    def _go(self, delta: int) -> None:
        if self._doc is None:
            return
        self._page = max(0, min(self._doc.page_count - 1, self._page + delta))
        self._show_page()
        self._refresh()

    def _update_readout(self, *_args) -> None:
        rect = self.viewer.box()
        if self._doc is None or rect is None:
            self.readout.setText("")
            return
        r = self._doc[self._page].rect
        w, h = (rect[2] - rect[0]) * r.width * MM, (rect[3] - rect[1]) * r.height * MM
        self.readout.setText(f"Se conservan {w:.0f} × {h:.0f} mm  (página: {r.width * MM:.0f} × {r.height * MM:.0f} mm)")
        self._refresh()

    # --------------------------------------------------------------- alcance
    def _on_scope_changed(self, *_args) -> None:
        scope = self.scope_combo.currentIndex()
        self.range_edit.setVisible(scope == SCOPE_RANGE)
        self._pages, invalid = None, False
        if self._doc is not None:
            n = self._doc.page_count
            if scope == SCOPE_CURRENT:
                self._pages = [self._page + 1]
            elif scope == SCOPE_ALL:
                self._pages = list(range(1, n + 1))
            else:
                text = self.range_edit.text().strip()
                if text:
                    try:
                        self._pages = expand_pages(parse_ranges(text, n))
                    except ValueError:
                        invalid = True
        self.range_edit.setProperty("invalid", invalid)
        self.range_edit.style().unpolish(self.range_edit)
        self.range_edit.style().polish(self.range_edit)
        self._refresh()

    # ---------------------------------------------------------------- estado
    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _refresh(self, *_args) -> None:
        busy = self._task is not None or self._detect is not None
        loaded = self._doc is not None
        self.run_btn.setEnabled(not busy and loaded and bool(self._pages) and self.viewer.box() is not None)
        self.auto_btn.setEnabled(not busy and loaded and bool(self._pages))
        self.reset_rect_btn.setEnabled(not busy and loaded)
        self.open_pdf_btn.setEnabled(not busy)
        self.close_btn.setEnabled(self._task is None and (loaded or self._detect is not None))
        for w in (self.scope_combo, self.range_edit, self.mode_combo, self.margin_spin):
            w.setEnabled(not busy and loaded)
        self.prev_btn.setEnabled(not busy and loaded and self._page > 0)
        self.next_btn.setEnabled(not busy and loaded and self._doc is not None and self._page < self._doc.page_count - 1)

    # --------------------------------------------------- detección automática
    def _auto_detect(self) -> None:
        if self._path is None or not self._pages or self._detect is not None:
            return
        path, pages, margin, gen = self._path, list(self._pages), self.margin_spin.value(), self._gen
        self._set_status("Analizando el contenido…")
        self.progress.setRange(0, len(pages))
        self.progress.setValue(0)
        self.progress.setVisible(True)
        task = TaskWorker(lambda cb: detect_margins(path, pages, margin, cb), self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)))
        task.succeeded.connect(lambda r: self._on_detected(gen, r, len(pages)))
        task.failed.connect(lambda m: self._set_status(f"No se pudo analizar: {m}", "error") if gen == self._gen else None)
        task.finished.connect(self._detect_finished)
        self._detect = task
        self._refresh()
        task.start()

    def _on_detected(self, gen: int, rect, n_pages: int) -> None:
        if gen != self._gen:
            return
        if rect is None:
            self._set_status("Las páginas elegidas están en blanco: no hay contenido que detectar.", "error")
            return
        self.viewer.set_box(rect)
        what = "la página" if n_pages == 1 else f"las {n_pages} páginas"
        self._set_status(f"Márgenes detectados sobre {what} (+{self.margin_spin.value():g} mm de seguridad). "
                         "Podés ajustar el recuadro a mano.", "success")

    def _detect_finished(self) -> None:
        task, self._detect = self._detect, None
        if task is not None:
            task.deleteLater()
        self.progress.setVisible(False)
        self._refresh()

    # -------------------------------------------------------------- exportar
    def _start(self) -> None:
        rect = self.viewer.box()
        if self._task is not None or not (self._path and self._pages and rect):
            return
        src, pages, mode = self._path, list(self._pages), self.mode_combo.currentData()
        dst = unique_path(output.beside(src, f"{Path(src).stem}_recortado.pdf"))
        self._open_dir = str(dst.parent)

        def job(progress):
            n = crop_pdf(src, dst, rect, pages, mode, progress)
            return str(dst), n

        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Recortando…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(job, self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)))
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo recortar: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    def _on_done(self, result) -> None:
        out, n = result
        self._set_status(f"✔ Listo: «{Path(out).name}» ({n} página{'s' if n != 1 else ''} recortada{'s' if n != 1 else ''})",
                         "success")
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
        self._gen += 1
        for w in (self._detect, self._task):
            if w is not None:
                w.wait(30000)
        self._close_doc()
