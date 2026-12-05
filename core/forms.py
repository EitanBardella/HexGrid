"""Rellenar formularios (AcroForm) y anotación rápida: texto libre, resaltados y marcas ✓ / ✗ sobre cualquier PDF.

Dos mundos que conviven en el mismo archivo de salida:
  * Campos interactivos (`page.widgets()`): se listan con su valor actual y se pueden cambiar (texto, casillas,
    combos, listas y grupos de opciones). Al guardar se pueden «aplanar» (`Document.bake`): los datos quedan como
    contenido fijo de la página y ya no se pueden alterar.
  * Anotaciones rápidas, para formularios escaneados sin campos: texto (Helvetica estándar, buscable), resaltado
    semitransparente y marcas ✓ / ✗ dibujadas con trazos vectoriales (no dependen de ninguna fuente).

Las posiciones de las anotaciones son fracciones (0..1) de la página *tal como se ve* (origen arriba-izquierda), igual
que Firmar y Censurar: no dependen de la resolución ni de la rotación de la página. Sin dependencias de Qt.
"""
from __future__ import annotations

import gc
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from .metrics import PhaseFn, RunMetrics, Stopwatch, announce_save
from .ocr import OcrCancelled
from .pdf_engine import PdfError, open_pdf

ProgressFn = Callable[[int, int], None]
Rect4 = tuple[float, float, float, float]

KIND_TEXT, KIND_HIGHLIGHT, KIND_CHECK, KIND_CROSS = "text", "highlight", "check", "cross"
TEXT_BASELINE = 0.9  # la línea base del texto queda a esta fracción del cuerpo, contando desde el borde superior
LINE_HEIGHT = 1.2  # interlineado del texto libre (múltiplo del cuerpo)
HIGHLIGHT_OPACITY = 0.4
DEFAULT_TEXT_COLOR, DEFAULT_MARK_COLOR, DEFAULT_HIGHLIGHT_COLOR = "#000000", "#C62828", "#FFEB3B"
MARK_SEGMENTS: dict[str, list[list[tuple[float, float]]]] = {  # trazos dentro de un cuadrado unitario
    KIND_CHECK: [[(0.12, 0.56), (0.38, 0.83), (0.88, 0.17)]],
    KIND_CROSS: [[(0.16, 0.16), (0.84, 0.84)], [(0.84, 0.16), (0.16, 0.84)]],
}
MARK_STROKE = 0.13  # grosor del trazo respecto del lado de la marca

# tipos de campo que se editan (los botones y las firmas no)
_T_CHECK, _T_COMBO, _T_LIST, _T_RADIO, _T_TEXT = (pymupdf.PDF_WIDGET_TYPE_CHECKBOX, pymupdf.PDF_WIDGET_TYPE_COMBOBOX,
                                                  pymupdf.PDF_WIDGET_TYPE_LISTBOX, pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON,
                                                  pymupdf.PDF_WIDGET_TYPE_TEXT)
_FLAG_READONLY, _FLAG_MULTILINE, _FLAG_EDITABLE_COMBO = 1, 1 << 12, 1 << 18


# ===================================================================================================== modelos
@dataclass
class FormField:
    key: str  # identificador estable dentro del documento (para devolver los valores editados)
    name: str
    kind: str  # "text" | "check" | "radio" | "combo" | "list"
    page: int  # 0-based
    rect: Rect4  # fracciones de la página visible
    value: str | bool  # texto, opción elegida (radio/combo/lista) o marcado (casilla)
    options: list[str] = field(default_factory=list)
    read_only: bool = False
    multiline: bool = False
    editable_choice: bool = False  # combo en el que también se puede escribir
    max_len: int = 0  # 0 = sin límite


@dataclass
class Annot:
    kind: str
    page: int  # 0-based
    x: float  # texto: esquina superior izquierda · resaltado y marcas: caja (x, y, w, h)
    y: float
    w: float = 0.0
    h: float = 0.0
    text: str = ""
    size: float = 12.0  # cuerpo del texto en puntos (y tamaño de la marca)
    color: str = DEFAULT_TEXT_COLOR


@dataclass
class FillReport:
    pages: int = 0
    fields_set: int = 0
    flattened: bool = False
    texts: int = 0
    highlights: int = 0
    marks: int = 0

    def summary(self) -> str:
        def n(c: int, one: str, many: str) -> str:
            return f"{c} {one if c == 1 else many}"

        parts = []
        if self.fields_set:
            parts.append(n(self.fields_set, "campo completado", "campos completados"))
        if self.flattened:
            parts.append("formulario aplanado")
        if self.texts:
            parts.append(n(self.texts, "texto", "textos"))
        if self.highlights:
            parts.append(n(self.highlights, "resaltado", "resaltados"))
        if self.marks:
            parts.append(n(self.marks, "marca", "marcas"))
        return ", ".join(parts) or "sin cambios"


