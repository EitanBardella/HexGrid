"""Estudio y escaneos: varias páginas por hoja (N-up), modo lectura nocturna y fotocopia limpia."""
from __future__ import annotations

import gc
import io
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

import pymupdf
from PIL import Image, ImageChops, ImageEnhance, ImageFilter, ImageOps

from .metrics import PhaseFn, RunMetrics, Stopwatch, announce_save
from .ocr import OcrCancelled
from .pdf_engine import PdfError, open_pdf

ProgressCallback = Callable[[int, int], None]
SAVE_GARBAGE = 1  # garbage=3 es muy lento en PDFs de cientos de páginas


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise OcrCancelled

A4 = (595.276, 841.89)  # puntos
MARGIN, GAP = 20.0, 12.0
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


# =============================================================================== N-up
def _cells(per_sheet: int) -> tuple[tuple[float, float], list[pymupdf.Rect]]:
    """Tamaño de la hoja y rectángulos de cada celda (2: A4 apaisado, 2 columnas; 4: A4 vertical, grilla 2×2)."""
    if per_sheet == 2:
        w, h = A4[1], A4[0]
        cols, rows = 2, 1
    elif per_sheet == 4:
        w, h = A4
        cols, rows = 2, 2
    else:
        raise ValueError("Elegí 2 o 4 páginas por hoja.")
    cw = (w - 2 * MARGIN - (cols - 1) * GAP) / cols
    ch = (h - 2 * MARGIN - (rows - 1) * GAP) / rows
    cells = [pymupdf.Rect(MARGIN + c * (cw + GAP), MARGIN + r * (ch + GAP), MARGIN + c * (cw + GAP) + cw, MARGIN + r * (ch + GAP) + ch)
             for r in range(rows) for c in range(cols)]
    return (w, h), cells


def nup_pdf(src: str | Path, dst: str | Path, per_sheet: int = 2, border: bool = False,
            progress: ProgressCallback | None = None) -> int:
    """Agrupa `per_sheet` páginas por hoja. Devuelve la cantidad de hojas del resultado."""
    (w, h), cells = _cells(per_sheet)
    with open_pdf(src) as doc:
        out = pymupdf.open()
        try:
            total = doc.page_count
            sheets = 0
            for first in range(0, total, per_sheet):
                sheet = out.new_page(width=w, height=h)
                sheets += 1
                for k, cell in enumerate(cells):
                    index = first + k
                    if index >= total:
                        break
                    r = doc[index].rect  # tamaño visible de la página origen
                    scale = min(cell.width / r.width, cell.height / r.height)
                    pw, ph = r.width * scale, r.height * scale
                    placed = pymupdf.Rect(cell.x0 + (cell.width - pw) / 2, cell.y0 + (cell.height - ph) / 2,
                                          cell.x0 + (cell.width + pw) / 2, cell.y0 + (cell.height + ph) / 2)
                    sheet.show_pdf_page(placed, doc, index, keep_proportion=False)
                    if border:
                        sheet.draw_rect(placed, color=(0.45, 0.45, 0.45), width=0.6)
                if progress:
                    progress(min(first + per_sheet, total), total)
            out.save(str(dst), garbage=3, deflate=True)
        finally:
            out.close()
    return sheets


# ======================================================================= lectura nocturna
DARK_BG, DARK_FG = (0x1E, 0x1E, 0x1E), (0xE5, 0xE5, 0xE5)


def dark_image(img: Image.Image) -> Image.Image:
    """Invierte la luminosidad conservando los tonos y la mapea al rango #1E1E1E (fondo) … #E5E5E5 (texto)."""
    inv = ImageOps.invert(img.convert("RGB"))
    h, s, v = inv.convert("HSV").split()
    h = h.point(lambda x: (x + 128) % 256)  # al invertir se dio vuelta el tono: se restituye
    rgb = Image.merge("HSV", (h, s, v)).convert("RGB")
    lo, hi = DARK_BG[0], DARK_FG[0]
    return rgb.point(lambda x: lo + x * (hi - lo) / 255.0)


