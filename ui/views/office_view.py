"""Herramienta «Office ↔ PDF y Excel»: Office → PDF, PDF → Word y tablas de PDF → Excel."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.office import (
    OFFICE_EXTENSIONS,
    PER_PAGE,
    PER_TABLE,
    Engines,
    detect_engines,
    office_to_pdf,
    pdf_to_docx,
    pdf_to_xlsx,
    scan_tables,
)
from core.pdf_engine import PdfError, open_pdf, read_info, render_page, unique_path
from core import output
from ui import icons
from ui.text import plural
from ui.views.base import BaseView
from ui.widgets.empty_list import EmptyHintList
from ui.widgets.drop_zone import DropZone
from ui.widgets.pdf_source import PdfSource
from ui.workers import TaskWorker
from ui.widgets.themed_progress import ThemedProgressBar
from ui.widgets.no_wheel_combo import NoWheelComboBox
from ui.widgets.rect_selector_viewer import RectSelectorViewer

AREA_RES = 900  # lado mayor (px) con que se muestra la página al dibujar el área

MODE_OFFICE, MODE_WORD, MODE_EXCEL = 0, 1, 2
PATH_ROLE = Qt.ItemDataRole.UserRole
OFFICE_FILTER = "Documentos de Office (*.docx *.doc *.rtf *.xlsx *.xls *.xlsm *.pptx *.ppt)"


class OfficeView(BaseView):
    tool_key = "office"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Office ↔ PDF y Excel",
            "Convertí documentos de Office a PDF, un PDF a Word editable, o las tablas de un PDF a Excel.",
            parent,
        )
        self._engines: Engines = detect_engines()
        self._pdf = None
        self._task: TaskWorker | None = None
        self._scan: TaskWorker | None = None
        self._gen = 0
        self._open_dir: str | None = None
        self._scan_result = None
        self._scan_key = None
        self._area_doc = None
        self._area_page = 0

        self._scan_timer = QTimer(self)
        self._scan_timer.setSingleShot(True)
        self._scan_timer.setInterval(250)
        self._scan_timer.timeout.connect(self._run_scan)

        # selector de modo
        self.mode_group = QButtonGroup(self)
        seg = QHBoxLayout()
        seg.setSpacing(6)
        for i, text in enumerate(("Office → PDF", "PDF → Word", "PDF → Excel (tablas)")):
            b = QPushButton(text)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setMinimumWidth(150)
            self.mode_group.addButton(b, i)
            seg.addWidget(b)
        seg.addStretch(1)
        self.root.addLayout(seg)

        self.pdf_source = PdfSource(show_range=True)
        self.pdf_source.file_chosen.connect(self.load_pdf)
        self.pdf_source.closed.connect(self.reset)
        self.pdf_source.range_changed.connect(self._on_range_changed)
        self.root.addWidget(self.pdf_source)

        self.mode_stack = QStackedWidget()
        self.mode_stack.addWidget(self._build_office_page())
        self.mode_stack.addWidget(self._build_word_page())
        self.mode_stack.addWidget(self._build_excel_page())
        self.root.addWidget(self.mode_stack, 1)
        self.mode_group.idClicked.connect(self._on_mode)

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
        self.run_btn = QPushButton("Convertir a PDF")
        self.run_btn.setObjectName("primary")
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)
        self._on_mode(MODE_OFFICE)

    # ------------------------------------------------------------------ UI
    @staticmethod
    def _small(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("summary")
        lbl.setWordWrap(True)
        return lbl

    def _build_office_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.office_drop = DropZone("Soltá tus documentos de Office acá", "Word, Excel o PowerPoint · o hacé clic para elegirlos",
                                    extensions=OFFICE_EXTENSIONS, filter_text=OFFICE_FILTER)
        self.office_drop.setFixedHeight(88)
        self.office_drop.files_dropped.connect(self.add_office_files)
        lay.addWidget(self.office_drop)

        self.engine_label = QLabel("")
        self.engine_label.setWordWrap(True)
        lay.addWidget(self.engine_label)

        self.summary = self._small("Sin archivos")
        self.add_btn = QPushButton("Agregar archivos")
        self.add_btn.setIcon(icons.icon("plus", "#e2e8f0"))
        self.add_btn.clicked.connect(self.office_drop.browse)
        self.remove_btn = self.danger_button("Quitar selección")
        self.remove_btn.setIcon(icons.icon("trash", "#e2e8f0"))
        self.remove_btn.clicked.connect(self._remove_selected)
        self.clear_btn = QPushButton("Limpiar todo")
        self.clear_btn.clicked.connect(self.reset)
        bar = QHBoxLayout()
        bar.addWidget(self.summary, 1)
        bar.addWidget(self.add_btn)
        bar.addWidget(self.remove_btn)
        bar.addWidget(self.clear_btn)
        lay.addLayout(bar)

        self.files = EmptyHintList('Todavía no cargaste documentos.\nArrastralos a la zona de arriba o usá «Agregar archivos».')
        self.files.setObjectName("fileList")
        self.files.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.files.itemSelectionChanged.connect(self._refresh)
        lay.addWidget(self.files, 1)
        self._refresh_engine_label()
        return page

    def _build_word_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        panel = QFrame()
        panel.setObjectName("panel")
        inner = QVBoxLayout(panel)
        inner.setContentsMargins(18, 14, 18, 14)
        title = QLabel("PDF → Word (.docx)")
        title.setObjectName("panelTitle")
        inner.addWidget(title)
        inner.addWidget(self._small(
            "Genera un documento de Word editable con el texto, las imágenes y las tablas del PDF. "
            "Elegí arriba qué páginas convertir. La conversión es aproximada: los diseños complejos "
            "pueden necesitar retoques en Word. Se guarda junto al PDF, sin pisar nada."))
        lay.addWidget(panel)
        lay.addStretch(1)
        return page

    def _build_excel_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        panel = QFrame()
        panel.setObjectName("panel")
        inner = QVBoxLayout(panel)
        inner.setContentsMargins(18, 14, 18, 14)
        inner.setSpacing(8)
        title = QLabel("Tablas detectadas")
        title.setObjectName("panelTitle")
        inner.addWidget(title)
        self.scan_label = QLabel("Cargá un PDF para analizar sus tablas.")
        self.scan_label.setWordWrap(True)
        inner.addWidget(self.scan_label)
        self.scan_detail = self._small("")
        self.scan_detail.setMinimumHeight(40)  # deja lugar a las 2 líneas de detalle
        inner.addWidget(self.scan_detail)
        lay.addWidget(panel)

        opts = QFrame()
        opts.setObjectName("panel")
        form = QVBoxLayout(opts)
        form.setContentsMargins(18, 14, 18, 14)
        form.setSpacing(8)
        t2 = QLabel("Opciones del Excel")
        t2.setObjectName("panelTitle")
        form.addWidget(t2)
        form.addWidget(self._small("Organización de hojas"))
        self.org_combo = NoWheelComboBox()
        self.org_combo.addItem("Una hoja por tabla", PER_TABLE)
        self.org_combo.addItem("Consolidar tablas por página", PER_PAGE)
        self.org_combo.setMaximumWidth(320)
        form.addWidget(self.org_combo)
        self.graphics_check = QCheckBox("Incluir gráficos e imágenes (hoja «Gráficos e imágenes»)")
        form.addWidget(self.graphics_check)
        form.addWidget(self._small("Se recortan como PNG las imágenes y los dibujos vectoriales grandes de las "
                                   "páginas que tienen tablas."))
        self.area_check = QCheckBox("Seleccionar área manualmente")
        self.area_check.setToolTip("Para tablas que la detección automática no encuentra o para exportar sólo una parte de la página")
        form.addWidget(self.area_check)
        lay.addWidget(opts)

        # visor para dibujar el rectángulo sobre la tabla (sólo en modo «área manual»)
        self.area_panel = QFrame()
        self.area_panel.setObjectName("panel")
        ap = QVBoxLayout(self.area_panel)
        ap.setContentsMargins(18, 12, 18, 12)
        ap.setSpacing(8)
        nav = QHBoxLayout()
        self.area_prev = QPushButton("‹")
        self.area_next = QPushButton("›")
        for b in (self.area_prev, self.area_next):
            b.setFixedWidth(40)
        self.area_prev.clicked.connect(lambda: self._area_go(-1))
        self.area_next.clicked.connect(lambda: self._area_go(1))
        self.area_page_label = QLabel("—")
        self.area_clear = QPushButton("Borrar rectángulo")
        self.area_clear.clicked.connect(lambda: self.area_viewer.clear_rects())
        nav.addWidget(self._small("Dibujá un rectángulo sobre la tabla (arrastrando)."), 1)
        nav.addWidget(self.area_prev)
        nav.addWidget(self.area_page_label)
        nav.addWidget(self.area_next)
        nav.addWidget(self.area_clear)
        ap.addLayout(nav)
        self.area_viewer = RectSelectorViewer(multi=False, dim_outside=True)
        self.area_viewer.setMinimumHeight(300)
        self.area_viewer.rects_changed.connect(self._on_area_changed)
        ap.addWidget(self.area_viewer, 1)
        self.area_panel.setVisible(False)
        lay.addWidget(self.area_panel, 1)
        lay.addStretch(0)
        self.graphics_check.toggled.connect(self._update_scan_text)
        self.area_check.toggled.connect(self._on_area_toggled)
        return page

    # -------------------------------------------------------------- modos
    def _mode(self) -> int:
        return self.mode_group.checkedId()

    def _on_mode(self, mode: int) -> None:
        self.mode_stack.setCurrentIndex(mode)
        self.pdf_source.setVisible(mode != MODE_OFFICE)
        self.run_btn.setText(("Convertir a PDF", "Convertir a Word", "Exportar a Excel")[mode])
        self.run_btn.setIcon(icons.icon(("office", "file-text", "file-text")[mode], "#ffffff"))
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("")
        if mode == MODE_EXCEL and self._pdf is not None and not self._scan_ready():
            self._scan_timer.start()
        self._refresh()

    def _set_mode(self, mode: int) -> None:
        self.mode_group.button(mode).setChecked(True)
        self._on_mode(mode)

    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    # ------------------------------------------------------- A: Office → PDF
    def _refresh_engine_label(self) -> None:
        e = self._engines
        if e.any:
            self.engine_label.setText("Motores detectados:  " + e.describe())
            self.engine_label.setObjectName("summary")
        else:
            self.engine_label.setText("⚠ No se encontró Microsoft Office ni LibreOffice en este equipo. "
                                      "Instalá alguno de los dos para convertir documentos de Office a PDF.")
            self.engine_label.setObjectName("warning")
        self.engine_label.style().unpolish(self.engine_label)
        self.engine_label.style().polish(self.engine_label)

    def add_office_files(self, paths: list[str]) -> None:
        if self._task is not None:
            return
        self._set_mode(MODE_OFFICE)
        existing = {self.files.item(i).data(PATH_ROLE) for i in range(self.files.count())}
        for path in paths:
            if path in existing or not path.lower().endswith(OFFICE_EXTENSIONS):
                continue
            item = QListWidgetItem(f"{Path(path).name}\nListo para convertir")
            item.setData(PATH_ROLE, path)
            item.setToolTip(path)
            self.files.addItem(item)
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("")
        self._refresh()

    def _remove_selected(self) -> None:
        for item in self.files.selectedItems():
            self.files.takeItem(self.files.row(item))
        self._refresh()

    # -------------------------------------------------- B / C: desde un PDF
    def load_pdf(self, path: str) -> None:
        if self._task is not None:
            return
        try:
            info = read_info(path)
        except PdfError as exc:
            self._set_status(str(exc), "error")
            return
        self._gen += 1
        self._pdf = info
        self.pdf_source.reset_range()
        self.pdf_source.set_info(info, "file-text")
        self._scan_result = None
        if self.area_check.isChecked():
            self._area_open()
        if self._mode() == MODE_OFFICE:
            self._set_mode(MODE_WORD)
        self.open_btn.setVisible(False)
        self._set_status("")
        self._on_range_changed()

    def load_path(self, path: str) -> None:
        if path.lower().endswith(".pdf"):
            self.load_pdf(path)
        else:
            self.add_office_files([path])

    def _on_range_changed(self) -> None:
        if self._mode() == MODE_EXCEL and self._pdf is not None:
            self._scan_timer.start()
        self._refresh()

    # ---- área manual (modo C) ----
    def _area(self):
        """(página base 1, rectángulo normalizado) si el modo está activo y hay rectángulo; si no, None."""
        if not self.area_check.isChecked() or self._pdf is None:
            return None
        box = self.area_viewer.box()
        return None if box is None else (self._area_page + 1, tuple(box))

    def _on_area_toggled(self, on: bool) -> None:
        self.area_panel.setVisible(on)
        self._scan_result = None
        if on:
            self._area_open()
            self.scan_label.setText("Dibujá un rectángulo sobre la tabla.")
            self.scan_detail.setText("")
        elif self._pdf is not None:
            self._close_area_doc()
            self._scan_timer.start()
        self._refresh()

    def _area_open(self) -> None:
        self._close_area_doc()
        if self._pdf is None:
            return
        try:
            self._area_doc = open_pdf(self._pdf.path)
        except PdfError as exc:
            self._set_status(str(exc), "error")
            return
        self._area_page = 0
        self._area_show()

    def _close_area_doc(self) -> None:
        if self._area_doc is not None:
            self._area_doc.close()
            self._area_doc = None
        self.area_viewer.clear_page()

    def _area_show(self) -> None:
        if self._area_doc is None:
            return
        t = render_page(self._area_doc, self._area_page, AREA_RES)
        self.area_viewer.set_page(QImage(t.samples, t.width, t.height, t.stride, QImage.Format.Format_RGB888).copy())
        self.area_viewer.clear_rects()
        self.area_page_label.setText(f"Página {self._area_page + 1} de {self._area_doc.page_count}")

    def _area_go(self, delta: int) -> None:
        if self._area_doc is None or self._scan is not None or self._task is not None:
            return
        self._area_page = max(0, min(self._area_doc.page_count - 1, self._area_page + delta))
        self._area_show()
        self._on_area_changed()

    def _on_area_changed(self) -> None:
        """Se dibujó, movió o borró el rectángulo: se vuelve a analizar esa región."""
        if self._mode() != MODE_EXCEL or not self.area_check.isChecked():
            return
        self._gen += 1  # descarta un análisis anterior
        self._scan_result = None
        if self.area_viewer.box() is None:
            self.scan_label.setText("Dibujá un rectángulo sobre la tabla.")
            self.scan_detail.setText("")
            self._scan_timer.stop()
        else:
            self._scan_timer.start()
        self._refresh()

    # ---- análisis de tablas (modo C) ----
    def _scan_ready(self) -> bool:
        return getattr(self, "_scan_result", None) is not None and self._scan_key == self._current_key()

    def _current_key(self):
        pages = self.pdf_source.pages()
        area = self._area()
        return (self._pdf.path if self._pdf else None, None if area else (tuple(pages) if pages else None), area)

    def _run_scan(self) -> None:
        area = self._area()
        pages = [area[0]] if area else self.pdf_source.pages()
        if self._pdf is None or not pages or (self.area_check.isChecked() and area is None):
            return
        if self._scan is not None:  # todavía hay un análisis en curso: se reintenta al terminar
            self._scan_timer.start()
            return
        self._gen += 1
        gen, path, key = self._gen, self._pdf.path, self._current_key()
        self._scan_result = None
        self.scan_label.setText("Analizando tablas…")
        self.scan_detail.setText("")
        self.progress.setRange(0, len(pages))
        self.progress.setValue(0)
        self.progress.setVisible(True)
        task = TaskWorker(lambda cb: scan_tables(path, pages, cb, area), self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)) if gen == self._gen else None)
        task.succeeded.connect(lambda r: self._on_scanned(gen, key, r))
        task.failed.connect(lambda m: self._set_status(f"No se pudo analizar: {m}", "error") if gen == self._gen else None)
        task.finished.connect(self._scan_finished)
        self._scan = task
        self._refresh()
        task.start()

    def _on_scanned(self, gen: int, key, scan) -> None:
        if gen != self._gen:
            return
        self._scan_result, self._scan_key = scan, key
        self._update_scan_text()
        self._refresh()

    def _scan_finished(self) -> None:
        task, self._scan = self._scan, None
        if task is not None:
            task.deleteLater()
        self.progress.setVisible(False)
        self._refresh()

    def _update_scan_text(self, *_args) -> None:
        scan = getattr(self, "_scan_result", None)
        if scan is None:
            return
        if not scan.tables:
            if self.area_check.isChecked():
                self.scan_label.setText("No se detectó una tabla dentro del rectángulo.")
                self.scan_detail.setText("Ajustá el rectángulo para que abarque toda la tabla. Los PDF escaneados no tienen tablas detectables.")
            else:
                self.scan_label.setText("No se detectaron tablas en las páginas elegidas.")
                self.scan_detail.setText("Probá con otro rango de páginas o seleccioná el área manualmente. Los PDF escaneados no tienen tablas detectables.")
            return
        pages = scan.pages_with_tables
        self.scan_label.setText(f"{plural(len(scan.tables), 'tabla detectada', 'tablas detectadas')} "
                                f"en {plural(len(pages), 'página', 'páginas')}")
        listing = ", ".join(f"pág. {p}: {sum(1 for t in scan.tables if t.page == p)}" for p in pages[:10])
        detail = listing + ("…" if len(pages) > 10 else "")
        if self.graphics_check.isChecked():
            detail += f"\nGráficos e imágenes en esas páginas: {len(scan.graphics)}"
        self.scan_detail.setText(detail)

    # --------------------------------------------------------------- estado
    def reset(self) -> None:
        if self._task is not None:
            return
        self._gen += 1
        self._scan_timer.stop()
        self.files.clear()
        self._pdf = None
        self._scan_result = None
        self.pdf_source.set_info(None)
        self.pdf_source.reset_range()
        self.org_combo.setCurrentIndex(0)
        self.graphics_check.setChecked(False)
        self.area_check.setChecked(False)
        self._close_area_doc()
        self.scan_label.setText("Cargá un PDF para analizar sus tablas.")
        self.scan_detail.setText("")
        self.progress.setVisible(False)
        self._set_mode(MODE_OFFICE)

    def _refresh(self, *_args) -> None:
        idle, mode = self._task is None, self._mode()
        busy_scan = self._scan is not None
        n = self.files.count()
        self.summary.setText("Sin archivos" if not n else plural(n, "archivo", "archivos"))
        if mode == MODE_OFFICE:
            self.run_btn.setEnabled(idle and n > 0 and self._engines.any)
        else:
            pages = self.pdf_source.pages()
            ok = idle and self._pdf is not None and bool(pages)
            if mode == MODE_EXCEL:
                self.area_check.setEnabled(idle and self._pdf is not None)
                area_on = self.area_check.isChecked()
                for w in (self.area_prev, self.area_next, self.area_clear):
                    w.setEnabled(idle and self._scan is None)
                self.area_prev.setEnabled(idle and self._scan is None and self._area_page > 0)
                self.area_next.setEnabled(idle and self._scan is None and self._area_doc is not None
                                          and self._area_page < self._area_doc.page_count - 1)
                if area_on and self.area_viewer.box() is None:
                    ok = False
                    self.scan_label.setText("Dibujá un rectángulo sobre la tabla.")
                scan = getattr(self, "_scan_result", None)
                ok = ok and not busy_scan and scan is not None and bool(scan.tables) and self._scan_key == self._current_key()
            self.run_btn.setEnabled(ok)
        self.add_btn.setEnabled(idle)
        self.remove_btn.setEnabled(idle and bool(self.files.selectedItems()))
        self.clear_btn.setEnabled(idle and (n > 0 or self._pdf is not None))
        self.office_drop.setEnabled(idle)
        self.pdf_source.set_busy(not idle)
        for b in self.mode_group.buttons():
            b.setEnabled(idle)

    # ------------------------------------------------------------ conversión
    def _start(self) -> None:
        if self._task is not None:
            return
        mode = self._mode()
        if mode == MODE_OFFICE:
            sources = [self.files.item(i).data(PATH_ROLE) for i in range(self.files.count())]
            if not sources:
                return
            engines = self._engines
            plan = [(src, str(unique_path(output.beside(src, Path(src).stem + ".pdf")))) for src in sources]
            self._open_dir = str(Path(plan[0][1]).parent)

            def job(progress):
                results = []
                for i, (src, dst) in enumerate(plan, start=1):
                    try:
                        results.append((src, dst, office_to_pdf(src, dst, engines), None))
                    except Exception as exc:  # noqa: BLE001 - un archivo malo no frena el lote
                        results.append((src, None, None, str(exc)))
                    progress(i, len(plan))
                return "office", results
        elif mode == MODE_WORD:
            if self._pdf is None:
                return
            src, pages = self._pdf.path, self.pdf_source.pages()
            subset = None if pages == list(range(1, self._pdf.pages + 1)) else pages
            dst = str(unique_path(output.beside(src, Path(src).stem + ".docx")))
            self._open_dir = str(Path(dst).parent)

            def job(progress):
                return "word", dst, pdf_to_docx(src, dst, subset, progress)
        else:
            if self._pdf is None:
                return
            src, pages = self._pdf.path, self.pdf_source.pages()
            area = self._area()
            if area:
                pages = [area[0]]
            org, graphics = self.org_combo.currentData(), self.graphics_check.isChecked()
            dst = str(unique_path(output.beside(src, f"{Path(src).stem}_tablas.xlsx")))
            self._open_dir = str(Path(dst).parent)

            def job(progress):
                return "excel", dst, pdf_to_xlsx(src, dst, pages, org, graphics, progress, area)

        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Convirtiendo…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(job, self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)))
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo convertir: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    def _on_done(self, result) -> None:
        kind = result[0]
        if kind == "office":
            results = result[1]
            ok = 0
            by_src = {r[0]: r for r in results}
            for i in range(self.files.count()):
                item = self.files.item(i)
                src, dst, engine, err = by_src[item.data(PATH_ROLE)]
                if err:
                    item.setText(f"{Path(src).name}\n✘ {err}")
                else:
                    ok += 1
                    item.setText(f"{Path(src).name}\n✔ Convertido con {engine} → {Path(dst).name}")
            failed = len(results) - ok
            if ok:
                msg = f"✔ {plural(ok, 'archivo convertido', 'archivos convertidos')} a PDF"
                if failed:
                    msg += f" · {plural(failed, 'con error', 'con error')}"
                self._set_status(msg, "success")
                self.open_btn.setVisible(True)
                if len(results) == 1 and not failed:
                    self.set_chain_path(results[0][1])
            else:
                self._set_status("No se pudo convertir ningún archivo. Revisá el detalle de cada uno en la lista.", "error")
        elif kind == "word":
            _k, out, pages = result
            self._set_status(f"✔ Listo: «{Path(out).name}» ({plural(pages, 'página convertida', 'páginas convertidas')})", "success")
            self.open_btn.setVisible(True)
        else:
            _k, out, report = result
            self._set_status(f"✔ Listo: «{Path(out).name}» · {plural(report.tables, 'tabla', 'tablas')} en "
                             f"{plural(report.sheets, 'hoja', 'hojas')}"
                             + (f" · {plural(report.graphics, 'gráfico/imagen', 'gráficos/imágenes')}" if report.graphics else ""),
                             "success")
            self.open_btn.setVisible(True)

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
        self._scan_timer.stop()
        self._close_area_doc()
        for w in (self._scan, self._task):
            if w is not None:
                w.wait(120000)
