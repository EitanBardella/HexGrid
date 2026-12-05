"""Conversión Imágenes → PDF y PDF → Imágenes."""
from __future__ import annotations

import io
from collections.abc import Callable, Sequence
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

from .pdf_engine import PdfError, open_pdf, unique_path

ProgressCallback = Callable[[int, int], None]

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
A4 = (595.276, 841.89)  # puntos (210 × 297 mm)
MM = 72 / 25.4
DEFAULT_DPI = 150  # resolución asumida para «ajustar a cada imagen» si la foto no declara una

PAGE_FIT, PAGE_A4_AUTO, PAGE_A4_PORTRAIT, PAGE_A4_LANDSCAPE = "fit", "a4_auto", "a4_portrait", "a4_landscape"
MARGINS_MM = {"none": 0, "small": 10, "normal": 20}


def _load_oriented(path: str | Path) -> Image.Image:
    """Abre la imagen aplicando la orientación EXIF."""
    try:
        img = Image.open(path)
        img.load()
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"No se pudo abrir la imagen «{Path(path).name}»: {exc}") from exc
    return ImageOps.exif_transpose(img)


def _encode(img: Image.Image, original: Image.Image | None = None) -> bytes:
    """Bytes listos para insertar. Con transparencia -> PNG; el resto -> JPEG de alta calidad."""
    out = io.BytesIO()
    has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
    if has_alpha:
        img.convert("RGBA").save(out, "PNG", optimize=True)
    else:
        img.convert("RGB").save(out, "JPEG", quality=95, subsampling=0, optimize=True)
    return out.getvalue()


def _native_jpeg_bytes(path: str | Path) -> bytes | None:
    """Si es un JPEG ya derecho (sin rotación EXIF), devuelve sus bytes originales: sin recompresión."""
    try:
        with Image.open(path) as im:
            if im.format == "JPEG" and im.mode in ("RGB", "L") and im.getexif().get(0x0112, 1) == 1:
                return Path(path).read_bytes()
    except Exception:  # noqa: BLE001
        pass
    return None


def _natural_size_pt(img: Image.Image, dpi_info) -> tuple[float, float]:
    dpi = DEFAULT_DPI
    if dpi_info and dpi_info[0] and dpi_info[0] >= 72:
        dpi = min(float(dpi_info[0]), 600.0)
    return img.width * 72 / dpi, img.height * 72 / dpi


def images_to_pdf(
    paths: Sequence[str | Path],
    output: str | Path,
    page_mode: str = PAGE_FIT,
    margin_mm: float = 0,
    progress: ProgressCallback | None = None,
) -> int:
    """Crea un PDF con una imagen por página (en el orden dado). Devuelve la cantidad de páginas."""
    if not paths:
        raise ValueError("No hay imágenes para convertir.")
    margin = margin_mm * MM
    doc = pymupdf.open()
    try:
        for i, path in enumerate(paths, start=1):
            img = _load_oriented(path)
            dpi_info = img.info.get("dpi")
            data = _native_jpeg_bytes(path) or _encode(img)
            iw, ih = img.width, img.height
            if page_mode == PAGE_FIT:
                w, h = _natural_size_pt(img, dpi_info)
                page = doc.new_page(width=w + 2 * margin, height=h + 2 * margin)
                rect = pymupdf.Rect(margin, margin, margin + w, margin + h)
            else:
                landscape = page_mode == PAGE_A4_LANDSCAPE or (page_mode == PAGE_A4_AUTO and iw > ih)
                pw, ph = (A4[1], A4[0]) if landscape else A4
                page = doc.new_page(width=pw, height=ph)
                box = pymupdf.Rect(margin, margin, pw - margin, ph - margin)
                scale = min(box.width / iw, box.height / ih)
                w, h = iw * scale, ih * scale
                rect = pymupdf.Rect(box.x0 + (box.width - w) / 2, box.y0 + (box.height - h) / 2,
                                    box.x0 + (box.width + w) / 2, box.y0 + (box.height + h) / 2)
            page.insert_image(rect, stream=data, keep_proportion=False)
            if progress:
                progress(i, len(paths))
        doc.save(str(output), garbage=3, deflate=True)
        return doc.page_count
    finally:
        doc.close()


FORMATS = {"png": ("PNG", ".png"), "jpg": ("JPEG", ".jpg"), "webp": ("WEBP", ".webp")}


def pdf_to_images(
    src: str | Path,
    out_dir: str | Path,
    pages: Sequence[int],
    fmt: str = "png",
    dpi: int = 150,
    quality: int = 85,
    progress: ProgressCallback | None = None,
) -> list[str]:
    """Renderiza `pages` (base 1) a imágenes dentro de `out_dir` (se crea; nunca pisa archivos)."""
    if fmt not in FORMATS:
        raise ValueError(f"Formato no soportado: {fmt}")
    if not pages:
        raise ValueError("No hay páginas seleccionadas.")
    pil_format, ext = FORMATS[fmt]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(src).stem
    results: list[str] = []
    with open_pdf(src) as doc:
        if min(pages) < 1 or max(pages) > doc.page_count:
            raise ValueError("Páginas fuera de rango.")
        width = len(str(doc.page_count))
        for i, number in enumerate(pages, start=1):
            pix = doc[number - 1].get_pixmap(dpi=dpi, alpha=False)
            target = unique_path(out / f"{stem}_p{number:0{width}d}{ext}")
            if fmt == "png":
                pix.save(str(target))
            else:
                img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                if fmt == "jpg":
                    img.save(target, "JPEG", quality=int(quality), optimize=True, dpi=(dpi, dpi))
                else:
                    img.save(target, "WEBP", quality=int(quality), method=4)
            results.append(str(target))
            if progress:
                progress(i, len(pages))
    return results
