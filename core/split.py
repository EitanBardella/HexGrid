"""Extracción por rangos o división individual."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path

import pymupdf

from .pdf_engine import open_pdf, unique_path

ProgressCallback = Callable[[int, int], None]
Range = tuple[int, int]


def parse_ranges(spec: str, page_count: int) -> list[Range]:
    """Convierte «1-3, 5, 8-10» en [(1,3),(5,5),(8,10)] (base 1, inclusivo)."""
    ranges: list[Range] = []
    for part in spec.replace(" ", "").split(","):
        if not part:
            continue
        try:
            a, _, b = part.partition("-")
            start = int(a)
            end = int(b) if b else start
        except ValueError as exc:
            raise ValueError(f"Rango inválido: «{part}»") from exc
        if not (1 <= start <= end <= page_count):
            raise ValueError(f"Fuera de límites (1-{page_count}): «{part}»")
        ranges.append((start, end))
    if not ranges:
        raise ValueError("No se indicó ningún rango.")
    return ranges


def expand_pages(ranges: Iterable[Range]) -> list[int]:
    """Páginas (base 1) de los rangos, sin repetir y respetando el orden indicado."""
    seen: dict[int, None] = {}
    for start, end in ranges:
        for p in range(start, end + 1):
            seen.setdefault(p)
    return list(seen)


def format_ranges(pages: Iterable[int]) -> str:
    """Inverso de parse_ranges: [1,2,3,5,8,9] -> «1-3, 5, 8-9»."""
    out: list[str] = []
    run: list[int] = []
    for p in sorted(set(pages)):
        if run and p == run[-1] + 1:
            run.append(p)
            continue
        if run:
            out.append(f"{run[0]}-{run[-1]}" if len(run) > 1 else str(run[0]))
        run = [p]
    if run:
        out.append(f"{run[0]}-{run[-1]}" if len(run) > 1 else str(run[0]))
    return ", ".join(out)


def extract_pages(
    path: str | Path, pages: list[int], output: str | Path, progress: ProgressCallback | None = None
) -> str:
    """Guarda en `output` un único PDF con las páginas indicadas (base 1, en ese orden)."""
    if not pages:
        raise ValueError("No hay páginas seleccionadas.")
    with open_pdf(path) as doc:
        if max(pages) > doc.page_count or min(pages) < 1:
            raise ValueError("Páginas fuera de rango.")
        doc.select([p - 1 for p in pages])
        doc.save(str(output), garbage=3, deflate=True)
    if progress:
        progress(1, 1)
    return str(output)


def split_by_ranges(
    path: str | Path,
    spec: str | list[Range],
    output_dir: str | Path,
    progress: ProgressCallback | None = None,
) -> list[str]:
    """Genera un PDF por cada rango. Nunca pisa archivos existentes."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(path).stem
    results: list[str] = []
    with open_pdf(path) as src:
        ranges = parse_ranges(spec, src.page_count) if isinstance(spec, str) else list(spec)
        w = len(str(src.page_count))
        for i, (start, end) in enumerate(ranges, start=1):
            tag = f"{start:0{w}d}" if start == end else f"{start:0{w}d}-{end:0{w}d}"
            target = unique_path(out_dir / f"{stem}_p{tag}.pdf")
            part = pymupdf.open()
            try:
                part.insert_pdf(src, from_page=start - 1, to_page=end - 1)
                part.save(str(target), garbage=3, deflate=True)
            finally:
                part.close()
            results.append(str(target))
            if progress:
                progress(i, len(ranges))
    return results


def split_individual(
    path: str | Path, output_dir: str | Path, progress: ProgressCallback | None = None
) -> list[str]:
    with open_pdf(path) as src:
        pages = src.page_count
    return split_by_ranges(path, [(p, p) for p in range(1, pages + 1)], output_dir, progress)


HALF_VERTICAL, HALF_HORIZONTAL = "vertical", "horizontal"


def split_halves(path: str | Path, output: str | Path, direction: str = HALF_VERTICAL,
                 progress: ProgressCallback | None = None) -> int:
    """Parte cada página en dos, en orden de lectura: izquierda→derecha (vertical) o arriba→abajo (horizontal).

    Cada mitad es una copia de la página con el área visible recortada (el contenido pesado se comparte,
    por eso el archivo no se duplica). Devuelve la cantidad de páginas del resultado.
    """
    from .crop import set_visible_rect

    if direction not in (HALF_VERTICAL, HALF_HORIZONTAL):
        raise ValueError("Dirección de corte inválida.")
    first, second = (((0, 0, 0.5, 1), (0.5, 0, 1, 1)) if direction == HALF_VERTICAL
                     else ((0, 0, 1, 0.5), (0, 0.5, 1, 1)))
    with open_pdf(path) as doc:
        total = doc.page_count
        for i in range(total - 1, -1, -1):  # de atrás hacia adelante para no alterar los índices pendientes
            doc.fullcopy_page(i, i + 1 if i + 1 < doc.page_count else -1)  # -1 = al final
            set_visible_rect(doc, doc[i], first)
            set_visible_rect(doc, doc[i + 1], second)
            if progress:
                progress(total - i, total)
        doc.save(str(output), garbage=3, deflate=True)
    return total * 2


def _build_part(src: pymupdf.Document, first: int, last: int) -> bytes:
    part = pymupdf.open()
    try:
        part.insert_pdf(src, from_page=first, to_page=last)
        return part.tobytes(garbage=3, deflate=True)
    finally:
        part.close()


def split_by_size(
    path: str | Path,
    output_dir: str | Path,
    max_mb: float,
    progress: ProgressCallback | None = None,
) -> tuple[list[str], list[int]]:
    """Agrupa páginas consecutivas en partes que no superen `max_mb` MB.

    Devuelve (archivos creados, páginas — base 1 — que por sí solas ya exceden el límite).
    """
    if max_mb <= 0:
        raise ValueError("El peso máximo debe ser mayor que cero.")
    limit = int(max_mb * 1024 * 1024)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(path).stem
    files: list[str] = []
    oversize: list[int] = []
    with open_pdf(path) as src:
        n = src.page_count
        single = [len(_build_part(src, i, i)) for i in range(n)]  # peso de cada página sola (estimación)
        i = 0
        while i < n:
            j, est = i, 0
            while j < n and (j == i or est + single[j] <= limit):  # crece mientras la suma estimada entre
                est += single[j]
                j += 1
            data = _build_part(src, i, j - 1)
            while len(data) > limit and j - i > 1:  # la estimación es aproximada: se verifica el peso real
                j -= 1
                data = _build_part(src, i, j - 1)
            if len(data) > limit:
                oversize.append(i + 1)  # una sola página ya excede el límite: se guarda igual, pero se avisa
            target = unique_path(out_dir / f"{stem}_parte_{len(files) + 1}.pdf")
            target.write_bytes(data)
            files.append(str(target))
            i = j
            if progress:
                progress(i, n)
    return files, oversize
