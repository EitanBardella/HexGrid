"""Herramienta «Dividir»: extrae páginas o rangos de un PDF."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
)

from core import output
from core.pdf_engine import format_size, unique_path
from core.split import (
    HALF_HORIZONTAL,
    HALF_VERTICAL,
    expand_pages,
    extract_pages,
    format_ranges,
    parse_ranges,
    split_by_ranges,
    split_by_size,
    split_halves,
    split_individual,
)
from ui import icons
from ui.views.base import BaseView
from ui.widgets.elided_label import ElidedLabel, WrapLabel
from ui.widgets.drop_zone import DropZone
from ui.widgets.page_grid import PageSelectGrid
from ui.workers import PageThumbWorker, TaskWorker
from ui.widgets.no_wheel_combo import NoWheelComboBox
from ui.widgets.themed_progress import ThemedProgressBar

MODE_SELECTED, MODE_RANGES, MODE_ALL, MODE_HALF, MODE_SIZE = 0, 1, 2, 3, 4


class SplitView(BaseView):
    tool_key = "split"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Dividir PDF",
            "Cargá un PDF, elegí páginas con clics (Ctrl / Shift) o escribí rangos, y exportalas.",
            parent,
        )
        self._info = None
        self._page_worker: PageThumbWorker | None = None
        self._task: TaskWorker | None = None
        self._open_dir: str | None = None
        self._ranges: list[tuple[int, int]] | None = None  # None = texto inválido

        self.drop_zone = DropZone("Soltá un PDF acá", "o hacé clic para elegirlo", multiple=False)
        self.drop_zone.setFixedHeight(88)
        self.drop_zone.files_dropped.connect(lambda paths: self.load_file(paths[0]))
        self.root.addWidget(self.drop_zone)

        self.file_label = ElidedLabel("Ningún archivo cargado", keep_meta=True)
        self.file_label.setObjectName("summary")
        self.all_btn = QPushButton("Seleccionar todo")
        self.all_btn.clicked.connect(self._select_all)
        self.none_btn = QPushButton("Limpiar selección")
        self.none_btn.clicked.connect(lambda: self._set_text_and_select(""))
        self.close_btn = self.close_file_button()
        self.close_btn.clicked.connect(self.reset)
        bar = QHBoxLayout()
        bar.addWidget(self.file_label, 1)
        bar.addWidget(self.all_btn)
        bar.addWidget(self.none_btn)
        bar.addWidget(self.close_btn)
        self.root.addLayout(bar)

        self.grid = PageSelectGrid()
        self.grid.itemSelectionChanged.connect(self._on_grid_selection)
        self.root.addWidget(self.grid, 1)

        # Opciones: modo de exportación + rango manual
        self.mode_group = QButtonGroup(self)
        modes = [
            "Extraer páginas seleccionadas en un solo PDF",
            "Dividir por rangos (un PDF por cada rango)",
            "Extraer todas las páginas sueltas (un PDF por página)",
            "Partir cada página a la mitad (libros, dos en uno)",
            "Dividir por peso máximo (MB)",
        ]
        radios = QVBoxLayout()
        radios.setSpacing(6)
        for i, text in enumerate(modes):
            rb = QRadioButton(text)
            rb.setChecked(i == MODE_SELECTED)
            self.mode_group.addButton(rb, i)
            radios.addWidget(rb)
        self.mode_group.idToggled.connect(lambda *_: self._refresh())

        self.range_edit = QLineEdit()
        self.range_edit.setPlaceholderText("ej. 1-3, 5, 8-10")
        self.range_edit.textEdited.connect(self._on_text_edited)
        self.range_hint = QLabel("")
        self.range_hint.setObjectName("summary")
        self.range_hint.setWordWrap(True)
        field = QVBoxLayout()
        field.setSpacing(6)
        self.range_caption = QLabel("Páginas / rangos")
        field.addWidget(self.range_caption)
        field.addWidget(self.range_edit)
        self.dir_combo = NoWheelComboBox()
        self.dir_combo.addItem("Vertical (izquierda / derecha)", HALF_VERTICAL)
        self.dir_combo.addItem("Horizontal (arriba / abajo)", HALF_HORIZONTAL)
        self.dir_caption = QLabel("Corte")
        self.size_spin = QDoubleSpinBox()
        self.size_spin.setRange(0.1, 500.0)
        self.size_spin.setDecimals(1)
        self.size_spin.setSingleStep(0.5)
        self.size_spin.setValue(2.0)
        self.size_spin.setSuffix(" MB")
        self.size_caption = QLabel("Peso máximo por parte")
        for w in (self.dir_caption, self.dir_combo, self.size_caption, self.size_spin):
            field.addWidget(w)
        field.addWidget(self.range_hint)
        field.addStretch()

        opts = QHBoxLayout()
        opts.setSpacing(12)
        opts.addLayout(radios, 3)
        opts.addLayout(field, 2)
        self.root.addLayout(opts)

        self.progress = ThemedProgressBar()
        self.progress.setVisible(False)
        self.root.addWidget(self.progress)
        self.status = WrapLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.open_btn = QPushButton("Mostrar en carpeta")
        self.open_btn.setIcon(icons.icon("folder", "#e2e8f0"))
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self.open_btn.clicked.connect(self._open_folder)
        self.run_btn = QPushButton("Exportar")
        self.run_btn.setObjectName("primary")
        self.run_btn.setIcon(icons.icon("split", "#ffffff"))
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)

        self._refresh()

    # ---------- carga ----------
    def load_file(self, path: str) -> None:
        if self._task is not None:
            return
        self.reset()
        self.file_label.setText("Cargando…")
        worker = PageThumbWorker(path, parent=self)
        worker.opened.connect(self._on_opened)
        worker.page_ready.connect(self._on_page_ready)
        worker.failed.connect(self._on_load_failed)
        self._page_worker = worker
        worker.start()

    def load_path(self, path: str) -> None:
        self.load_file(path)

    def reset(self) -> None:
        """Cancela la carga en curso y deja la vista como recién abierta."""
        if self._task is not None:
            return
        self._stop_page_worker()
        self._info = None
        self.grid.set_page_count(0)
        self.file_label.setText("Ningún archivo cargado")
        self.mode_group.button(MODE_SELECTED).setChecked(True)
        self._set_text_and_select("")
        self._set_status("")
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self.progress.setVisible(False)
        self._refresh()

    def _stop_page_worker(self) -> None:
        w, self._page_worker = self._page_worker, None
        if w is not None:
            w.requestInterruption()
            w.wait(5000)
            w.deleteLater()

    def _on_opened(self, info) -> None:
        if self.sender() is not self._page_worker:
            return
        self._info = info
        self.grid.set_page_count(info.pages)
        self.file_label.setText(f"{info.name} · {info.pages} páginas · {format_size(info.size_bytes)}")
        self._refresh()

    def _on_page_ready(self, index: int, image) -> None:
        if self.sender() is self._page_worker:
            self.grid.set_thumbnail(index, image)
            self.grid.viewport().update()

    def _on_load_failed(self, message: str) -> None:
        if self.sender() is not self._page_worker:
            return
        self.file_label.setText("Ningún archivo cargado")
        self._set_status(message, "error")
        self._refresh()

    # ---------- sincronización selección <-> texto ----------
    def _on_grid_selection(self) -> None:
        self.range_edit.setText(format_ranges(self.grid.selected_pages()))
        self._parse_text()
        self._refresh()

    def _on_text_edited(self, _text: str) -> None:
        if self._parse_text() and self._info is not None:
            self.grid.select_pages(expand_pages(self._ranges or []))
        self._refresh()

    def _set_text_and_select(self, text: str) -> None:
        self.range_edit.setText(text)
        if self._parse_text() and self._info is not None:
            self.grid.select_pages(expand_pages(self._ranges or []))
        self._refresh()

    def _select_all(self) -> None:
        if self._info is not None:
            self._set_text_and_select(f"1-{self._info.pages}")

    def _parse_text(self) -> bool:
        """Actualiza self._ranges. Devuelve False si el texto es inválido."""
        text = self.range_edit.text().strip()
        error = ""
        self._ranges = []
        if text and self._info is not None:
            try:
                self._ranges = parse_ranges(text, self._info.pages)
            except ValueError as exc:
                self._ranges, error = None, str(exc)
        elif text:
            self._ranges, error = None, "Primero cargá un PDF."
        self.range_edit.setProperty("invalid", bool(error))
        self.range_edit.style().unpolish(self.range_edit)
        self.range_edit.style().polish(self.range_edit)
        self._range_error = error
        return self._ranges is not None

    # ---------- estado ----------
    def _mode(self) -> int:
        return self.mode_group.checkedId()

    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _refresh(self) -> None:
        mode, loaded, idle = self._mode(), self._info is not None, self._task is None
        ranges = self._ranges
        n_pages = len(expand_pages(ranges)) if ranges else 0
        if self._range_error_text() and mode in (MODE_SELECTED, MODE_RANGES, MODE_ALL):
            hint = self._range_error_text()
        elif not loaded:
            hint = ""
        elif mode == MODE_SELECTED:
            hint = f"Se creará 1 PDF con {n_pages} páginas." if n_pages else "Seleccioná al menos una página."
        elif mode == MODE_RANGES:
            hint = f"Se crearán {len(ranges)} PDF." if ranges else "Definí al menos un rango."
        elif mode == MODE_HALF:
            hint = f"El resultado tendrá {self._info.pages * 2} páginas (cada una se parte en dos, en orden de lectura)."
        elif mode == MODE_SIZE:
            hint = "Se agrupan páginas seguidas sin pasar el peso indicado; se avisa si una sola página ya lo supera."
        else:
            hint = f"Se crearán {self._info.pages} PDFs (uno por página)."
        self.range_hint.setText(hint)
        uses_range = mode in (MODE_SELECTED, MODE_RANGES, MODE_ALL)
        for w in (self.range_caption, self.range_edit):
            w.setVisible(uses_range)
        for w in (self.dir_caption, self.dir_combo):
            w.setVisible(mode == MODE_HALF)
        for w in (self.size_caption, self.size_spin):
            w.setVisible(mode == MODE_SIZE)
        self.dir_combo.setEnabled(idle)
        self.size_spin.setEnabled(idle)
        self.range_edit.setEnabled(idle and loaded and mode != MODE_ALL)
        ok = loaded and idle and (mode in (MODE_HALF, MODE_SIZE) or (ranges is not None and (mode == MODE_ALL or bool(ranges))))
        self.run_btn.setEnabled(ok)
        self.all_btn.setEnabled(loaded and idle)
        self.none_btn.setEnabled(loaded and idle)
        self.close_btn.setEnabled(idle and (loaded or self._page_worker is not None))
        self.drop_zone.setEnabled(idle)
        for b in self.mode_group.buttons():
            b.setEnabled(idle)

    def _range_error_text(self) -> str:
        return getattr(self, "_range_error", "")

    # ---------- exportación ----------
    def _start(self) -> None:
        info, mode = self._info, self._mode()
        if info is None or self._task is not None:
            return
        src, stem = info.path, Path(info.path).stem
        parent = str(output.resolve(Path(src).parent))
        if mode == MODE_SELECTED:
            pages = expand_pages(self._ranges or [])
            out_file, _ = QFileDialog.getSaveFileName(
                self, "Guardar PDF extraído", str(unique_path(Path(parent) / f"{stem}_extraido.pdf")),
                "Archivos PDF (*.pdf)",
            )
            if not out_file:
                return
            if not out_file.lower().endswith(".pdf"):
                out_file += ".pdf"
            self._open_dir = str(Path(out_file).parent)
            fn = lambda cb: [extract_pages(src, pages, out_file, cb)]  # noqa: E731
        elif mode == MODE_HALF:
            direction = self.dir_combo.currentData()
            out_file, _ = QFileDialog.getSaveFileName(
                self, "Guardar PDF con las páginas partidas", str(unique_path(Path(parent) / f"{stem}_mitades.pdf")),
                "Archivos PDF (*.pdf)",
            )
            if not out_file:
                return
            if not out_file.lower().endswith(".pdf"):
                out_file += ".pdf"
            self._open_dir = str(Path(out_file).parent)
            fn = lambda cb: (split_halves(src, out_file, direction, cb), [out_file])[1]  # noqa: E731
        else:
            folder = QFileDialog.getExistingDirectory(self, "Carpeta de destino", parent)
            if not folder:
                return
            self._open_dir = folder
            self._oversize = []
            if mode == MODE_SIZE:
                limit = self.size_spin.value()

                def fn(cb):
                    files, over = split_by_size(src, folder, limit, cb)
                    self._oversize = over
                    return files
            elif mode == MODE_RANGES:
                ranges = list(self._ranges or [])
                fn = lambda cb: split_by_ranges(src, ranges, folder, cb)  # noqa: E731
            else:
                fn = lambda cb: split_individual(src, folder, cb)  # noqa: E731

        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Exportando…")
        self.progress.setRange(0, 0)  # indeterminado hasta el primer avance
        self.progress.setVisible(True)
        task = TaskWorker(fn, self)
        task.progress.connect(self._on_progress)
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo exportar: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setRange(0, total)
        self.progress.setValue(done)

    def _on_done(self, outputs: list) -> None:
        if len(outputs) == 1:
            self._set_status(f"✔ Listo: «{Path(outputs[0]).name}»", "success")
        else:
            msg = f"✔ Listo: {len(outputs)} archivos en «{Path(outputs[0]).parent.name}»"
            over = getattr(self, "_oversize", [])
            if over:
                pages = ", ".join(str(p) for p in over)
                msg += f" · ⚠ {'La página' if len(over) == 1 else 'Las páginas'} {pages} {'supera' if len(over) == 1 else 'superan'} el límite por sí sola{'' if len(over) == 1 else 's'} (quedó en su propia parte)."
            self._set_status(msg, "success")
        self.open_btn.setVisible(True)
        self.set_chain_path(outputs[0] if len(outputs) == 1 else None)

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
        self._stop_page_worker()
        if self._task is not None:
            self._task.wait(15000)