def _image_boxes(page: pymupdf.Page, scale: float) -> list[tuple[int, int, int, int]]:
    """Cajas (en píxeles del render) de las imágenes incrustadas que NO ocupan casi toda la página."""
    boxes = []
    seen: set[tuple[int, ...]] = set()
    page_area = page.rect.get_area()
    for img in page.get_images(full=True):
        for rect in page.get_image_rects(img[0]):
            vis = (pymupdf.Rect(rect) * page.rotation_matrix).normalize() & page.rect
            if vis.is_empty or vis.width < 24 or vis.height < 24 or vis.get_area() > 0.8 * page_area:
                continue  # íconos diminutos o el escaneo que ES la página: se oscurecen como el resto
            box = (int(vis.x0 * scale), int(vis.y0 * scale), int(vis.x1 * scale) + 1, int(vis.y1 * scale) + 1)
            if box not in seen:
                seen.add(box)
                boxes.append(box)
    return boxes


def dark_mode_pdf(src: str | Path, dst: str | Path, dpi: int = 150, keep_images: bool = True,
                  progress: ProgressCallback | None = None, cancel_event: threading.Event | None = None,
                  metrics: RunMetrics | None = None, on_phase: PhaseFn | None = None) -> int:
    """Versión nocturna del PDF: fondo gris oscuro, texto gris claro e imágenes sin invertir.

    Cada página se rasteriza (JPEG) y, en páginas sin rotación, se reinserta el texto como capa invisible
    para poder buscar y copiar. Devuelve la cantidad de páginas. Si se cancela, no deja ningún archivo.
    """
    if metrics is not None:
        metrics.start()
    scale = dpi / 72.0
    dst = Path(dst)
    with open_pdf(src) as doc:
        out = pymupdf.open()
        try:
            total = doc.page_count
            for i, page in enumerate(doc):
                _check_cancel(cancel_event)
                pix = page.get_pixmap(dpi=dpi, alpha=False)
                original = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                del pix
                pymupdf.TOOLS.store_shrink(100)  # vacía la caché global de MuPDF: si no, la RAM crece página a página
                result = dark_image(original)
                if keep_images:
                    for box in _image_boxes(page, scale):
                        result.paste(original.crop(box), box[:2])  # la imagen vuelve a su aspecto original
                buf = io.BytesIO()
                result.save(buf, "JPEG", quality=82, optimize=True)
                del original, result
                r = page.rect
                new = out.new_page(width=r.width, height=r.height)
                new.insert_image(new.rect, stream=buf.getvalue())
                del buf
                if page.rotation == 0:  # capa de texto invisible (búsqueda y copiado), con un solo Shape por página
                    shape = new.new_shape()
                    for x0, y0, x1, y1, word, *_ in page.get_text("words"):
                        size = max(4.0, (y1 - y0) * 0.85)
                        try:
                            shape.insert_text((x0, y1 - (y1 - y0) * 0.2), word + " ", fontsize=size, render_mode=3)
                        except Exception:  # noqa: BLE001 - un carácter raro no debe abortar la página
                            continue
                    shape.commit()
                del new
                if (i + 1) % 5 == 0:
                    gc.collect()
                if progress:
                    progress(i + 1, total)
            _check_cancel(cancel_event)
            announce_save(on_phase)
            with Stopwatch(metrics):
                out.save(str(dst), garbage=SAVE_GARBAGE, deflate=True)
        except BaseException:
            dst.unlink(missing_ok=True)
            raise
        finally:
            out.close()
            gc.collect()
    if metrics is not None:
        metrics.finish(total)
    return total


# ========================================================================== fotocopia limpia
MODE_GRAY, MODE_BW = "gray", "bw"


