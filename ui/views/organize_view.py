"""Herramienta «Organizar»: reordenar, rotar y eliminar páginas de un PDF."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider

from core.organize import detect_blank_pages, organize_pdf
from core.pdf_engine import format_size, unique_path
from core import output
from ui import icons
from ui.text import plural
from ui.views.base import BaseView
from ui.widgets.elided_label import ElidedLabel, WrapLabel
from ui.widgets.drop_zone import DropZone
from ui.widgets.organize_grid import OrganizeGrid
from ui.workers import PageThumbWorker, TaskWorker
from ui.widgets.themed_progress import ThemedProgressBar


class OrganizeView(BaseView):
    tool_key = "organize"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Organizar páginas",
            "Arrastrá las páginas para reordenarlas. Pasá el mouse sobre una miniatura para rotarla o eliminarla.",
            parent,
        )
        self._info = None
        self._page_worker: PageThumbWorker | None = None
        self._task: TaskWorker | None = None
        self._open_dir: str | None = None
        self._detect: TaskWorker | None = None
        self._gen = 0

        self.drop_zone = DropZone("Soltá un PDF acá", "o hacé clic para elegirlo", multiple=False)
        self.drop_zone.setFixedHeight(88)
        self.drop_zone.files_dropped.connect(lambda paths: self.load_file(paths[0]))
        self.root.addWidget(self.drop_zone)

        self.summary = ElidedLabel("Ningún archivo cargado", keep_meta=True)
        self.summary.setObjectName("summary")
        self.restore_btn = QPushButton("Restablecer cambios")
        self.restore_btn.clicked.connect(lambda: self.grid.restore())
        self.close_btn = self.close_file_button()
        self.close_btn.clicked.connect(self.reset)
        bar = QHBoxLayout()
        bar.addWidget(self.summary, 1)
        bar.addWidget(self.restore_btn)
        bar.addWidget(self.close_btn)
        self.root.addLayout(bar)

        # detección de hojas en blanco (marca como eliminadas las que encuentra; se revisan antes de guardar)
        self.blank_btn = QPushButton("Detectar hojas en blanco")
        self.blank_btn.setIcon(icons.icon("eraser", "#e2e8f0"))
        self.blank_btn.clicked.connect(self._detect_blank)
        self.tol_slider = QSlider(Qt.Orientation.Horizontal)
        self.tol_slider.setRange(980, 999)  # 98,0 % … 99,9 % de píxeles de fondo
        self.tol_slider.setValue(995)
        self.tol_slider.setFixedWidth(180)
        self.tol_slider.setToolTip("Más alto = sólo hojas realmente vacías; más bajo = también las casi vacías")
        self.tol_label = QLabel("")
        self.tol_label.setObjectName("summary")
        self.tol_label.setMinimumWidth(48)
        self.tol_slider.valueChanged.connect(self._on_tolerance)
        cap = QLabel("Tolerancia")
        cap.setObjectName("summary")
        blank_row = QHBoxLayout()
        blank_row.setSpacing(10)
        blank_row.addWidget(self.blank_btn)
        blank_row.addWidget(cap)
        blank_row.addWidget(self.tol_slider)
        blank_row.addWidget(self.tol_label)
        blank_row.addStretch(1)
        self.root.addLayout(blank_row)
        self._on_tolerance()

        self.grid = OrganizeGrid()
        self.grid.changed.connect(self._refresh)
        self.root.addWidget(self.grid, 1)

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
        self.run_btn = QPushButton("Guardar PDF")
        self.run_btn.setObjectName("primary")
        self.run_btn.setIcon(icons.icon("organize", "#ffffff"))
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)
        self._refresh()

    # ---------- carga / reinicio ----------
    def load_path(self, path: str) -> None:
        self.load_file(path)

    def load_file(self, path: str) -> None:
        if self._task is not None:
            return
        self.reset()
        self.summary.setText("Cargando…")
        worker = PageThumbWorker(path, parent=self)
        worker.opened.connect(self._on_opened)
        worker.page_ready.connect(self._on_page_ready)
        worker.failed.connect(self._on_load_failed)
        self._page_worker = worker
        worker.start()

    def _stop_page_worker(self) -> None:
        w, self._page_worker = self._page_worker, None
        if w is not None:
            w.requestInterruption()
            w.wait(5000)
            w.deleteLater()

    def _on_tolerance(self, *_args) -> None:
        self.tol_label.setText(f"{self.tol_slider.value() / 10:.1f} %".replace(".", ","))

    def _detect_blank(self) -> None:
        if self._info is None or self._detect is not None or self._task is not None:
            return
        path, tol, gen = self._info.path, self.tol_slider.value() / 1000.0, self._gen
        self._set_status("Buscando hojas en blanco…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(lambda cb: detect_blank_pages(path, tol, cb), self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)) if gen == self._gen else None)
        task.succeeded.connect(lambda blanks: self._on_blanks(gen, blanks))
        task.failed.connect(lambda m: self._set_status(f"No se pudo analizar: {m}", "error") if gen == self._gen else None)
        task.finished.connect(self._detect_finished)
        self._detect = task
        self._refresh()
        task.start()

    def _on_blanks(self, gen: int, blanks: list[int]) -> None:
        if gen != self._gen:
            return
        removed = self.grid.delete_originals(set(blanks))
        if not blanks:
            self._set_status("No se encontraron hojas en blanco con esa tolerancia.", "info")
        elif not removed:
            self._set_status("Las hojas en blanco ya estaban eliminadas.", "info")
        else:
            self._set_status(f"Se marcaron {plural(removed, 'hoja en blanco', 'hojas en blanco')} como eliminadas. "
                             "Revisalas y, si alguna no corresponde, tocá \"Restablecer cambios\".", "success")

    def _detect_finished(self) -> None:
        task, self._detect = self._detect, None
        if task is not None:
            task.deleteLater()
        self.progress.setVisible(False)
        self._refresh()

    def reset(self) -> None:
        if self._task is not None:
            return
        self._gen += 1  # descarta una detección en curso
        self._stop_page_worker()
        self._info = None
        self.grid.set_page_count(0)
        self._set_status("")
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self.progress.setVisible(False)
        self._refresh()

    def _on_opened(self, info) -> None:
        if self.sender() is not self._page_worker:
            return
        self._info = info
        self.grid.set_page_count(info.pages)
        self._refresh()

    def _on_page_ready(self, index: int, image) -> None:
        if self.sender() is self._page_worker:
            self.grid.set_thumbnail(index, image)

    def _on_load_failed(self, message: str) -> None:
        if self.sender() is not self._page_worker:
            return
        self._set_status(message, "error")
        self._refresh()

    # ---------- estado ----------
    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _refresh(self, *_args) -> None:
        loaded, idle = self._info is not None, self._task is None
        if loaded:
            total, deleted, rotated = self.grid.stats()
            parts = [f"{self._info.name} · {self.grid.count()} de {total} páginas · {format_size(self._info.size_bytes)}"]
            if deleted:
                parts.append(f"{deleted} eliminada{'s' if deleted != 1 else ''}")
            if rotated:
                parts.append(f"{rotated} rotada{'s' if rotated != 1 else ''}")
            self.summary.setText(" · ".join(parts))
        elif self._page_worker is None:
            self.summary.setText("Ningún archivo cargado")
        self.run_btn.setEnabled(loaded and idle and self.grid.count() > 0)
        self.restore_btn.setEnabled(loaded and idle and self.grid.is_modified())
        self.blank_btn.setEnabled(loaded and idle and self._detect is None)
        self.tol_slider.setEnabled(idle and self._detect is None)
        self.close_btn.setEnabled(idle and (loaded or self._page_worker is not None))
        self.drop_zone.setEnabled(idle)
        self.grid.setEnabled(idle)

    # ---------- exportación ----------
    def _start(self) -> None:
        if self._info is None or self._task is not None or self.grid.count() == 0:
            return
        src, ops = self._info.path, self.grid.ops()
        dst = unique_path(output.beside(src, f"{Path(src).stem}_organizado.pdf"))
        self._open_dir = str(dst.parent)
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Guardando…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)

        def job(progress):
            n = organize_pdf(src, dst, ops)
            progress(1, 1)
            return str(dst), n

        task = TaskWorker(job, self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)))
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo guardar: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    def _on_done(self, result) -> None:
        out, n = result
        self._set_status(f"✔ Listo: «{Path(out).name}» ({n} páginas)", "success")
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
        if self._detect is not None:
            self._detect.wait(15000)
        self._stop_page_worker()
        if self._task is not None:
            self._task.wait(15000)
