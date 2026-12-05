"""Comparación de dos PDFs: diferencia visual (píxeles) y diferencia de texto (difflib)."""
from __future__ import annotations

import difflib
import html
import io
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from PIL import Image, ImageChops, ImageFilter

from .pdf_engine import open_pdf

ProgressCallback = Callable[[int, int], None]

HIGHLIGHT = (255, 0, 170)  # magenta brillante
PIXEL_THRESHOLD = 40  # diferencia mínima (0-255) para contar un píxel como cambiado
SCAN_DPI = 72
VIEW_DPI = 110
NEWLINE = "\n"


@dataclass(frozen=True)
class PageResult:
    page: int  # base 1
    in_a: bool
    in_b: bool
    similarity: float  # 0..1 (1 = idéntica)
    added: int  # palabras agregadas
    removed: int  # palabras eliminadas

    @property
    def changed(self) -> bool:
        return (not self.in_a) or (not self.in_b) or self.similarity < 0.99995 or self.added > 0 or self.removed > 0


@dataclass(frozen=True)
class TextDiff:
    html: str
    added: int
    removed: int


# ----------------------------------------------------------------- imágenes
def render_page_image(doc: pymupdf.Document | None, index: int, dpi: int) -> Image.Image | None:
    if doc is None or index >= doc.page_count:
        return None
    pix = doc[index].get_pixmap(dpi=dpi, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _pad(img: Image.Image | None, size: tuple[int, int]) -> Image.Image:
    canvas = Image.new("RGB", size, "white")
    if img is not None:
        canvas.paste(img, (0, 0))
    return canvas


def diff_images(a: Image.Image | None, b: Image.Image | None) -> tuple[Image.Image, Image.Image, float]:
    """Devuelve (A con cambios en magenta, B con cambios en magenta, similitud 0..1).

    La similitud se mide sobre el contenido (píxeles no blancos en A o en B), para que una hoja casi
    vacía con un cambio chico no salga «99,9 % igual» sólo por el fondo blanco.
    """
    w = max(i.width for i in (a, b) if i is not None)
    h = max(i.height for i in (a, b) if i is not None)
    pa, pb = _pad(a, (w, h)), _pad(b, (w, h))
    diff = ImageChops.difference(pa, pb).convert("L")
    mask = diff.point(lambda v: 255 if v > PIXEL_THRESHOLD else 0)
    ink = ImageChops.lighter(pa.convert("L").point(lambda v: 255 if v < 200 else 0),
                             pb.convert("L").point(lambda v: 255 if v < 200 else 0))
    changed = sum(mask.histogram()[255:])
    content = sum(ink.histogram()[255:])
    similarity = 1.0 if changed == 0 else max(0.0, 1.0 - changed / max(content, changed))
    shown = mask.filter(ImageFilter.MaxFilter(3))  # engorda un poco el marcado para que se vea
    return _tint(pa, shown), _tint(pb, shown), similarity


def _tint(base: Image.Image, mask: Image.Image) -> Image.Image:
    washed = Image.blend(base, Image.new("RGB", base.size, "white"), 0.45)  # atenúa el contenido
    return Image.composite(Image.new("RGB", base.size, HIGHLIGHT), washed, mask)


def overlay_image(a: Image.Image | None, b: Image.Image | None) -> tuple[Image.Image, float]:
    """Superpuesto: cambios en magenta sobre la página B atenuada (más lo eliminado de A en tono más oscuro)."""
    w = max(i.width for i in (a, b) if i is not None)
    h = max(i.height for i in (a, b) if i is not None)
    pa, pb = _pad(a, (w, h)), _pad(b, (w, h))
    _, tinted_b, sim = diff_images(pa, pb)
    return tinted_b, sim


def side_by_side(a: Image.Image | None, b: Image.Image | None, gap: int = 16) -> tuple[Image.Image, float]:
    ta, tb, sim = diff_images(a, b)
    canvas = Image.new("RGB", (ta.width * 2 + gap, ta.height), (30, 41, 59))
    canvas.paste(ta, (0, 0))
    canvas.paste(tb, (ta.width + gap, 0))
    return canvas, sim


# --------------------------------------------------------------------- texto
def _tokens(doc: pymupdf.Document | None, index: int) -> list[str]:
    """Palabras de la página en orden de lectura; un «\\n» separa bloques (párrafos)."""
    if doc is None or index >= doc.page_count:
        return []
    out: list[str] = []
    for b in doc[index].get_text("blocks", sort=True):
        if b[6] == 0:
            words = b[4].split()
            if words:
                out.extend(words)
                out.append(NEWLINE)
    return out


DIFF_COLORS_DARK = {"del": "#f87171", "ins": "#4ade80", "ins_bg": "#14301f"}
DIFF_COLORS_LIGHT = {"del": "#be123c", "ins": "#15803d", "ins_bg": "#dcfce7"}


def text_diff(doc_a: pymupdf.Document | None, doc_b: pymupdf.Document | None, index: int,
              colors: dict[str, str] | None = None) -> TextDiff:
    """HTML con lo eliminado en rojo tachado y lo agregado en verde (comparación palabra a palabra)."""
    ta, tb = _tokens(doc_a, index), _tokens(doc_b, index)
    sm = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
    colors = colors or DIFF_COLORS_DARK
    parts: list[str] = []
    added = removed = 0

    def emit(tokens: list[str], style: str | None) -> None:
        buf: list[str] = []
        for tok in tokens:
            if tok == NEWLINE:
                if buf:
                    parts.append(_span(" ".join(buf), style, colors))
                    buf = []
                parts.append("<br>")
            else:
                buf.append(tok)
        if buf:
            parts.append(_span(" ".join(buf), style, colors))
        parts.append(" ")

    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            emit(ta[i1:i2], None)
        else:
            if i2 > i1:
                removed += sum(1 for t in ta[i1:i2] if t != NEWLINE)
                emit(ta[i1:i2], "del")
            if j2 > j1:
                added += sum(1 for t in tb[j1:j2] if t != NEWLINE)
                emit(tb[j1:j2], "ins")
    body = "".join(parts) or "<i>(esta página no tiene texto)</i>"
    return TextDiff(body, added, removed)


def _span(text: str, style: str | None, colors: dict[str, str]) -> str:
    esc = html.escape(text)
    if style == "del":
        return f'<span style="color:{colors["del"]}; text-decoration:line-through;">{esc}</span>'
    if style == "ins":
        return f'<span style="color:{colors["ins"]}; background-color:{colors["ins_bg"]};">{esc}</span>'
    return esc


# ------------------------------------------------------------------- análisis
def compare_pages(doc_a: pymupdf.Document, doc_b: pymupdf.Document, progress: ProgressCallback | None = None
                  ) -> list[PageResult]:
    """Resultado por página (alineadas por posición) para ubicar rápido dónde hay cambios."""
    total = max(doc_a.page_count, doc_b.page_count)
    results: list[PageResult] = []
    for i in range(total):
        ia, ib = render_page_image(doc_a, i, SCAN_DPI), render_page_image(doc_b, i, SCAN_DPI)
        if ia is None or ib is None:
            sim = 0.0
        else:
            sim = diff_images(ia, ib)[2]
        td = text_diff(doc_a, doc_b, i)
        results.append(PageResult(i + 1, ia is not None, ib is not None, sim, td.added, td.removed))
        if progress:
            progress(i + 1, total)
    return results


def analyze(path_a: str | Path, path_b: str | Path, progress: ProgressCallback | None = None) -> list[PageResult]:
    with open_pdf(path_a) as a, open_pdf(path_b) as b:
        return compare_pages(a, b, progress)


# ------------------------------------------------------------------- reporte
def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def export_report(
    path_a: str | Path,
    path_b: str | Path,
    dst: str | Path,
    results: list[PageResult] | None = None,
    progress: ProgressCallback | None = None,
) -> int:
    """PDF resumen: una portada con la tabla de cambios y una hoja por página modificada (A | B resaltado)."""
    with open_pdf(path_a) as a, open_pdf(path_b) as b:
        results = results or compare_pages(a, b)
        changed = [r for r in results if r.changed]
        out = pymupdf.open()
        try:
            _summary_pages(out, Path(path_a).name, Path(path_b).name, a.page_count, b.page_count, results, changed)
            for k, r in enumerate(changed, start=1):
                _diff_page(out, a, b, r)
                if progress:
                    progress(k, len(changed))
            out.save(str(dst), garbage=3, deflate=True)
        finally:
            out.close()
    return len(changed)


def _summary_pages(out, name_a, name_b, pages_a, pages_b, results, changed) -> None:
    W, H, margin = 595.0, 842.0, 48.0
    lines = [f"A (original):  {name_a}  ·  {pages_a} páginas", f"B (modificado):  {name_b}  ·  {pages_b} páginas", "",
             f"Páginas con diferencias: {len(changed)} de {len(results)}", ""]
    for r in results:
        if not (r.in_a and r.in_b):
            lines.append(f"Página {r.page}: solo existe en {'A' if r.in_a else 'B'}")
        elif r.changed:
            lines.append(f"Página {r.page}: {r.similarity * 100:.1f} % similar  ·  +{r.added} / -{r.removed} palabras")
    if not changed:
        lines.append("Los dos documentos son idénticos.")
    page = None
    y = 0.0
    for i, text in enumerate(lines):
        if page is None or y > H - margin:
            page = out.new_page(width=W, height=H)
            page.insert_text((margin, margin + 8), "Reporte de diferencias", fontsize=20, fontname="hebo")
            y = margin + 44
        page.insert_text((margin, y), text, fontsize=11, fontname="helv")
        y += 17


def _diff_page(out, a, b, r: PageResult) -> None:
    ia, ib = render_page_image(a, r.page - 1, 110), render_page_image(b, r.page - 1, 110)
    img, _sim = side_by_side(ia, ib)
    W, H, m = 842.0, 595.0, 28.0
    page = out.new_page(width=W, height=H)
    status = ("solo en B" if not r.in_a else "solo en A" if not r.in_b else f"{r.similarity * 100:.1f} % similar")
    page.insert_text((m, m + 6), f"Página {r.page}  ·  {status}  ·  +{r.added} / -{r.removed} palabras",
                     fontsize=12, fontname="hebo")
    page.insert_text((m, m + 22), "Izquierda: A (original)   ·   Derecha: B (modificado)   ·   magenta = cambios",
                     fontsize=8.5, fontname="helv", color=(0.4, 0.4, 0.4))
    box = pymupdf.Rect(m, m + 30, W - m, H - m)
    scale = min(box.width / img.width, box.height / img.height)
    w, h = img.width * scale, img.height * scale
    rect = pymupdf.Rect(box.x0 + (box.width - w) / 2, box.y0, box.x0 + (box.width + w) / 2, box.y0 + h)
    page.insert_image(rect, stream=_png(img))
