"""Unión y reordenamiento de páginas."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import pymupdf

from .pdf_engine import open_pdf

ProgressCallback = Callable[[int, int], None]


def merge_pdfs(
    paths: Sequence[str | Path],
    output: str | Path,
    progress: ProgressCallback | None = None,
) -> int:
    """Une `paths` (en ese orden) en `output`. Devuelve el total de páginas."""
    if len(paths) < 1:
        raise ValueError("No hay archivos para unir.")
    out = pymupdf.open()
    try:
        total = len(paths)
        for i, path in enumerate(paths, start=1):
            with open_pdf(path) as src:
                out.insert_pdf(src)
            if progress:
                progress(i, total)
        pages = out.page_count
        out.save(str(output), garbage=3, deflate=True)
        return pages
    finally:
        out.close()


def reorder_pages(path: str | Path, order: Sequence[int], output: str | Path) -> None:
    """Guarda un PDF con las páginas de `path` en el orden dado (índices base 0)."""
    with open_pdf(path) as doc:
        doc.select(list(order))
        doc.save(str(output), garbage=3, deflate=True)
