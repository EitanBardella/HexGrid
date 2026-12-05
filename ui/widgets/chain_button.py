"""Botón «Seguir editando ▾»: envía el resultado a otra herramienta."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QMenu, QPushButton

from ui import icons
from ui.tools import NOT_CHAIN_TARGETS, SECTIONS


class ChainButton(QPushButton):
    chosen = Signal(str)  # clave de la herramienta destino

    def __init__(self, own_key: str, parent=None) -> None:
        super().__init__("Seguir editando ▾", parent)
        self.setObjectName("ghost")
        menu = QMenu(self)
        first = True
        for _title, tools in SECTIONS:
            entries = [t for t in tools if t[0] != own_key and t[0] not in NOT_CHAIN_TARGETS]
            if not entries:
                continue
            if not first:
                menu.addSeparator()
            first = False
            for key, label, icon_name in entries:
                action = menu.addAction(icons.icon(icon_name, "#e2e8f0"), label)
                action.triggered.connect(lambda _=False, k=key: self.chosen.emit(k))
        self.setMenu(menu)
