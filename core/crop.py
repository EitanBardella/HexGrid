"""Recorte de páginas con coordenadas normalizadas (0..1, origen arriba-izquierda, tal como se ve la página)."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import pymupdf
from PIL import Image

from .pdf_engine import open_pdf

ProgressCallback = Callable[[int, int], None]
Rect4 = tuple[float, float, float, float]

CROP_STANDARD = "cropbox"  # CropBox: recorte estándar y reversible
CROP_STRICT = "strict"  # CropBox + MediaBox: ningún visor muestra la zona recortada
MM = 72 / 25.4
WHITE_LEVEL = 245  # por encima de este gris (0-255) un píxel cuenta como blanco


def page_content_bbox(page: pymupdf.Page, dpi: int = 72) -> Rect4 | None:
    """Rectángulo normalizado que contiene todo lo que no es blanco en la página (None si está en blanco)."""
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
    img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    box = img.point(lambda v: 255 if v < WHITE_LEVEL else 0).getbbox()
    if box is None:
        return None
    return box[0] / pix.width, box[1] / pix.height, box[2] / pix.width, box[3] / pix.height


def detect_margins(
    src: str | Path,
    pages: Sequence[int],
    margin_mm: float = 5.0,
    progress: ProgressCallback | None = None,
) -> Rect4 | None:
    """Rectángulo común que abarca el contenido de `pages` (base 1) más `margin_mm` de seguridad.

    Con varias páginas devuelve la unión de sus contenidos, de modo que un único recorte sirva a todas.
    Devuelve None si todas las páginas están en blanco.
    """
    x0 = y0 = 1.0
    x1 = y1 = 0.0
    found = False
    with open_pdf(src) as doc:
        for i, number in enumerate(pages, start=1):
            page = doc[number - 1]
            box = page_content_bbox(page)
            if box is not None:
                found = True
                w, h = page.rect.width, page.rect.height
                mx, my = margin_mm * MM / w, margin_mm * MM / h
                x0, y0 = min(x0, box[0] - mx), min(y0, box[1] - my)
                x1, y1 = max(x1, box[2] + mx), max(y1, box[3] + my)
            if progress:
                progress(i, len(pages))
    if not found:
        return None
    return max(0.0, x0), max(0.0, y0), min(1.0, x1), min(1.0, y1)


def set_visible_rect(doc: pymupdf.Document, page: pymupdf.Page, rect_norm: Rect4, strict: bool = False) -> None:
    """Deja visible sólo `rect_norm` (fracciones de la página tal como se ve). Con `strict` también ajusta el MediaBox."""
    x0, y0, x1, y1 = rect_norm
    r = page.rect  # tamaño visible (ya considera la rotación y el CropBox actual)
    vis = pymupdf.Rect(r.x0 + x0 * r.width, r.y0 + y0 * r.height, r.x0 + x1 * r.width, r.y0 + y1 * r.height)
    box = (vis * page.derotation_matrix).normalize()
    # set_cropbox usa coordenadas relativas al MediaBox: si la página ya tenía un CropBox desplazado
    # (p. ej. un PDF recortado antes) hay que sumar la posición de ese CropBox.
    cx, cy = page.cropbox_position.x, page.cropbox_position.y
    page.set_cropbox(pymupdf.Rect(box.x0 + cx, box.y0 + cy, box.x1 + cx, box.y1 + cy))
    if strict:
        # MediaBox = CropBox, copiando el arreglo tal cual está en el PDF (mismo espacio de usuario,
        # así el contenido no se desplaza como pasaría al convertir coordenadas a mano).
        kind, value = doc.xref_get_key(page.xref, "CropBox")
        if kind == "array":
            doc.xref_set_key(page.xref, "MediaBox", value)


def crop_pdf(
    src: str | Path,
    dst: str | Path,
    rect_norm: Rect4,
    pages: Sequence[int],
    mode: str = CROP_STANDARD,
    progress: ProgressCallback | None = None,
) -> int:
    """Recorta `pages` (base 1) al rectángulo normalizado. Devuelve cuántas páginas recortó."""
    x0, y0, x1, y1 = rect_norm
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise ValueError("El rectángulo de recorte es inválido.")
    if not pages:
        raise ValueError("No hay páginas para recortar.")
    with open_pdf(src) as doc:
        for i, number in enumerate(pages, start=1):
            if not 1 <= number <= doc.page_count:
                raise ValueError(f"Página fuera de rango: {number}")
            set_visible_rect(doc, doc[number - 1], rect_norm, strict=(mode == CROP_STRICT))
            if progress:
                progress(i, len(pages))
        doc.save(str(dst), garbage=3, deflate=True)
    return len(pages)