# ============================================================================================ campos del formulario
def _visible_norm(rect: pymupdf.Rect, page: pymupdf.Page) -> Rect4:
    vis = pymupdf.Rect(rect) * page.rotation_matrix
    vis.normalize()
    w, h = max(page.rect.width, 1e-6), max(page.rect.height, 1e-6)
    return (max(0.0, vis.x0 / w), max(0.0, vis.y0 / h), min(1.0, vis.x1 / w), min(1.0, vis.y1 / h))


def _checked(value) -> bool:
    return str(value).strip().lower() not in ("", "off", "false", "0", "none", "no")


def fields_from_doc(doc: pymupdf.Document) -> list[FormField]:
    """Campos editables de un documento ya abierto."""
    fields: list[FormField] = []
    radios: dict[str, FormField] = {}
    for pno, page in enumerate(doc):
        for w in page.widgets() or []:
            ftype = w.field_type
            if ftype not in (_T_TEXT, _T_CHECK, _T_COMBO, _T_LIST, _T_RADIO):
                continue  # botones y firmas digitales: no se editan acá
            flags = int(w.field_flags or 0)
            rect = _visible_norm(w.rect, page)
            name = w.field_name or f"campo{w.xref}"
            ro = bool(flags & _FLAG_READONLY)
            if ftype == _T_RADIO:
                state = w.on_state()
                group = radios.get(name)
                if group is None:
                    group = radios[name] = FormField(f"r:{name}", name, "radio", pno, rect, "", [], ro)
                    fields.append(group)
                if state and state != "Off":
                    group.options.append(str(state))
                    if _checked(w.field_value):
                        group.value = str(state)
                else:
                    group.read_only = True  # un grupo mal formado: se muestra pero no se edita
                continue
            if ftype == _T_CHECK:
                fields.append(FormField(f"w{w.xref}", name, "check", pno, rect, _checked(w.field_value), [], ro))
            elif ftype in (_T_COMBO, _T_LIST):
                opts = [str(c if isinstance(c, str) else c[-1]) for c in (w.choice_values or [])]
                fields.append(FormField(f"w{w.xref}", name, "combo" if ftype == _T_COMBO else "list", pno, rect,
                                        str(w.field_value or ""), opts, ro, False, bool(flags & _FLAG_EDITABLE_COMBO)))
            else:
                fields.append(FormField(f"w{w.xref}", name, "text", pno, rect, str(w.field_value or ""), [], ro,
                                        bool(flags & _FLAG_MULTILINE), False, int(w.text_maxlen or 0)))
    return fields


def list_fields(path: str | Path) -> list[FormField]:
    """Campos editables del PDF (vacío si no es un formulario). Lanza `PdfError` si el archivo no se puede abrir."""
    with open_pdf(path) as doc:
        return fields_from_doc(doc) if doc.is_form_pdf else []


def has_fields(path: str | Path) -> bool:
    with open_pdf(path) as doc:
        return bool(doc.is_form_pdf) and any(True for p in doc for _ in (p.widgets() or []))


