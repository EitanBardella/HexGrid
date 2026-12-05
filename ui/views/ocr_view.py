"""Herramienta «OCR PDF»: convierte escaneos y fotos de texto impreso en un PDF buscable o en texto editable."""
from __future__ import annotations

import gc
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core import ocr, output
from core.metrics import RunMetrics
from core.pdf_engine import PdfError, PdfInfo, format_size, read_info, unique_path
from core.split import expand_pages, parse_ranges
from ui import icons
from ui.text import plural
from ui.views.base import BaseView
from ui.widgets.drop_zone import DropZone
from ui.widgets.elided_label import WrapLabel
from ui.widgets.file_card import FileCard
from ui.widgets.no_wheel_combo import NoWheelComboBox
from ui.widgets.themed_progress import ThemedProgressBar
from ui.workers import TaskWorker

OUT_PDF, OUT_TEXT = 0, 1
ACCEPTED = (".pdf",) + ocr.IMAGE_EXTENSIONS
ACCEPT_FILTER = "PDF o imágenes (*.pdf *.jpg *.jpeg *.png *.webp *.bmp)"
PREVIEW_MAX_CHARS = 200_000


class OcrView(BaseView):
    tool_key = "ocr"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "OCR PDF",
            "Convertí escaneos y fotos de libros, apuntes o diapositivas impresas en un PDF buscable o en texto editable. "
            "Todo se reconoce en tu computadora, sin conexión.",
            parent,
        )
        self._task: TaskWorker | None = None
        self._cancel: threading.Event | None = None
        self._pdf: PdfInfo | None = None
        self._pages: list[int] | None = None  # páginas elegidas (PDF); None = rango inválido o sin PDF
        self._text_path: str | None = None  # último texto guardado (para «Abrir en Markdown → PDF»)
        self._open_dir: str | None = None

        # ---- carga: zona de soltar / tarjeta del PDF
        self.drop_zone = DropZone("Soltá un PDF o tus imágenes acá",
                                  "JPG, PNG, WEBP o BMP (varias) · o hacé clic para elegirlos",
                                  extensions=ACCEPTED, filter_text=ACCEPT_FILTER)
        self.drop_zone.files_dropped.connect(self.add_files)
        self.pdf_card = FileCard()
        self.pdf_card.closed.connect(self.reset)
        self.input_stack = QStackedWidget()
        self.input_stack.addWidget(self.drop_zone)
        self.input_stack.addWidget(self.pdf_card)
        self.input_stack.setFixedHeight(96)
        self.root.addWidget(self.input_stack)

        # ---- lista de imágenes (reordenables) — sólo cuando se cargan imágenes
        self.images_box = QWidget()
        ib = QVBoxLayout(self.images_box)
        ib.setContentsMargins(0, 0, 0, 0)
        ib.setSpacing(6)
        self.image_list = QListWidget()
        self.image_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.image_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.image_list.setMaximumHeight(150)
        self.image_list.itemSelectionChanged.connect(self._refresh)
        self.image_list.model().rowsMoved.connect(self._refresh)
        QShortcut(QKeySequence.StandardKey.Delete, self.image_list, activated=self._remove_selected,
                  context=Qt.ShortcutContext.WidgetShortcut)
        self.image_summary = QLabel("")
        self.image_summary.setObjectName("summary")
        self.remove_btn = self.danger_button("Quitar selección")
        self.remove_btn.setIcon(icons.icon("trash", "#e2e8f0"))
        self.remove_btn.clicked.connect(self._remove_selected)
        self.clear_btn = QPushButton("Limpiar todo")
        self.clear_btn.clicked.connect(self.reset)
        bar = QHBoxLayout()
        bar.addWidget(self.image_summary, 1)
        bar.addWidget(self.remove_btn)
        bar.addWidget(self.clear_btn)
        ib.addLayout(bar)
        ib.addWidget(self.image_list)
        self.images_box.setVisible(False)
        self.root.addWidget(self.images_box)

        # ---- opciones
        panel = QFrame()
        panel.setObjectName("panel")
        form = QVBoxLayout(panel)
        form.setContentsMargins(18, 14, 18, 14)
        form.setSpacing(10)
        title = QLabel("Resultado")
        title.setObjectName("panelTitle")
        form.addWidget(title)

        self.mode_group = QButtonGroup(self)
        seg = QHBoxLayout()
        seg.setSpacing(6)
        for i, text in enumerate(("PDF con texto buscable (.pdf)", "Texto editable (.md / .txt)")):
            b = QPushButton(text)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setMinimumWidth(210)
            self.mode_group.addButton(b, i)
            seg.addWidget(b)
        self.fmt_combo = NoWheelComboBox()
        self.fmt_combo.addItem("Markdown (.md)", "md")
        self.fmt_combo.addItem("Texto plano (.txt)", "txt")
        self.fmt_combo.setMinimumWidth(170)
        seg.addSpacing(8)
        seg.addWidget(self.fmt_combo)
        seg.addStretch(1)
        form.addLayout(seg)
        self.mode_hint = self._small("")
        self.mode_hint.setWordWrap(True)
        form.addWidget(self.mode_hint)

        enh = QLabel("Mejora de imagen")
        enh.setObjectName("panelTitle")
        form.addSpacing(4)
        form.addWidget(enh)
        self.deskew_check = QCheckBox("Enderezar páginas torcidas (Deskew)")
        self.deskew_check.setChecked(True)
        self.deskew_check.setToolTip("Corrige inclinaciones leves, de hasta ±15°")
        self.contrast_check = QCheckBox("Mejorar contraste de escaneo")
        self.contrast_check.setChecked(True)
        self.contrast_check.setToolTip("Quita sombras y realza el texto en fotos de hojas (sólo ayuda a reconocer; "
                                       "no cambia lo que se ve en el PDF)")
        checks = QHBoxLayout()
        checks.setSpacing(24)
        checks.addWidget(self.deskew_check)
        checks.addWidget(self.contrast_check)
        checks.addStretch(1)
        form.addLayout(checks)

        form.addWidget(self._small("Páginas (sólo para PDF)"))
        self.range_edit = QLineEdit()
        self.range_edit.setPlaceholderText("todas")
        self.range_edit.setToolTip("Escribí «todas» o un rango, por ejemplo 1-15, 20")
        self.range_edit.setMaximumWidth(260)
        self.range_hint = self._small("ej. todas  ·  1-15, 20")
        rng = QHBoxLayout()
        rng.addWidget(self.range_edit)
        rng.addWidget(self.range_hint, 1)
        form.addLayout(rng)
        self.root.addWidget(panel)

        # ---- vista previa del texto
        self.preview_box = QWidget()
        pv = QVBoxLayout(self.preview_box)
        pv.setContentsMargins(0, 0, 0, 0)
        pv.setSpacing(6)
        self.preview = QPlainTextEdit()
        self.preview.setObjectName("previewText")
        self.preview.setReadOnly(True)
        self.preview.setMinimumHeight(170)
        self.preview.setPlaceholderText("Acá vas a ver el texto reconocido.")
        pv.addWidget(self.preview, 1)
        self.stats = QLabel("")
        self.stats.setObjectName("summary")
        self.copy_btn = QPushButton("Copiar texto")
        self.copy_btn.clicked.connect(self._copy)
        self.to_md_btn = QPushButton("Abrir en Markdown → PDF")
        self.to_md_btn.setIcon(icons.icon("markdown", "#e2e8f0"))
        self.to_md_btn.clicked.connect(self._open_in_markdown)
        prow = QHBoxLayout()
        prow.addWidget(self.stats, 1)
        prow.addWidget(self.copy_btn)
        prow.addWidget(self.to_md_btn)
        pv.addLayout(prow)
        self.preview_box.setVisible(False)
        self.root.addWidget(self.preview_box, 1)
        self.root.addStretch(0)

        # ---- pie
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
        self.cancel_btn = QPushButton("Cancelar")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self._cancel_run)
        self.run_btn = QPushButton("Reconocer texto")
        self.run_btn.setObjectName("primary")
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.cancel_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)

        self.mode_group.idClicked.connect(self._on_mode)
        self.range_edit.textChanged.connect(self._on_range)
        self._on_mode(OUT_PDF)

    @staticmethod
    def _small(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("summary")
        return lbl

    # ------------------------------------------------------------------ estado de la vista
    def _mode(self) -> int:
        return self.mode_group.checkedId()

    def _image_paths(self) -> list[str]:
        return [self.image_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.image_list.count())]

    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _on_mode(self, mode: int) -> None:
        text = mode == OUT_TEXT
        self.fmt_combo.setVisible(text)
        self.mode_hint.setText(
            "Texto en orden de lectura, con una marca por página. Revisalo antes de usarlo: el OCR puede equivocarse."
            if text else
            "Un PDF nuevo que se ve igual pero con el texto reconocido incrustado: se puede seleccionar y buscar con Ctrl + F.")
        self.preview_box.setVisible(text)
        self.run_btn.setText("Reconocer texto" if text else "Crear PDF buscable")
        self.run_btn.setIcon(icons.icon("file-text" if text else "file", "#ffffff"))
        self._clear_result()
        self._refresh()

    def _on_range(self, *_args) -> None:
        self._pages = None
        invalid = False
        if self._pdf is not None:
            raw = self.range_edit.text().strip()
            if not raw or raw.lower() in ("todas", "todo", "todos"):
                self._pages = list(range(1, self._pdf.pages + 1))
                self.range_hint.setText(f"{plural(self._pdf.pages, 'página', 'páginas')} en total")
            else:
                try:
                    self._pages = expand_pages(parse_ranges(raw, self._pdf.pages))
                    self.range_hint.setText(f"Se procesarán {plural(len(self._pages), 'página', 'páginas')}")
                except ValueError as exc:
                    invalid = True
                    self.range_hint.setText(str(exc))
        else:
            self.range_hint.setText("ej. todas  ·  1-15, 20")
        self.range_edit.setProperty("invalid", invalid)
        self.range_edit.style().unpolish(self.range_edit)
        self.range_edit.style().polish(self.range_edit)
        self._refresh()

    def _clear_result(self) -> None:
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._text_path = None
        self.to_md_btn.setEnabled(False)

    # ------------------------------------------------------------------ carga de archivos
    def add_files(self, paths: list[str]) -> None:
        if self._task is not None:
            return
        pdfs = [p for p in paths if p.lower().endswith(".pdf")]
        images = [p for p in paths if p.lower().endswith(ocr.IMAGE_EXTENSIONS)]
        if pdfs:
            self.load_pdf(pdfs[0])
            if len(pdfs) > 1 or images:
                self._set_status("Se cargó el primer PDF; el OCR trabaja con un PDF o con un lote de imágenes, no con ambos.")
        elif images:
            self.add_images(images)

    def load_pdf(self, path: str) -> None:
        if self._task is not None:
            return
        try:
            info = read_info(path)
        except PdfError as exc:
            self._set_status(str(exc), "error")
            return
        self.reset(keep_status=True)
        self._pdf = info
        self.pdf_card.set_file(info.name, f"{plural(info.pages, 'página', 'páginas')} · {format_size(info.size_bytes)}", "file")
        self.input_stack.setCurrentIndex(1)
        self._set_status("")
        self._on_range()

    def add_images(self, paths: list[str]) -> None:
        if self._task is not None:
            return
        if self._pdf is not None:
            self.reset(keep_status=True)
        known = set(self._image_paths())
        for p in paths:
            if p in known or not Path(p).is_file():
                continue
            item = QListWidgetItem(Path(p).name)
            self.image_list.addItem(item)
            item.setData(Qt.ItemDataRole.UserRole, p)
            item.setToolTip(p)
            known.add(p)
        self._set_status("")
        self._refresh()

    def _remove_selected(self) -> None:
        if self._task is not None:
            return
        for item in self.image_list.selectedItems():
            self.image_list.takeItem(self.image_list.row(item))
        self._refresh()

    # ------------------------------------------------------------------ BaseView
    def load_path(self, path: str) -> None:
        if path.lower().endswith(".pdf"):
            self.load_pdf(path)
        elif path.lower().endswith(ocr.IMAGE_EXTENSIONS):
            self.add_images([path])
        else:
            self._set_status("El OCR trabaja con un PDF o con imágenes (JPG, PNG, WEBP, BMP).", "error")

    def reset(self, keep_status: bool = False) -> None:
        if self._task is not None:
            return
        self._pdf = None
        self._pages = None
        self.image_list.clear()
        self.input_stack.setCurrentIndex(0)
        self.range_edit.clear()
        self.preview.clear()
        self.stats.setText("")
        self.progress.setVisible(False)
        self._clear_result()
        if not keep_status:
            self._set_status("")
        ocr.release_engine()  # el motor ocupa ~150 MB: se vuelve a cargar solo en el próximo OCR
        self._on_range()

    def _refresh(self, *_args) -> None:
        idle = self._task is None
        has_pdf = self._pdf is not None
        n_img = self.image_list.count()
        self.images_box.setVisible(n_img > 0 and not has_pdf)
        self.image_summary.setText(plural(n_img, "imagen", "imágenes") + " · arrastrá para reordenar")
        if has_pdf:
            ready = bool(self._pages)
        else:
            ready = n_img > 0
        self.run_btn.setEnabled(idle and ready)
        self.cancel_btn.setVisible(not idle)
        self.remove_btn.setEnabled(idle and bool(self.image_list.selectedItems()))
        self.clear_btn.setEnabled(idle and n_img > 0)
        self.pdf_card.close_btn.setEnabled(idle)
        self.range_edit.setEnabled(idle and has_pdf)
        for w in (self.drop_zone, self.image_list, self.deskew_check, self.contrast_check, self.fmt_combo):
            w.setEnabled(idle)
        for b in self.mode_group.buttons():
            b.setEnabled(idle)
        self.to_md_btn.setEnabled(idle and bool(self._text_path))
        self.copy_btn.setEnabled(bool(self.preview.toPlainText()))

    # ------------------------------------------------------------------ ejecución
    def _source(self):
        return self._pdf.path if self._pdf is not None else self._image_paths()

    def _start(self) -> None:
        if self._task is not None:
            return
        source = self._source()
        if self._pdf is None and not source:
            return
        pages = list(self._pages) if self._pdf is not None and self._pages else None
        deskew, enhance = self.deskew_check.isChecked(), self.contrast_check.isChecked()
        first = self._pdf.path if self._pdf is not None else source[0]
        stem = Path(first).stem
        as_text = self._mode() == OUT_TEXT
        fmt = self.fmt_combo.currentData()
        out_path = unique_path(output.beside(first, f"{stem}_ocr.{fmt if as_text else 'pdf'}"))
        self._open_dir = str(out_path.parent)
        cancel = self._cancel = threading.Event()

        def job(progress, on_phase):
            metrics = RunMetrics()
            try:
                if as_text:
                    text = ocr.extract_ocr_text(source, out_path, fmt, pages, deskew, enhance, progress, cancel, metrics)
                    return "text", str(out_path), text, metrics
                n = ocr.build_searchable_pdf(source, out_path, pages, deskew, enhance, progress, cancel, metrics, on_phase)
                return "pdf", str(out_path), n, metrics
            except ocr.OcrCancelled:
                return "cancelled", "", None, metrics

        self._clear_result()
        self.preview.clear()
        self.stats.setText("")
        self._set_status("Cargando el motor de reconocimiento…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(job, self)
        task.progress.connect(self._on_progress)
        task.phase.connect(self._on_phase)
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo hacer el OCR: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)
        if total:
            self._set_status(f"Reconociendo página {min(done + 1, total)} de {total}…")

    def _on_phase(self, text: str) -> None:
        """Fase final (guardar y optimizar): la barra pasa a indeterminada y se avisa que no es un cuelgue."""
        self.progress.setRange(0, 0)
        self.cancel_btn.setEnabled(False)  # ya no se puede cancelar: está escribiendo el archivo
        self._set_status(text)

    def _cancel_run(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            self.cancel_btn.setEnabled(False)
            self._set_status("Cancelando…")

    def _on_done(self, result) -> None:
        kind, target, detail, metrics = result
        if kind == "cancelled":
            self._set_status("Cancelado: no se guardó ningún archivo.")
            return
        self._open_dir = str(Path(target).parent)
        self.open_btn.setVisible(True)
        if kind == "pdf":
            self._set_status(f"✔ Completado: {metrics.summary()} · «{Path(target).name}» con texto buscable", "success")
            self.set_chain_path(target)
            return
        text: str = detail
        shown = text if len(text) <= PREVIEW_MAX_CHARS else text[:PREVIEW_MAX_CHARS] + "\n\n… (vista previa recortada; el archivo guardado está completo)"
        self.preview.setPlainText(shown)
        words = len(text.split())
        self.stats.setText(f"{plural(words, 'palabra', 'palabras')} · {plural(len(text), 'carácter', 'caracteres')}")
        self._text_path = target
        self._set_status(f"✔ Completado: {metrics.summary()} · texto guardado en «{Path(target).name}»", "success")

    def _task_finished(self) -> None:
        task, self._task = self._task, None
        self._cancel = None
        if task is not None:
            task.deleteLater()
        self.progress.setVisible(False)
        self.cancel_btn.setEnabled(True)
        gc.collect()
        self._refresh()

    # ------------------------------------------------------------------ acciones de texto
    def _copy(self) -> None:
        QApplication.clipboard().setText(self.preview.toPlainText())
        self._set_status("Texto copiado al portapapeles.", "success")

    def _open_in_markdown(self) -> None:
        if self._text_path:
            self.open_in_tool.emit("md_pdf", self._text_path)

    def _open_folder(self) -> None:
        if self._open_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._open_dir))

    def shutdown(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
        if self._task is not None:
            self._task.wait(30000)
