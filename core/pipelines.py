"""Recetas (pipelines): secuencias de pasos que encadenan las funciones de `core/` sin intervención manual.

Una receta es un nombre, un sufijo para el archivo final y una lista de pasos con parámetros. Al ejecutarla
cada archivo recorre los pasos en orden (salvo «Unir», que junta todo en uno) dentro de una carpeta temporal:
los intermedios se descartan solos y sólo queda el resultado final, junto al original y con el sufijo elegido.
Los originales no se modifican nunca.

Este módulo no depende de Qt. Las recetas viven en `%APPDATA%\\HexGrid\\recipes.json`.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from . import md_pdf, output, themes
from .compress import PRESETS as COMPRESS_PRESETS
from .compress import compress_pdf
from .merge import merge_pdfs
from .ocr import OcrCancelled, build_searchable_pdf
from .organize import detect_blank_pages, organize_pdf
from .pdf_engine import PdfError, format_size, open_pdf, unique_path
from .repair import repair_pdf
from .sanitize import sanitize_pdf
from .security import protect_pdf
from .split import split_halves
from .stamp import POSITION_NAMES, WatermarkSpec, NumberingSpec, apply_stamps, validate
from .study_scan import MODE_BW, MODE_GRAY, clean_scan_pdf, dark_mode_pdf, nup_pdf

ProgressFn = Callable[[int, int, str], None]  # hechos, total, mensaje

NUMBER_FORMATS = ["{n}", "Página {n} de {total}", "{n} / {total}"]
SUFFIX_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


# ================================================================================ definición de pasos
@dataclass(frozen=True)
class Param:
    key: str
    label: str
    kind: str  # "choice" | "float" | "int" | "bool" | "text" | "template"
    default: object
    options: tuple[tuple[object, str], ...] = ()  # (valor, texto) para "choice"
    lo: float = 0
    hi: float = 100
    step: float = 1
    suffix: str = ""
    placeholder: str = ""

    def clean(self, value):
        """Valor válido para este parámetro (cae al valor por defecto si `value` no sirve)."""
        if self.kind == "bool":
            return bool(value) if isinstance(value, (bool, int)) else self.default
        if self.kind == "choice":
            for v, _ in self.options:
                if str(v) == str(value):
                    return v
            return self.default
        if self.kind in ("float", "int"):
            try:
                n = float(value)
            except (TypeError, ValueError):
                return self.default
            if n != n:
                return self.default
            n = max(self.lo, min(self.hi, n))
            return int(round(n)) if self.kind == "int" else round(n, 3)
        if self.kind in ("text", "template"):
            return value.strip()[:120] if isinstance(value, str) else self.default
        return self.default


@dataclass(frozen=True)
class StepDef:
    key: str
    label: str
    description: str
    icon: str
    params: tuple[Param, ...]
    run: Callable[..., bool | None]  # (src(s), dst, params, ctx) → False si no hizo falta escribir (pasa el mismo archivo)
    summary: Callable[[dict], str] = lambda p: ""
    collapses: bool = False  # recibe todos los archivos y devuelve uno solo
    accepts_text: bool = False  # también acepta .md/.txt como entrada


@dataclass
class Step:
    type: str
    params: dict = field(default_factory=dict)


@dataclass
class Recipe:
    name: str
    suffix: str = "_receta"
    steps: list[Step] = field(default_factory=list)


@dataclass(frozen=True)
class Context:
    password: str | None = None
    cancelled: Callable[[], bool] | None = None  # para pasos largos (OCR) que revisan la cancelación entre páginas


# ------------------------------------------------------------------------------------- implementaciones
def _run_merge(srcs: list[Path], dst: Path, _p: dict, _ctx: Context) -> bool:
    if len(srcs) == 1:
        return False
    merge_pdfs(srcs, dst)
    return True


def _run_blank(src: Path, dst: Path, p: dict, _ctx: Context) -> bool:
    blanks = set(detect_blank_pages(src, float(p["tolerance"]) / 100))
    if not blanks:
        return False
    with open_pdf(src) as doc:
        keep = [i for i in range(doc.page_count) if i not in blanks]
    if not keep:
        raise PdfError("todas las hojas parecen en blanco")
    organize_pdf(src, dst, [(i, 0) for i in keep])
    return True


def _run_halves(src: Path, dst: Path, p: dict, _ctx: Context) -> bool:
    split_halves(src, dst, p["direction"])
    return True


def _run_nup(src: Path, dst: Path, p: dict, _ctx: Context) -> bool:
    nup_pdf(src, dst, int(p["per_sheet"]), bool(p["border"]))
    return True


def _run_dark(src: Path, dst: Path, _p: dict, ctx: Context) -> bool:
    try:
        dark_mode_pdf(src, dst, cancel_event=_CancelProbe(ctx.cancelled))
    except OcrCancelled as exc:
        raise RecipeCancelled from exc
    return True


def _run_scan(src: Path, dst: Path, p: dict, ctx: Context) -> bool:
    try:
        clean_scan_pdf([src], dst, mode=p["mode"], contrast=float(p["contrast"]), remove_shadows=bool(p["shadows"]),
                       cancel_event=_CancelProbe(ctx.cancelled))
    except OcrCancelled as exc:
        raise RecipeCancelled from exc
    return True


def _run_compress(src: Path, dst: Path, p: dict, _ctx: Context) -> bool:
    compress_pdf(src, dst, p["preset"])
    return True


def _run_sanitize(src: Path, dst: Path, p: dict, _ctx: Context) -> bool:
    sanitize_pdf(src, dst, bool(p["metadata"]), bool(p["flatten"]), bool(p["structure"]))
    return True


def _stamp_specs(p: dict) -> tuple[NumberingSpec | None, WatermarkSpec | None]:
    numbering = NumberingSpec(fmt=p["format"], position=p["position"]) if p["numbering"] else None
    text = str(p["watermark"]).strip()
    watermark = WatermarkSpec(text=text, opacity=float(p["opacity"]) / 100) if text else None
    return numbering, watermark


def _run_stamp(src: Path, dst: Path, p: dict, _ctx: Context) -> bool:
    numbering, watermark = _stamp_specs(p)
    apply_stamps(src, dst, numbering, watermark)
    return True


class _CancelProbe:
    """Adapta el `cancelled()` de la receta a la interfaz de un threading.Event (sólo `is_set`)."""

    def __init__(self, fn: Callable[[], bool] | None) -> None:
        self._fn = fn

    def is_set(self) -> bool:
        return bool(self._fn and self._fn())


def _run_ocr(src: Path, dst: Path, p: dict, ctx: Context) -> bool:
    try:
        build_searchable_pdf(src, dst, None, bool(p["deskew"]), bool(p["contrast"]), None, _CancelProbe(ctx.cancelled))
    except OcrCancelled as exc:
        raise RecipeCancelled from exc
    return True


def _run_repair(src: Path, dst: Path, _p: dict, ctx: Context) -> bool:
    try:
        repair_pdf(src, dst, cancel_event=_CancelProbe(ctx.cancelled))
    except OcrCancelled as exc:
        raise RecipeCancelled from exc
    return True


def _run_protect(src: Path, dst: Path, _p: dict, ctx: Context) -> bool:
    if not ctx.password:
        raise PdfError("falta la contraseña para proteger el archivo")
    protect_pdf(src, dst, ctx.password)
    return True


def _run_md(src: Path, dst: Path, p: dict, _ctx: Context) -> bool:
    if src.suffix.lower() == ".pdf":
        return False  # ya es PDF: pasa sin cambios
    md_pdf.markdown_file_to_pdf(src, dst, md_pdf.get_style(p["template"]))
    return True


def _yes(flag: bool) -> str:
    return "sí" if flag else "no"


def _compress_label(key: str) -> str:
    return COMPRESS_PRESETS[key].label if key in COMPRESS_PRESETS else str(key)


STEP_DEFS: dict[str, StepDef] = {d.key: d for d in [
    StepDef("md", "Convertir Markdown → PDF",
            "Convierte archivos .md o .txt a PDF con una de tus plantillas. Los PDF pasan sin cambios.", "markdown",
            (Param("template", "Plantilla", "template", md_pdf.DEFAULT_PRESET),),
            _run_md, lambda p: str(p["template"]), accepts_text=True),
    StepDef("merge", "Unir archivos", "Junta todos los archivos cargados en un solo PDF (en el orden en que se cargaron).",
            "merge", (), _run_merge, lambda p: "todos en uno", collapses=True),
    StepDef("blank", "Eliminar hojas en blanco", "Quita las hojas vacías o uniformes.", "organize",
            (Param("tolerance", "Tolerancia", "float", 99.0, lo=98.0, hi=99.9, step=0.1, suffix=" %"),),
            _run_blank, lambda p: f"tolerancia {float(p['tolerance']):g} %"),
    StepDef("halves", "Dividir páginas a la mitad", "Parte cada página en dos (libros escaneados de dos páginas por hoja).",
            "split",
            (Param("direction", "Corte", "choice", "vertical",
                   (("vertical", "Vertical (izquierda y derecha)"), ("horizontal", "Horizontal (arriba y abajo)"))),),
            _run_halves, lambda p: "vertical" if p["direction"] == "vertical" else "horizontal"),
    StepDef("nup", "Estudio: varias páginas por hoja", "Agrupa 2 o 4 páginas en cada hoja para imprimir.", "study",
            (Param("per_sheet", "Páginas por hoja", "choice", 2, ((2, "2 por hoja"), (4, "4 por hoja"))),
             Param("border", "Borde fino alrededor de cada página", "bool", False)),
            _run_nup, lambda p: f"{p['per_sheet']} por hoja"),
    StepDef("dark", "Estudio: lectura nocturna", "Fondo oscuro y texto claro; las imágenes conservan sus colores.", "study",
            (), _run_dark, lambda p: "fondo oscuro"),
    StepDef("scan", "Estudio: fotocopia limpia", "Limpia el fondo y las sombras de escaneos y fotos de documentos.",
            "study",
            (Param("mode", "Modo", "choice", MODE_GRAY,
                   ((MODE_GRAY, "Escala de grises"), (MODE_BW, "Blanco y negro"))),
             Param("contrast", "Contraste", "float", 1.4, lo=0.8, hi=2.5, step=0.1),
             Param("shadows", "Limpiar el fondo y las sombras", "bool", True)),
            _run_scan, lambda p: "grises" if p["mode"] == MODE_GRAY else "blanco y negro"),
    StepDef("ocr", "OCR: PDF con texto buscable",
            "Reconoce el texto de escaneos y fotos (100 % local) y lo incrusta para poder buscar y seleccionar. Es lento: va mejor al principio de la receta.",
            "ocr",
            (Param("deskew", "Enderezar páginas torcidas", "bool", True),
             Param("contrast", "Mejorar contraste de escaneo", "bool", True)),
            _run_ocr, lambda p: ", ".join(n for n, k in (("enderezar", "deskew"), ("contraste", "contrast")) if p[k])
            or "sin mejoras"),
    StepDef("compress", "Comprimir", "Reduce el peso bajando la resolución de las imágenes.", "compress",
            (Param("preset", "Nivel", "choice", "medium",
                   tuple((k, v.label) for k, v in COMPRESS_PRESETS.items())),),
            _run_compress, lambda p: _compress_label(p["preset"])),
    StepDef("sanitize", "Sanitizar", "Borra metadatos y/o aplana formularios y anotaciones.", "eraser",
            (Param("metadata", "Eliminar metadatos y XMP", "bool", True),
             Param("flatten", "Aplanar formularios y anotaciones", "bool", False),
             Param("structure", "Limpiar estructura interna", "bool", True)),
            _run_sanitize,
            lambda p: ", ".join(n for n, k in (("metadatos", "metadata"), ("aplanar", "flatten"),
                                               ("estructura", "structure")) if p[k]) or "sin opciones"),
    StepDef("repair", "Reparar PDF", "Reabre un PDF dañado o cortado y lo reescribe sano (omite las páginas que no se pueden leer).",
            "repair", (), _run_repair, lambda p: "reescribir sano"),
    StepDef("stamp", "Numerar y marca de agua", "Numera las páginas y/o agrega una marca de agua de texto.", "stamp",
            (Param("numbering", "Numerar páginas", "bool", True),
             Param("format", "Formato", "choice", NUMBER_FORMATS[1], tuple((f, f) for f in NUMBER_FORMATS)),
             Param("position", "Posición", "choice", "br", tuple(POSITION_NAMES.items())),
             Param("watermark", "Marca de agua (vacío = ninguna)", "text", "", placeholder="CONFIDENCIAL"),
             Param("opacity", "Opacidad de la marca", "int", 30, lo=5, hi=100, step=5, suffix=" %")),
            _run_stamp,
            lambda p: " + ".join(x for x in (f"«{p['format']}»" if p["numbering"] else "",
                                             f"marca «{p['watermark']}»" if str(p["watermark"]).strip() else "") if x)
            or "sin opciones"),
    StepDef("protect", "Proteger con contraseña", "Cifra el PDF (AES-256). La contraseña se pide al ejecutar y nunca se guarda.",
            "lock", (), _run_protect, lambda p: "se pide al ejecutar"),
]}


def new_step(key: str) -> Step:
    d = STEP_DEFS[key]
    return Step(key, {p.key: p.default for p in d.params})


def clean_step(step: Step) -> Step | None:
    """Paso con parámetros válidos o None si su tipo no existe."""
    d = STEP_DEFS.get(step.type)
    if d is None:
        return None
    raw = step.params if isinstance(step.params, dict) else {}
    return Step(step.type, {p.key: p.clean(raw.get(p.key, p.default)) for p in d.params})


def describe_step(step: Step) -> str:
    d = STEP_DEFS[step.type]
    detail = d.summary(step.params)
    return f"{d.label} · {detail}" if detail else d.label


def clean_suffix(suffix: str) -> str:
    return SUFFIX_BAD.sub("", suffix or "").strip()[:40]


# ================================================================================================ validación
def check_recipe(recipe: Recipe) -> list[str]:
    """Problemas que impiden ejecutar la receta (lista vacía = válida)."""
    problems: list[str] = []
    steps = recipe.steps
    if not steps:
        problems.append("La receta no tiene pasos.")
    for i, s in enumerate(steps):
        if s.type == "md" and i != 0:
            problems.append("«Convertir Markdown → PDF» tiene que ser el primer paso.")
        if s.type == "protect" and i != len(steps) - 1:
            problems.append("«Proteger con contraseña» tiene que ser el último paso (después no se puede editar el PDF).")
        if s.type == "sanitize" and not (s.params.get("metadata") or s.params.get("flatten") or s.params.get("structure")):
            problems.append("«Sanitizar» necesita al menos una opción activa.")
        if s.type == "stamp":
            try:
                validate(*_stamp_specs(s.params))
            except ValueError as exc:
                problems.append(f"«Numerar y marca de agua»: {exc}")
            else:
                if not s.params.get("numbering") and not str(s.params.get("watermark", "")).strip():
                    problems.append("«Numerar y marca de agua» necesita numeración o texto de marca de agua.")
        if s.type == "md" and s.params.get("template") not in md_pdf.all_styles():
            problems.append(f"La plantilla «{s.params.get('template')}» ya no existe.")
    return list(dict.fromkeys(problems))


def needs_password(recipe: Recipe) -> bool:
    return any(s.type == "protect" for s in recipe.steps)


def accepts_text_inputs(recipe: Recipe) -> bool:
    return bool(recipe.steps) and STEP_DEFS[recipe.steps[0].type].accepts_text


def check_inputs(recipe: Recipe, inputs: Sequence[str | Path]) -> list[str]:
    if not inputs:
        return ["No hay archivos cargados."]
    if accepts_text_inputs(recipe):
        return []
    bad = [Path(p).name for p in inputs if Path(p).suffix.lower() != ".pdf"]
    if bad:
        return ["Esta receta trabaja con PDF; empieza con «Convertir Markdown → PDF» para aceptar .md o .txt: "
                + ", ".join(bad[:3]) + ("…" if len(bad) > 3 else "")]
    return []


# ================================================================================================ ejecución
@dataclass(frozen=True)
class RecipeResult:
    path: str
    sources: tuple[str, ...]  # nombres de los archivos de origen
    pages: int
    size_before: int
    size_after: int


class RecipeCancelled(Exception):
    pass


@dataclass
class _Item:
    path: Path  # archivo actual (original o intermedio)
    stem: str  # nombre base del resultado final
    origin_dir: Path
    sources: list[str]
    size_before: int


def run_recipe(
    recipe: Recipe,
    inputs: Sequence[str | Path],
    progress: ProgressFn | None = None,
    password: str | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> tuple[list[RecipeResult], list[str]]:
    """Ejecuta `recipe` sobre `inputs`. Devuelve (resultados, errores por archivo).

    Los intermedios viven en una carpeta temporal que se borra siempre (también ante un error o una cancelación).
    """
    problems = check_recipe(recipe) + check_inputs(recipe, inputs)
    if problems:
        raise PdfError(" ".join(problems))
    if needs_password(recipe) and not password:
        raise PdfError("Esta receta protege el archivo: falta la contraseña.")
    ctx = Context(password, cancelled)
    suffix = clean_suffix(recipe.suffix)

    items = [_Item(Path(p), Path(p).stem, Path(p).parent, [Path(p).name], Path(p).stat().st_size) for p in inputs]
    # Total de unidades de trabajo (un paso sobre un archivo = 1) para la barra de progreso
    total, count = 0, len(items)
    for s in recipe.steps:
        total += count
        if STEP_DEFS[s.type].collapses:
            count = 1
    done = 0
    errors: list[str] = []
    results: list[RecipeResult] = []

    with tempfile.TemporaryDirectory(prefix="pdftoolkit_receta_") as tmp_name:
        tmp = Path(tmp_name)

        def in_tmp(p: Path) -> bool:
            return tmp in p.parents

        def tick(label: str) -> None:
            nonlocal done
            done += 1
            if progress:
                progress(done, total, label)

        def check_cancel() -> None:
            if cancelled and cancelled():
                raise RecipeCancelled()

        for si, step in enumerate(recipe.steps, start=1):
            d = STEP_DEFS[step.type]
            head = f"Paso {si}/{len(recipe.steps)} · {d.label}"
            check_cancel()
            if d.collapses:
                if errors:
                    raise PdfError("No se puede unir porque falló un archivo: " + errors[0])
                dst = tmp / f"p{si}_unido.pdf"
                if progress:
                    progress(done, total, f"{head} · {len(items)} archivos")
                wrote = d.run([i.path for i in items], dst, step.params, ctx)
                first = items[0]
                merged = _Item(dst if wrote else first.path, first.stem, first.origin_dir,
                               [n for i in items for n in i.sources], sum(i.size_before for i in items))
                for i in items:
                    if in_tmp(i.path) and i.path != merged.path:
                        i.path.unlink(missing_ok=True)
                for _ in items:
                    tick(head)
                items = [merged]
                continue
            nxt: list[_Item] = []
            for k, item in enumerate(items):
                check_cancel()
                if progress:
                    progress(done, total, f"{head} · {item.sources[0]}")
                src = item.path
                if src.suffix.lower() != ".pdf" and not d.accepts_text:
                    errors.append(f"{item.sources[0]}: el paso «{d.label}» necesita un PDF.")
                    tick(head)
                    continue
                dst = tmp / f"p{si}_{k}_{item.stem}.pdf"
                try:
                    wrote = d.run(src, dst, step.params, ctx)
                except RecipeCancelled:
                    raise
                except Exception as exc:  # noqa: BLE001 - un archivo malo no frena a los demás
                    dst.unlink(missing_ok=True)
                    errors.append(f"{item.sources[0]}: {exc}")
                    if in_tmp(src):
                        src.unlink(missing_ok=True)
                    tick(head)
                    continue
                if wrote is False:
                    nxt.append(item)
                else:
                    if in_tmp(src):
                        src.unlink(missing_ok=True)  # el intermedio anterior ya no hace falta
                    item.path = dst
                    nxt.append(item)
                tick(head)
            items = nxt

        for item in items:  # resultados finales: se sacan de la carpeta temporal (o se copian si no hubo cambios)
            check_cancel()
            dst = unique_path(output.resolve(item.origin_dir) / f"{item.stem}{suffix}.pdf")
            if in_tmp(item.path):
                shutil.move(str(item.path), str(dst))
            else:
                shutil.copyfile(item.path, dst)
            results.append(RecipeResult(str(dst), tuple(item.sources), _page_count(dst), item.size_before,
                                        dst.stat().st_size))
    return results, errors


def _page_count(path: Path) -> int:
    """Páginas del resultado (0 si está cifrado y no se puede leer sin la clave)."""
    import pymupdf

    try:
        with pymupdf.open(str(path)) as doc:
            return 0 if doc.needs_pass else doc.page_count
    except Exception:  # noqa: BLE001
        return 0


def summarize(results: Sequence[RecipeResult]) -> str:
    before = sum(r.size_before for r in results)
    after = sum(r.size_after for r in results)
    return f"{format_size(before)} → {format_size(after)}"


# ============================================================================================ persistencia
def recipes_path() -> Path:
    return themes.config_dir() / "recipes.json"


def default_recipes() -> list[Recipe]:
    return [
        Recipe("Entrega facultad", "_entrega", [
            new_step("merge"),
            Step("blank", {"tolerance": 99.0}),
            Step("compress", {"preset": "medium"}),
            Step("stamp", {"numbering": True, "format": "Página {n} de {total}", "position": "bc",
                           "watermark": "", "opacity": 30}),
        ]),
        Recipe("Pack trámites < 2 MB", "_tramite", [
            new_step("merge"),
            Step("compress", {"preset": "high"}),
            Step("sanitize", {"metadata": True, "flatten": True, "structure": True}),
        ]),
        Recipe("Apuntes limpios", "_apuntes", [
            Step("blank", {"tolerance": 98.5}),
            Step("scan", {"mode": MODE_GRAY, "contrast": 1.4, "shadows": True}),
            Step("compress", {"preset": "medium"}),
        ]),
    ]


def _recipe_to_json(r: Recipe) -> dict:
    return {"name": r.name, "suffix": r.suffix, "steps": [{"type": s.type, "params": s.params} for s in r.steps]}


def _recipe_from_json(data) -> Recipe | None:
    if not isinstance(data, dict) or not isinstance(data.get("name"), str):
        return None
    name = re.sub(r"\s+", " ", data["name"]).strip()[:60]
    if not name:
        return None
    steps: list[Step] = []
    for raw in data.get("steps") or []:
        if isinstance(raw, dict):
            s = clean_step(Step(str(raw.get("type")), raw.get("params") or {}))
            if s is not None:
                steps.append(s)
    suffix = data.get("suffix")
    return Recipe(name, clean_suffix(suffix) if isinstance(suffix, str) else "_receta", steps)


def save_recipes(recipes: Sequence[Recipe]) -> None:
    path = recipes_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"version": 1, "recipes": [_recipe_to_json(r) for r in recipes]}, ensure_ascii=False, indent=2)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_recipes(write_defaults: bool = True) -> list[Recipe]:
    """Recetas guardadas. La primera vez (archivo inexistente) crea las 3 de ejemplo; si el archivo está dañado
    lo respalda como recipes.json.bak y arranca con las de ejemplo."""
    path = recipes_path()
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            raw = data.get("recipes") if isinstance(data, dict) else None
            if isinstance(raw, list):
                found = [r for r in (_recipe_from_json(x) for x in raw) if r is not None]
                names: set[str] = set()
                unique = []
                for r in found:
                    if r.name not in names:
                        names.add(r.name)
                        unique.append(r)
                return unique
        except (OSError, ValueError):
            pass
        try:
            shutil.copyfile(path, path.with_suffix(".json.bak"))
        except OSError:
            pass
    recipes = default_recipes()
    if write_defaults:
        try:
            save_recipes(recipes)
        except OSError:
            pass
    return recipes
