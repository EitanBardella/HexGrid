"""Manual de usuario y ayuda: introducción y una ficha con diagrama por cada herramienta."""
from __future__ import annotations

import html

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ui import icons, manual_content
from ui.tools import SECTIONS
from ui.views.base import BaseView
from ui.widgets.first_run_dialog import ShortcutButton
from ui.widgets.manual_diagram import ManualDiagram
from ui.widgets.output_folder_picker import OutputFolderPicker

KEY_ROLE = Qt.ItemDataRole.UserRole
INTRO_KEY = "_intro"
LEGAL_KEY = "_legal"


def _label(text: str, name: str, wrap: bool = True) -> QLabel:
    if name in ("manualBody", "manualLead"):  # interlineado cómodo para lectura prolongada
        lbl = QLabel(f'<div style="line-height: 145%;">{html.escape(text)}</div>')
        lbl.setTextFormat(Qt.TextFormat.RichText)
    else:
        lbl = QLabel(text)
    lbl.setObjectName(name)
    lbl.setWordWrap(wrap)
    lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lbl


class ManualView(BaseView):
    tool_key = "_manual"
    open_tool_requested = Signal(str)  # clave de la herramienta que el usuario quiere abrir

    def __init__(self, parent=None) -> None:
        super().__init__("Ayuda / Manual", "Cómo usar HexGrid, herramienta por herramienta.", parent)
        self._labels = {key: label for _, tools in SECTIONS for key, label, _ in tools}
        self._cache: dict[str, QWidget] = {}

        body = QHBoxLayout()
        body.setSpacing(16)
        self.toc = QListWidget()
        self.toc.setObjectName("manualToc")
        self.toc.setFixedWidth(196)
        self._fill_toc()
        self._fit_toc_width()
        self.toc.currentItemChanged.connect(self._on_toc_changed)
        body.addWidget(self.toc)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("manualScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)  # el diagrama no se achica: si falta ancho, se desplaza
        body.addWidget(self.scroll, 1)
        self.root.addLayout(body, 1)
        self.show_section(INTRO_KEY)

    # ---------------------------------------------------------------- índice
    def _fill_toc(self) -> None:
        intro = QListWidgetItem("Cómo funciona HexGrid")
        intro.setData(KEY_ROLE, INTRO_KEY)
        self.toc.addItem(intro)
        for title, tools in SECTIONS:
            head = QListWidgetItem(title.upper())
            head.setFlags(Qt.ItemFlag.NoItemFlags)
            f = head.font()
            f.setPointSizeF(8)
            f.setBold(True)
            head.setFont(f)
            self.toc.addItem(head)
            for key, label, _icon in tools:
                item = QListWidgetItem("   " + label)
                item.setData(KEY_ROLE, key)
                self.toc.addItem(item)
        head = QListWidgetItem("LEGAL")  # al final de todo del índice
        head.setFlags(Qt.ItemFlag.NoItemFlags)
        f = head.font()
        f.setPointSizeF(8)
        f.setBold(True)
        head.setFont(f)
        self.toc.addItem(head)
        legal = QListWidgetItem("   Licencia, Términos y Privacidad")
        legal.setData(KEY_ROLE, LEGAL_KEY)
        self.toc.addItem(legal)

    def _on_toc_changed(self, current: QListWidgetItem | None, _prev) -> None:
        if current is not None and current.data(KEY_ROLE):
            self._show(current.data(KEY_ROLE))

    def show_section(self, key: str | None = None) -> None:
        key = key or INTRO_KEY
        for i in range(self.toc.count()):
            if self.toc.item(i).data(KEY_ROLE) == key:
                self.toc.setCurrentRow(i)
                return
        self.toc.setCurrentRow(0)

    def current_key(self) -> str:
        item = self.toc.currentItem()
        return item.data(KEY_ROLE) if item else INTRO_KEY

    # ----------------------------------------------------------------- fichas
    def _show(self, key: str) -> None:
        page = self._cache.get(key)
        if page is None:
            page = self._build_page(key)
            self._cache[key] = page
        old = self.scroll.takeWidget()  # no se destruye: queda en la caché
        if old is not None:
            old.setParent(None)
        self.scroll.setWidget(page)
        self.scroll.verticalScrollBar().setValue(0)

    def _build_legal_page(self) -> QWidget:
        data = manual_content.LEGAL
        page = QWidget()
        page.setObjectName("manualHolder")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 0, 12, 24)
        lay.setSpacing(12)
        lay.addWidget(_label(data["title"], "manualTitle"))
        lay.addWidget(_label(data["lead"], "manualLead"))
        for sec_title, paragraphs in data["sections"]:
            lay.addWidget(_label(sec_title, "manualH2"))
            for para in paragraphs:
                lay.addWidget(_label(para, "manualBody"))
        lay.addStretch(1)
        return page

    def _build_page(self, key: str) -> QWidget:
        if key == LEGAL_KEY:
            return self._build_legal_page()
        if key == INTRO_KEY:
            data = manual_content.INTRO
            title, lead, open_key = data["title"], data["lead"], None
        else:
            data = manual_content.TOOL_DOCS[key]
            title, lead, open_key = self._labels[key], data["lead"], key

        page = QWidget()
        page.setObjectName("manualHolder")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 0, 12, 24)
        lay.setSpacing(12)
        lay.addWidget(_label(title, "manualTitle"))
        lay.addWidget(_label(lead, "manualLead"))

        frame = QFrame()
        frame.setObjectName("diagramFrame")
        fl = QVBoxLayout(frame)
        fl.setContentsMargins(8, 8, 8, 8)
        fl.addWidget(ManualDiagram(data["scene"]()))
        lay.addWidget(frame)

        lay.addWidget(_label("Paso a paso" if open_key else "Primeros pasos", "manualH2"))
        for n, step in enumerate(data["steps"], start=1):
            row = QHBoxLayout()
            row.setSpacing(12)
            badge = QLabel(str(n))
            badge.setObjectName("stepBadge")
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(_label(step, "manualBody"), 1)
            lay.addLayout(row)

        lay.addWidget(_label("Consejos", "manualH2"))
        for tip in data["tips"]:
            lay.addWidget(_label("•  " + tip, "manualBody"))

        lay.addWidget(_label("Atajos de teclado", "manualH2"))
        for keys, desc in data["shortcuts"]:
            row = QHBoxLayout()
            row.setSpacing(12)
            kbd = QLabel(keys)
            kbd.setObjectName("kbd")
            row.addWidget(kbd, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(_label(desc, "manualBody"), 1)
            lay.addLayout(row)

        for sec_title, paragraphs in data.get("sections", []):  # apartados extra de la ficha
            lay.addWidget(_label(sec_title, "manualH2"))
            for para in paragraphs:
                lay.addWidget(_label(para, "manualBody"))

        if key == INTRO_KEY:  # por si se mueve la carpeta del programa y hay que regenerar el acceso directo
            lay.addWidget(_label("Acceso directo", "manualH2"))
            lay.addWidget(_label("Si movés la carpeta de HexGrid a otro lugar, podés volver a crear el acceso directo del Escritorio.",
                                 "manualBody"))
            note = QLabel("")
            note.setObjectName("status")
            note.setWordWrap(True)
            btn_row = QHBoxLayout()
            btn_row.addWidget(ShortcutButton(disable_after=False, status_label=note))
            btn_row.addStretch(1)
            lay.addLayout(btn_row)
            lay.addWidget(note)
            lay.addSpacing(8)
            lay.addWidget(OutputFolderPicker())  # misma preferencia que en la bienvenida: se puede cambiar cuando se quiera

        if open_key:
            btn = QPushButton(f"Abrir {title}")
            btn.setObjectName("primary")
            btn.setIcon(icons.icon("help", "on_accent"))
            btn.clicked.connect(lambda _=False, k=open_key: self.open_tool_requested.emit(k))
            row = QHBoxLayout()
            row.addWidget(btn)
            row.addStretch(1)
            lay.addSpacing(6)
            lay.addLayout(row)
        lay.addStretch(1)
        return page

    def _fit_toc_width(self) -> None:
        """Ajusta el índice a la letra actual: los encabezados de categoría toman un alto calculado con su fuente real
        (si no, con «Texto extra grande» se pisaban con el ítem anterior) y el índice se ensancha lo justo."""
        base = self.toc.font()
        for i in range(self.toc.count()):
            item = self.toc.item(i)
            if item.data(KEY_ROLE):
                continue  # ítems normales: los dimensiona el QSS
            f = QFont(base)
            f.setPointSizeF(max(8.0, base.pointSizeF() * 0.78))
            f.setBold(True)
            item.setFont(f)
            item.setSizeHint(QSize(10, QFontMetrics(f).height() + 26))  # padding vertical holgado
        self.toc.setFixedWidth(max(196, self.toc.sizeHintForColumn(0) + 34))

    def on_theme_changed(self, theme) -> None:
        self._fit_toc_width()

    # BaseView
    def load_path(self, path: str) -> None:
        pass

    def reset(self) -> None:
        self.show_section(INTRO_KEY)
