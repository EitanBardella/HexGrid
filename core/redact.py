"""Censura permanente: elimina de verdad el texto y los píxeles bajo cada zona marcada."""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .pdf_engine import open_pdf

ProgressCallback = Callable[[int, int], None]
Rect4 = tuple[float, float, float, float]

FILLS: dict[str, tuple[float, float, float]] = {
    "black": (0.0, 0.0, 0.0),
    "white": (1.0, 1.0, 1.0),
    "gray": (0.25, 0.25, 0.25),
}
LABEL_COLOR = {"black": (1.0, 1.0, 1.0), "white": (0.0, 0.0, 0.0), "gray": (1.0, 1.0, 1.0)}


@dataclass(frozen=True)
class Mark:
    page: int  # base 1
    rect: Rect4  # normalizado 0..1, origen arriba-izquierda, tal como se ve la página


@dataclass(frozen=True)
class RedactReport:
    marks: int
    pages: int


def _to_visible_norm(rect: pymupdf.Rect, page: pymupdf.Page) -> Rect4:
    """Rect de PyMuPDF (coordenadas sin rotar) -> normalizado sobre la página tal como se ve."""
    vis = (pymupdf.Rect(rect) * page.rotation_matrix).normalize()
    r = page.rect
    return ((vis.x0 - r.x0) / r.width, (vis.y0 - r.y0) / r.height,
            (vis.x1 - r.x0) / r.width, (vis.y1 - r.y0) / r.height)


def find_text(
    src: str | Path,
    query: str,
    case_sensitive: bool = False,
    pages: Sequence[int] | None = None,
    progress: ProgressCallback | None = None,
) -> list[Mark]:
    """Todas las coincidencias de `query` como marcas (una por aparición)."""
    query = query.strip()
    if not query:
        raise ValueError("Escribí el texto a buscar.")
    marks: list[Mark] = []
    with open_pdf(src) as doc:
        numbers = list(pages) if pages else list(range(1, doc.page_count + 1))
        for i, number in enumerate(numbers, start=1):
            page = doc[number - 1]
            hits = page.search_for(query)  # ignora mayúsculas/minúsculas
            if case_sensitive:
                hits = [h for h in hits if query in page.get_textbox(h)]
            for h in hits:
                marks.append(Mark(number, _to_visible_norm(h, page)))
            if progress:
                progress(i, len(numbers))
    return marks


def redact_pdf(
    src: str | Path,
    dst: str | Path,
    marks: Sequence[Mark],
    fill: str = "black",
    label: str = "",
    progress: ProgressCallback | None = None,
) -> RedactReport:
    """Aplica las censuras y guarda la copia. El contenido eliminado no se puede recuperar de `dst`."""
    if not marks:
        raise ValueError("No hay zonas marcadas para censurar.")
    if fill not in FILLS:
        raise ValueError("Color de relleno inválido.")
    by_page: dict[int, list[Rect4]] = {}
    for m in marks:
        by_page.setdefault(m.page, []).append(m.rect)
    label = label.strip()
    _pending: list = []
    with open_pdf(src) as doc:
        for i, (number, rects) in enumerate(sorted(by_page.items()), start=1):
            if not 1 <= number <= doc.page_count:
                raise ValueError(f"Página fuera de rango: {number}")
            page = doc[number - 1]
            r = page.rect
            # Si la página tiene un CropBox desplazado, PyMuPDF dibuja mal el relleno en páginas rotadas.
            # Se aplica la censura con el CropBox temporalmente igual al MediaBox y se restaura después.
            original_cropbox = pymupdf.Rect(page.cropbox)
            offset = page.cropbox_position
            shifted = bool(offset.x or offset.y)
            for x0, y0, x1, y1 in rects:
                visible = pymupdf.Rect(r.x0 + x0 * r.width, r.y0 + y0 * r.height,
                                       r.x0 + x1 * r.width, r.y0 + y1 * r.height)
                # las anotaciones de censura usan coordenadas sin rotar (como search_for / get_text)
                area = (visible * page.derotation_matrix).normalize()
                if shifted:
                    area = pymupdf.Rect(area.x0 + offset.x, area.y0 + offset.y, area.x1 + offset.x, area.y1 + offset.y)
                kwargs = {}
                if label:
                    # el rótulo sólo se pone si entra en la zona (PyMuPDF lo omite en silencio si no entra)
                    per_pt = pymupdf.get_text_length(label, fontname="helv", fontsize=1)
                    size = min(11.0, visible.height * 0.6, visible.width * 0.92 / per_pt)
                    if size >= 4.5:
                        kwargs = dict(text=label, fontname="helv", fontsize=size,
                                      align=pymupdf.TEXT_ALIGN_CENTER, text_color=LABEL_COLOR[fill])
                _pending.append((area, kwargs))
            if shifted:
                page.set_cropbox(page.mediabox)
            for area, kwargs in _pending:
                page.add_redact_annot(area, fill=FILLS[fill], **kwargs)
            _pending.clear()
            page.apply_redactions(
                images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                text=pymupdf.PDF_REDACT_TEXT_REMOVE,
            )
            if shifted:
                page.set_cropbox(original_cropbox)
            if progress:
                progress(i, len(by_page))
        # garbage=4: descarta los objetos huérfanos que aún contuvieran el contenido original
        doc.save(str(dst), garbage=4, deflate=True, clean=True)
    return RedactReport(len(marks), len(by_page))


