"""Diagnóstico y limpieza: metadatos, formularios/anotaciones y estructura interna."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .pdf_engine import open_pdf

ProgressCallback = Callable[[int, int], None]

METADATA_FIELDS = ("title", "author", "subject", "keywords", "creator", "producer", "creationDate", "modDate")
KEEP_ALWAYS = ("format", "encryption")  # no son metadatos editables


@dataclass(frozen=True)
class Diagnosis:
    path: str
    name: str
    size_bytes: int
    pages: int
    metadata: dict[str, str] = field(default_factory=dict)  # sólo campos de METADATA_FIELDS
    has_xmp: bool = False
    annotations: int = 0
    form_fields: int = 0
    attachments: int = 0


@dataclass(frozen=True)
class SanitizeReport:
    metadata_fields: int = 0  # campos de metadatos que tenían valor
    xmp_removed: bool = False
    annotations_flattened: int = 0
    fields_flattened: int = 0
    attachments_removed: int = 0
    size_before: int = 0
    size_after: int = 0


def _count_annots_and_fields(doc) -> tuple[int, int]:
    annots = widgets = 0
    for page in doc:
        annots += sum(1 for _ in page.annots() or [])
        widgets += sum(1 for _ in page.widgets() or [])
    return annots, widgets


def _attachment_count(doc) -> int:
    names = len(doc.embfile_names())
    file_annots = sum(1 for page in doc for a in (page.annots() or []) if a.type[0] == 17)  # FileAttachment
    return names + file_annots


def _has_xmp(doc) -> bool:
    try:
        return bool(doc.get_xml_metadata())
    except Exception:  # noqa: BLE001
        return False


def diagnose(path: str | Path) -> Diagnosis:
    p = Path(path)
    with open_pdf(p) as doc:
        meta = {k: (doc.metadata or {}).get(k) or "" for k in METADATA_FIELDS}
        annots, widgets = _count_annots_and_fields(doc)
        return Diagnosis(str(p), p.name, p.stat().st_size, doc.page_count, meta, _has_xmp(doc),
                         annots, widgets, _attachment_count(doc))


def format_pdf_date(value: str) -> str:
    """«D:20240131154500+01'00'» -> «2024-01-31 15:45»; si no se entiende, devuelve el texto tal cual."""
    v = value[2:] if value.startswith("D:") else value
    if len(v) >= 8 and v[:8].isdigit():
        out = f"{v[0:4]}-{v[4:6]}-{v[6:8]}"
        if len(v) >= 12 and v[8:12].isdigit():
            out += f" {v[8:10]}:{v[10:12]}"
        return out
    return value


def sanitize_pdf(
    src: str | Path,
    dst: str | Path,
    remove_metadata: bool = True,
    flatten: bool = True,
    clean_structure: bool = True,
    progress: ProgressCallback | None = None,
) -> SanitizeReport:
    """Escribe una copia limpia en `dst` (el original no se toca)."""
    if not (remove_metadata or flatten or clean_structure):
        raise ValueError("Elegí al menos una opción de limpieza.")
    before = Path(src).stat().st_size
    steps = sum([remove_metadata, flatten, clean_structure]) + 1
    done = 0

    def tick() -> None:
        nonlocal done
        done += 1
        if progress:
            progress(done, steps)

    meta_fields = n_annots = n_fields = n_attach = 0
    xmp = False
    with open_pdf(src) as doc:
        if flatten:
            n_annots, n_fields = _count_annots_and_fields(doc)
            if n_annots or n_fields:
                doc.bake(annots=True, widgets=True)
            tick()
        if clean_structure:
            n_attach = _attachment_count(doc)
            for name in list(doc.embfile_names()):
                doc.embfile_del(name)
            for page in doc:  # adjuntos en forma de anotación (si no se aplanaron ya)
                for annot in list(page.annots() or []):
                    if annot.type[0] == 17:
                        page.delete_annot(annot)
            tick()
        if remove_metadata:
            current = doc.metadata or {}
            meta_fields = sum(1 for k in METADATA_FIELDS if current.get(k))
            xmp = _has_xmp(doc)
            doc.set_metadata({})
            doc.del_xml_metadata()
            tick()
        opts = {"garbage": 4, "deflate": True, "clean": True} if clean_structure else {"garbage": 1, "deflate": True}
        doc.save(str(dst), **opts)
        tick()
    return SanitizeReport(meta_fields, xmp, n_annots, n_fields, n_attach, before, Path(dst).stat().st_size)
