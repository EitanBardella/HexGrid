"""Herramienta «Reparar PDF»: reabre un archivo dañado, truncado o con la tabla xref rota y lo guarda sano."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout

from core import output
from core.metrics import RunMetrics
from core.ocr import OcrCancelled
from core.pdf_engine import format_size, unique_path
from core.repair import RepairReport, describe, repair_pdf
from ui import icons
from ui.views.base import BaseView
from ui.widgets.drop_zone import DropZone
from ui.widgets.file_card import FileCard
from ui.widgets.themed_progress import ThemedProgressBar
from ui.workers import TaskWorker

RESULT_ROWS = [
    ("total", "Páginas encontradas"), ("recovered", "Páginas recuperadas"), ("skipped", "Páginas dañadas omitidas"),
    ("warned", "Con avisos (posiblemente incompletas)"), ("rebuilt", "Estructura interna"), ("size", "Tamaño"),
]


class RepairView(BaseView):
    tool_key = "repair"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Reparar PDF",
            "Abrí un PDF dañado, cortado o con la estructura rota y guardalo sano en un archivo nuevo. "
            "Todo se hace en tu equipo.",
            parent,
        )
        self._path: str | None = None
        self._task: TaskWorker | None = None
        self._cancel: threading.Event | None = None
        self._open_dir: str | None = None

        self.drop_zone = DropZone("Soltá el PDF dañado acá", "o hacé clic para elegirlo", multiple=False)
        self.drop_zone.files_dropped.connect(lambda paths: self.load_file(paths[0]))
        self.card = FileCard()
        self.card.closed.connect(self.reset)
        self.top_stack = QStackedWidget()
        self.top_stack.addWidget(self.drop_zone)
        self.top_stack.addWidget(self.card)
        self.top_stack.setFixedHeight(96)
        self.root.addWidget(self.top_stack)

        body = QHBoxLayout()
        body.setSpacing(16)
        body.addWidget(self._build_how_panel(), 2)
        body.addWidget(self._build_result_panel(), 3)
        self.root.addLayout(body)
        self.root.addStretch(1)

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
        self.run_btn = QPushButton("Reparar y guardar")
        self.run_btn.setObjectName("primary")
        self.run_btn.setIcon(icons.icon("repair", "#ffffff"))
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.cancel_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)
        self._show_report(None)
        self._refresh()

    # ---------- paneles ----------
    def _build_how_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(8)
        title = QLabel("Qué hace")
        title.setObjectName("panelTitle")
        lay.addWidget(title)
        for text in ("Reconstruye la tabla interna (xref) si está rota o falta.",
                     "Si el archivo está cortado, rearma el documento con las páginas que quedaron.",
                     "Prueba cada página: las que no se pueden leer se omiten y se te avisa cuáles.",
                     "Reescribe todo en un archivo nuevo y comprobado. El original no se toca."):
            lbl = QLabel("•  " + text)
            lbl.setObjectName("summary")
            lbl.setWordWrap(True)
            lay.addWidget(lbl)
        lay.addStretch(1)
        return panel

    def _build_result_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(18, 14, 18, 14)
        title = QLabel("Resultado")
        title.setObjectName("panelTitle")
        lay.addWidget(title)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        self._values: dict[str, QLabel] = {}
        for r, (key, label) in enumerate(RESULT_ROWS):
            name = QLabel(label)
            name.setObjectName("summary")
            value = QLabel("—")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(name, r, 0)
            grid.addWidget(value, r, 1)
            self._values[key] = value
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        lay.addStretch(1)
        return panel

    def _show_report(self, r: RepairReport | None) -> None:
        for v in self._values.values():
            v.setText("—")
        if r is None:
            return
        self._values["total"].setText(str(r.total) + (" (archivo cortado)" if r.cut_off else ""))
        self._values["recovered"].setText(str(r.recovered))
        self._values["skipped"].setText(", ".join(map(str, r.skipped)) if r.skipped else "Ninguna")
        self._values["warned"].setText(", ".join(map(str, r.warned)) if r.warned else "Ninguna")
        if r.rescued:
            structure = "Reconstruida · rescate página por página"
        else:
            structure = "Reconstruida" if (r.rebuilt or r.cut_off) else "Sana"
        self._values["rebuilt"].setText(structure)
        self._values["size"].setText(describe(r))

    # ---------- carga / reinicio ----------
    def load_path(self, path: str) -> None:
        self.load_file(path)

    def load_file(self, path: str) -> None:
        if self._task is not None:
            return
        self.reset()
        p = Path(path)
        try:
            size = p.stat().st_size
        except OSError as exc:
            self._set_status(f"No se pudo leer «{p.name}»: {exc}", "error")
            return
        self._path = str(p)
        self.card.set_file(p.name, f"{format_size(size)} · listo para reparar", "repair")
        self.top_stack.setCurrentIndex(1)
        self._refresh()

    def reset(self) -> None:
        if self._task is not None:
            return
        self._path = None
        self.top_stack.setCurrentIndex(0)
        self._show_report(None)
        self._set_status("")
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self.progress.setVisible(False)
        self._refresh()

    # ---------- estado ----------
    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _refresh(self, *_args) -> None:
        idle = self._task is None
        self.run_btn.setEnabled(idle and self._path is not None)
        self.cancel_btn.setVisible(not idle)
        self.card.close_btn.setEnabled(idle)
        self.drop_zone.setEnabled(idle)

    # ---------- ejecución ----------
    def _start(self) -> None:
        src = self._path
        if src is None or self._task is not None:
            return
        dst = unique_path(output.beside(src, f"{Path(src).stem}_reparado.pdf"))
        self._open_dir = str(dst.parent)
        cancel = self._cancel = threading.Event()
        self._show_report(None)
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Analizando el archivo…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)

        def job(progress, on_phase):
            metrics = RunMetrics()
            try:
                report = repair_pdf(src, dst, progress, cancel, metrics, on_phase)
            except OcrCancelled:
                return None, None, metrics
            return str(dst), report, metrics

        task = TaskWorker(job, self)
        task.progress.connect(self._on_progress)
        task.phase.connect(self._on_phase)
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo reparar: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)
        if total:
            self._set_status(f"Revisando página {min(done + 1, total)} de {total}…")

    def _on_phase(self, text: str) -> None:
        self.progress.setRange(0, 0)
        self.cancel_btn.setEnabled(False)  # ya está escribiendo el archivo nuevo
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
        self._show_report(report)
        kind = "success" if report.complete else "info"
        self._set_status(f"✔ Completado: {metrics.summary()} · «{Path(out).name}»: {report.summary()}", kind)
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