def _background(gray: Image.Image) -> Image.Image:
    """Estima el fondo (papel + sombras) quitando el texto con un filtro de máximo y suavizando."""
    small = gray.resize((max(1, gray.width // 8), max(1, gray.height // 8)), Image.BILINEAR)
    small = small.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(6))
    return small.resize(gray.size, Image.BILINEAR)


def clean_image(img: Image.Image, mode: str = MODE_GRAY, contrast: float = 1.4, brightness: float = 1.0,
                remove_shadows: bool = True) -> Image.Image:
    """Mejora una foto de documento: escala de grises o blanco y negro de alto contraste, sin fondo sombreado."""
    gray = ImageOps.grayscale(img)
    if remove_shadows:
        gray = ImageChops.add(gray, ImageChops.invert(_background(gray)))  # el fondo pasa a blanco parejo
    gray = ImageOps.autocontrast(gray, cutoff=2)
    gray = ImageEnhance.Brightness(gray).enhance(brightness)
    gray = ImageEnhance.Contrast(gray).enhance(contrast)
    if mode == MODE_BW:
        cut = _otsu(gray)
        return gray.point(lambda v: 255 if v > cut else 0).convert("1")
    return gray


def _otsu(gray: Image.Image) -> int:
    hist = gray.histogram()
    total = sum(hist)
    sum_all = sum(i * h for i, h in enumerate(hist))
    best, weight_b, sum_b, cut = 0.0, 0, 0, 128
    for t in range(256):
        weight_b += hist[t]
        if weight_b == 0 or weight_b == total:
            continue
        sum_b += t * hist[t]
        mean_b, mean_f = sum_b / weight_b, (sum_all - sum_b) / (total - weight_b)
        between = weight_b * (total - weight_b) * (mean_b - mean_f) ** 2
        if between > best:
            best, cut = between, t
    return max(60, min(cut, 200))  # evita umbrales extremos en páginas casi blancas


def _load_inputs(paths: Sequence[str | Path], render_dpi: int):
    """Genera imágenes PIL: una por imagen de entrada o por página de cada PDF."""
    for path in paths:
        p = Path(path)
        if p.suffix.lower() == ".pdf":
            with open_pdf(p) as doc:
                for page in doc:
                    pix = page.get_pixmap(dpi=render_dpi, alpha=False)
                    yield Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        else:
            try:
                img = Image.open(p)
                img.load()
            except Exception as exc:  # noqa: BLE001
                raise PdfError(f"No se pudo abrir la imagen «{p.name}»: {exc}") from exc
            yield ImageOps.exif_transpose(img)


def count_inputs(paths: Sequence[str | Path]) -> int:
    n = 0
    for path in paths:
        if Path(path).suffix.lower() == ".pdf":
            with open_pdf(path) as doc:
                n += doc.page_count
        else:
            n += 1
    return n


def clean_scan_pdf(
    inputs: Sequence[str | Path],
    dst: str | Path,
    mode: str = MODE_GRAY,
    contrast: float = 1.4,
    brightness: float = 1.0,
    remove_shadows: bool = True,
    render_dpi: int = 200,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    metrics: RunMetrics | None = None,
    on_phase: PhaseFn | None = None,
) -> int:
    """Crea un PDF liviano (una página A4 por imagen o página de entrada) con las capturas mejoradas."""
    if not inputs:
        raise ValueError("No hay archivos para procesar.")
    if metrics is not None:
        metrics.start()
    dst = Path(dst)
    total = count_inputs(inputs)
    out = pymupdf.open()
    try:
        for i, img in enumerate(_load_inputs(inputs, render_dpi), start=1):
            _check_cancel(cancel_event)
            if max(img.size) > 2600:  # fotos de celular enormes: no hace falta más resolución para leer
                img.thumbnail((2600, 2600), Image.LANCZOS)
            clean = clean_image(img, mode, contrast, brightness, remove_shadows)
            buf = io.BytesIO()
            if mode == MODE_BW:
                clean.save(buf, "PNG", optimize=True)
            else:
                clean.save(buf, "JPEG", quality=70, optimize=True)
            landscape = img.width > img.height
            w, h = (A4[1], A4[0]) if landscape else A4
            page = out.new_page(width=w, height=h)
            scale = min(w / clean.width, h / clean.height)
            iw, ih = clean.width * scale, clean.height * scale
            page.insert_image(pymupdf.Rect((w - iw) / 2, (h - ih) / 2, (w + iw) / 2, (h + ih) / 2), stream=buf.getvalue())
            del img, clean, buf, page
            pymupdf.TOOLS.store_shrink(100)
            if i % 5 == 0:
                gc.collect()
            if progress:
                progress(i, total)
        _check_cancel(cancel_event)
        announce_save(on_phase)
        with Stopwatch(metrics):
            out.save(str(dst), garbage=SAVE_GARBAGE, deflate=True)
        count = out.page_count
    except BaseException:
        dst.unlink(missing_ok=True)
        raise
    finally:
        out.close()
        gc.collect()
    if metrics is not None:
        metrics.finish(count)
    return count
