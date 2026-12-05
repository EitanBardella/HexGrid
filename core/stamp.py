"""Numeración de páginas y marca de agua de texto.

Todo el dibujo pasa por `apply_to_page`, que usan tanto la exportación como la vista previa
(así lo que se ve es exactamente lo que se guarda).
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .pdf_engine import Thumbnail, open_pdf, render_page

ProgressCallback = Callable[[int, int], None]
Color = tuple[float, float, float]

COLORS: dict[str, Color] = {
    "Negro": (0.0, 0.0, 0.0),
    "Gris oscuro": (0.25, 0.25, 0.25),
    "Gris": (0.5, 0.5, 0.5),
    "Azul": (0.114, 0.306, 0.847),
    "Rojo": (0.8, 0.1, 0.1),
}
# Posición en grilla de 9 puntos: fila (t/m/b) + columna (l/c/r)
POSITIONS = ("tl", "tc", "tr", "ml", "mc", "mr", "bl", "bc", "br")
POSITION_NAMES = {
    "tl": "Arriba, izquierda", "tc": "Arriba, centro", "tr": "Arriba, derecha",
    "ml": "Centro, izquierda", "mc": "Centro", "mr": "Centro, derecha",
    "bl": "Abajo, izquierda", "bc": "Abajo, centro", "br": "Abajo, derecha",
}
FONT = "helv"
MARGIN = 28.0  # distancia al borde de la página (pt)
ROTATION_SIGN = -1  # sentido de pymupdf.Matrix(deg) respecto al horario visual (verificado en tests)


@dataclass(frozen=True)
class NumberingSpec:
    fmt: str = "{n}"
    position: str = "br"
    start_page: int = 1  # primera página que se numera (base 1)
    first_number: int = 1  # número que lleva esa primera página
    font_size: float = 11.0
    color: Color = COLORS["Gris oscuro"]

    def label(self, index: int, page_count: int) -> str | None:
        """Texto para la página `index` (base 0) o None si no se numera."""
        if index + 1 < self.start_page:
            return None
        n = self.first_number + (index + 1 - self.start_page)
        total = self.first_number + (page_count - self.start_page)
        return self.fmt.replace("{total}", str(total)).replace("{n}", str(n))


@dataclass(frozen=True)
class WatermarkSpec:
    text: str
    angle: float = -45.0  # grados, positivo = horario (como CSS); -45 = diagonal ascendente
    font_size: float = 72.0
    color: Color = COLORS["Gris"]
    opacity: float = 0.3


def _check_text(text: str, what: str) -> None:
    if not text.strip():
        raise ValueError(f"{what}: el texto está vacío.")
    try:
        text.encode("cp1252")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{what}: hay caracteres no soportados ({text[exc.start]!r}).") from exc


def validate(numbering: NumberingSpec | None, watermark: WatermarkSpec | None) -> None:
    if numbering is None and watermark is None:
        raise ValueError("Activá la numeración o la marca de agua.")
    if numbering is not None:
        _check_text(numbering.fmt, "Formato de numeración")
        if numbering.position not in POSITIONS:
            raise ValueError("Posición inválida.")
        if numbering.start_page < 1:
            raise ValueError("La página inicial debe ser 1 o mayor.")
    if watermark is not None:
        _check_text(watermark.text, "Marca de agua")
        if not 0.0 < watermark.opacity <= 1.0:
            raise ValueError("Opacidad inválida.")


def _draw_text(page, text, anchor, angle_cw, size, color, opacity=1.0, pivot=None) -> None:
    """Dibuja `text` con la línea de base empezando en `anchor` (coordenadas *visibles* de la página).

    `angle_cw` es la rotación visual en sentido horario. Se compensa la rotación propia de la página.
    """
    d = page.derotation_matrix
    p_u = pymupdf.Point(anchor) * d
    piv_u = pymupdf.Point(pivot or anchor) * d
    psi = (angle_cw - page.rotation) % 360
    morph = None if psi == 0 else (piv_u, pymupdf.Matrix(ROTATION_SIGN * psi))
    page.insert_text(p_u, text, fontsize=size, fontname=FONT, color=color, fill_opacity=opacity,
                     morph=morph, overlay=True)


def _number_anchor(page, text: str, spec: NumberingSpec) -> pymupdf.Point:
    r, fs = page.rect, spec.font_size
    tw = pymupdf.get_text_length(text, fontname=FONT, fontsize=fs)
    row, col = spec.position
    x = {"l": r.x0 + MARGIN, "c": r.x0 + (r.width - tw) / 2, "r": r.x1 - MARGIN - tw}[col]
    y = {"t": r.y0 + MARGIN + fs * 0.8, "m": r.y0 + r.height / 2 + fs * 0.3, "b": r.y1 - MARGIN}[row]
    return pymupdf.Point(x, y)


def _fit_watermark_size(page, spec: WatermarkSpec) -> float:
    """Reduce el tamaño si el texto no entra a lo largo de su dirección."""
    r = page.rect
    tw = pymupdf.get_text_length(spec.text, fontname=FONT, fontsize=spec.font_size)
    a = math.radians(spec.angle)
    c, s = abs(math.cos(a)), abs(math.sin(a))
    limits = []
    if c > 1e-6:
        limits.append(r.width / c)
    if s > 1e-6:
        limits.append(r.height / s)
    available = min(limits) * 0.9
    return spec.font_size if tw <= available else spec.font_size * available / tw


def apply_to_page(page, index: int, page_count: int, numbering: NumberingSpec | None,
                  watermark: WatermarkSpec | None) -> None:
    if watermark is not None:
        size = _fit_watermark_size(page, watermark)
        tw = pymupdf.get_text_length(watermark.text, fontname=FONT, fontsize=size)
        r = page.rect
        center = pymupdf.Point(r.x0 + r.width / 2, r.y0 + r.height / 2)
        # Se rota el punto de arranque alrededor del centro (en el plano visible) y el texto gira sobre sí mismo.
        dx, dy = -tw / 2, size * 0.3
        a = math.radians(watermark.angle)
        anchor = pymupdf.Point(center.x + dx * math.cos(a) - dy * math.sin(a),
                               center.y + dx * math.sin(a) + dy * math.cos(a))
        _draw_text(page, watermark.text, anchor, watermark.angle, size, watermark.color, watermark.opacity)
    if numbering is not None:
        label = numbering.label(index, page_count)
        if label:
            _draw_text(page, label, _number_anchor(page, label, numbering), 0.0,
                       numbering.font_size, numbering.color)


def apply_stamps(
    src: str | Path,
    dst: str | Path,
    numbering: NumberingSpec | None,
    watermark: WatermarkSpec | None,
    progress: ProgressCallback | None = None,
) -> int:
    """Guarda en `dst` el PDF estampado. Devuelve la cantidad de páginas."""
    validate(numbering, watermark)
    with open_pdf(src) as doc:
        total = doc.page_count
        for i, page in enumerate(doc):
            apply_to_page(page, i, total, numbering, watermark)
            if progress:
                progress(i + 1, total)
        doc.save(str(dst), garbage=3, deflate=True)
    return total


def render_preview(doc: pymupdf.Document, index: int, numbering: NumberingSpec | None,
                   watermark: WatermarkSpec | None, max_size: int = 1400) -> Thumbnail:
    """Renderiza la página `index` ya estampada, sin tocar el documento original."""
    tmp = pymupdf.open()
    try:
        tmp.insert_pdf(doc, from_page=index, to_page=index)
        apply_to_page(tmp[0], index, doc.page_count, numbering, watermark)
        return render_page(tmp, 0, max_size)
    finally:
        tmp.close()
