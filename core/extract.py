"""Extracción de texto (plano / Markdown) e imágenes incrustadas."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .pdf_engine import open_pdf, unique_path

ProgressCallback = Callable[[int, int], None]

BULLETS = ("•", "·", "▪", "◦", "–", "-", "*")
MIN_CHARS_PER_PAGE = 10  # menos que esto = la página casi no tiene capa de texto


@dataclass(frozen=True)
class TextResult:
    text: str
    pages: int
    chars: int
    pages_with_text: int
    looks_scanned: bool  # parece un escaneo: sin (o casi sin) capa de texto
    fmt: str


def _clean(s: str) -> str:
    return re.sub(r"[ \t]+", " ", s).strip()


def _parse_blocks(page) -> list[tuple[float, list[str]]]:
    """Bloques de texto en orden de lectura: (tamaño de fuente máximo, líneas limpias)."""
    out = []
    for b in page.get_text("dict", sort=True)["blocks"]:
        if b.get("type") != 0:
            continue
        lines, size = [], 0.0
        for line in b["lines"]:
            txt = _clean("".join(sp["text"] for sp in line["spans"]))
            if txt:
                lines.append(txt)
                size = max(size, max(sp["size"] for sp in line["spans"]))
        if lines:
            out.append((size, lines))
    return out


def _is_heading_candidate(size: float, body: float, lines: list[str]) -> bool:
    return bool(body) and size / body >= 1.12 and len(lines) <= 2 and len(" ".join(lines)) <= 140


def _heading_levels(blocks_by_page, body: float) -> dict[float, int]:
    """Niveles por rango de tamaño: el más grande = «#», el siguiente = «##», etc. (máx. 4)."""
    sizes = {round(size * 2) / 2 for blocks in blocks_by_page for size, lines in blocks
             if _is_heading_candidate(size, body, lines)}
    return {size: min(i + 1, 4) for i, size in enumerate(sorted(sizes, reverse=True))}


def _body_size(blocks_by_page) -> float:
    """Tamaño de fuente más usado (ponderado por caracteres): se toma como texto normal."""
    counts: Counter[float] = Counter()
    for blocks in blocks_by_page:
        for size, lines in blocks:
            counts[round(size, 1)] += sum(len(l) for l in lines)
    return counts.most_common(1)[0][0] if counts else 11.0


def _render_md(blocks, body: float, levels: dict[float, int]) -> list[str]:
    out: list[str] = []
    for size, lines in blocks:
        joined = " ".join(lines)
        if _is_heading_candidate(size, body, lines):
            out.append("#" * levels[round(size * 2) / 2] + " " + joined)
        elif all(l.startswith(BULLETS) for l in lines):
            out.append("\n".join("- " + l.lstrip("".join(BULLETS) + " ") for l in lines))
        else:
            out.append(joined)
    return out


def _page_blocks_txt(page) -> list[str]:
    out = []
    for b in page.get_text("blocks", sort=True):
        if b[6] == 0:  # bloque de texto
            txt = "\n".join(_clean(l) for l in b[4].splitlines() if l.strip())
            if txt:
                out.append(txt)
    return out


def extract_text(
    src: str | Path,
    fmt: str = "txt",
    page_separators: bool = True,
    progress: ProgressCallback | None = None,
) -> TextResult:
    """Texto en orden de lectura. `fmt` = «txt» o «md» (encabezados por tamaño de fuente relativo)."""
    if fmt not in ("txt", "md"):
        raise ValueError("Formato no soportado.")
    parts: list[str] = []
    chars = with_text = 0
    with open_pdf(src) as doc:
        total = doc.page_count
        parsed, body, levels = [], 0.0, {}
        if fmt == "md":  # 1.ª pasada: leer bloques y fijar tamaño normal y niveles de encabezado
            parsed = [_parse_blocks(page) for page in doc]
            body = _body_size(parsed)
            levels = _heading_levels(parsed, body)
        for i, page in enumerate(doc, start=1):
            blocks = _render_md(parsed[i - 1], body, levels) if fmt == "md" else _page_blocks_txt(page)
            n = sum(len(re.sub(r"\s", "", b)) for b in blocks)
            chars += n
            with_text += n >= MIN_CHARS_PER_PAGE
            sep = ""
            if page_separators and i > 1:
                sep = f"---\n\n<!-- Página {i} -->\n\n" if fmt == "md" else f"----- Página {i} -----\n\n"
            parts.append(sep + "\n\n".join(blocks))
            if progress:
                progress(i, total)
    text = "\n\n".join(p for p in parts if p.strip()).strip() + "\n"
    scanned = total > 0 and with_text / total < 0.2
    return TextResult(text if chars else "", total, chars, with_text, scanned, fmt)


# ------------------------------------------------------------------ imágenes
@dataclass(frozen=True)
class ImageRef:
    xref: int
    page: int  # base 1
    width: int
    height: int


def list_images(src: str | Path) -> list[ImageRef]:
    """Todas las apariciones de imágenes embebidas (una por página y xref)."""
    refs: list[ImageRef] = []
    with open_pdf(src) as doc:
        for number, page in enumerate(doc, start=1):
            seen_on_page: set[int] = set()
            for img in page.get_images(full=True):
                xref = img[0]
                if xref not in seen_on_page:
                    seen_on_page.add(xref)
                    refs.append(ImageRef(xref, number, img[2], img[3]))
    return refs


def select_images(refs: list[ImageRef], skip_duplicates: bool = True, min_size: int = 0) -> list[ImageRef]:
    """Aplica el filtro de tamaño mínimo (ambos lados) y, opcionalmente, deduplica por xref."""
    out, seen = [], set()
    for r in refs:
        if min_size and (r.width < min_size or r.height < min_size):
            continue
        if skip_duplicates:
            if r.xref in seen:
                continue
            seen.add(r.xref)
        out.append(r)
    return out


def extract_images(
    src: str | Path,
    out_dir: str | Path,
    selection: list[ImageRef],
    progress: ProgressCallback | None = None,
) -> list[str]:
    """Guarda cada imagen tal como está embebida (formato y resolución originales)."""
    if not selection:
        raise ValueError("No hay imágenes para extraer.")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    results: list[str] = []
    with open_pdf(src) as doc:
        for i, ref in enumerate(selection, start=1):
            data = doc.extract_image(ref.xref)
            if data and data.get("image"):
                ext = {"jpeg": "jpg"}.get(data["ext"], data["ext"])
                target = unique_path(out / f"{Path(src).stem}_p{ref.page:03d}_x{ref.xref}.{ext}")
                target.write_bytes(data["image"])
                results.append(str(target))
            if progress:
                progress(i, len(selection))
    return results