# ----------------------------------------------------------- detección automática (expresiones regulares)
# Cada patrón devuelve en el grupo 1 el texto exacto a censurar.
_SEP = r"[ .\-]"
PATTERNS: dict[str, tuple[str, re.Pattern]] = {
    "dni": ("DNI", re.compile(
        r"(?<![\d.])(\d{1,2}\.\d{3}\.\d{3})(?![\d.]|,\d)"                                  # 12.345.678
        r"|\bD\.?\s?N\.?\s?I\.?\s*(?:N[°ºo.]{0,2})?\s*[:\-]?\s*(\d{1,2}\.?\d{3}\.?\d{3})(?!\d)",  # DNI 12345678
        re.IGNORECASE)),
    "cuit": ("CUIT/CUIL", re.compile(r"(?<![\d\-])((?:20|23|24|27|30|33|34)[ \-]?\d{8}[ \-]?\d)(?![\d\-])")),
    "email": ("Emails", re.compile(r"([A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,})")),
    "phone": ("Teléfonos", re.compile(
        r"(?<![\w.])(\+\d{1,3}[ .\-]?(?:\d[ .\-]?){8,12}\d)(?!\d)"                       # +54 9 11 1234-5678
        r"|(?<![\w.\-])((?:\(?0\d{2,4}\)?[ \-])?\d{4}[ \-]\d{4})(?![\d\-])"            # (011) 4321-8765 / 4321-8765
        r"|(?<![\w.\-])(15[ \-]?\d{4}[ \-]?\d{4})(?![\d\-])")),                           # 15-1234-5678
}


def pattern_label(kind: str) -> str:
    return PATTERNS[kind][0]


def _inside(a: Rect4, b: Rect4, tol: float = 0.004) -> bool:
    """¿`a` está contenido en `b` (con una pequeña tolerancia)?"""
    return a[0] >= b[0] - tol and a[1] >= b[1] - tol and a[2] <= b[2] + tol and a[3] <= b[3] + tol


def _confirmed(page: pymupdf.Page, hit: pymupdf.Rect, value: str, regex: re.Pattern) -> bool:
    """El texto vecino a `hit` vuelve a dar `value` como dato completo con el mismo patrón."""
    around = page.get_textbox(pymupdf.Rect(hit.x0 - 70, hit.y0, hit.x1 + 40, hit.y1))
    for line in around.splitlines():
        for m in regex.finditer(line):
            if any(g and g.strip() == value for g in m.groups()):
                return True
    return False


def find_pattern(src: str | Path, kind: str, pages: Sequence[int] | None = None,
                 progress: ProgressCallback | None = None) -> list[Mark]:
    """Marcas para todas las apariciones de un tipo de dato (dni, cuit, email, phone), sin duplicados."""
    if kind not in PATTERNS:
        raise ValueError(f"Patrón desconocido: {kind}")
    regex = PATTERNS[kind][1]
    marks: list[Mark] = []
    with open_pdf(src) as doc:
        numbers = list(pages) if pages else list(range(1, doc.page_count + 1))
        for i, number in enumerate(numbers, start=1):
            page = doc[number - 1]
            found: dict[str, None] = {}
            for line in page.get_text().splitlines():  # por línea: los datos no cruzan saltos de línea
                for m in regex.finditer(line):
                    value = next((g for g in m.groups() if g), None)
                    if value:
                        found.setdefault(value.strip())
            seen: list[Rect4] = []
            for text in found:
                for hit in page.search_for(text):
                    if not _confirmed(page, hit, text, regex):  # descarta coincidencias dentro de otro dato (p. ej. el DNI dentro de un CUIT)
                        continue
                    rect = _to_visible_norm(hit, page)
                    if any(_inside(rect, o) for o in seen):
                        continue
                    seen[:] = [o for o in seen if not _inside(o, rect)]  # si ya había una más chica contenida, queda la grande
                    seen.append(rect)
            marks.extend(Mark(number, r) for r in seen)
            if progress:
                progress(i, len(numbers))
    return marks
