"""Paletas de color, persistencia de la configuración y render de la plantilla QSS (sin dependencias de Qt)."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

DEFAULT_THEME = "Arctic Navy"
APP_DIR_NAME = "HexGrid"
LEGACY_DIR_NAME = "PDF-Toolkit"  # nombre anterior de la app: su carpeta se migra sola

# Apariencia: una sola fuente (Bahnschrift, con respaldo limpio a Segoe UI) y dos escalas de texto
FONT_FAMILY = 'Bahnschrift, "Segoe UI", Arial, sans-serif'
SCALE_NORMAL = 1.35  # el QSS está escrito para 100 %: este es el tamaño «Normal» de la interfaz
SCALE_XL = 1.55  # casilla «Texto extra grande» (~115 % adicional sobre el normal)


# ------------------------------------------------------------------ color
def _rgb(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _hex(rgb: tuple[float, float, float]) -> str:
    r, g, b = (max(0, min(255, round(v))) for v in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def mix(a: str, b: str, t: float) -> str:
    """Mezcla a→b: t=0 devuelve a, t=1 devuelve b."""
    (r1, g1, b1), (r2, g2, b2) = _rgb(a), _rgb(b)
    return _hex((r1 + (r2 - r1) * t, g1 + (g2 - g1) * t, b1 + (b2 - b1) * t))


def luminance(color: str) -> float:
    def lin(v: int) -> float:
        s = v / 255
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(v) for v in _rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: str, b: str) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def vivid(fg: str, bg_list: list[str], ratio: float = 3.0, min_sat: float = 0.5) -> str:
    """Como `readable`, pero conserva el matiz y la viveza del color (sólo cambia la luminosidad).

    Sirve para bordes: un rosa pastel pasa a un rosa intenso, no a un gris amarronado.
    """
    import colorsys

    r, g, b = (c / 255 for c in _rgb(fg))
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if s > 0.04:  # los grises puros quedan grises
        s = max(s, min_sat)
    lighten = all(luminance(c) < 0.4 for c in bg_list)  # fondo oscuro: el borde se aclara; fondo claro: se oscurece
    out = fg
    for step in range(41):
        if all(contrast_ratio(out, c) >= ratio for c in bg_list):
            return out
        vv = min(1.0, v + (1 - v) * step / 40) if lighten else v * (1 - step / 40 * 0.9)
        rr, gg, bb = colorsys.hsv_to_rgb(h, s, vv)
        out = _hex((rr * 255, gg * 255, bb * 255))
    return out


def readable(fg: str, bg_list: list[str], ratio: float = 4.5) -> str:
    """Oscurece o aclara `fg` hasta alcanzar `ratio` de contraste contra todos los fondos de `bg_list`."""
    target = "#000000" if all(luminance(b) > 0.4 for b in bg_list) else "#FFFFFF"
    out = fg
    for step in range(21):
        if all(contrast_ratio(out, b) >= ratio for b in bg_list):
            return out
        out = mix(fg, target, (step + 1) / 20)
    return out


def legible(fg: str, bg_list: list[str], ratio: float) -> str:
    """Como `readable`, pero prueba aclarar y oscurecer y se queda con el cambio más chico que alcanza `ratio`.

    Sirve para fondos de luminosidad media, donde ir siempre hacia el blanco (o el negro) puede no alcanzar nunca.
    """
    if all(contrast_ratio(fg, b) >= ratio for b in bg_list):
        return fg
    for step in range(1, 21):
        for target in ("#FFFFFF", "#000000"):
            out = mix(fg, target, step / 20)
            if all(contrast_ratio(out, b) >= ratio for b in bg_list):
                return out
    return max(("#FFFFFF", "#000000"), key=lambda c: min(contrast_ratio(c, b) for b in bg_list))


# ------------------------------------------------------------------ temas
@dataclass(frozen=True)
class Theme:
    name: str
    is_dark: bool
    tokens: dict[str, str]

    def __getattr__(self, item: str) -> str:  # theme.BG_MAIN
        try:
            return self.tokens[item]
        except KeyError:
            raise AttributeError(item) from None

    def role(self, role: str) -> str:
        """Color de un rol de ícono («text», «muted», «accent», «on_accent», «sidebar_text»…)."""
        return self.tokens[ICON_ROLES[role]]


ICON_ROLES = {
    "text": "TEXT_PRIMARY",
    "muted": "TEXT_MUTED",
    "accent": "ACCENT",
    "on_accent": "ICON_ON_ACCENT",
    "sidebar_text": "SIDEBAR_TEXT",
    "sidebar_muted": "SIDEBAR_NAV",
    "sidebar_active_text": "SIDEBAR_ACTIVE_TEXT",
}


def _build(name: str, **p: str) -> Theme:
    """Completa con colores derivados los tokens que la paleta no define explícitamente."""
    bg_main, bg_card, sidebar = p["BG_MAIN"], p["BG_CARD"], p["BG_SIDEBAR"]
    dark = luminance(bg_main) < 0.4
    t: dict[str, str] = dict(p)
    # Bordes y textos secundarios siempre nítidos (antes era el modo «alto contraste»): se conserva el tono de cada paleta
    # y sólo se aclara u oscurece lo necesario para que resalten sobre el fondo.
    t["BORDER"] = vivid(p["BORDER"], [bg_main, bg_card], 3.0)
    t.setdefault("BG_INPUT", bg_card if not dark else mix(bg_card, bg_main, 0.45))
    t.setdefault("BG_HOVER", mix(bg_card, t["ACCENT"], 0.10) if not dark else mix(bg_card, t["TEXT_PRIMARY"], 0.10))
    t.setdefault("TEXT_SECONDARY", t["TEXT_PRIMARY"])
    t.setdefault("TEXT_MUTED", readable(mix(t["TEXT_PRIMARY"], bg_card, 0.25), [bg_main, bg_card, t["BG_INPUT"]], 7.0))
    t["GHOST_TEXT"] = readable(t["TEXT_SECONDARY"], [t["BG_HOVER"], bg_main, t["BG_INPUT"]], 4.5)
    if "ACCENT_HOVER_TEXT" not in t:  # si el texto del botón no se lee sobre el hover, se elige el de mejor contraste
        if contrast_ratio(t["ACCENT_TEXT"], t["ACCENT_HOVER"]) >= 4.5:
            t["ACCENT_HOVER_TEXT"] = t["ACCENT_TEXT"]
        else:
            t["ACCENT_HOVER_TEXT"] = max((t["ACCENT_TEXT"], "#FFFFFF", sidebar, t["TEXT_PRIMARY"]),
                                         key=lambda c: contrast_ratio(c, t["ACCENT_HOVER"]))
    t.setdefault("ICON_ON_ACCENT", t["ACCENT_TEXT"])
    t.setdefault("BORDER_SOFT", mix(t["BORDER"], bg_main, 0.55))
    t.setdefault("BG_VIEWER", mix(bg_main, "#000000", 0.35) if dark else mix(bg_main, "#1A3D63", 0.14))
    t.setdefault("SIDEBAR_TEXT", t["TEXT_PRIMARY"])
    t.setdefault("SIDEBAR_SUBTITLE", mix(t["SIDEBAR_TEXT"], sidebar, 0.35))
    t.setdefault("SIDEBAR_NAV", mix(t["SIDEBAR_TEXT"], sidebar, 0.12))
    t.setdefault("SIDEBAR_HOVER", mix(sidebar, t["SIDEBAR_TEXT"], 0.10))
    t.setdefault("SIDEBAR_ACTIVE", t["ACCENT"])
    t.setdefault("SIDEBAR_ACTIVE_TEXT", t["ACCENT_TEXT"])
    t.setdefault("SIDEBAR_ACTIVE_BORDER", t["ACCENT_HOVER"] if t["ACCENT_HOVER"] != t["SIDEBAR_ACTIVE"] else t["ACCENT"])
    t.setdefault("SIDEBAR_BORDER", mix(sidebar, t["SIDEBAR_TEXT"], 0.14))
    t.setdefault("BORDER_STRONG", vivid(t["BORDER"], [bg_main, bg_card], 4.2))
    t["SIDEBAR_SUBTITLE"] = readable(t["SIDEBAR_SUBTITLE"], [sidebar], 7.0)
    t["SIDEBAR_NAV"] = readable(t["SIDEBAR_NAV"], [sidebar], 7.0)
    t["ACCENT_PRESSED"] = mix(t["ACCENT"], "#000000", 0.18)
    t["ACCENT_DISABLED"] = mix(t["ACCENT"], bg_main, 0.55)
    t["ACCENT_SOFT_BG"] = mix(bg_card, t["ACCENT"], 0.16 if dark else 0.10)
    t["DISABLED_BG"] = mix(t["BG_INPUT"], bg_main, 0.5)
    # Deshabilitado = atenuado pero legible: contraste mínimo 3,2:1 (el texto normal ronda 7:1, así que se sigue
    # distinguiendo a simple vista). Antes algunos temas quedaban en ~2,1:1 y no se leía qué opción era.
    t["DISABLED_TEXT"] = legible(mix(t["TEXT_MUTED"], bg_card, 0.45), [t["DISABLED_BG"], bg_card], 3.2)
    t["ACCENT_DISABLED_TEXT"] = legible(mix(t["ACCENT_TEXT"], bg_main, 0.35), [t["ACCENT_DISABLED"]], 3.2)
    t["SCROLL"] = mix(t["BORDER"], bg_main, 0.25)
    t["SCROLL_HOVER"] = mix(t["BORDER"], t["TEXT_PRIMARY"], 0.35)
    ok, err = ("#4ADE80", "#FB7185") if dark else ("#15803D", "#BE123C")
    t["SUCCESS"] = readable(ok, [bg_main, bg_card], 4.5)
    t["ERROR"] = readable(err, [bg_main, bg_card], 4.5)
    t["DANGER_BG"] = mix(bg_card, "#F43F5E", 0.25 if dark else 0.12)
    if dark:
        t.update(WARN_BG="#3B2A12", WARN_BORDER="#B45309", WARN_TEXT="#FCD34D")
    else:
        t.update(WARN_BG="#FEF3C7", WARN_BORDER="#D97706", WARN_TEXT="#92400E")
    return Theme(name, dark, t)


THEMES: dict[str, Theme] = {th.name: th for th in (
    _build(
        "Arctic Navy",
        BG_SIDEBAR="#0A1931", SIDEBAR_TEXT="#F6FAFD", SIDEBAR_SUBTITLE="#B3CFE5",
        BG_MAIN="#F6FAFD", BG_CARD="#FFFFFF", BORDER="#B3CFE5", BG_HOVER="#EBF3FA",
        TEXT_PRIMARY="#0A1931", TEXT_SECONDARY="#1A3D63",
        ACCENT="#1A3D63", ACCENT_HOVER="#4A7FA7", ACCENT_TEXT="#F6FAFD",
        SIDEBAR_ACTIVE="#1A3D63", SIDEBAR_ACTIVE_BORDER="#4A7FA7",
    ),
    _build(
        "Fiery Ocean",
        BG_SIDEBAR="#003049", SIDEBAR_TEXT="#FDF0D5", SIDEBAR_SUBTITLE="#669BBC",
        BG_MAIN="#FDF0D5", BG_CARD="#FFF9EC", BORDER="#669BBC",
        TEXT_PRIMARY="#003049", TEXT_SECONDARY="#780000",
        ACCENT="#C1121F", ACCENT_HOVER="#780000", ACCENT_TEXT="#FDF0D5",
    ),
    _build(
        "Retro Amber",
        BG_SIDEBAR="#161616", SIDEBAR_TEXT="#E8D8C9", SIDEBAR_SUBTITLE="#9FB3CC",
        BG_MAIN="#1E1E1E", BG_CARD="#2A2A2A", BORDER="#4B607F",
        TEXT_PRIMARY="#E8D8C9", TEXT_SECONDARY="#9FB3CC",
        ACCENT="#F3701E", ACCENT_HOVER="#FF8538", ACCENT_TEXT="#161616",
    ),
    _build(
        "Holst Velvet",
        BG_SIDEBAR="#3A0B17", SIDEBAR_TEXT="#F7D6DC", SIDEBAR_SUBTITLE="#E07A94",
        BG_MAIN="#4B0F1E", BG_CARD="#6D1D32", BORDER="#8E2B44",
        TEXT_PRIMARY="#F7D6DC", TEXT_SECONDARY="#E07A94",
        ACCENT="#CC5671", ACCENT_HOVER="#B23C59", ACCENT_TEXT="#FFFFFF",
        SIDEBAR_ACTIVE="#B23C59",  # blanco sobre #CC5671 da poco contraste: la pestaña activa usa el tono del hover
    ),
    _build(
        "Cyberpunk Street",
        BG_SIDEBAR="#1A1A1A", SIDEBAR_TEXT="#F5F2DC", SIDEBAR_SUBTITLE="#CCFF00",
        BG_MAIN="#262626", BG_CARD="#323232", BORDER="#FF007F",
        TEXT_PRIMARY="#F5F2DC", TEXT_SECONDARY="#CCFF00",
        ACCENT="#FF007F", ACCENT_HOVER="#CCFF00", ACCENT_TEXT="#FFFFFF", ACCENT_HOVER_TEXT="#1A1A1A",
        ICON_ON_ACCENT="#1A1A1A",  # legible sobre el rosa y sobre el lima del hover
        SIDEBAR_ACTIVE_TEXT="#1A1A1A",
    ),
    _build(
        "Sakura Lo-Fi",
        BG_SIDEBAR="#2B1B1E", SIDEBAR_TEXT="#FDECE4", SIDEBAR_SUBTITLE="#FF94B8",
        BG_MAIN="#FDF3EE", BG_CARD="#FFFFFF", BORDER="#F2C6D4",
        TEXT_PRIMARY="#2B1B1E", TEXT_SECONDARY="#6E474F",
        ACCENT="#E61E7A", ACCENT_HOVER="#FF5C9D", ACCENT_TEXT="#FFFFFF",
    ),
    _build(
        "Mecha Violet",
        BG_SIDEBAR="#1A1625", SIDEBAR_TEXT="#EDE8F5", SIDEBAR_SUBTITLE="#84E138",
        BG_MAIN="#221D30", BG_CARD="#2E2740", BORDER="#5E4B8B",
        TEXT_PRIMARY="#F2EEF9", TEXT_SECONDARY="#B8AED0",
        ACCENT="#7C4DFF", ACCENT_HOVER="#6838F5", ACCENT_TEXT="#FFFFFF",
    ),
)}
THEME_NAMES = list(THEMES)


def get_theme(name: str | None) -> Theme:
    return THEMES.get(name or "", THEMES[DEFAULT_THEME])


def render_qss(template: str, theme: Theme, **extra: str) -> str:
    """Reemplaza los tokens {{NOMBRE}} de la plantilla. Falla si queda alguno sin resolver."""
    values = {**theme.tokens, **extra}

    def sub(m: re.Match) -> str:
        key = m.group(1)
        if key not in values:
            raise KeyError(f"Token QSS desconocido: {key}")
        return values[key]

    return re.sub(r"\{\{([A-Z0-9_]+)\}\}", sub, template)


# ------------------------------------------------------------ configuración
def config_dir() -> Path:
    """%APPDATA%\\HexGrid (o la carpeta de HEXGRID_CONFIG_DIR, útil para pruebas). Migra la carpeta de PDF-Toolkit."""
    override = os.environ.get("HEXGRID_CONFIG_DIR") or os.environ.get("PDFTOOLKIT_CONFIG_DIR")
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    target = Path(base) / APP_DIR_NAME
    _migrate_legacy(Path(base) / LEGACY_DIR_NAME, target)
    return target


_migration_checked = False


def _migrate_legacy(old: Path, new: Path) -> None:
    """Primer arranque como HexGrid: copia la carpeta de PDF-Toolkit (config, plantillas, recetas) si existe.

    Se copia y no se mueve: la carpeta anterior queda intacta como respaldo.
    """
    global _migration_checked
    if _migration_checked:
        return
    _migration_checked = True
    try:
        if old.is_dir() and not new.exists():
            shutil.copytree(old, new, ignore=shutil.ignore_patterns("cache", "*.tmp"))
    except OSError:
        pass


def config_path() -> Path:
    return config_dir() / "config.json"


DEFAULT_CONFIG = {"theme": DEFAULT_THEME, "first_run_done": False, "welcome_shown": False, "xl_text": False,
                  "default_output_dir": "", "custom_colors": [""] * 8}


def load_config() -> dict:
    """Configuración guardada; si no existe o está corrupta devuelve los valores por defecto."""
    data = dict(DEFAULT_CONFIG)
    try:
        saved = json.loads(config_path().read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            data.update(saved)
    except (OSError, ValueError):
        pass
    if data.get("theme") not in THEMES:
        data["theme"] = DEFAULT_THEME
    data["first_run_done"] = bool(data.get("first_run_done"))
    data["welcome_shown"] = bool(data.get("welcome_shown"))
    data["default_output_dir"] = data["default_output_dir"] if isinstance(data.get("default_output_dir"), str) else ""
    data["xl_text"] = bool(data.get("xl_text"))
    cc = data.get("custom_colors")  # 8 ranuras de «Colores guardados»: '#RRGGBB' o '' (vacía)
    cc = [c if isinstance(c, str) and len(c) == 7 and c.startswith("#") else "" for c in cc] if isinstance(cc, list) else []
    data["custom_colors"] = (cc + [""] * 8)[:8]
    data.pop("big_text", None)  # clave de la v0.13–0.16 («Letras más grandes»): el tamaño normal ahora es ese
    data.pop("high_contrast", None)  # clave de versiones anteriores (alto contraste): ya no existe
    return data


def config_exists() -> bool:
    return config_path().is_file()


def save_config(**updates) -> dict:
    """Mezcla `updates` con lo guardado y escribe el archivo de forma atómica."""
    data = load_config()
    data.update(updates)
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return data
