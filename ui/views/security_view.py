"""Herramienta «Proteger»: cifrar con contraseña (AES-256) o quitar la contraseña."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.pdf_engine import PdfError, format_size, unique_path
from core import output
from core.security import inspect, protect_pdf, unlock_pdf
from ui import icons
from ui.views.base import BaseView
from ui.widgets.elided_label import ElidedLabel
from ui.widgets.drop_zone import DropZone
from ui.workers import TaskWorker
from ui.widgets.themed_progress import ThemedProgressBar

MODE_PROTECT, MODE_UNLOCK = 0, 1


def password_field(placeholder: str) -> QLineEdit:
    """Campo de contraseña con botón de mostrar/ocultar dentro del campo."""
    edit = QLineEdit()
    edit.setPlaceholderText(placeholder)
    edit.setEchoMode(QLineEdit.EchoMode.Password)
    action = edit.addAction(icons.icon("eye", "#94a3b8"), QLineEdit.ActionPosition.TrailingPosition)
    action.setCheckable(True)
    action.setToolTip("Mostrar / ocultar")

    def toggle(show: bool) -> None:
        edit.setEchoMode(QLineEdit.EchoMode.Normal if show else QLineEdit.EchoMode.Password)
        action.setIcon(icons.icon("eye-off" if show else "eye", "#94a3b8"))

    action.toggled.connect(toggle)
    return edit


class SecurityView(BaseView):
    tool_key = "security"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Proteger / Desbloquear",
            "Cifrá un PDF con contraseña (AES-256) o generá una copia sin contraseña.",
            parent,
        )
        self._info = None
        self._task: TaskWorker | None = None
        self._open_dir: str | None = None
        self._last_mode = MODE_PROTECT

        self.drop_zone = DropZone("Soltá un PDF acá", "o hacé clic para elegirlo", multiple=False)
        self.drop_zone.files_dropped.connect(lambda paths: self.load_file(paths[0]))

        # tarjeta de archivo cargado
        self.file_icon = QLabel()
        self.file_name = ElidedLabel("")  # un nombre largo no ensancha la vista
        self.file_name.setObjectName("panelTitle")
        self.file_meta = ElidedLabel("")
        self.file_meta.setObjectName("summary")
        self.close_btn = self.close_file_button()
        self.close_btn.clicked.connect(self.reset)
        card = QFrame()
        card.setObjectName("panel")
        row = QHBoxLayout(card)
        row.setContentsMargins(20, 16, 20, 16)
        row.setSpacing(16)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(self.file_name)
        texts.addWidget(self.file_meta)
        row.addWidget(self.file_icon)
        row.addLayout(texts, 1)
        row.addWidget(self.close_btn)

        self.top_stack = QStackedWidget()
        self.top_stack.addWidget(self.drop_zone)
        self.top_stack.addWidget(card)
        self.top_stack.setFixedHeight(110)
        self.root.addWidget(self.top_stack)

        # modo
        self.protect_tab = QPushButton("Proteger con contraseña")
        self.unlock_tab = QPushButton("Quitar contraseña")
        tabs = QHBoxLayout()
        tabs.setSpacing(6)
        self.mode_group = QButtonGroup(self)
        for i, b in enumerate((self.protect_tab, self.unlock_tab)):
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setChecked(i == 0)
            self.mode_group.addButton(b, i)
            tabs.addWidget(b, 1)
        tabs.addStretch(2)
        self.mode_group.idClicked.connect(self._on_mode)
        self.root.addLayout(tabs)

        self.mode_stack = QStackedWidget()
        self.mode_stack.addWidget(self._build_protect_form())
        self.mode_stack.addWidget(self._build_unlock_form())
        self.root.addWidget(self.mode_stack)
        self.root.addStretch(1)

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
        self.run_btn = QPushButton("Proteger y guardar")
        self.run_btn.setObjectName("primary")
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)
        self._on_mode(MODE_PROTECT)

    # ---------- formularios ----------
    def _form(self, *widgets: QWidget) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(8)
        for x in widgets:
            lay.addWidget(x)
        w.setMaximumWidth(460)
        return w

    def _build_protect_form(self) -> QWidget:
        self.pw1 = password_field("Contraseña")
        self.pw2 = password_field("Confirmar contraseña")
        self.pw_hint = QLabel("")
        self.pw_hint.setObjectName("summary")
        self.pw1.textChanged.connect(self._validate)
        self.pw2.textChanged.connect(self._validate)
        return self._form(QLabel("Contraseña para abrir el archivo"), self.pw1, self.pw2, self.pw_hint)

    def _build_unlock_form(self) -> QWidget:
        self.pw_current = password_field("Contraseña actual")
        self.pw_current.textChanged.connect(self._validate)
        self.unlock_hint = QLabel("Se verifica la contraseña antes de guardar; el original no se modifica.")
        self.unlock_hint.setObjectName("summary")
        self.unlock_hint.setWordWrap(True)
        return self._form(QLabel("Contraseña actual del archivo"), self.pw_current, self.unlock_hint)

    # ---------- archivo ----------
    def load_path(self, path: str) -> None:
        self.load_file(path)

    def load_file(self, path: str) -> None:
        if self._task is not None:
            return
        try:
            info = inspect(path)
        except PdfError as exc:
            self._set_status(str(exc), "error")
            return
        self.reset()
        self._info = info
        self.file_name.setText(info.name)
        pages = f"{info.pages} páginas" if info.pages else "páginas ocultas hasta ingresar la contraseña"
        self.file_meta.setText(f"{pages} · {format_size(info.size_bytes)} · "
                               + ("protegido con contraseña" if info.encrypted else "sin contraseña"))
        icons.bind_label(self.file_icon, "lock" if info.encrypted else "unlock", "accent" if info.encrypted else "muted", 40)
        self.top_stack.setCurrentIndex(1)
        # modo sugerido según el estado del archivo
        target = MODE_UNLOCK if info.encrypted else MODE_PROTECT
        self.mode_group.button(target).setChecked(True)
        self._on_mode(target)

    def reset(self) -> None:
        if self._task is not None:
            return
        self._info = None
        self.top_stack.setCurrentIndex(0)
        for f in (self.pw1, self.pw2, self.pw_current):
            f.clear()
            f.setEchoMode(QLineEdit.EchoMode.Password)
        self.mode_group.button(MODE_PROTECT).setChecked(True)
        self._set_status("")
        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self.progress.setVisible(False)
        self._on_mode(MODE_PROTECT)

    # ---------- estado ----------
    def _mode(self) -> int:
        return self.mode_group.checkedId()

    def _on_mode(self, mode: int) -> None:
        self.mode_stack.setCurrentIndex(mode)
        self.run_btn.setText("Proteger y guardar" if mode == MODE_PROTECT else "Quitar contraseña y guardar")
        self.run_btn.setIcon(icons.icon("lock" if mode == MODE_PROTECT else "unlock", "#ffffff"))
        self._validate()

    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _problem(self) -> str:
        """Motivo por el que no se puede ejecutar (vacío si todo está bien)."""
        info, mode = self._info, self._mode()
        if info is None:
            return ""
        if mode == MODE_PROTECT:
            if info.encrypted:
                return "Este archivo ya tiene contraseña: usá «Quitar contraseña»."
            if not self.pw1.text():
                return ""
            if self.pw2.text() != self.pw1.text():
                return "Las contraseñas no coinciden."
            return ""
        if not info.encrypted:
            return "Este archivo no tiene contraseña."
        return ""

    def _validate(self, *_args) -> None:
        idle, loaded, mode = self._task is None, self._info is not None, self._mode()
        problem = self._problem()
        if mode == MODE_PROTECT:
            self.pw_hint.setText(problem)
            ok = bool(self.pw1.text()) and self.pw1.text() == self.pw2.text() and not problem
        else:
            self.unlock_hint.setText(problem or "Se verifica la contraseña antes de guardar; el original no se modifica.")
            ok = bool(self.pw_current.text()) and not problem
        self.run_btn.setEnabled(idle and loaded and ok)
        self.close_btn.setEnabled(idle)
        self.drop_zone.setEnabled(idle)
        for b in self.mode_group.buttons():
            b.setEnabled(idle)

    # ---------- exportación ----------
    def _start(self) -> None:
        info, mode = self._info, self._mode()
        if info is None or self._task is not None:
            return
        src = info.path
        suffix = "_protegido" if mode == MODE_PROTECT else "_desbloqueado"
        dst = unique_path(output.beside(src, f"{Path(src).stem}{suffix}.pdf"))
        self._open_dir = str(dst.parent)
        password = self.pw1.text() if mode == MODE_PROTECT else self.pw_current.text()
        self._last_mode = mode

        def job(progress):
            if mode == MODE_PROTECT:
                protect_pdf(src, dst, password)
            else:
                unlock_pdf(src, dst, password)
            progress(1, 1)
            return str(dst)

        self.open_btn.setVisible(False)
        self.set_chain_path(None)
        self._set_status("Procesando…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        task = TaskWorker(job, self)
        task.succeeded.connect(self._on_done)
        task.failed.connect(lambda m: self._set_status(m, "error"))
        task.finished.connect(self._task_finished)
        self._task = task
        self._validate()
        task.start()

    def _on_done(self, out: str) -> None:
        self._set_status(f"✔ Listo: «{Path(out).name}»", "success")
        self.open_btn.setVisible(True)
        if self._last_mode == MODE_UNLOCK:  # un PDF cifrado no se puede encadenar a otras herramientas
            self.set_chain_path(out)

    def _task_finished(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.deleteLater()
        self.progress.setVisible(False)
        self._validate()

    def _open_folder(self) -> None:
        if self._open_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._open_dir))

    def shutdown(self) -> None:
        if self._task is not None:
            self._task.wait(15000)
