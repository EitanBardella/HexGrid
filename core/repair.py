"""Reparar PDF: abre archivos dañados, truncados o con la tabla `xref` rota y los reescribe sanos en un archivo nuevo.

Estrategia, de menor a mayor esfuerzo:
  1. Abrir con PyMuPDF, que reconstruye solo la tabla `xref` (`doc.is_repaired`) y tolera basura antes de la cabecera.
  2. Comprobar página por página que se pueda leer y dibujar. Las que fallan se descartan; las que se dibujan con
     avisos del motor (streams parcialmente rotos) se conservan, pero se informan.
  3. Reescribir (`garbage=3, deflate=True, clean=True`). Si el guardado completo falla, se rescata página por página en un
     PDF nuevo con todo lo que se pueda leer.
Si no se recupera ninguna página no se deja ningún archivo. Sin dependencias de Qt.
"""
from __future__ import annotations

import gc
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from .metrics import PhaseFn, RunMetrics, Stopwatch, announce_save
from .ocr import OcrCancelled
from .pdf_engine import PdfError, format_size

ProgressFn = Callable[[int, int], None]
PROBE_DPI = 12  # resolución de la prueba de lectura: sólo hace falta interpretar la página, no verla bien


@dataclass
class RepairReport:
    total: int = 0  # páginas que el motor encontró en el origen
    recovered: int = 0  # páginas del archivo nuevo
    skipped: list[int] = field(default_factory=list)  # n.º (1-based) de las páginas ilegibles que se omitieron
    warned: list[int] = field(default_factory=list)  # páginas conservadas pero con avisos (contenido posiblemente incompleto)
    rebuilt: bool = False  # hubo que reconstruir la estructura interna (xref)
    rescued: bool = False  # se rescató página por página en vez de guardar el documento entero
    cut_off: bool = False  # el archivo estaba cortado: se rearmó el árbol de páginas con las que quedaban
    size_before: int = 0
    size_after: int = 0

    @property
    def complete(self) -> bool:
        return not self.skipped

    def summary(self) -> str:
        """Texto breve para el estado de la interfaz."""
        if self.skipped:
            nums = ", ".join(str(n) for n in self.skipped[:12]) + ("…" if len(self.skipped) > 12 else "")
            core = f"se recuperaron {self.recovered} de {self.total} páginas; se omitieron las dañadas ({nums})"
        else:
            core = f"se recuperaron las {self.total} páginas" if self.total != 1 else "se recuperó la página"
        extra = []
        if self.cut_off:
            extra.append("el archivo estaba cortado: sólo quedaban esas páginas")
        elif self.rebuilt:
            extra.append("estructura interna reconstruida")
        if self.warned:
            extra.append(f"{len(self.warned)} con avisos")
        return core + (f" ({'; '.join(extra)})" if extra else "")


