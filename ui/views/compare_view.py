"""Herramienta «Comparar PDFs»: diferencia visual (píxeles) y de texto entre dos documentos."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from PIL import Image

from core.compare import (
    VIEW_DPI,
    PageResult,
    analyze,
    export_report,
    overlay_image,
    render_page_image,
    side_by_side,
    DIFF_COLORS_DARK,
    DIFF_COLORS_LIGHT,
    text_diff,
)
from core.pdf_engine import PdfError, PdfInfo, format_size, info_from_doc, open_pdf, unique_path
from core import output
from ui import icons, palette
from ui.text import plural
from ui.views.base import BaseView
from ui.widgets.drop_zone import DropZone
from ui.widgets.file_card import FileCard
from ui.widgets.image_viewer import ImageViewer
from ui.workers import TaskWorker
from ui.widgets.themed_progress import ThemedProgressBar
from ui.widgets.no_wheel_combo import NoWheelComboBox

MODE_VISUAL, MODE_TEXT = 0, 1
STYLE_OVERLAY, STYLE_SIDE = 0, 1


def to_qimage(img: Image.Image) -> QImage:
    rgb = img.convert("RGB")
    return QImage(rgb.tobytes(), rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888).copy()


class DocSlot(QWidget):
    """Zona de carga de uno de los dos documentos (arrastrar o elegir) con su tarjeta."""

    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        self.title = QLabel(title)
        self.title.setObjectName("panelTitle")
        self.drop_zone = DropZone("Soltá un PDF acá", "o hacé clic para elegirlo", multiple=False)
        self.card = FileCard()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.drop_zone)
        self.stack.addWidget(self.card)
        self.stack.setFixedHeight(88)
        self.drop_zone.setFixedHeight(88)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.title)
        lay.addWidget(self.stack)

    def set_info(self, info: PdfInfo | None) -> None:
        if info is None:
            self.stack.setCurrentIndex(0)
        else:
            self.card.set_file(info.name, f"{info.pages} páginas · {format_size(info.size_bytes)}", "file")
            self.stack.setCurrentIndex(1)


class CompareView(BaseView):
    tool_key = "compare"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Comparar PDFs",
            "Cargá el original y la versión modificada para ver qué cambió, página por página.",
            parent,
        )
        self._docs: list = [None, None]  # pymupdf.Document de A y B
        self._paths: list[str | None] = [None, None]
        self._results: list[PageResult] | None = None
        self._page = 0
        self._gen = 0
        self._scan: TaskWorker | None = None
        self._task: TaskWorker | None = None
        self._open_dir: str | None = None

        # carga dual
        self.slots = [DocSlot("Documento A — Original"), DocSlot("Documento B — Modificado")]
        for i, slot in enumerate(self.slots):
            slot.drop_zone.files_dropped.connect(lambda paths, k=i: self.load_into(k, paths[0]))
            slot.card.closed.connect(lambda k=i: self._close_slot(k))
        slots = QHBoxLayout()
        slots.setSpacing(16)
        for s in self.slots:
            slots.addWidget(s, 1)
        self.root.addLayout(slots)

        # barra de controles
        self.mode_group = QButtonGroup(self)
        modes = QHBoxLayout()
        modes.setSpacing(6)
        for i, text in enumerate(("Diff visual (píxeles)", "Diff de texto")):
            b = QPushButton(text)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setMinimumWidth(150)
            self.mode_group.addButton(b, i)
            modes.addWidget(b)
        self.mode_group.idClicked.connect(self._on_mode)
        self.style_combo = NoWheelComboBox()
        self.style_combo.addItems(["Superpuesto", "Lado a lado"])
        self.style_combo.currentIndexChanged.connect(lambda *_: self._render())
        self.clear_btn = QPushButton("Limpiar todo")
        self.clear_btn.clicked.connect(self.reset)
        self.sim_label = QLabel("")
        self.sim_label.setObjectName("panelTitle")
        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addLayout(modes)
        bar.addWidget(self.style_combo)
        bar.addSpacing(12)
        bar.addWidget(self.sim_label, 1)
        bar.addWidget(self.clear_btn)
        self.root.addLayout(bar)

        self.viewer = ImageViewer()
        self.text_view = QTextBrowser()
        self.text_view.setObjectName("previewText")
        self.text_view.setOpenLinks(False)
        self.content = QStackedWidget()
        self.content.addWidget(self.viewer)
        self.content.addWidget(self.text_view)
        self.root.addWidget(self.content, 1)

        # navegación sincronizada
        self.prev_btn = QPushButton("‹  Anterior")
        self.prev_btn.clicked.connect(lambda: self._go(-1))
        self.next_btn = QPushButton("Siguiente  ›")
        self.next_btn.clicked.connect(lambda: self._go(1))
        self.page_label = QLabel("—")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_label.setMinimumWidth(130)
        self.next_diff_btn = QPushButton("Siguiente diferencia ⇥")
        self.next_diff_btn.setObjectName("ghost")
        self.next_diff_btn.clicked.connect(self._next_diff)
        self.summary = QLabel("")
        self.summary.setObjectName("summary")
        nav = QHBoxLayout()
        nav.setSpacing(8)
        nav.addWidget(self.summary, 1)
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.page_label)
        nav.addWidget(self.next_btn)
        nav.addWidget(self.next_diff_btn)
        self.root.addLayout(nav)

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
        self.run_btn = QPushButton("Exportar reporte de diferencias (.pdf)")
        self.run_btn.setObjectName("primary")
        self.run_btn.setIcon(icons.icon("compare", "#ffffff"))
        self.run_btn.clicked.connect(self._export)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)
        self._render()
        self._refresh()

    # ------------------------------------------------------------- documentos
    def load_path(self, path: str) -> None:
        """Encadenado: el PDF entra en el primer lugar libre (A, luego B; si ambos están ocupados, reemplaza B)."""
        slot = 0 if self._docs[0] is None else 1
        self.load_into(slot, path)

    def load_into(self, k: int, path: str) -> None:
        if self._task is not None:
            return
        try:
            doc = open_pdf(path)
        except PdfError as exc:
            self._set_status(str(exc), "error")
            return
        if self._docs[k] is not None:
            self._docs[k].close()
        self._docs[k], self._paths[k] = doc, path
        self.slots[k].set_info(info_from_doc(doc, path))
        self._set_status("")
        self._after_docs_changed()

    def _close_slot(self, k: int) -> None:
        if self._task is not None:
            return
        if self._docs[k] is not None:
            self._docs[k].close()
        self._docs[k], self._paths[k] = None, None
        self.slots[k].set_info(None)
        self._after_docs_changed()

    def _after_docs_changed(self) -> None:
        self._gen += 1
        self._results = None
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._page = min(self._page, max(0, self._page_count() - 1))
        self._render()
        if self._docs[0] is not None and self._docs[1] is not None:
            self._start_scan()
        else:
            self.summary.setText("")
        self._refresh()

    def _page_count(self) -> int:
        return max((d.page_count for d in self._docs if d is not None), default=0)

    def reset(self) -> None:
        if self._task is not None:
            return
        self._gen += 1  # descarta un análisis en curso
        for k in (0, 1):
            if self._docs[k] is not None:
                self._docs[k].close()
            self._docs[k], self._paths[k] = None, None
            self.slots[k].set_info(None)
        self._results, self._page = None, 0
        self.mode_group.button(MODE_VISUAL).setChecked(True)
        self.content.setCurrentIndex(MODE_VISUAL)
        self.style_combo.setCurrentIndex(STYLE_OVERLAY)
        self.summary.setText("")
        self._set_status("")
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self.progress.setVisible(False)
        self._render()
        self._refresh()

    # ----------------------------------------------------------------- análisis
    def _start_scan(self) -> None:
        a, b, gen = self._paths[0], self._paths[1], self._gen
        self.summary.setText("Analizando diferencias…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(lambda cb: analyze(a, b, cb), self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)) if gen == self._gen else None)
        task.succeeded.connect(lambda r: self._on_scanned(gen, r))
        task.failed.connect(lambda m: self._on_scan_failed(gen, m))
        task.finished.connect(self._scan_finished)
        self._scan = task
        self._refresh()
        task.start()

    def _on_scanned(self, gen: int, results: list[PageResult]) -> None:
        if gen != self._gen:
            return
        self._results = results
        changed = [r.page for r in results if r.changed]
        if not changed:
            self.summary.setText("Los dos documentos son idénticos.")
        else:
            shown = ", ".join(str(p) for p in changed[:12]) + ("…" if len(changed) > 12 else "")
            self.summary.setText(f"{plural(len(changed), 'página con diferencias', 'páginas con diferencias')} "
                                 f"de {len(results)}: {shown}")
        self._render()

    def _on_scan_failed(self, gen: int, message: str) -> None:
        if gen == self._gen:
            self.summary.setText("")
            self._set_status(f"No se pudo comparar: {message}", "error")

    def _scan_finished(self) -> None:
        task, self._scan = self._scan, None
        if task is not None:
            task.deleteLater()
        self.progress.setVisible(False)
        self._refresh()

    # --------------------------------------------------------------- navegación
    def _go(self, delta: int) -> None:
        n = self._page_count()
        if n:
            self._page = max(0, min(n - 1, self._page + delta))
            self._render()
            self._refresh()

    def _next_diff(self) -> None:
        if not self._results:
            return
        n = len(self._results)
        for step in range(1, n + 1):
            i = (self._page + step) % n
            if self._results[i].changed:
                self._page = i
                self._render()
                self._refresh()
                return

    def _on_mode(self, mode: int) -> None:
        self.content.setCurrentIndex(mode)
        self._render()
        self._refresh()

    # ------------------------------------------------------------------ vista
    def _render(self) -> None:
        mode = self.mode_group.checkedId()
        self.style_combo.setVisible(mode == MODE_VISUAL)
        a, b = self._docs
        n = self._page_count()
        if n == 0:
            self.viewer.set_image(None, "Cargá el documento A (original) y el B (modificado).")
            self.text_view.setHtml("")
            self.page_label.setText("—")
            self.sim_label.setText("")
            return
        self.page_label.setText(f"Página {self._page + 1} de {n}")
        i = self._page
        has_a, has_b = a is not None and i < a.page_count, b is not None and i < b.page_count
        if a is None or b is None:
            only = a if a is not None else b
            img = render_page_image(only, i, VIEW_DPI) if only is not None and i < only.page_count else None
            self.viewer.set_image(to_qimage(img) if img else None, "")
            self.sim_label.setText("Cargá el otro documento para comparar.")
            self.text_view.setHtml("")
            return
        if mode == MODE_VISUAL:
            ia, ib = render_page_image(a, i, VIEW_DPI), render_page_image(b, i, VIEW_DPI)
            if ia is None and ib is None:
                self.viewer.set_image(None, "Esta página no existe en ninguno de los dos documentos.")
                return
            img, sim = (overlay_image(ia, ib) if self.style_combo.currentIndex() == STYLE_OVERLAY
                        else side_by_side(ia, ib))
            self.viewer.set_image(to_qimage(img))
            note = "" if (has_a and has_b) else f"  ·  solo existe en {'A' if has_a else 'B'}"
            self.sim_label.setText(f"Similitud de la página: {sim * 100:.1f} %{note}".replace(".", ","))
        else:
            th = palette.current()
            td = text_diff(a, b, i, DIFF_COLORS_DARK if th.is_dark else DIFF_COLORS_LIGHT)
            css = f"font-family:'Segoe UI'; font-size:11pt; color:{th.TEXT_PRIMARY}; line-height:150%;"
            self.text_view.setHtml(
                f"<div style=\"{css}\">{td.html}</div>"
                f"<p style='color:{th.TEXT_MUTED};'><small>Rojo tachado = eliminado de A · verde = agregado en B</small></p>")
            self.sim_label.setText(f"+{td.added} / −{td.removed} palabras en esta página")

    def on_theme_changed(self, theme) -> None:
        self._render()

    # ------------------------------------------------------------------ estado
    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _refresh(self, *_args) -> None:
        idle = self._task is None
        both = self._docs[0] is not None and self._docs[1] is not None
        n = self._page_count()
        self.prev_btn.setEnabled(n > 0 and self._page > 0)
        self.next_btn.setEnabled(n > 0 and self._page < n - 1)
        self.next_diff_btn.setEnabled(bool(self._results) and any(r.changed for r in self._results))
        self.run_btn.setEnabled(idle and both and self._results is not None)
        self.clear_btn.setEnabled(idle and (self._docs[0] is not None or self._docs[1] is not None))
        for s in self.slots:
            s.drop_zone.setEnabled(idle)
            s.card.close_btn.setEnabled(idle)

    # ------------------------------------------------------------------ reporte
    def _export(self) -> None:
        if self._task is not None or self._results is None or not all(self._paths):
            return
        a, b, results = self._paths[0], self._paths[1], list(self._results)
        dst = unique_path(output.beside(a, f"{Path(a).stem}_vs_{Path(b).stem}_diferencias.pdf"))
        self._open_dir = str(dst.parent)
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Generando reporte…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)

        def job(progress):
            return str(dst), export_report(a, b, dst, results, progress)

        task = TaskWorker(job, self)
        task.progress.connect(lambda d, t: (self.progress.setRange(0, t), self.progress.setValue(d)))
        task.succeeded.connect(self._on_exported)
        task.failed.connect(lambda m: self._set_status(f"No se pudo generar el reporte: {m}", "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._refresh()
        task.start()

    def _on_exported(self, result) -> None:
        out, changed = result
        self._set_status(f"✔ Reporte guardado: «{Path(out).name}» ({plural(changed, 'página modificada', 'páginas modificadas')})",
                         "success")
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
        for w in (self._scan, self._task):
            if w is not None:
                w.wait(30000)
        for d in self._docs:
            if d is not None:
                d.close()
