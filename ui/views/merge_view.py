"""Herramienta «Unir»: combina varios PDFs en uno, en el orden elegido."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
)

from core.pdf_engine import format_size
from core import output
from ui import icons
from ui.views.base import BaseView
from ui.widgets.drop_zone import DropZone
from ui.widgets.page_grid import PageGrid
from ui.workers import MergeWorker, ThumbnailWorker
from ui.widgets.themed_progress import ThemedProgressBar


class MergeView(BaseView):
    tool_key = "merge"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Unir PDFs",
            "Arrastrá varios PDFs, ordenalos arrastrando las tarjetas y exportalos como un único archivo.",
            parent,
        )
        self._thumb_workers: set[ThumbnailWorker] = set()
        self._merge_worker: MergeWorker | None = None
        self._last_output: str | None = None

        self.drop_zone = DropZone("Soltá tus PDFs acá", "o hacé clic para seleccionarlos desde el explorador")
        self.drop_zone.files_dropped.connect(self.add_files)
        self.root.addWidget(self.drop_zone)

        # Barra de herramientas de la lista
        self.summary = QLabel("Sin archivos")
        self.summary.setObjectName("summary")
        self.add_btn = QPushButton("Agregar PDFs")
        self.add_btn.setIcon(icons.icon("plus", "#e2e8f0"))
        self.add_btn.clicked.connect(self.drop_zone.browse)
        self.remove_btn = QPushButton("Quitar selección")
        self.remove_btn.setObjectName("danger")
        self.remove_btn.setIcon(icons.icon("trash", "#e2e8f0"))
        self.remove_btn.clicked.connect(self._remove_selected)
        self.clear_btn = QPushButton("Limpiar todo")
        self.clear_btn.clicked.connect(self.reset)
        bar = QHBoxLayout()
        bar.addWidget(self.summary, 1)
        bar.addWidget(self.add_btn)
        bar.addWidget(self.remove_btn)
        bar.addWidget(self.clear_btn)
        self.root.addLayout(bar)

        self.grid = PageGrid()
        self.grid.files_dropped.connect(self.add_files)
        self.grid.itemSelectionChanged.connect(self._refresh)
        self.grid.model().rowsInserted.connect(self._refresh)
        self.grid.model().rowsRemoved.connect(self._refresh)
        self.root.addWidget(self.grid, 1)

        # Pie: progreso, estado y acción principal
        self.progress = ThemedProgressBar()
        self.progress.setVisible(False)
        self.root.addWidget(self.progress)

        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.open_btn = QPushButton("Mostrar en carpeta")
        self.open_btn.setIcon(icons.icon("folder", "#e2e8f0"))
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self.open_btn.clicked.connect(self._open_output_folder)
        self.merge_btn = QPushButton("Unir y guardar")
        self.merge_btn.setObjectName("primary")
        self.merge_btn.setIcon(icons.icon("merge", "#ffffff"))
        self.merge_btn.clicked.connect(self._start_merge)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.merge_btn)
        self.root.addLayout(foot)

        self._refresh()

    # ---- estado ----
    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _busy(self) -> bool:
        return self._merge_worker is not None

    def _refresh(self, *_args) -> None:
        infos = self.grid.loaded_infos()
        pending = self.grid.pending_count()
        if not infos and not pending:
            self.summary.setText("Sin archivos")
        else:
            pages = sum(i.pages for i in infos)
            size = format_size(sum(i.size_bytes for i in infos))
            text = f"{len(infos)} archivo{'s' if len(infos) != 1 else ''} · {pages} páginas · {size}"
            if pending:
                text += f" · cargando {pending}…"
            self.summary.setText(text)
        idle = not self._busy()
        self.merge_btn.setEnabled(idle and len(infos) >= 2 and pending == 0)
        self.remove_btn.setEnabled(idle and bool(self.grid.selectedItems()))
        self.clear_btn.setEnabled(idle and self.grid.count() > 0)
        self.add_btn.setEnabled(idle)

    # ---- agregar / quitar ----
    def add_files(self, paths: list[str]) -> None:
        if self._busy():
            return
        jobs = [(self.grid.add_placeholder(p), p) for p in paths]
        if not jobs:
            return
        self._set_status("")
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        worker = ThumbnailWorker(jobs, self)
        worker.loaded.connect(self._on_loaded)
        worker.failed.connect(self._on_failed)
        worker.finished.connect(lambda w=worker: self._thumb_done(w))
        self._thumb_workers.add(worker)
        worker.start()

    def _on_loaded(self, item_id: int, info, image) -> None:
        self.grid.set_loaded(item_id, info, image)
        self._refresh()

    def _on_failed(self, item_id: int, message: str) -> None:
        self.grid.remove_by_id(item_id)
        self._set_status(message, "error")
        self._refresh()

    def _thumb_done(self, worker: ThumbnailWorker) -> None:
        self._thumb_workers.discard(worker)
        worker.deleteLater()
        self._refresh()

    def _remove_selected(self) -> None:
        self.grid.remove_selected()

    def load_path(self, path: str) -> None:
        self.add_files([path])

    def reset(self) -> None:
        """Cancela cargas de miniaturas en curso y deja la vista como recién abierta."""
        if self._busy():
            return
        for w in list(self._thumb_workers):
            w.loaded.disconnect()
            w.failed.disconnect()
            w.requestInterruption()
        self.grid.clear()
        self._set_status("")
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self.progress.setVisible(False)
        self._refresh()

    # ---- exportación en segundo plano ----
    def _start_merge(self) -> None:
        infos = self.grid.loaded_infos()
        if len(infos) < 2 or self._busy():
            return
        default = str(output.beside(infos[0].path, "unido.pdf"))
        out_file, _ = QFileDialog.getSaveFileName(self, "Guardar PDF unido", default, "Archivos PDF (*.pdf)")
        if not out_file:
            return
        if not out_file.lower().endswith(".pdf"):
            out_file += ".pdf"

        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Uniendo archivos…")
        self.progress.setRange(0, len(infos))
        self.progress.setValue(0)
        self.progress.setVisible(True)
        worker = MergeWorker([i.path for i in infos], out_file, self)
        worker.progress.connect(lambda done, total: self.progress.setValue(done))
        worker.succeeded.connect(self._on_merge_ok)
        worker.failed.connect(self._on_merge_failed)
        worker.finished.connect(self._merge_done)
        self._merge_worker = worker
        self._refresh()
        worker.start()

    def _on_merge_ok(self, output: str, pages: int) -> None:
        self._last_output = output
        self._set_status(f"✔ Listo: «{Path(output).name}» ({pages} páginas)", "success")
        self.open_btn.setVisible(True)
        self.set_chain_path(output)

    def _on_merge_failed(self, message: str) -> None:
        self._set_status(f"No se pudo unir: {message}", "error")

    def _merge_done(self) -> None:
        worker, self._merge_worker = self._merge_worker, None
        if worker is not None:
            worker.deleteLater()
        self.progress.setVisible(False)
        self._refresh()

    def _open_output_folder(self) -> None:
        if self._last_output:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self._last_output).parent)))

    def shutdown(self) -> None:
        for w in list(self._thumb_workers):
            w.requestInterruption()
            w.wait(3000)
        if self._merge_worker is not None:
            self._merge_worker.wait(10000)
