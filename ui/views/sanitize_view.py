"""Herramienta «Sanitizar»: ver qué información oculta tiene un PDF y limpiarla."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
)

from core.pdf_engine import format_size, unique_path
from core import output
from core.sanitize import Diagnosis, SanitizeReport, diagnose, format_pdf_date, sanitize_pdf
from ui import icons
from ui.views.base import BaseView
from ui.widgets.drop_zone import DropZone
from ui.widgets.file_card import FileCard
from ui.workers import TaskWorker
from ui.widgets.themed_progress import ThemedProgressBar

META_ROWS = [
    ("title", "Título"), ("author", "Autor"), ("subject", "Asunto"), ("keywords", "Palabras clave"),
    ("creator", "Creador"), ("producer", "Productor"), ("creationDate", "Creación"), ("modDate", "Modificación"),
]


class SanitizeView(BaseView):
    tool_key = "sanitize"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Sanitizar PDF",
            "Revisá qué información oculta contiene el archivo y eliminala antes de compartirlo.",
            parent,
        )
        self._diag: Diagnosis | None = None
        self._loader: TaskWorker | None = None
        self._task: TaskWorker | None = None
        self._open_dir: str | None = None

        self.drop_zone = DropZone("Soltá un PDF acá", "o hacé clic para elegirlo", multiple=False)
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
        body.addWidget(self._build_diag_panel(), 3)
        body.addWidget(self._build_options_panel(), 2)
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
        self.run_btn = QPushButton("Limpiar y guardar")
        self.run_btn.setObjectName("primary")
        self.run_btn.setIcon(icons.icon("eraser", "#ffffff"))
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)
        self._show_diagnosis(None)
        self._refresh()

    # ---------- paneles ----------
    def _build_diag_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(18, 14, 18, 14)
        title = QLabel("Información detectada")
        title.setObjectName("panelTitle")
        lay.addWidget(title)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        self._values: dict[str, QLabel] = {}
        rows = META_ROWS + [("xmp", "Metadatos XMP"), ("annots", "Anotaciones"), ("fields", "Campos de formulario"),
                            ("attach", "Archivos adjuntos")]
        for r, (key, label) in enumerate(rows):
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
        return panel

    def _build_options_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(10)
        title = QLabel("Qué limpiar")
        title.setObjectName("panelTitle")
        lay.addWidget(title)
        self.meta_check = QCheckBox("Eliminar metadatos y XML XMP")
        self.flat_check = QCheckBox("Aplanar formularios y anotaciones")
        self.struct_check = QCheckBox("Limpiar estructura interna")
        self.meta_hint = self._hint("Borra título, autor, fechas, software creador y el XML XMP.")
        self.flat_hint = self._hint("Convierte campos y comentarios en contenido fijo, no editable.")
        self.struct_hint = self._hint("Quita adjuntos embebidos y objetos huérfanos; recomprime.")
        for chk, hint in ((self.meta_check, self.meta_hint), (self.flat_check, self.flat_hint),
                          (self.struct_check, self.struct_hint)):
            chk.setChecked(True)
            chk.toggled.connect(self._refresh)
            lay.addWidget(chk)
            lay.addWidget(hint)
        lay.addStretch(1)
        return panel

    @staticmethod
    def _hint(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("summary")
        lbl.setWordWrap(True)
        lbl.setContentsMargins(24, 0, 0, 4)
        return lbl

    # ---------- carga / reinicio ----------
    def load_path(self, path: str) -> None:
        self.load_file(path)

    def load_file(self, path: str) -> None:
        if self._task is not None:
            return
        self.reset()
        self.card.set_file(Path(path).name, "Analizando…", "eraser")
        self.top_stack.setCurrentIndex(1)
        loader = TaskWorker(lambda _cb: diagnose(path), self)
        loader.succeeded.connect(self._on_diagnosed)
        loader.failed.connect(self._on_load_failed)
        loader.finished.connect(lambda l=loader: self._loader_done(l))
        self._loader = loader
        loader.start()
        self._refresh()

    def _loader_done(self, loader: TaskWorker) -> None:
        if self._loader is loader:
            self._loader = None
        loader.deleteLater()
        self._refresh()

    def _on_diagnosed(self, diag: Diagnosis) -> None:
        if self.sender() is not self._loader:
            return
        self._diag = diag
        self.card.set_file(diag.name, f"{diag.pages} páginas · {format_size(diag.size_bytes)}", "eraser")
        self._show_diagnosis(diag)
        self._refresh()

    def _on_load_failed(self, message: str) -> None:
        if self.sender() is not self._loader:
            return
        self.top_stack.setCurrentIndex(0)
        self._set_status(message, "error")

    def reset(self) -> None:
        if self._task is not None:
            return
        if self._loader is not None:  # ignorar el resultado de una carga en curso
            self._loader.succeeded.disconnect()
            self._loader.failed.disconnect()
            self._loader = None
        self._diag = None
        self.top_stack.setCurrentIndex(0)
        for chk in (self.meta_check, self.flat_check, self.struct_check):
            chk.setChecked(True)
        self._show_diagnosis(None)
        self._set_status("")
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self.progress.setVisible(False)
        self._refresh()

    def _show_diagnosis(self, d: Diagnosis | None) -> None:
        for v in self._values.values():
            v.setText("—")
        if d is None:
            return
        for key, _ in META_ROWS:
            raw = d.metadata.get(key, "")
            text = format_pdf_date(raw) if key.endswith("Date") and raw else raw
            self._values[key].setText(text or "—")
        self._values["xmp"].setText("Sí" if d.has_xmp else "No")
        self._values["annots"].setText(str(d.annotations))
        self._values["fields"].setText(str(d.form_fields))
        self._values["attach"].setText(str(d.attachments))
        a = f"{d.annotations} anotación" + ("" if d.annotations == 1 else "es")
        f = f"{d.form_fields} campo" + ("" if d.form_fields == 1 else "s")
        self.flat_hint.setText(f"Convierte campos y comentarios en contenido fijo, no editable ({a}, {f}).")
        self.struct_hint.setText(f"Quita adjuntos embebidos ({d.attachments}) y objetos huérfanos; recomprime.")

    # ---------- estado ----------
    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _refresh(self, *_args) -> None:
        idle = self._task is None
        any_opt = self.meta_check.isChecked() or self.flat_check.isChecked() or self.struct_check.isChecked()
        self.run_btn.setEnabled(idle and self._diag is not None and any_opt)
        self.card.close_btn.setEnabled(idle)
        self.drop_zone.setEnabled(idle)
        for chk in (self.meta_check, self.flat_check, self.struct_check):
            chk.setEnabled(idle)

    # ---------- exportación ----------
    def _start(self) -> None:
        d = self._diag
        if d is None or self._task is not None:
            return
        opts = (self.meta_check.isChecked(), self.flat_check.isChecked(), self.struct_check.isChecked())
        dst = unique_path(output.beside(d.path, f"{Path(d.path).stem}_limpio.pdf"))
        self._open_dir = str(dst.parent)
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Limpiando…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)

        def job(progress):
            return str(dst), sanitize_pdf(d.path, dst, *opts, progress=progress)

        task = TaskWorker(job, self)
        task.progress.connect(lambda done, total: (self.progress.setRange(0, total), self.progress.setValue(done)))
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo limpiar: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    @staticmethod
    def summarize(r: SanitizeReport) -> str:
        def n(count: int, one: str, many: str) -> str:
            return f"{count} {one if count == 1 else many}"

        parts = []
        if r.metadata_fields or r.xmp_removed:
            parts.append(f"metadatos eliminados ({n(r.metadata_fields, 'campo', 'campos')}{' + XMP' if r.xmp_removed else ''})")
        if r.annotations_flattened or r.fields_flattened:
            parts.append(f"{n(r.annotations_flattened, 'anotación', 'anotaciones')} y "
                         f"{n(r.fields_flattened, 'campo', 'campos')} aplanados")
        if r.attachments_removed:
            parts.append(n(r.attachments_removed, "adjunto eliminado", "adjuntos eliminados"))
        body = ", ".join(parts) or "no había nada que limpiar"
        return f"{body} · {format_size(r.size_before)} → {format_size(r.size_after)}"

    def _on_done(self, result) -> None:
        out, report = result
        self._set_status(f"✔ «{Path(out).name}»: {self.summarize(report)}", "success")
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
        for w in (self._loader, self._task):
            if w is not None:
                w.wait(15000)
