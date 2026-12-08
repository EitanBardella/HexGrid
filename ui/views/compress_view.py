"""Herramienta «Comprimir»: reduce el peso de uno o varios PDFs (lote)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
)

from core import output
from core.compress import PRESETS, compress_pdf, savings_percent
from core.pdf_engine import PdfError, format_size, read_info, unique_path
from ui import icons
from ui.views.base import BaseView
from ui.widgets.empty_list import EmptyHintList
from ui.widgets.drop_zone import DropZone
from ui.workers import TaskWorker
from ui.widgets.themed_progress import ThemedProgressBar

PATH_ROLE = Qt.ItemDataRole.UserRole


def describe(before: int, after: int) -> str:
    return f"{format_size(before)} → {format_size(after)} (-{savings_percent(before, after)}%)"


class CompressView(BaseView):
    tool_key = "compress"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Comprimir PDF",
            "Reducí el peso recomprimiendo y bajando la resolución de las imágenes. Podés procesar varios a la vez.",
            parent,
        )
        self._task: TaskWorker | None = None
        self._open_dir: str | None = None
        self._sizes: dict[str, int] = {}

        self.drop_zone = DropZone("Soltá tus PDFs acá", "o hacé clic para seleccionarlos")
        self.drop_zone.setFixedHeight(88)
        self.drop_zone.files_dropped.connect(self.add_files)
        self.root.addWidget(self.drop_zone)

        self.summary = QLabel("Sin archivos")
        self.summary.setObjectName("summary")
        self.remove_btn = QPushButton("Quitar selección")
        self.remove_btn.setObjectName("danger")
        self.remove_btn.setIcon(icons.icon("trash", "#e2e8f0"))
        self.remove_btn.clicked.connect(self._remove_selected)
        self.clear_btn = QPushButton("Limpiar todo")
        self.clear_btn.clicked.connect(self.reset)
        bar = QHBoxLayout()
        bar.addWidget(self.summary, 1)
        bar.addWidget(self.remove_btn)
        bar.addWidget(self.clear_btn)
        self.root.addLayout(bar)

        self.files = EmptyHintList('Todavía no cargaste ningún PDF.\nArrastralos a la zona de arriba o hacé clic en ella para elegirlos.')
        self.files.setObjectName("fileList")
        self.files.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.files.itemSelectionChanged.connect(self._refresh)
        self.root.addWidget(self.files, 1)

        # Presets
        self.preset_group = QButtonGroup(self)
        presets = QHBoxLayout()
        presets.setSpacing(12)
        for i, preset in enumerate(PRESETS.values()):
            rb = QRadioButton(f"{preset.label}\n{preset.description}")
            rb.setObjectName("presetCard")
            rb.setChecked(preset.key == "medium")
            self.preset_group.addButton(rb, i)
            presets.addWidget(rb, 1)
        self.root.addLayout(presets)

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
        self.open_btn.clicked.connect(self._open_folder)
        self.run_btn = QPushButton("Comprimir")
        self.run_btn.setObjectName("primary")
        self.run_btn.setIcon(icons.icon("compress", "#ffffff"))
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)
        self._refresh()

    # ---------- archivos ----------
    def add_files(self, paths: list[str]) -> None:
        if self._task is not None:
            return
        errors = []
        for path in paths:
            if path in self._sizes:
                continue
            try:
                info = read_info(path)
            except PdfError as exc:
                errors.append(str(exc))
                continue
            self._sizes[path] = info.size_bytes
            item = QListWidgetItem(self._row_text(info.name, f"{format_size(info.size_bytes)} · {info.pages} págs."))
            item.setData(PATH_ROLE, path)
            item.setToolTip(f"{path}\n{info.size_bytes:,} bytes".replace(",", "."))
            self.files.addItem(item)
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("\n".join(errors), "error" if errors else "info")
        self._refresh()

    @staticmethod
    def _row_text(name: str, detail: str) -> str:
        return f"{name}\n{detail}"

    def _remove_selected(self) -> None:
        for item in self.files.selectedItems():
            self._sizes.pop(item.data(PATH_ROLE), None)
            self.files.takeItem(self.files.row(item))
        self._refresh()

    def load_path(self, path: str) -> None:
        self.add_files([path])

    def reset(self) -> None:
        if self._task is not None:
            return
        self.files.clear()
        self._sizes.clear()
        for i, preset in enumerate(PRESETS.values()):
            if preset.key == "medium":
                self.preset_group.button(i).setChecked(True)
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

    def _refresh(self) -> None:
        n = self.files.count()
        total = sum(self._sizes.values())
        self.summary.setText(
            "Sin archivos" if not n else f"{n} archivo{'s' if n != 1 else ''} · peso original total: {format_size(total)}"
        )
        idle = self._task is None
        self.run_btn.setEnabled(idle and n > 0)
        self.remove_btn.setEnabled(idle and bool(self.files.selectedItems()))
        self.clear_btn.setEnabled(idle and n > 0)
        self.drop_zone.setEnabled(idle)
        for b in self.preset_group.buttons():
            b.setEnabled(idle)

    # ---------- compresión ----------
    def _start(self) -> None:
        if self._task is not None or not self.files.count():
            return
        paths = [self.files.item(i).data(PATH_ROLE) for i in range(self.files.count())]
        folder = QFileDialog.getExistingDirectory(self, "Carpeta de destino", str(output.resolve(Path(paths[0]).parent)))
        if not folder:
            return
        preset = list(PRESETS.values())[self.preset_group.checkedId()]
        self._open_dir = folder

        def job(progress):
            results = []
            for i, src in enumerate(paths, start=1):
                dst = unique_path(Path(folder) / f"{Path(src).stem}_comprimido.pdf")
                try:
                    before, after = compress_pdf(src, dst, preset)
                    results.append((src, str(dst), before, after, None))
                except Exception as exc:  # noqa: BLE001 - un archivo malo no frena el lote
                    results.append((src, None, 0, 0, str(exc)))
                progress(i, len(paths))
            return results

        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status(f"Comprimiendo con preset «{preset.label}»…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(job, self)
        task.progress.connect(self._on_progress)
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo comprimir: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setRange(0, total)
        self.progress.setValue(done)

    def _on_done(self, results: list) -> None:
        total_before = total_after = failed = 0
        by_path = {r[0]: r for r in results}
        for i in range(self.files.count()):
            item = self.files.item(i)
            src, _dst, before, after, err = by_path[item.data(PATH_ROLE)]
            name = Path(src).name
            if err:
                failed += 1
                item.setText(self._row_text(name, f"Error: {err}"))
            else:
                total_before += before
                total_after += after
                item.setText(self._row_text(name, describe(before, after)))
        ok = len(results) - failed
        if ok:
            msg = f"✔ {describe(total_before, total_after)}"
            if total_after >= total_before:
                msg = f"Estos archivos ya están optimizados: no se pudo reducir su peso ({format_size(total_before)})."
            if failed:
                msg += f" · {failed} con error"
            self._set_status(msg, "success" if total_after < total_before else "info")
            self.open_btn.setVisible(True)
            if len(results) == 1 and not failed:
                self.set_chain_path(results[0][1])
        else:
            self._set_status("No se pudo comprimir ningún archivo.", "error")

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
        if self._task is not None:
            self._task.wait(30000)
