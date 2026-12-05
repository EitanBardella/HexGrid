"""Asistente de bienvenida (primer inicio): recorrido rápido con diagramas y accesos al manual."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ui import manual_content
from ui.widgets.manual_diagram import ManualDiagram


class WelcomeDialog(QDialog):
    finished_with = Signal(str)  # «start» o «manual» (también «start» si se cierra con la X)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Recorrido rápido de HexGrid")
        self.setModal(True)
        self.resize(820, 640)
        self._action = "start"
        self._steps = manual_content.welcome_scenes()

        title = QLabel("Recorrido rápido")
        title.setObjectName("manualTitle")
        sub = QLabel("Un recorrido de un minuto. Todo se procesa en tu equipo.")
        sub.setObjectName("manualLead")
        head = QVBoxLayout()
        head.setSpacing(2)
        head.addWidget(title)
        head.addWidget(sub)

        self.stack = QStackedWidget()
        for step_title, step_text, scene in self._steps:
            page = QWidget()
            pl = QVBoxLayout(page)
            pl.setContentsMargins(0, 0, 0, 0)
            pl.setSpacing(10)
            frame = QFrame()
            frame.setObjectName("diagramFrame")
            fl = QVBoxLayout(frame)
            fl.setContentsMargins(8, 8, 8, 8)
            fl.addWidget(ManualDiagram(scene))
            h = QLabel(step_title)
            h.setObjectName("manualH2")
            body = QLabel(step_text)
            body.setObjectName("manualBody")
            body.setWordWrap(True)
            pl.addWidget(frame)
            pl.addWidget(h)
            pl.addWidget(body)
            pl.addStretch(1)
            self.stack.addWidget(page)

        self.dots = QHBoxLayout()
        self.dots.addStretch(1)
        self._dot_labels = []
        for _ in self._steps:
            d = QLabel("●")
            self._dot_labels.append(d)
            self.dots.addWidget(d)
        self.dots.addStretch(1)
        self.prev_btn = QPushButton("‹  Anterior")
        self.prev_btn.clicked.connect(lambda: self._go(-1))
        self.next_btn = QPushButton("Siguiente  ›")
        self.next_btn.clicked.connect(lambda: self._go(1))
        nav = QHBoxLayout()
        nav.addWidget(self.prev_btn)
        nav.addLayout(self.dots, 1)
        nav.addWidget(self.next_btn)

        self.manual_btn = QPushButton("Ir al Manual Completo")
        self.manual_btn.clicked.connect(lambda: self._finish("manual"))
        self.start_btn = QPushButton("Empezar a usar")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(lambda: self._finish("start"))
        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(self.manual_btn)
        foot.addWidget(self.start_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 22)
        lay.setSpacing(14)
        lay.addLayout(head)
        lay.addWidget(self.stack, 1)
        lay.addLayout(nav)
        lay.addLayout(foot)
        self._go(0)

    def _go(self, delta: int) -> None:
        i = max(0, min(self.stack.count() - 1, self.stack.currentIndex() + delta))
        self.stack.setCurrentIndex(i)
        self.prev_btn.setEnabled(i > 0)
        self.next_btn.setEnabled(i < self.stack.count() - 1)
        for k, d in enumerate(self._dot_labels):
            d.setObjectName("dotActive" if k == i else "dot")
            d.style().unpolish(d)
            d.style().polish(d)

    def _finish(self, action: str) -> None:
        self._action = action
        self.accept()

    def done(self, result: int) -> None:  # accept / reject / cerrar con la X: siempre cuenta como «ya lo vi»
        super().done(result)
        self.finished_with.emit(self._action)