def _check(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise OcrCancelled


def _open_damaged(src: Path) -> tuple[pymupdf.Document, bool]:
    """Abre el archivo tal cual; si no se puede, descarta lo que haya antes de la cabecera `%PDF-` y reintenta."""
    try:
        doc = pymupdf.open(str(src))
        if doc.page_count > 0 or doc.needs_pass:
            return doc, False
        doc.close()
    except Exception:  # noqa: BLE001 - PyMuPDF lanza varios tipos
        pass
    data = src.read_bytes()
    start = data.find(b"%PDF-")
    if start < 0:
        raise PdfError(f"«{src.name}» no parece un PDF: no se encontró la cabecera del formato.")
    data = data[start:]
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
        if doc.page_count > 0:
            return doc, False
        doc.close()
    except Exception:  # noqa: BLE001
        pass
    patched = _graft_page_tree(data)  # truncado: falta el catálogo / árbol de páginas
    if patched is not None:
        try:
            doc = pymupdf.open(stream=patched, filetype="pdf")
            if doc.page_count > 0:
                return doc, True
            doc.close()
        except Exception:  # noqa: BLE001
            pass
    raise PdfError(f"No se pudo leer «{src.name}», ni siquiera reconstruyéndolo: no quedan páginas recuperables.")


_PAGE_OBJ = re.compile(rb"(\d+)\s+(\d+)\s+obj\b(?:(?!endobj).){0,4000}?/Type\s*/Page(?![A-Za-z])", re.S)


def _graft_page_tree(data: bytes) -> bytes | None:
    """Si el archivo quedó cortado y perdió el catálogo y el árbol de páginas, los vuelve a escribir al final.

    Busca los objetos `/Type /Page` que sobrevivan, agrega un `/Pages` que los reúne y un `/Catalog` nuevo, y deja que
    MuPDF reconstruya la tabla de objetos al abrirlo. Devuelve None si no hay ninguna página en los bytes.
    """
    end = data.rfind(b"endobj")
    if end < 0:
        return None
    data = data[:end + 6]  # el último objeto cortado a medias (un stream sin cerrar) se descarta: no se puede pegar nada detrás
    pages = [(int(m.group(1)), int(m.group(2))) for m in _PAGE_OBJ.finditer(data)]
    if not pages:
        return None
    top = max((int(m.group(1)) for m in re.finditer(rb"(?m)^\s*(\d+)\s+\d+\s+obj\b", data)), default=0)
    pages_no, root_no = top + 1, top + 2
    kids = b" ".join(b"%d %d R" % p for p in pages)
    tail = (b"\n%d 0 obj\n<< /Type /Pages /Kids [%s] /Count %d >>\nendobj\n" % (pages_no, kids, len(pages))
            + b"%d 0 obj\n<< /Type /Catalog /Pages %d 0 R >>\nendobj\n" % (root_no, pages_no)
            + b"trailer\n<< /Root %d 0 R /Size %d >>\n%%%%EOF\n" % (root_no, root_no + 1))
    return data + tail


def _probe_page(doc: pymupdf.Document, index: int) -> tuple[bool, bool]:
    """(legible, con_avisos): carga y dibuja la página en baja resolución, mirando los avisos del motor."""
    pymupdf.TOOLS.reset_mupdf_warnings()
    try:
        page = doc.load_page(index)
        page.get_pixmap(dpi=PROBE_DPI, alpha=False)
        page.get_text("text")
    except Exception:  # noqa: BLE001
        return False, False
    finally:
        pymupdf.TOOLS.store_shrink(100)
    warnings = pymupdf.TOOLS.mupdf_warnings() or ""
    bad = any(w in warnings.lower() for w in ("error", "cannot", "invalid", "corrupt", "truncated"))
    return True, bad


def repair_pdf(
    src: str | Path,
    dst: str | Path,
    progress: ProgressFn | None = None,
    cancel_event: threading.Event | None = None,
    metrics: RunMetrics | None = None,
    on_phase: PhaseFn | None = None,
) -> RepairReport:
    """Crea `dst` con lo que se pueda recuperar de `src`. Devuelve el informe; lanza `PdfError` si no hay nada que rescatar."""
    src, dst = Path(src), Path(dst)
    if src.resolve() == dst.resolve():
        raise PdfError("El archivo de salida no puede ser el mismo que el original.")
    if metrics is not None:
        metrics.start()
    report = RepairReport(size_before=src.stat().st_size)
    doc, report.cut_off = _open_damaged(src)
    try:
        if doc.needs_pass:
            raise PdfError(f"«{src.name}» está protegido con contraseña: desbloquealo primero.")
        report.rebuilt = bool(getattr(doc, "is_repaired", False))
        total = report.total = doc.page_count
        if total == 0:
            raise PdfError("No se encontró ninguna página recuperable en el archivo.")
        good: list[int] = []
        if progress:
            progress(0, total)
        for i in range(total):
            _check(cancel_event)
            ok, warned = _probe_page(doc, i)
            if ok:
                good.append(i)
                if warned:
                    report.warned.append(i + 1)
            else:
                report.skipped.append(i + 1)
            if progress:
                progress(i + 1, total)
        if not good:
            raise PdfError("Ninguna de las páginas se pudo leer: el archivo está demasiado dañado.")
        _check(cancel_event)
        announce_save(on_phase)
        with Stopwatch(metrics):
            _write(doc, good, dst, report)
        report.recovered = _verify(dst)
        if report.recovered < len(good) and not report.rescued:  # el archivo guardado no abre completo: último recurso
            dst.unlink(missing_ok=True)
            _rescue(doc, good, dst, report)
            report.recovered = _verify(dst)
        if report.recovered == 0:
            raise PdfError("El archivo reparado no se pudo leer: el original está demasiado dañado.")
        report.size_after = dst.stat().st_size
    except BaseException:
        dst.unlink(missing_ok=True)
        raise
    finally:
        doc.close()
        gc.collect()
    if metrics is not None:
        metrics.finish(report.recovered)
    return report


def _write(doc: pymupdf.Document, good: list[int], dst: Path, report: RepairReport) -> None:
    """Guarda el documento entero (sin las páginas ilegibles); si el guardado falla, rescata página por página."""
    try:
        if len(good) < doc.page_count:
            doc.select(good)
        doc.save(str(dst), garbage=3, deflate=True, clean=True)
    except Exception:  # noqa: BLE001 - un stream roto puede impedir el guardado completo
        dst.unlink(missing_ok=True)
        _rescue(doc, good, dst, report)


def _rescue(doc: pymupdf.Document, good: list[int], dst: Path, report: RepairReport) -> None:
    """Copia cada página legible a un PDF nuevo; las que fallan al copiarse se omiten e informan."""
    out = pymupdf.open()
    report.rescued = True
    # tras `select`, las páginas válidas ocupan las primeras posiciones; si no hubo selección son las originales
    count = doc.page_count
    positions = range(count) if len(good) == count else good
    skipped_now: list[int] = []
    try:
        for pos, orig in zip(positions, good):
            try:
                out.insert_pdf(doc, from_page=pos, to_page=pos)
            except Exception:  # noqa: BLE001
                skipped_now.append(orig + 1)
        if out.page_count == 0:
            raise PdfError("No se pudo copiar ninguna página: el archivo está demasiado dañado.")
        try:
            out.set_metadata(doc.metadata or {})
        except Exception:  # noqa: BLE001 - los metadatos dañados no deben impedir el rescate
            pass
        out.save(str(dst), garbage=3, deflate=True, clean=True)
    finally:
        out.close()
    report.skipped = sorted(set(report.skipped) | set(skipped_now))


def _verify(dst: Path) -> int:
    """Reabre el archivo nuevo y devuelve cuántas páginas se leen bien (el resultado tiene que ser sano de verdad)."""
    try:
        check = pymupdf.open(str(dst))
    except Exception:  # noqa: BLE001
        return 0
    n = 0
    try:
        for i in range(check.page_count):
            try:
                check.load_page(i).get_pixmap(dpi=PROBE_DPI, alpha=False)
                n += 1
            except Exception:  # noqa: BLE001
                pass
        pymupdf.TOOLS.store_shrink(100)
    finally:
        check.close()
    return n


def describe(report: RepairReport) -> str:
    """Una línea con el tamaño antes/después."""
    return f"{format_size(report.size_before)} → {format_size(report.size_after)}"
