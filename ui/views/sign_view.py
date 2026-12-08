"""Herramienta «Firmar»: dibuja o carga una firma y la estampa en el PDF."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.pdf_engine import PdfError, format_size, info_from_doc, open_pdf, render_page, unique_path
from core import output
from core.sign import has_saved_signature, insert_signature, load_saved_signature, prepare_signature_image, save_signature
from core.split import expand_pages, parse_ranges
from ui import icons
from ui.views.base import BaseView
from ui.widgets.fit_width import fit_width
from ui.widgets.elided_label import ElidedLabel
from ui.widgets.drop_zone import DropZone, pdf_paths_from_mime
from ui.widgets.page_viewer import PageViewer
from ui.widgets.signature_pad import INK_BLACK, INK_BLUE, SignaturePad, qimage_to_png
from ui.workers import TaskWorker
from ui.widgets.themed_progress import ThemedProgressBar
from ui.widgets.no_wheel_combo import NoWheelComboBox

VIEW_RES = 1800  # lado mayor (px) con el que se renderiza la página en el visor

SCOPE_CURRENT, SCOPE_ALL, SCOPE_RANGE = 0, 1, 2


def _dot(color: str) -> QIcon:
    pm = QPixmap(14, 14)
    pm.fill(Qt.GlobalColor.transparent)
    from PySide6.QtGui import QPainter

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(1, 1, 12, 12)
    p.end()
    return QIcon(pm)


class SignView(BaseView):
    tool_key = "sign"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Firmar PDF",
            "Dibujá o cargá tu firma, ubicala sobre la página y exportá una copia firmada.",
            parent,
        )
        self.setAcceptDrops(True)
        self._doc = None
        self._path: str | None = None
        self._page = 0
        self._task: TaskWorker | None = None
        self._sig_png: bytes | None = None
        self._upload_path: str | None = None
        self._open_dir: str | None = None
        self._pages: list[int] | None = None  # páginas (base 1) donde se firmará; None = inválido

        # barra superior
        self.file_label = ElidedLabel("Ningún archivo cargado", keep_meta=True)
        self.file_label.setObjectName("summary")
        self.open_pdf_btn = QPushButton("Abrir otro PDF")
        self.open_pdf_btn.clicked.connect(self._browse_pdf)
        top = QHBoxLayout()
        top.addWidget(self.file_label, 1)
        top.addWidget(self.open_pdf_btn)
        self.close_btn = self.close_file_button()
        self.close_btn.clicked.connect(self.reset)
        top.addWidget(self.close_btn)
        self.root.addLayout(top)

        # centro: visor + panel de firma
        body = QHBoxLayout()
        body.setSpacing(16)
        body.addLayout(self._build_viewer_column(), 1)
        body.addWidget(self._build_panel())
        self.root.addLayout(body, 1)

        # pie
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
        self.run_btn = QPushButton("Firmar y guardar")
        self.run_btn.setObjectName("primary")
        self.run_btn.setIcon(icons.icon("sign", "#ffffff"))
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)

        self._on_scope_changed()
        self._refresh()

    # ------------------------------------------------------------------ UI
    def _build_viewer_column(self) -> QVBoxLayout:
        self.drop_zone = DropZone("Soltá un PDF acá", "o hacé clic para elegirlo", multiple=False)
        self.drop_zone.files_dropped.connect(lambda paths: self.load_file(paths[0]))
        self.viewer = PageViewer()
        self.viewer.signature_changed.connect(self._refresh)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.drop_zone)
        self.stack.addWidget(self.viewer)

        self.prev_btn = QPushButton("‹  Anterior")
        self.prev_btn.clicked.connect(lambda: self._go(-1))
        self.next_btn = QPushButton("Siguiente  ›")
        self.next_btn.clicked.connect(lambda: self._go(1))
        self.page_label = QLabel("—")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_label.setMinimumWidth(90)

        self.scope_combo = NoWheelComboBox()
        self.scope_combo.addItems(["Página actual", "Todas las páginas", "Rango específico"])
        self.scope_combo.currentIndexChanged.connect(self._on_scope_changed)
        self.range_edit = QLineEdit()
        self.range_edit.setPlaceholderText("ej. 1-3, 5")
        self.range_edit.setFixedWidth(90)
        self.range_edit.textChanged.connect(self._on_scope_changed)

        nav = QHBoxLayout()
        nav.setSpacing(8)
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.page_label)
        nav.addWidget(self.next_btn)
        nav.addStretch(1)

        col = QVBoxLayout()
        col.setSpacing(10)
        col.addWidget(self.stack, 1)
        col.addLayout(nav)
        return col

    def _build_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        fit_width(panel, 300)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        title = QLabel("Tu firma")
        title.setObjectName("panelTitle")
        lay.addWidget(title)

        # selector de origen
        self.draw_tab = QPushButton("Dibujar")
        self.upload_tab = QPushButton("Subir imagen")
        tabs = QHBoxLayout()
        tabs.setSpacing(6)
        self.tab_group = QButtonGroup(self)
        for i, b in enumerate((self.draw_tab, self.upload_tab)):
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setChecked(i == 0)
            self.tab_group.addButton(b, i)
            tabs.addWidget(b, 1)
        lay.addLayout(tabs)
        self.source_stack = QStackedWidget()
        self.tab_group.idClicked.connect(self.source_stack.setCurrentIndex)
        self.source_stack.addWidget(self._build_draw_page())
        self.source_stack.addWidget(self._build_upload_page())
        lay.addWidget(self.source_stack)

        self.sig_state = QLabel("Todavía no hay firma.")
        self.sig_state.setObjectName("summary")
        self.sig_state.setWordWrap(True)
        lay.addWidget(self.sig_state)
        lay.addStretch(1)

        lay.addWidget(self.scope_combo)
        lay.addWidget(self.range_edit)
        self.range_edit.setFixedWidth(16777215)  # ancho completo dentro del panel

        self.save_default_btn = QPushButton("Guardar firma")
        self.save_default_btn.setToolTip("Guardar la firma actual como predeterminada")
        self.save_default_btn.clicked.connect(self._save_default)
        self.use_default_btn = QPushButton("Usar guardada")
        self.use_default_btn.setToolTip("Usar la firma predeterminada guardada")
        self.use_default_btn.clicked.connect(self._use_default)
        defaults = QHBoxLayout()
        defaults.setSpacing(6)
        defaults.addWidget(self.save_default_btn)
        defaults.addWidget(self.use_default_btn)
        lay.addLayout(defaults)
        return panel

    def _build_draw_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.pad = SignaturePad()
        lay.addWidget(self.pad)

        self.black_btn = QPushButton("Negro")
        self.blue_btn = QPushButton("Azul tinta")
        colors = QHBoxLayout()
        colors.setSpacing(6)
        self.color_group = QButtonGroup(self)
        for b, c in ((self.black_btn, INK_BLACK), (self.blue_btn, INK_BLUE)):
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setIcon(_dot(c))
            b.setChecked(c == INK_BLACK)
            b.clicked.connect(lambda _=False, col=c: self.pad.set_color(col))
            self.color_group.addButton(b)
            colors.addWidget(b, 1)
        lay.addLayout(colors)

        self.width_slider = QSlider(Qt.Orientation.Horizontal)
        self.width_slider.setRange(1, 8)
        self.width_slider.setValue(3)
        self.width_slider.valueChanged.connect(self.pad.set_pen_width)
        row = QHBoxLayout()
        row.addWidget(QLabel("Grosor"))
        row.addWidget(self.width_slider, 1)
        lay.addLayout(row)

        clear = QPushButton("Limpiar")
        clear.clicked.connect(self.pad.clear)
        use = QPushButton("Usar firma")
        use.setObjectName("primary")
        use.clicked.connect(self._use_drawn)
        btns = QHBoxLayout()
        btns.addWidget(clear)
        btns.addWidget(use, 1)
        lay.addLayout(btns)
        return page

    def _build_upload_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        pick = QPushButton("Elegir imagen (PNG / JPG)…")
        pick.setIcon(icons.icon("upload", "#e2e8f0"))
        pick.clicked.connect(self._pick_image)
        self.bg_check = QCheckBox("Quitar fondo blanco")
        self.bg_check.setChecked(True)
        self.bg_check.toggled.connect(self._process_upload)
        self.preview = QLabel("Sin imagen")
        self.preview.setObjectName("sigPreview")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(110)
        lay.addWidget(pick)
        lay.addWidget(self.bg_check)
        lay.addWidget(self.preview)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------- documento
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

    def reset(self) -> None:
        """Cierra el PDF, descarta la firma y vuelve a la zona de arrastre."""
        if self._task is not None:
            return
        self._close_doc()
        self._path, self._page = None, 0
        self._sig_png = self._upload_path = None
        self.viewer.clear()
        self.stack.setCurrentWidget(self.drop_zone)
        self.pad.clear()
        self.pad.set_color(INK_BLACK)
        self.black_btn.setChecked(True)
        self.width_slider.setValue(3)
        self.tab_group.button(0).setChecked(True)
        self.source_stack.setCurrentIndex(0)
        self.bg_check.setChecked(True)
        self.preview.clear()
        self.preview.setText("Sin imagen")
        self.sig_state.setText("Todavía no hay firma.")
        self.page_label.setText("—")
        self.file_label.setText("Ningún archivo cargado")
        self.scope_combo.setCurrentIndex(SCOPE_CURRENT)
        self.range_edit.clear()
        self._set_status("")
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self.progress.setVisible(False)
        self._on_scope_changed()

    def _browse_pdf(self) -> None:
        self.drop_zone.browse()

    def _close_doc(self) -> None:
        if self._doc is not None:
            self._doc.close()
            self._doc = None

    def load_file(self, path: str) -> None:
        if self._task is not None:
            return
        try:
            doc = open_pdf(path)
        except PdfError as exc:
            self._set_status(str(exc), "error")
            return
        self._close_doc()
        self._doc, self._path, self._page = doc, path, 0
        info = info_from_doc(doc, path)
        self.file_label.setText(f"{info.name} · {info.pages} páginas · {format_size(info.size_bytes)}")
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("")
        self.stack.setCurrentWidget(self.viewer)
        self._show_page()
        self._on_scope_changed()

    def _show_page(self) -> None:
        t = render_page(self._doc, self._page, VIEW_RES)
        img = QImage(t.samples, t.width, t.height, t.stride, QImage.Format.Format_RGB888).copy()
        self.viewer.set_page(img)
        self.page_label.setText(f"Página {self._page + 1} de {self._doc.page_count}")
        self.prev_btn.setEnabled(self._page > 0)
        self.next_btn.setEnabled(self._page < self._doc.page_count - 1)
        if self.scope_combo.currentIndex() == SCOPE_CURRENT:
            self._on_scope_changed()

    def _go(self, delta: int) -> None:
        if self._doc is None:
            return
        self._page = max(0, min(self._doc.page_count - 1, self._page + delta))
        self._show_page()

    # ----------------------------------------------------------------- firma
    def _set_signature(self, png: bytes) -> None:
        self._sig_png = png
        self.viewer.set_signature(QImage.fromData(png))
        self.sig_state.setText("Firma lista: arrastrala sobre la página; el cuadrito de la esquina la escala.")
        self._set_status("")
        self._refresh()

    def _use_drawn(self) -> None:
        img = self.pad.to_image()
        if img is None:
            self._set_status("Dibujá tu firma en el recuadro primero.", "error")
            return
        self._set_signature(qimage_to_png(img))

    def _pick_image(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Elegir imagen de firma", "", "Imágenes (*.png *.jpg *.jpeg *.bmp)")
        if f:
            self._upload_path = f
            self._process_upload()

    def _process_upload(self, *_args) -> None:
        if not self._upload_path:
            return
        try:
            png = prepare_signature_image(self._upload_path, remove_background=self.bg_check.isChecked())
        except Exception as exc:  # noqa: BLE001
            self._set_status(f"No se pudo usar la imagen: {exc}", "error")
            return
        pm = QPixmap()
        pm.loadFromData(png)
        self.preview.setPixmap(pm.scaled(240, 100, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        self._set_signature(png)

    def _save_default(self) -> None:
        if self._sig_png:
            try:
                save_signature(self._sig_png)
            except OSError as exc:
                self._set_status(f"No se pudo guardar la firma: {exc}", "error")
                return
            self._set_status("Firma guardada como predeterminada.", "success")
            self._refresh()

    def _use_default(self) -> None:
        try:
            self._set_signature(load_saved_signature())
        except OSError as exc:
            self._set_status(f"No se pudo leer la firma guardada: {exc}", "error")

    # ---------------------------------------------------------------- alcance
    def _on_scope_changed(self, *_args) -> None:
        scope = self.scope_combo.currentIndex()
        self.range_edit.setVisible(scope == SCOPE_RANGE)
        self.range_edit.setEnabled(scope == SCOPE_RANGE and self._task is None)
        self._pages, invalid = None, False
        if self._doc is not None:
            n = self._doc.page_count
            if scope == SCOPE_CURRENT:
                self._pages = [self._page + 1]
            elif scope == SCOPE_ALL:
                self._pages = list(range(1, n + 1))
            else:
                text = self.range_edit.text().strip()
                if text:
                    try:
                        self._pages = expand_pages(parse_ranges(text, n))
                    except ValueError:
                        invalid = True
        self.range_edit.setProperty("invalid", invalid)
        self.range_edit.style().unpolish(self.range_edit)
        self.range_edit.style().polish(self.range_edit)
        self._refresh()

    # ----------------------------------------------------------------- estado
    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _refresh(self, *_args) -> None:
        idle = self._task is None
        loaded = self._doc is not None
        self.run_btn.setEnabled(idle and loaded and self.viewer.has_signature() and bool(self._pages))
        self.open_pdf_btn.setEnabled(idle)
        self.scope_combo.setEnabled(idle and loaded)
        self.range_edit.setEnabled(idle and loaded and self.scope_combo.currentIndex() == SCOPE_RANGE)
        self.prev_btn.setEnabled(idle and loaded and self._page > 0)
        self.next_btn.setEnabled(idle and loaded and self._doc is not None and self._page < self._doc.page_count - 1)
        self.save_default_btn.setEnabled(self._sig_png is not None)
        self.close_btn.setEnabled(idle and (loaded or self.viewer.has_signature()))
        self.use_default_btn.setEnabled(has_saved_signature())

    # --------------------------------------------------------------- exportar
    def _start(self) -> None:
        rect = self.viewer.signature_rect_norm()
        if self._task is not None or not (self._path and self._sig_png and self._pages and rect):
            return
        src, png, pages = self._path, self._sig_png, list(self._pages)
        dst = unique_path(output.beside(src, f"{Path(src).stem}_firmado.pdf"))
        self._open_dir = str(dst.parent)

        def job(progress):
            insert_signature(src, dst, png, pages, rect, progress)
            return str(dst), len(pages)

        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Firmando…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(job, self)
        task.progress.connect(lambda done, total: (self.progress.setRange(0, total), self.progress.setValue(done)))
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(f"No se pudo firmar: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    def _on_done(self, result) -> None:
        out, n = result
        self._set_status(f"✔ Firmado en {n} página{'s' if n != 1 else ''}: «{Path(out).name}»", "success")
        self.open_btn.setVisible(True)
        self.set_chain_path(out)

    def _task_finished(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.deleteLater()
        self.progress.setVisible(False)
        self._on_scope_changed()

    def _open_folder(self) -> None:
        if self._open_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._open_dir))

    def shutdown(self) -> None:
        if self._task is not None:
            self._task.wait(30000)
        self._close_doc()
