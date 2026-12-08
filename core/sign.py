"""Inserción de firma visual con coordenadas normalizadas."""
from __future__ import annotations

import io
from collections.abc import Callable, Sequence
from pathlib import Path

import pymupdf
from PIL import Image

from . import themes
from .paths import resource_path
from .pdf_engine import open_pdf

ProgressCallback = Callable[[int, int], None]

SAVED_SIGNATURE_NAME = "saved_signature.png"
_LEGACY_SIGNATURE = resource_path("assets") / SAVED_SIGNATURE_NAME  # versiones ≤ 1.2.0: dentro de la carpeta del programa


def saved_signature_path() -> Path:
    """Firma predeterminada del usuario: en su carpeta de datos (%APPDATA%\\HexGrid), nunca junto al programa.

    Si existe la firma de una versión anterior (guardada en `assets/`) y todavía no hay una nueva, se copia una vez.
    """
    path = themes.config_dir() / SAVED_SIGNATURE_NAME
    if not path.is_file() and _LEGACY_SIGNATURE.is_file():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_LEGACY_SIGNATURE.read_bytes())
        except OSError:
            pass
    return path


def has_saved_signature() -> bool:
    return saved_signature_path().is_file()


def load_saved_signature() -> bytes:
    return saved_signature_path().read_bytes()


def save_signature(png: bytes) -> Path:
    """Guarda `png` como firma predeterminada (escritura atómica). Devuelve la ruta."""
    path = saved_signature_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(png)
    tmp.replace(path)
    return path


def _read_image(image: bytes | str | Path) -> bytes:
    return image if isinstance(image, bytes) else Path(image).read_bytes()


def prepare_signature_image(
    source: bytes | str | Path,
    remove_background: bool = False,
    max_width: int = 1600,
    white_level: int = 235,
) -> bytes:
    """Devuelve un PNG RGBA recortado al contenido.

    Con `remove_background`, el blanco/gris claro (foto o escaneo) pasa a transparente
    de forma gradual, conservando el color de la tinta.
    """
    img = Image.open(io.BytesIO(_read_image(source))).convert("RGBA")
    if remove_background:
        lum = img.convert("L")
        ramp = lum.point(lambda v: 0 if v >= white_level else min(255, (white_level - v) * 3))
        alpha = Image.eval(img.getchannel("A"), lambda a: a)
        alpha = Image.composite(ramp, Image.new("L", img.size, 0), alpha.point(lambda a: 255 if a else 0))
        img.putalpha(alpha)
    bbox = img.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    if bbox is None:
        raise ValueError("No se detectó ninguna firma en la imagen.")
    img = img.crop(bbox)
    if img.width > max_width:
        img = img.resize((max_width, round(img.height * max_width / img.width)), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def insert_signature(
    src: str | Path,
    dst: str | Path,
    image: bytes | str | Path,
    pages: Sequence[int],
    rect_norm: tuple[float, float, float, float],
    progress: ProgressCallback | None = None,
) -> int:
    """Estampa la firma en `pages` (base 1). Devuelve cuántas páginas firmó.

    `rect_norm` = (x0, y0, x1, y1) en 0..1 con origen arriba-izquierda de la página *tal como se ve*
    (independiente de resolución y rotación). Se respeta x0, y0 y el ancho (x1-x0); el alto se
    deriva de la proporción de la imagen, de modo que la firma nunca se deforma aunque las
    páginas tengan distinto tamaño.
    """
    x0, y0, x1, y1 = rect_norm
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise ValueError("Coordenadas normalizadas fuera de rango.")
    if not pages:
        raise ValueError("No hay páginas donde firmar.")
    data = _read_image(image)
    iw, ih = Image.open(io.BytesIO(data)).size
    aspect = ih / iw

    with open_pdf(src) as doc:
        for done, number in enumerate(pages, start=1):
            if not 1 <= number <= doc.page_count:
                raise ValueError(f"Página fuera de rango: {number}")
            page = doc[number - 1]
            r = page.rect  # tamaño visible (ya considera la rotación)
            w = (x1 - x0) * r.width
            h = w * aspect
            if h > r.height:  # páginas más bajas que la de referencia
                w, h = w * r.height / h, r.height
            left = r.x0 + x0 * r.width
            top = min(r.y0 + y0 * r.height, r.y1 - h)
            rect = pymupdf.Rect(left, top, left + w, top + h)
            rect = (rect * page.derotation_matrix).normalize()
            page.insert_image(
                rect, stream=data, keep_proportion=False, overlay=True, rotate=page.rotation
            )
            if progress:
                progress(done, len(pages))
        doc.save(str(dst), garbage=3, deflate=True)
    return len(pages)
