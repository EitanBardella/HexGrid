"""Herramienta «Extraer contenido»: texto (plano / Markdown) e imágenes incrustadas de un PDF."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.extract import ImageRef, TextResult, extract_images, extract_text, list_images, select_images
from core.pdf_engine import PdfError, PdfInfo, format_size, read_info, unique_path
from core import output
from ui import icons
from ui.text import plural
from ui.views.base import BaseView
from ui.widgets.drop_zone import DropZone
from ui.widgets.file_card import FileCard
from ui.workers import TaskWorker
from ui.widgets.themed_progress import ThemedProgressBar

TAB_TEXT, TAB_IMAGES = 0, 1
PREVIEW_LIMIT = 200_000  # caracteres que se muestran en la vista previa (copiar / guardar usan todo)


class ExtractView(BaseView):
    tool_key = "extract"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Extraer contenido",
            "Sacá el texto de un PDF (texto plano o Markdown) o sus imágenes incrustadas, en su calidad original.",
            parent,
        )
        self._info: PdfInfo | None = None
        self._text: str = ""  # texto completo extraído (la vista previa puede estar recortada)
        self._gen = 0  # versión del documento cargado: descarta resultados de trabajos viejos
        self._tgen = 0  # versión de la extracción de texto (cambia con cada opción)
        self._workers: set[TaskWorker] = set()
        self._export: TaskWorker | None = None
        self._refs: list[ImageRef] = []
        self._open_dir: str | None = None

        self._text_timer = QTimer(self)
        self._text_timer.setSingleShot(True)
        self._text_timer.setInterval(150)
        self._text_timer.timeout.connect(self._run_text)

        self.drop_zone = DropZone("Soltá un PDF acá", "o hacé clic para elegirlo", multiple=False)
        self.drop_zone.files_dropped.connect(lambda paths: self.load_file(paths[0]))
        self.card = FileCard()
        self.card.closed.connect(self.reset)
        self.top_stack = QStackedWidget()
        self.top_stack.addWidget(self.drop_zone)
        self.top_stack.addWidget(self.card)
        self.top_stack.setFixedHeight(96)
        self.root.addWidget(self.top_stack)

        self.tab_group = QButtonGroup(self)
        tabs = QHBoxLayout()
        tabs.setSpacing(6)
        for i, text in enumerate(("Texto / Markdown", "Imágenes incrustadas")):
            b = QPushButton(text)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setMinimumWidth(170)
            self.tab_group.addButton(b, i)
            tabs.addWidget(b)
        tabs.addStretch(1)
        self.root.addLayout(tabs)
        self.tab_stack = QStackedWidget()
        self.tab_stack.addWidget(self._build_text_tab())
        self.tab_stack.addWidget(self._build_images_tab())
        self.tab_group.idClicked.connect(self.tab_stack.setCurrentIndex)
        self.root.addWidget(self.tab_stack, 1)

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
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        self.root.addLayout(foot)
        self._refresh()

    # ------------------------------------------------------------------ UI
    def _build_text_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.txt_radio = QRadioButton("Texto plano (.txt)")
        self.md_radio = QRadioButton("Markdown (.md)")
        self.txt_radio.setChecked(True)
        self.sep_check = QCheckBox("Separadores de página")
        self.sep_check.setChecked(True)
        opts = QHBoxLayout()
        opts.setSpacing(20)
        for w in (self.txt_radio, self.md_radio, self.sep_check):
            opts.addWidget(w)
        opts.addStretch(1)
        lay.addLayout(opts)

        self.warning = QLabel("⚠ Este PDF parece escaneado: no tiene capa de texto, por eso no hay nada que extraer. "
                              "Para obtener el texto hace falta OCR.")
        self.warning.setObjectName("warning")
        self.warning.setWordWrap(True)
        self.warning.setVisible(False)
        lay.addWidget(self.warning)

        self.preview = QPlainTextEdit()
        self.preview.setObjectName("previewText")
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText("Cargá un PDF para ver el texto extraído acá.")
        lay.addWidget(self.preview, 1)

        self.stats = QLabel("")
        self.stats.setObjectName("summary")
        self.copy_btn = QPushButton("Copiar texto")
        self.copy_btn.clicked.connect(self._copy)
        self.save_btn = QPushButton("Guardar archivo (.txt)")
        self.save_btn.setObjectName("primary")
        self.save_btn.clicked.connect(self._save_text)
        row = QHBoxLayout()
        row.addWidget(self.stats, 1)
        row.addWidget(self.copy_btn)
        row.addWidget(self.save_btn)
        lay.addLayout(row)

        for w in (self.txt_radio, self.md_radio, self.sep_check):
            w.toggled.connect(self._on_text_options)
        return page

    def _build_images_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        self.img_summary = QLabel("Cargá un PDF para analizar sus imágenes.")
        self.img_summary.setObjectName("panelTitle")
        lay.addWidget(self.img_summary)
        self.dup_check = QCheckBox("Omitir duplicados (misma imagen repetida en varias páginas)")
        self.dup_check.setChecked(True)
        self.min_check = QCheckBox("Ignorar imágenes menores a")
        self.min_check.setChecked(True)
        self.min_spin = QSpinBox()
        self.min_spin.setRange(1, 5000)
        self.min_spin.setValue(100)
        self.min_spin.setSuffix(" px")
        self.min_spin.setToolTip("Se ignoran las imágenes si su ancho o su alto es menor")
        mrow = QHBoxLayout()
        mrow.addWidget(self.min_check)
        mrow.addWidget(self.min_spin)
        mrow.addStretch(1)
        lay.addWidget(self.dup_check)
        lay.addLayout(mrow)
        self.img_hint = QLabel("")
        self.img_hint.setObjectName("summary")
        self.img_hint.setWordWrap(True)
        lay.addWidget(self.img_hint)
        lay.addStretch(1)
        self.extract_btn = QPushButton("Extraer imágenes")
        self.extract_btn.setObjectName("primary")
        self.extract_btn.setIcon(icons.icon("image", "#ffffff"))
        self.extract_btn.clicked.connect(self._start_images)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.extract_btn)
        lay.addLayout(row)
        for w in (self.dup_check, self.min_check):
            w.toggled.connect(self._on_image_options)
        self.min_spin.valueChanged.connect(self._on_image_options)
        return page

    # ------------------------------------------------------- carga / reinicio
    def load_path(self, path: str) -> None:
        self.load_file(path)

    def load_file(self, path: str) -> None:
        if self._export is not None:
            return
        try:
            info = read_info(path)
        except PdfError as exc:
            self._set_status(str(exc), "error")
            return
        self.reset()
        self._info = info
        self.card.set_file(info.name, f"{info.pages} páginas · {format_size(info.size_bytes)}", "file-text")
        self.top_stack.setCurrentIndex(1)
        self._run_text()
        self._run_scan()
        self._refresh()

    def reset(self) -> None:
        if self._export is not None:
            return
        self._gen += 1  # los trabajos en curso quedan descartados
        self._text_timer.stop()
        self._info = None
        self._text = ""
        self._refs = []
        self.top_stack.setCurrentIndex(0)
        for w in (self.txt_radio, self.md_radio, self.sep_check, self.dup_check, self.min_check, self.min_spin):
            w.blockSignals(True)
        self.txt_radio.setChecked(True)
        self.sep_check.setChecked(True)
        self.dup_check.setChecked(True)
        self.min_check.setChecked(True)
        self.min_spin.setValue(100)
        for w in (self.txt_radio, self.md_radio, self.sep_check, self.dup_check, self.min_check, self.min_spin):
            w.blockSignals(False)
        self.tab_group.button(TAB_TEXT).setChecked(True)
        self.tab_stack.setCurrentIndex(TAB_TEXT)
        self.preview.clear()
        self.warning.setVisible(False)
        self.stats.setText("")
        self.img_summary.setText("Cargá un PDF para analizar sus imágenes.")
        self.img_hint.setText("")
        self.save_btn.setText("Guardar archivo (.txt)")
        self._set_status("")
        self.open_btn.setVisible(False)
        self.progress.setVisible(False)
        self._refresh()

    # --------------------------------------------------------------- estado
    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _fmt(self) -> str:
        return "md" if self.md_radio.isChecked() else "txt"

    def _refresh(self) -> None:
        loaded, idle = self._info is not None, self._export is None
        has_text = bool(self._text)
        self.copy_btn.setEnabled(has_text)
        self.save_btn.setEnabled(has_text and idle)
        self.extract_btn.setEnabled(loaded and idle and bool(self._selected()))
        self.card.close_btn.setEnabled(idle)
        self.drop_zone.setEnabled(idle)
        self.min_spin.setEnabled(self.min_check.isChecked())

    # ----------------------------------------------------------- tab: texto
    def _on_text_options(self, *_args) -> None:
        self.save_btn.setText(f"Guardar archivo (.{self._fmt()})")
        if self._info is not None:
            self._text_timer.start()

    def _spawn(self, fn, on_ok, valid) -> None:
        """Ejecuta `fn` en un hilo; el resultado se aplica sólo si `valid()` sigue siendo cierto."""
        task = TaskWorker(fn, self)
        task.succeeded.connect(lambda r: on_ok(r) if valid() else None)
        task.failed.connect(lambda m: self._on_error(m) if valid() else None)
        task.finished.connect(lambda t=task: (self._workers.discard(t), t.deleteLater()))
        self._workers.add(task)
        task.start()

    def _on_error(self, message: str) -> None:
        self._set_status(message, "error")
        self.progress.setVisible(False)

    def _run_text(self) -> None:
        if self._info is None:
            return
        self._tgen += 1  # invalida el resultado de una extracción anterior
        gen, tgen = self._gen, self._tgen
        path, fmt, seps = self._info.path, self._fmt(), self.sep_check.isChecked()
        self.preview.setPlainText("Extrayendo texto…")
        self._text = ""
        self._refresh()
        self._spawn(lambda _cb: extract_text(path, fmt, seps), self._on_text,
                    lambda: gen == self._gen and tgen == self._tgen)

    def _on_text(self, r: TextResult) -> None:
        self._text = r.text
        shown = r.text if len(r.text) <= PREVIEW_LIMIT else r.text[:PREVIEW_LIMIT] + "\n\n… (vista previa recortada; al copiar o guardar se usa todo el texto)"
        self.preview.setPlainText(shown)
        self.warning.setVisible(r.looks_scanned)
        self.stats.setText(f"{r.pages} páginas · {r.chars:,} caracteres · {r.pages_with_text} con texto".replace(",", "."))
        self._refresh()

    def _copy(self) -> None:
        if not self._text:
            return
        QApplication.clipboard().setText(self._text)
        self.copy_btn.setText("¡Copiado!")
        QTimer.singleShot(1500, lambda: self.copy_btn.setText("Copiar texto"))

    def _save_text(self) -> None:
        if not self._text or self._info is None:
            return
        fmt = self._fmt()
        default = str(unique_path(output.beside(self._info.path, f"{Path(self._info.path).stem}.{fmt}")))
        label = "Markdown (*.md)" if fmt == "md" else "Texto (*.txt)"
        out_file, _ = QFileDialog.getSaveFileName(self, "Guardar texto", default, label)
        if not out_file:
            return
        try:
            Path(out_file).write_text(self._text, encoding="utf-8")
        except OSError as exc:
            self._set_status(f"No se pudo guardar: {exc}", "error")
            return
        self._open_dir = str(Path(out_file).parent)
        self._set_status(f"✔ Guardado: «{Path(out_file).name}»", "success")
        self.open_btn.setVisible(True)

    # -------------------------------------------------------- tab: imágenes
    def _run_scan(self) -> None:
        if self._info is None:
            return
        path, gen = self._info.path, self._gen
        self.img_summary.setText("Analizando imágenes…")
        self._spawn(lambda _cb: list_images(path), self._on_scan, lambda: gen == self._gen)

    def _on_scan(self, refs: list[ImageRef]) -> None:
        self._refs = refs
        self._on_image_options()

    def _selected(self) -> list[ImageRef]:
        return select_images(self._refs, self.dup_check.isChecked(),
                             self.min_spin.value() if self.min_check.isChecked() else 0)

    def _on_image_options(self, *_args) -> None:
        if self._info is None:
            return
        total, unique = len(self._refs), len({r.xref for r in self._refs})
        sel = self._selected()
        if not total:
            self.img_summary.setText("Este PDF no contiene imágenes incrustadas.")
            self.img_hint.setText("")
        else:
            self.img_summary.setText(f"{plural(unique, 'imagen única', 'imágenes únicas')} "
                                     f"({plural(total, 'aparición', 'apariciones')} en total)")
            skipped = (unique if self.dup_check.isChecked() else total) - len(sel)
            self.img_hint.setText(
                f"Se {'extraerá' if len(sel) == 1 else 'extraerán'} {plural(len(sel), 'imagen', 'imágenes')}"
                + (f"; {skipped} se {'ignora' if skipped == 1 else 'ignoran'} por su tamaño." if skipped else ".")
                + " Se guardan en su formato y resolución originales.")
        self._refresh()

    def _start_images(self) -> None:
        sel = self._selected()
        if self._info is None or not sel or self._export is not None:
            return
        src = self._info.path
        out_dir = unique_path(output.beside(src, f"{Path(src).stem}_imagenes"))
        self._open_dir = str(out_dir)
        self.open_btn.setVisible(False)
        self._set_status("Extrayendo imágenes…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(lambda cb: (str(out_dir), extract_images(src, out_dir, sel, cb)), self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)))
        task.succeeded.connect(self._on_images_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo extraer: {m}", "error"))
        task.finished.connect(self._export_finished)
        self._export = task
        self._refresh()
        task.start()

    def _on_images_done(self, result) -> None:
        folder, files = result
        n = len(files)
        self._set_status(f"✔ {plural(n, 'imagen extraída', 'imágenes extraídas')} en «{Path(folder).name}»",
                         "success")
        self.open_btn.setVisible(True)

    def _export_finished(self) -> None:
        task, self._export = self._export, None
        if task is not None:
            task.deleteLater()
        self.progress.setVisible(False)
        self._refresh()

    def _open_folder(self) -> None:
        if self._open_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._open_dir))

    def shutdown(self) -> None:
        self._text_timer.stop()
        self._gen += 1
        for w in list(self._workers) + ([self._export] if self._export else []):
            w.wait(30000)
