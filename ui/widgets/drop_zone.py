"""Área de arrastrar y soltar archivos PDF."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QLabel, QVBoxLayout

from ui import icons, palette


IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def pdf_paths_from_mime(mime: QMimeData, extensions: tuple[str, ...] = (".pdf",)) -> list[str]:
    """Rutas locales con alguna de `extensions` contenidas en un drop (ignora todo lo demás)."""
    if not mime.hasUrls():
        return []
    paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
    return [p for p in paths if p.lower().endswith(extensions) and Path(p).is_file()]


class DropZone(QFrame):
    files_dropped = Signal(list)  # list[str]

    def __init__(self, title: str, hint: str, multiple: bool = True, parent=None,
                 extensions: tuple[str, ...] = (".pdf",), filter_text: str = "Archivos PDF (*.pdf)") -> None:
        super().__init__(parent)
        self._multiple = multiple
        self._extensions = extensions
        self._filter = filter_text
        self.setObjectName("dropZone")
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(80)  # menos que los contenedores de alto fijo (88-96 px) de las vistas: si no, el borde inferior quedaba recortado
        self.setProperty("active", False)

        glyph = QLabel()
        icons.bind_label(glyph, "upload", "accent", 36)
        glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)

        title_label = QLabel(title)
        title_label.setObjectName("dropTitle")
        hint_label = QLabel(hint)
        hint_label.setObjectName("dropHint")
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addStretch()
        texts.addWidget(title_label)
        texts.addWidget(hint_label)
        texts.addStretch()

        row = QHBoxLayout(self)
        row.setContentsMargins(24, 12, 24, 12)
        row.setSpacing(16)
        row.addStretch()
        row.addWidget(glyph)
        row.addLayout(texts)
        row.addStretch()

    def enterEvent(self, event) -> None:
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)  # fondo y esquinas redondeadas (QSS)
        highlighted = self.underMouse() or bool(self.property("active"))
        color = palette.color("ACCENT" if highlighted else "BORDER")
        if not self.isEnabled():
            color = palette.color("BORDER_SOFT")
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(color, 2, Qt.PenStyle.CustomDashLine)
        pen.setDashPattern([4, 3])
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        # adjusted(1, 1, -2, -2): QRect cuenta el último píxel como parte del rectángulo, así que se resta 1 más a derecha y abajo
        # y los 4 lados del trazo de 2 px quedan completos en cualquier alto
        p.drawRoundedRect(QRectF(self.rect().adjusted(1, 1, -2, -2)), 12, 12)

    def _set_active(self, active: bool) -> None:
        self.setProperty("active", active)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.browse()

    def browse(self) -> None:
        if self._multiple:
            files, _ = QFileDialog.getOpenFileNames(self, "Seleccionar archivos", "", self._filter)
        else:
            f, _ = QFileDialog.getOpenFileName(self, "Seleccionar archivo", "", self._filter)
            files = [f] if f else []
        if files:
            self.files_dropped.emit(files)

    def dragEnterEvent(self, event) -> None:
        if pdf_paths_from_mime(event.mimeData(), self._extensions):
            event.acceptProposedAction()
            self._set_active(True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._set_active(False)

    def dropEvent(self, event) -> None:
        self._set_active(False)
        paths = pdf_paths_from_mime(event.mimeData(), self._extensions)
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths if self._multiple else paths[:1])
