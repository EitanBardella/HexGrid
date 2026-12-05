"""Gestor de temas: aplica la plantilla QSS con la paleta elegida, en vivo, y recuerda la elección."""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QWidget

from core import themes
from core.paths import resource_path
from ui import icons, palette

BASE_QSS = resource_path("assets/styles/base.qss")

# SVG pequeños para flechas y tilde del QSS (QSS sólo acepta imágenes de archivo): se generan por tema
_SVGS = {
    "chevron-down.svg": ("TEXT_MUTED", '<path d="m6 9 6 6 6-6"/>'),
    "chevron-up.svg": ("TEXT_MUTED", '<path d="m18 15-6-6-6 6"/>'),
    "chevron-down-sidebar.svg": ("SIDEBAR_TEXT", '<path d="m6 9 6 6 6-6"/>'),
    "check.svg": ("ACCENT_TEXT", '<path d="M20 6 9 17l-5-5"/>'),
}
_SVG_TEMPLATE = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
                 'stroke-width="3" stroke-linecap="round" stroke-linejoin="round">{body}</svg>\n')


def _write_icon_files(theme: themes.Theme) -> Path:
    slug = theme.name.lower().replace(" ", "-")
    folder = themes.config_dir() / "cache" / slug
    folder.mkdir(parents=True, exist_ok=True)
    for filename, (token, body) in _SVGS.items():
        svg = _SVG_TEMPLATE.format(color=theme.tokens[token], body=body)
        target = folder / filename
        if not target.exists() or target.read_text(encoding="utf-8") != svg:
            target.write_text(svg, encoding="utf-8")
    return folder


_FONT_SIZE_RE = re.compile(r"font-size:\s*([\d.]+)pt")


class ThemeManager(QObject):
    changed = Signal(object)  # themes.Theme (también cuando cambia sólo la apariencia)

    def __init__(self, app: QApplication, parent=None) -> None:
        super().__init__(parent)
        self._app = app
        self._template = BASE_QSS.read_text(encoding="utf-8")
        cfg = themes.load_config()
        self.xl_text: bool = cfg["xl_text"]
        self._base_name: str = cfg["theme"]

    @property
    def scale(self) -> float:
        return themes.SCALE_XL if self.xl_text else themes.SCALE_NORMAL

    def set_appearance(self, xl_text: bool | None = None) -> None:
        """Cambia «Texto extra grande», lo aplica y lo recuerda."""
        if xl_text is not None:
            self.xl_text = bool(xl_text)
        self.apply(self._base_name, persist=False)
        try:
            themes.save_config(xl_text=self.xl_text)
        except OSError:
            pass

    def _render(self, theme: themes.Theme, icon_dir: str) -> str:
        qss = themes.render_qss(self._template, theme, ICONS_THEMED=icon_dir,
                                FONT_FAMILY=themes.FONT_FAMILY)
        f = self.scale  # escala todos los tamaños de letra del QSS
        qss = _FONT_SIZE_RE.sub(lambda m: f"font-size: {float(m.group(1)) * f:.1f}pt", qss)
        return qss

    @property
    def current(self) -> themes.Theme:
        return palette.current()

    def apply(self, name: str, persist: bool = True) -> themes.Theme:
        base = themes.get_theme(name)
        self._base_name = base.name
        theme = base
        try:
            icon_dir = _write_icon_files(theme).as_posix()
        except OSError:  # carpeta de datos no escribible: se usa la carpeta de íconos estáticos
            icon_dir = icons.ICONS_DIR.as_posix()
        palette.set_current(theme)
        self._app.setFont(QFont("Bahnschrift", max(1, round(10 * self.scale))))
        self._app.setStyleSheet(self._render(theme, icon_dir))
        icons.refresh_bound()
        for w in self._app.allWidgets():  # repinta lo que se dibuja a mano (miniaturas, visores, zonas de arrastre…)
            if isinstance(w, QWidget):
                hook = getattr(w, "refresh_theme", None)  # barras de progreso, ornamento…
                if callable(hook):
                    hook()
                w.update()
        if persist:
            try:
                themes.save_config(theme=base.name)
            except OSError:
                pass
        self.changed.emit(theme)
        return theme