# ================================================================================================ dibujo
def _hex_rgb(color: str) -> tuple[float, float, float]:
    c = (color or "#000000").lstrip("#")
    if len(c) != 6:
        c = "000000"
    return tuple(int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


_SYMBOL_FIX = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...", "€": "EUR"}


def latin1(text: str) -> str:
    """Helvetica estándar cubre Latin-1 (el español completo): lo demás se reemplaza por «?» en vez de fallar."""
    text = "".join(_SYMBOL_FIX.get(c, c) for c in text)
    return text.encode("latin-1", "replace").decode("latin-1")


def _to_page(page: pymupdf.Page, nx: float, ny: float) -> pymupdf.Point:
    """Punto (fracciones de la página visible) → coordenadas de la página sin rotar."""
    return pymupdf.Point(nx * page.rect.width, ny * page.rect.height) * page.derotation_matrix


def _draw_text(page: pymupdf.Page, a: Annot) -> None:
    for k, line in enumerate(a.text.split("\n")):
        if not line.strip():
            continue
        base = pymupdf.Point(a.x * page.rect.width, a.y * page.rect.height + a.size * (TEXT_BASELINE + LINE_HEIGHT * k))
        page.insert_text(base * page.derotation_matrix, latin1(line), fontsize=a.size, fontname="helv",
                         color=_hex_rgb(a.color), rotate=page.rotation)


def _draw_highlight(page: pymupdf.Page, a: Annot) -> None:
    p0, p1 = _to_page(page, a.x, a.y), _to_page(page, a.x + a.w, a.y + a.h)
    rect = pymupdf.Rect(p0, p1)
    rect.normalize()
    page.draw_rect(rect, color=None, fill=_hex_rgb(a.color), fill_opacity=HIGHLIGHT_OPACITY, overlay=True)


def _draw_mark(page: pymupdf.Page, a: Annot) -> None:
    side_w, side_h = a.w * page.rect.width, a.h * page.rect.height
    x0, y0 = a.x * page.rect.width, a.y * page.rect.height
    stroke = max(0.8, MARK_STROKE * min(side_w, side_h))
    for seg in MARK_SEGMENTS[a.kind]:
        pts = [pymupdf.Point(x0 + u * side_w, y0 + v * side_h) * page.derotation_matrix for u, v in seg]
        shape = page.new_shape()
        shape.draw_polyline(pts)
        shape.finish(color=_hex_rgb(a.color), fill=None, width=stroke, lineCap=1, lineJoin=1, closePath=False)
        shape.commit()


# ============================================================================================ aplicar y guardar
def _set_widget(w: pymupdf.Widget, kind: str, value) -> bool:
    try:
        if kind == "check":
            w.field_value = bool(value)
        elif kind == "radio":
            w.field_value = (str(w.on_state()) == str(value)) if value else False
        else:
            w.field_value = str(value)
        w.update()
        return True
    except Exception:  # noqa: BLE001 - un campo rebelde no debe impedir guardar el resto
        return False


def apply_changes(
    src: str | Path,
    dst: str | Path,
    values: dict[str, str | bool] | None = None,
    annots: Sequence[Annot] = (),
    flatten: bool = False,
    progress: ProgressFn | None = None,
    cancel_event: threading.Event | None = None,
    metrics: RunMetrics | None = None,
    on_phase: PhaseFn | None = None,
) -> FillReport:
    """Aplica los valores de los campos y las anotaciones y guarda `dst`. El original no se toca.

    `values` usa las claves de `FormField.key` y sólo hace falta pasar los campos que cambiaron.
    Orden: campos → aplanado (si se pidió) → anotaciones (siempre quedan como contenido fijo, encima de todo).
    """
    src, dst = Path(src), Path(dst)
    if src.resolve() == dst.resolve():
        raise PdfError("El archivo de salida no puede ser el mismo que el original.")
    values = values or {}
    if metrics is not None:
        metrics.start()
    by_page: dict[int, list[Annot]] = {}
    for a in annots:
        by_page.setdefault(a.page, []).append(a)
    report = FillReport()
    doc = open_pdf(src)
    try:
        total = report.pages = doc.page_count
        steps = total + 1
        if progress:
            progress(0, steps)
        if values:
            radios = {k[2:]: v for k, v in values.items() if k.startswith("r:")}
            for pno, page in enumerate(doc):
                if cancel_event is not None and cancel_event.is_set():
                    raise OcrCancelled
                for w in page.widgets() or []:
                    key = f"w{w.xref}"
                    ftype = w.field_type
                    if ftype == _T_RADIO and (w.field_name or f"campo{w.xref}") in radios:
                        if _set_widget(w, "radio", radios[w.field_name or f"campo{w.xref}"]):
                            report.fields_set += 1
                    elif key in values and ftype in (_T_TEXT, _T_CHECK, _T_COMBO, _T_LIST):
                        kind = "check" if ftype == _T_CHECK else "text"
                        if _set_widget(w, kind, values[key]):
                            report.fields_set += 1
        if flatten and doc.is_form_pdf:
            doc.bake(annots=False, widgets=True)  # los datos quedan como contenido fijo de la página
            report.flattened = True
        for pno in sorted(by_page):
            if cancel_event is not None and cancel_event.is_set():
                raise OcrCancelled
            if not 0 <= pno < total:
                continue
            page = doc[pno]
            for a in by_page[pno]:
                if a.kind == KIND_TEXT and a.text.strip():
                    _draw_text(page, a)
                    report.texts += 1
                elif a.kind == KIND_HIGHLIGHT and a.w > 0 and a.h > 0:
                    _draw_highlight(page, a)
                    report.highlights += 1
                elif a.kind in MARK_SEGMENTS and a.w > 0 and a.h > 0:
                    _draw_mark(page, a)
                    report.marks += 1
            if progress:
                progress(pno + 1, steps)
        if cancel_event is not None and cancel_event.is_set():
            raise OcrCancelled
        announce_save(on_phase)
        with Stopwatch(metrics):
            doc.save(str(dst), garbage=1, deflate=True)
    except BaseException:
        dst.unlink(missing_ok=True)
        raise
    finally:
        doc.close()
        gc.collect()
    if progress:
        progress(steps, steps)
    if metrics is not None:
        metrics.finish(report.pages)
    return report
