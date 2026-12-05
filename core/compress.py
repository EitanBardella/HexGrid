"""Compresión real: downsampling + recompresión JPEG de imágenes embebidas."""
from __future__ import annotations

import io
import math
import shutil
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from PIL import Image

from .pdf_engine import open_pdf


@dataclass(frozen=True)
class Preset:
    key: str
    label: str
    description: str
    dpi: int  # resolución objetivo de las imágenes
    quality: int  # calidad JPEG 1-100


PRESETS: dict[str, Preset] = {
    "low": Preset("low", "Baja (alta calidad)",
                  "Limpia metadatos, sin pérdida\n175 DPI · JPEG 85", 175, 85),
    "medium": Preset("medium", "Media (recomendada)",
                     "Equilibrio entre peso y nitidez\n120 DPI · JPEG 75", 120, 75),
    "high": Preset("high", "Máxima (menor peso)",
                   "Agresiva, para muchas imágenes\n80 DPI · JPEG 55", 80, 55),
}


def _effective_dpi(doc: pymupdf.Document) -> dict[int, float]:
    """xref de imagen -> DPI efectivo máximo con el que se muestra (invariante a rotaciones de 90°)."""
    dpi: dict[int, float] = {}
    for page in doc:
        for info in page.get_image_info(xrefs=True):
            xref, bbox = info.get("xref", 0), pymupdf.Rect(info["bbox"])
            if not xref or bbox.is_empty:
                continue
            area_px = info["width"] * info["height"]
            area_in = (bbox.width / 72) * (bbox.height / 72)
            dpi[xref] = max(dpi.get(xref, 0.0), math.sqrt(area_px / area_in))
    return dpi


def _resample_images(doc: pymupdf.Document, target_dpi: int, quality: int) -> int:
    """Baja cada imagen a `target_dpi` exactos con Pillow (LANCZOS) y la recodifica como JPEG.

    Omite imágenes con máscara de transparencia o bitonales. Devuelve cuántas reemplazó.
    """
    dpis = _effective_dpi(doc)
    replaced = 0
    done: set[int] = set()
    for page in doc:
        for img in page.get_images(full=True):
            xref, smask = img[0], img[1]
            if xref in done or smask or dpis.get(xref, 0) <= target_dpi * 1.02:
                continue
            done.add(xref)
            try:
                data = doc.extract_image(xref)
                if not data or data.get("bpc") == 1 or data.get("smask"):
                    continue
                pil = Image.open(io.BytesIO(data["image"]))
                if pil.mode in ("RGBA", "LA", "P"):
                    pil = pil.convert("RGBA")
                    flat = Image.new("RGB", pil.size, "white")
                    flat.paste(pil, mask=pil.getchannel("A"))
                    pil = flat
                elif pil.mode not in ("L", "RGB"):
                    pil = pil.convert("RGB")
                scale = target_dpi / dpis[xref]
                size = (max(1, round(pil.width * scale)), max(1, round(pil.height * scale)))
                pil = pil.resize(size, Image.Resampling.LANCZOS)
                out = io.BytesIO()
                pil.save(out, "JPEG", quality=quality, optimize=True)
                if out.tell() >= len(doc.xref_stream_raw(xref)):
                    continue  # no mejora el peso: se deja el original
                page.replace_image(xref, stream=out.getvalue())
                replaced += 1
            except Exception:  # noqa: BLE001 - una imagen rara no debe abortar el archivo
                continue
    return replaced


def compress_pdf(src: str | Path, dst: str | Path, preset: Preset | str = "medium") -> tuple[int, int]:
    """Comprime `src` en `dst`. Devuelve (bytes_antes, bytes_después).

    Si el resultado no fuera más liviano, `dst` es una copia del original (nunca crece).
    """
    p = PRESETS[preset] if isinstance(preset, str) else preset
    before = Path(src).stat().st_size
    with open_pdf(src) as doc:
        # Metadatos y miniaturas embebidas; se conservan adjuntos, links y formularios.
        doc.scrub(
            metadata=True, xml_metadata=True, thumbnails=True,
            attached_files=False, embedded_files=False, clean_pages=False,
            hidden_text=False, javascript=False, redactions=False, remove_links=False,
            reset_fields=False, reset_responses=False,
        )
        # 1) Remuestreo exacto con Pillow (LANCZOS) a los DPI del preset.
        _resample_images(doc, p.dpi, p.quality)
        # 2) Red de seguridad de MuPDF para lo que Pillow omitió (p. ej. imágenes con transparencia).
        doc.rewrite_images(dpi_threshold=p.dpi + 1, dpi_target=p.dpi, quality=p.quality)
        doc.save(str(dst), garbage=4, deflate=True, clean=True, use_objstms=True)
    after = Path(dst).stat().st_size
    if after >= before:
        shutil.copyfile(src, dst)
        after = before
    return before, after


def savings_percent(before: int, after: int) -> int:
    return round((1 - after / before) * 100) if before else 0
