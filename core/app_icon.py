"""Ícono de la aplicación: el hexágono isométrico de tres bloques de `HexGridLogo`, dibujado con Pillow (paleta Arctic Navy)."""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

from . import themes

NAVY, STEEL, MIST = "#0A1931", "#4A7FA7", "#B3CFE5"  # fondo, cara izquierda, cara superior
SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def _hex(cx: float, cy: float, r: float) -> list[tuple[float, float]]:
    return [(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))) for a in (-90, -30, 30, 90, 150, 210)]


def draw_icon(size: int = 1024) -> Image.Image:
    """Ícono cuadrado RGBA de `size` px (se dibuja a 4× y se reduce para suavizar los bordes)."""
    s = size * 4
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=s * 0.22, fill=NAVY)
    cx = cy = s / 2
    r = s * 0.37
    v = _hex(cx, cy, r)
    c = (cx, cy)
    right = themes.mix(STEEL, NAVY, 0.55)
    faces = [([v[0], v[1], c, v[5]], MIST), ([v[5], c, v[3], v[4]], STEEL), ([v[1], v[2], v[3], c], right)]
    for pts, color in faces:
        mid = (sum(p[0] for p in pts) / 4, sum(p[1] for p in pts) / 4)
        shrunk = [(mid[0] + (p[0] - mid[0]) * 0.9, mid[1] + (p[1] - mid[1]) * 0.9) for p in pts]  # rendija entre bloques
        d.polygon(shrunk, fill=color, outline=themes.mix(color, "#000000", 0.25), width=max(2, int(s * 0.006)))
    d.polygon(_hex(cx, cy, r * 0.27), fill=NAVY, outline=themes.mix(NAVY, "#000000", 0.3))
    return img.resize((size, size), Image.LANCZOS)


def write_ico(path: str | Path) -> Path:
    """Escribe un .ico multi-resolución (16×16 a 256×256)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    draw_icon(256).save(path, format="ICO", sizes=SIZES)
    return path
