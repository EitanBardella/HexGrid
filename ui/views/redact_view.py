"""Herramienta «Censurar»: eliminación permanente de zonas marcadas a mano o encontradas por búsqueda."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.pdf_engine import PdfError, format_size, info_from_doc, open_pdf, render_page, unique_path
from core import output
from core.redact import FILLS, PATTERNS, Mark, find_pattern, find_text, pattern_label, redact_pdf
from ui import icons
from ui.text import plural
from ui.views.base import BaseView
from ui.widgets.fit_width import fit_width
from ui.widgets.elided_label import ElidedLabel
from ui.widgets.drop_zone import DropZone, pdf_paths_from_mime
from ui.widgets.rect_selector_viewer import RectSelectorViewer
from ui.workers import TaskWorker
from ui.widgets.themed_progress import ThemedProgressBar
from ui.widgets.no_wheel_combo import NoWheelComboBox

VIEW_RES = 1600
FILL_OPTIONS = [("Negro sólido", "black"), ("Blanco sólido", "white"), ("Gris oscuro", "gray")]
MARK_ROLE = Qt.ItemDataRole.UserRole


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


class RedactView(BaseView):
    tool_key = "redact"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Censurar (eliminación permanente)",
            "Marcá zonas con el mouse o buscá un texto para tapar todas sus apariciones. "
            "Lo censurado se destruye de verdad: no queda texto ni imagen debajo.",
            parent,
        )
        self.setAcceptDrops(True)
        self._doc = None
        self._path: str | None = None
        self._page = 0
        self._marks: dict[int, list[tuple[float, float, float, float]]] = {}  # página (base 1) -> cajas
        self._task: TaskWorker | None = None
        self._search: TaskWorker | None = None
        self._gen = 0
        self._open_dir: str | None = None

        self._list_timer = QTimer(self)  # evita reconstruir la lista en cada movimiento del mouse
        self._list_timer.setSingleShot(True)
        self._list_timer.setInterval(80)
        self._list_timer.timeout.connect(self._rebuild_list)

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
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.open_btn = QPushButton("Mostrar en carpeta")
        self.open_btn.setIcon(icons.icon("folder", "#e2e8f0"))
        self.open_btn.setVisible(False)
        self.open_btn.clicked.connect(self._open_folder)
        self.run_btn = QPushButton("Censurar y guardar")
        self.run_btn.setObjectName("primary")
        self.run_btn.setIcon(icons.icon("redact", "#ffffff"))
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)
        self._rebuild_list()

    # ------------------------------------------------------------------ UI
    def _build_viewer_column(self) -> QVBoxLayout:
        self.drop_zone = DropZone("Soltá un PDF acá", "o hacé clic para elegirlo", multiple=False)
        self.drop_zone.files_dropped.connect(lambda paths: self.load_file(paths[0]))
        self.viewer = RectSelectorViewer(multi=True, color="#ef4444")
        self.viewer.rects_changed.connect(self._on_rects_changed)
        self.viewer.selection_changed.connect(lambda _i: self._refresh())
        self.stack = QStackedWidget()
        self.stack.addWidget(self.drop_zone)
        self.stack.addWidget(self.viewer)
        self.prev_btn = QPushButton("‹  Anterior")
        self.prev_btn.clicked.connect(lambda: self._go(-1))
        self.next_btn = QPushButton("Siguiente  ›")
        self.next_btn.clicked.connect(lambda: self._go(1))
        self.page_label = QLabel("—")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_label.setMinimumWidth(110)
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

    def _section(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName("panel")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        t = QLabel(title)
        t.setObjectName("panelTitle")
        lay.addWidget(t)
        return frame, lay

    def _build_panel(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setObjectName("optionsScroll")
        scroll.setWidgetResizable(True)
        fit_width(scroll, 376)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        holder.setObjectName("optionsHolder")
        col = QVBoxLayout(holder)
        col.setContentsMargins(0, 0, 14, 0)  # aire a la derecha: la barra de desplazamiento no pisa las tarjetas
        col.setSpacing(12)

        # --- marcas
        marks_box, lay = self._section("Zonas a censurar")
        self.counter = self._small("")
        lay.addWidget(self.counter)
        self.marks_list = QListWidget()
        self.marks_list.setObjectName("fileList")
        self.marks_list.setMinimumHeight(110)
        self.marks_list.setMaximumHeight(170)
        self.marks_list.itemClicked.connect(self._on_list_clicked)
        lay.addWidget(self.marks_list)
        row = QHBoxLayout()
        self.del_btn = self.danger_button("Borrar marca")
        self.del_btn.setIcon(icons.icon("trash", "#e2e8f0"))
        self.del_btn.clicked.connect(self._delete_mark)
        self.clear_marks_btn = QPushButton("Borrar todas")
        self.clear_marks_btn.clicked.connect(self._clear_marks)
        for b in (self.del_btn, self.clear_marks_btn):
            b.setStyleSheet("padding-left: 8px; padding-right: 8px;")  # entran lado a lado también con «Texto extra grande»
        row.addWidget(self.del_btn)
        row.addWidget(self.clear_marks_btn)
        lay.addLayout(row)
        hint = self._small("Arrastrá sobre la página para marcar una zona. Seleccioná una para moverla o "
                           "cambiar su tamaño; Supr la borra.")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        col.addWidget(marks_box)

        # --- búsqueda
        search_box, lay = self._section("Buscar y marcar texto")
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("ej. un DNI, un nombre o un monto")
        self.search_edit.returnPressed.connect(self._search_all)
        self.search_edit.textChanged.connect(self._refresh)
        self.case_check = QCheckBox("Distinguir mayúsculas")
        self.case_check.setToolTip("Distinguir mayúsculas de minúsculas al buscar")
        self.search_btn = QPushButton("Marcar coincidencias")
        self.search_btn.setToolTip("Marca todas las coincidencias del texto en el documento")
        self.search_btn.clicked.connect(self._search_all)
        lay.addWidget(self.search_edit)
        lay.addWidget(self.case_check)
        lay.addWidget(self.search_btn)
        auto_caption = QLabel("Detección automática en todo el documento")
        auto_caption.setObjectName("summary")
        auto_caption.setWordWrap(True)
        lay.addWidget(auto_caption)
        grid = QGridLayout()
        grid.setSpacing(6)
        self.pattern_btns: dict[str, QPushButton] = {}
        for i, kind in enumerate(PATTERNS):  # DNI, CUIT/CUIL, Emails, Teléfonos
            b = QPushButton(pattern_label(kind))
            b.setToolTip("Busca todas las apariciones y crea las marcas (sin duplicar las existentes)")
            b.clicked.connect(lambda _=False, k=kind: self._search_pattern(k))
            self.pattern_btns[kind] = b
            grid.addWidget(b, i // 2, i % 2)
        lay.addLayout(grid)
        col.addWidget(search_box)

        # --- apariencia
        look_box, lay = self._section("Aspecto de la censura")
        lay.addWidget(self._small("Color de relleno"))
        self.fill_combo = NoWheelComboBox()
        for label, key in FILL_OPTIONS:
            self.fill_combo.addItem(label, key)
        lay.addWidget(self.fill_combo)
        lay.addWidget(self._small("Texto sobre la caja (opcional)"))
        self.label_edit = QLineEdit()
        self.label_edit.setPlaceholderText("ej. [CENSURADO]")
        lay.addWidget(self.label_edit)
        self.hidden_check = QCheckBox("Limpiar también fuera de las páginas")
        self.hidden_check.setChecked(True)
        self.hidden_check.setToolTip(
            "Borra los metadatos y los archivos adjuntos, tapa el texto censurado en los marcadores y quita las notas, "
            "enlaces y campos de formulario que estén sobre una zona censurada o que contengan ese texto.")
        lay.addWidget(self.hidden_check)
        col.addWidget(look_box)

        warn = QLabel("⚠ La censura es irreversible en el archivo nuevo: el texto, las imágenes y los gráficos "
                      "bajo cada caja se eliminan de verdad. Tu original no se modifica. "
                      "Con «Limpiar también fuera de las páginas», el dato tampoco queda en metadatos, marcadores, "
                      "notas, enlaces, formularios ni adjuntos.")
        warn.setObjectName("warning")
        warn.setWordWrap(True)
        col.addWidget(warn)
        col.addStretch(1)
        scroll.setWidget(holder)
        return scroll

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
        self._refresh()

    def _close_doc(self) -> None:
        if self._doc is not None:
            self._doc.close()
            self._doc = None

    def reset(self) -> None:
        if self._task is not None:
            return
        self._gen += 1  # descarta una búsqueda en curso
        self._list_timer.stop()
        self._close_doc()
        self._path, self._page = None, 0
        self._marks.clear()
        self.viewer.clear_page()
        self.stack.setCurrentWidget(self.drop_zone)
        self.page_label.setText("—")
        self.file_label.setText("Ningún archivo cargado")
        self.search_edit.clear()
        self.case_check.setChecked(False)
        self.fill_combo.setCurrentIndex(0)
        self.label_edit.clear()
        self.hidden_check.setChecked(True)
        self._set_status("")
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self.progress.setVisible(False)
        self._rebuild_list()
        self._refresh()

    def _show_page(self) -> None:
        t = render_page(self._doc, self._page, VIEW_RES)
        self.viewer.set_page(QImage(t.samples, t.width, t.height, t.stride, QImage.Format.Format_RGB888).copy())
        self.viewer.set_rects(self._marks.get(self._page + 1, []))
        self.page_label.setText(f"Página {self._page + 1} de {self._doc.page_count}")
        self._rebuild_list()

    def _go(self, delta: int) -> None:
        if self._doc is None:
            return
        self._goto(self._page + delta)

    def _goto(self, index: int) -> None:
        index = max(0, min(self._doc.page_count - 1, index))
        if index != self._page:
            self._page = index
            self._show_page()
        self._refresh()

    # --------------------------------------------------------------- marcas
    def _on_rects_changed(self) -> None:
        if self._doc is None:
            return
        rects = self.viewer.rects()
        if rects:
            self._marks[self._page + 1] = rects
        else:
            self._marks.pop(self._page + 1, None)
        self._list_timer.start()
        self._refresh()

    def _total_marks(self) -> int:
        return sum(len(v) for v in self._marks.values())

    def _rebuild_list(self) -> None:
        self.marks_list.clear()
        for page in sorted(self._marks):
            for i in range(len(self._marks[page])):
                item = QListWidgetItem(f"Página {page} · marca {i + 1}")
                item.setData(MARK_ROLE, (page, i))
                self.marks_list.addItem(item)
        total, pages = self._total_marks(), len(self._marks)
        here = len(self._marks.get(self._page + 1, []))
        self.counter.setText("Sin marcas todavía." if not total else
                             f"{plural(total, 'marca', 'marcas')} en {plural(pages, 'página', 'páginas')} "
                             f"· {here} en la página actual")
        self._refresh()

    def _on_list_clicked(self, item: QListWidgetItem) -> None:
        page, idx = item.data(MARK_ROLE)
        if self._doc is None:
            return
        self._goto(page - 1)
        self.viewer.select(idx)
        self._refresh()

    def _delete_mark(self) -> None:
        if self.viewer.delete_selected():
            return  # rects_changed actualiza todo
        item = self.marks_list.currentItem()
        if item is not None:
            self._on_list_clicked(item)
            self.viewer.delete_selected()

    def _clear_marks(self) -> None:
        self._marks.clear()
        self.viewer.set_rects([])
        self._rebuild_list()

    # ------------------------------------------------------------ búsqueda
    def _search_all(self) -> None:
        text = self.search_edit.text().strip()
        if self._path is None or not text or self._search is not None:
            return
        path, case, gen = self._path, self.case_check.isChecked(), self._gen
        self._set_status(f"Buscando «{text}»…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(lambda cb: find_text(path, text, case, None, cb), self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)))
        task.succeeded.connect(lambda marks: self._on_found(gen, text, marks))
        task.failed.connect(lambda m: self._set_status(f"No se pudo buscar: {m}", "error") if gen == self._gen else None)
        task.finished.connect(self._search_finished)
        self._search = task
        self._refresh()
        task.start()

    def _search_pattern(self, kind: str) -> None:
        """Detección automática por expresión regular (DNI, CUIT/CUIL, emails, teléfonos)."""
        if self._path is None or self._search is not None:
            return
        path, gen, label = self._path, self._gen, pattern_label(kind)
        self._set_status(f"Buscando {label}…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(lambda cb: find_pattern(path, kind, None, cb), self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)))
        task.succeeded.connect(lambda marks: self._on_found(gen, label, marks, auto=True))
        task.failed.connect(lambda m: self._set_status(f"No se pudo buscar: {m}", "error") if gen == self._gen else None)
        task.finished.connect(self._search_finished)
        self._search = task
        self._refresh()
        task.start()

    def _on_found(self, gen: int, text: str, found: list[Mark], auto: bool = False) -> None:
        if gen != self._gen:
            return
        if not found:
            what = f"No se detectó ningún dato de tipo {text} en el documento." if auto else f"No se encontró \"{text}\"."
            self._set_status(f"{what} Si el PDF es un escaneo no tiene texto para buscar: marcá las zonas a mano.", "error")
            return
        new = 0
        for m in found:
            existing = self._marks.setdefault(m.page, [])
            if not any(_iou(m.rect, e) > 0.8 for e in existing):
                existing.append(m.rect)
                new += 1
        pages = len({m.page for m in found})
        self.viewer.set_rects(self._marks.get(self._page + 1, []))
        self._rebuild_list()
        self._set_status(f"{plural(len(found), 'coincidencia', 'coincidencias')} en {plural(pages, 'página', 'páginas')} "
                         f"({new} marcada{'s' if new != 1 else ''} nueva{'s' if new != 1 else ''}). "
                         "Revisá las marcas antes de exportar.", "success")

    def _search_finished(self) -> None:
        task, self._search = self._search, None
        if task is not None:
            task.deleteLater()
        self.progress.setVisible(False)
        self._refresh()

    # --------------------------------------------------------------- estado
    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _refresh(self, *_args) -> None:
        busy = self._task is not None or self._search is not None
        loaded = self._doc is not None
        has_marks = self._total_marks() > 0
        self.run_btn.setEnabled(not busy and loaded and has_marks)
        self.search_btn.setEnabled(not busy and loaded and bool(self.search_edit.text().strip()))
        for b in self.pattern_btns.values():
            b.setEnabled(not busy and loaded)
        self.search_edit.setEnabled(not busy and loaded)
        self.clear_marks_btn.setEnabled(not busy and has_marks)
        self.del_btn.setEnabled(not busy and (self.viewer.selected() >= 0 or self.marks_list.currentItem() is not None))
        self.open_pdf_btn.setEnabled(not busy)
        self.close_btn.setEnabled(self._task is None and loaded)
        self.prev_btn.setEnabled(not busy and loaded and self._page > 0)
        self.next_btn.setEnabled(not busy and loaded and self._doc is not None and self._page < self._doc.page_count - 1)
        for w in (self.fill_combo, self.label_edit, self.case_check, self.hidden_check):
            w.setEnabled(not busy and loaded)

    # ------------------------------------------------------------- exportar
    def _start(self) -> None:
        if self._task is not None or not self._path or not self._total_marks():
            return
        marks = [Mark(page, rect) for page, rects in sorted(self._marks.items()) for rect in rects]
        src, fill, label = self._path, self.fill_combo.currentData(), self.label_edit.text()
        clean_hidden = self.hidden_check.isChecked()
        dst = unique_path(output.beside(src, f"{Path(src).stem}_censurado.pdf"))
        self._open_dir = str(dst.parent)

        def job(progress):
            return str(dst), redact_pdf(src, dst, marks, fill, label, progress, clean_hidden=clean_hidden)

        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Censurando…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(job, self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)))
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo censurar: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    def _on_done(self, result) -> None:
        out, report = result
        self._set_status(f"✔ «{Path(out).name}»: {plural(report.marks, 'zona censurada', 'zonas censuradas')} en "
                         f"{plural(report.pages, 'página', 'páginas')}.{_hidden_summary(report)} Es irreversible en "
                         "este archivo; tu original no se modificó.", "success")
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
        self._list_timer.stop()
        for w in (self._search, self._task):
            if w is not None:
                w.wait(30000)
        self._close_doc()


def _hidden_summary(report) -> str:
    """« También se limpió: metadatos, 2 marcadores y 1 adjunto.» (vacío si no hubo nada que limpiar)."""
    parts = ["metadatos"] if report.metadata else []
    for n, one, many in ((report.bookmarks, "marcador", "marcadores"), (report.annotations, "nota", "notas"),
                         (report.links, "enlace", "enlaces"), (report.fields, "campo de formulario", "campos de formulario"),
                         (report.attachments, "adjunto", "adjuntos")):
        if n:
            parts.append(plural(n, one, many))
    if not parts:
        return ""
    joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " y " + parts[-1]
    return f" También se limpió: {joined}."
