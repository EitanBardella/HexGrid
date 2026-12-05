"""Reordenar, rotar y eliminar páginas."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import pymupdf
from PIL import Image

from .pdf_engine import open_pdf

ProgressCallback = Callable[[int, int], None]

PageOp = tuple[int, int]  # (índice original base 0, rotación adicional en grados)


def organize_pdf(src: str | Path, dst: str | Path, ops: Sequence[PageOp]) -> int:
    """Guarda en `dst` las páginas de `src` en el orden de `ops` (las omitidas se eliminan).

    Cada op es (índice_original, rotación) con rotación múltiplo de 90 que se suma a la que
    ya tenía la página. Devuelve la cantidad de páginas del resultado.
    """
    if not ops:
        raise ValueError("El resultado no tendría páginas.")
    with open_pdf(src) as doc:
        order = [i for i, _ in ops]
        if len(set(order)) != len(order) or min(order) < 0 or max(order) >= doc.page_count:
            raise ValueError("Índices de página inválidos.")
        if any(r % 90 for _, r in ops):
            raise ValueError("La rotación debe ser múltiplo de 90°.")
        doc.select(order)
        for page, (_, extra) in zip(doc, ops):
            if extra % 360:
                page.set_rotation((page.rotation + extra) % 360)
        doc.save(str(dst), garbage=3, deflate=True)
        return doc.page_count


def blank_ratio(page: pymupdf.Page, dpi: int = 50, band: int = 14) -> float:
    """Fracción de la página (0..1) cuyo gris está a ±`band` del nivel de fondo más frecuente."""
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
    hist = Image.frombytes("L", (pix.width, pix.height), pix.samples).histogram()
    mode = max(range(256), key=hist.__getitem__)
    return sum(hist[max(0, mode - band): mode + band + 1]) / max(1, pix.width * pix.height)


def detect_blank_pages(path: str | Path, tolerance: float = 0.99, progress: ProgressCallback | None = None) -> list[int]:
    """Índices (base 0) de las hojas en blanco o uniformes.

    Una hoja cuenta como vacía si al menos `tolerance` (0..1, p. ej. 0.99) de sus píxeles es del color de fondo.
    """
    if not 0.5 <= tolerance <= 1.0:
        raise ValueError("La tolerancia debe estar entre 50 % y 100 %.")
    blanks: list[int] = []
    with open_pdf(path) as doc:
        for i, page in enumerate(doc):
            if blank_ratio(page) >= tolerance:
                blanks.append(i)
            if progress:
                progress(i + 1, doc.page_count)
    return blanks
