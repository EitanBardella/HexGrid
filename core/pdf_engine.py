"""Acceso básico a PDFs y renderizado rápido de miniaturas con PyMuPDF.

Este módulo no depende de Qt: devuelve bytes crudos (RGB) que la UI convierte.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf


class PdfError(Exception):
    """Error legible para mostrar al usuario."""


@dataclass(frozen=True)
class PdfInfo:
    path: str
    name: str
    pages: int
    size_bytes: int


@dataclass(frozen=True)
class Thumbnail:
    samples: bytes  # RGB888
    width: int
    height: int
    stride: int


def open_pdf(path: str | Path) -> pymupdf.Document:
    """Abre un PDF validando que sea legible y no esté protegido con contraseña."""
    name = Path(path).name
    try:
        doc = pymupdf.open(str(path))
    except Exception as exc:  # noqa: BLE001 - PyMuPDF lanza varios tipos
        raise PdfError(f"No se pudo abrir «{name}»: {exc}") from exc
    if doc.needs_pass:
        doc.close()
        raise PdfError(f"«{name}» está protegido con contraseña.")
    if doc.page_count == 0:
        doc.close()
        raise PdfError(f"«{name}» no tiene páginas.")
    return doc


def info_from_doc(doc: pymupdf.Document, path: str | Path) -> PdfInfo:
    p = Path(path)
    return PdfInfo(str(p), p.name, doc.page_count, p.stat().st_size)


def render_page(doc: pymupdf.Document, page_index: int, max_size: int) -> Thumbnail:
    page = doc[page_index]
    rect = page.rect
    zoom = max_size / max(rect.width, rect.height, 1)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    return Thumbnail(bytes(pix.samples), pix.width, pix.height, pix.stride)


def read_info(path: str | Path) -> PdfInfo:
    with open_pdf(path) as doc:
        return info_from_doc(doc, path)


def render_thumbnail(path: str | Path, page_index: int = 0, max_size: int = 320) -> Thumbnail:
    with open_pdf(path) as doc:
        return render_page(doc, page_index, max_size)


def load_info_and_thumbnail(path: str | Path, max_size: int = 320) -> tuple[PdfInfo, Thumbnail]:
    """Abre el archivo una sola vez y devuelve metadatos + miniatura de la 1.ª página."""
    with open_pdf(path) as doc:
        return info_from_doc(doc, path), render_page(doc, 0, max_size)


def unique_path(path: str | Path) -> Path:
    """Devuelve `path` o, si ya existe, una variante «nombre (1).ext» libre."""
    p = Path(path)
    candidate, n = p, 1
    while candidate.exists():
        candidate = p.with_name(f"{p.stem} ({n}){p.suffix}")
        n += 1
    return candidate


def format_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"
