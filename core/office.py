"""Office → PDF (COM de Microsoft Office o LibreOffice), PDF → Word (pdf2docx) y PDF → Excel (tablas y gráficos)."""
from __future__ import annotations

import io
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from .pdf_engine import PdfError, open_pdf

# Se precargan en el hilo principal: importar numpy (dependencia de openpyxl y pdf2docx) por primera vez
# desde un QThread con PySide6 puede colgarse durante minutos.
import warnings

try:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # pdf2docx importa el alias «fitz», ya obsoleto
        import openpyxl  # noqa: F401
        import openpyxl.drawing.image  # noqa: F401
        import openpyxl.styles  # noqa: F401
        import openpyxl.utils  # noqa: F401
        import pdf2docx  # noqa: F401
except ImportError:  # el error claro se informa al convertir
    pass

ProgressCallback = Callable[[int, int], None]

WORD_EXT = (".doc", ".docx", ".rtf")
EXCEL_EXT = (".xls", ".xlsx", ".xlsm")
POWERPOINT_EXT = (".ppt", ".pptx")
OFFICE_EXTENSIONS = WORD_EXT + EXCEL_EXT + POWERPOINT_EXT

COM_PROGIDS = {"word": "Word.Application", "excel": "Excel.Application", "powerpoint": "PowerPoint.Application"}
CREATE_NO_WINDOW = 0x08000000


class OfficeError(Exception):
    """Error legible para mostrar al usuario."""


class OfficeUnavailable(OfficeError):
    """No hay ningún programa instalado capaz de convertir ese tipo de archivo."""


def kind_of(path: str | Path) -> str:
    ext = Path(path).suffix.lower()
    if ext in WORD_EXT:
        return "word"
    if ext in EXCEL_EXT:
        return "excel"
    if ext in POWERPOINT_EXT:
        return "powerpoint"
    raise OfficeError(f"Tipo de archivo no soportado: «{ext or Path(path).name}».")


# --------------------------------------------------------------- detección
@dataclass(frozen=True)
class Engines:
    word: bool = False
    excel: bool = False
    powerpoint: bool = False
    libreoffice: str | None = None  # ruta a soffice

    def com_for(self, kind: str) -> bool:
        return bool(getattr(self, kind))

    def can_convert(self, kind: str) -> bool:
        return self.com_for(kind) or bool(self.libreoffice)

    @property
    def any(self) -> bool:
        return self.word or self.excel or self.powerpoint or bool(self.libreoffice)

    def describe(self) -> str:
        def mark(ok: bool) -> str:
            return "✔" if ok else "✘"
        lo = "✔" if self.libreoffice else "✘"
        return (f"Word {mark(self.word)}  ·  Excel {mark(self.excel)}  ·  PowerPoint {mark(self.powerpoint)}"
                f"  ·  LibreOffice {lo}")


def _com_registered(progid: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{progid}\CLSID"):
            return True
    except OSError:
        return False


def find_libreoffice() -> str | None:
    env = os.environ.get("SOFFICE_PATH")  # permite apuntar a una instalación en otra ruta
    if env and Path(env).is_file():
        return env
    found = shutil.which("soffice") or shutil.which("soffice.exe")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        candidate = Path(base) / "LibreOffice" / "program" / "soffice.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def detect_engines() -> Engines:
    try:
        import win32com.client  # noqa: F401
        has_com = True
    except ImportError:
        has_com = False
    return Engines(
        word=has_com and _com_registered(COM_PROGIDS["word"]),
        excel=has_com and _com_registered(COM_PROGIDS["excel"]),
        powerpoint=has_com and _com_registered(COM_PROGIDS["powerpoint"]),
        libreoffice=find_libreoffice(),
    )


# -------------------------------------------------------------- Office → PDF
def _convert_com(kind: str, src: str, dst: str) -> None:
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    app = None
    try:
        app = win32com.client.DispatchEx(COM_PROGIDS[kind])  # instancia propia: no toca las ventanas del usuario
        try:
            app.AutomationSecurity = 3  # msoAutomationSecurityForceDisable: sin macros ni avisos
        except Exception:  # noqa: BLE001
            pass
        if kind == "word":
            app.Visible = False
            app.DisplayAlerts = 0
            doc = app.Documents.Open(FileName=src, ReadOnly=True, AddToRecentFiles=False, Visible=False,
                                     ConfirmConversions=False)
            try:
                doc.ExportAsFixedFormat(OutputFileName=dst, ExportFormat=17)  # wdExportFormatPDF
            finally:
                doc.Close(False)
        elif kind == "excel":
            app.Visible = False
            app.DisplayAlerts = False
            wb = app.Workbooks.Open(src, UpdateLinks=0, ReadOnly=True)
            try:
                wb.ExportAsFixedFormat(0, dst)  # xlTypePDF
            finally:
                wb.Close(False)
        else:
            pres = app.Presentations.Open(src, ReadOnly=True, Untitled=False, WithWindow=False)
            try:
                pres.SaveAs(dst, 32)  # ppSaveAsPDF
            finally:
                pres.Close()
    finally:
        if app is not None:
            try:
                app.Quit()
            except Exception:  # noqa: BLE001
                pass
        pythoncom.CoUninitialize()


def _convert_libreoffice(soffice: str, src: str, dst: str, timeout: int = 240) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        profile = Path(tmp, "profile").as_uri()
        cmd = [soffice, "--headless", "--norestore", f"-env:UserInstallation={profile}",
               "--convert-to", "pdf", "--outdir", tmp, src]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                                  creationflags=CREATE_NO_WINDOW if sys.platform == "win32" else 0)
        except subprocess.TimeoutExpired as exc:
            raise OfficeError("LibreOffice tardó demasiado en convertir el archivo.") from exc
        produced = Path(tmp) / (Path(src).stem + ".pdf")
        if proc.returncode != 0 or not produced.is_file():
            raise OfficeError(f"LibreOffice no pudo convertir el archivo. {(proc.stderr or proc.stdout).strip()[:200]}")
        shutil.move(str(produced), dst)


def office_to_pdf(src: str | Path, dst: str | Path, engines: Engines | None = None) -> str:
    """Convierte un documento de Office a PDF. Devuelve el motor usado («Word», «Excel», «PowerPoint», «LibreOffice»).

    Usa Microsoft Office por COM si está instalado y, si falla o no existe, LibreOffice (`soffice --headless`).
    """
    src_path, dst_path = Path(src).resolve(), Path(dst).resolve()
    if not src_path.is_file():
        raise OfficeError(f"No se encontró «{src_path.name}».")
    kind = kind_of(src_path)
    engines = engines or detect_engines()
    if not engines.can_convert(kind):
        raise OfficeUnavailable(
            "No se encontró Microsoft Office ni LibreOffice para convertir este tipo de archivo. "
            "Instalá alguno de los dos y volvé a intentar.")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    com_error = ""
    if engines.com_for(kind):
        try:
            _convert_com(kind, str(src_path), str(dst_path))
            if dst_path.is_file() and dst_path.stat().st_size > 0:
                return {"word": "Word", "excel": "Excel", "powerpoint": "PowerPoint"}[kind]
            com_error = "Office no generó el PDF."
        except Exception as exc:  # noqa: BLE001 - los errores COM son crípticos; se traducen abajo
            com_error = _friendly_com_error(exc)
        dst_path.unlink(missing_ok=True)
    if engines.libreoffice:
        _convert_libreoffice(engines.libreoffice, str(src_path), str(dst_path))
        return "LibreOffice"
    raise OfficeError(com_error or "No se pudo convertir el archivo.")


def _friendly_com_error(exc: Exception) -> str:
    text = str(exc)
    m = re.search(r"'([^']{8,200})'", text)  # los pywintypes.com_error traen el texto en una tupla
    detail = m.group(1) if m else text[:160]
    low = text.lower()
    if "password" in low or "contraseña" in low:
        return "El archivo está protegido con contraseña."
    return f"Microsoft Office no pudo convertir el archivo ({detail})."


# --------------------------------------------------------------- PDF → Word
def pdf_to_docx(src: str | Path, dst: str | Path, pages: Sequence[int] | None = None,
                progress: ProgressCallback | None = None) -> int:
    """Convierte `pages` (base 1; None = todas) a un .docx editable con pdf2docx. Devuelve páginas convertidas."""
    with open_pdf(src) as doc:  # valida: legible y sin contraseña
        total = doc.page_count
    if pages is not None:
        if not pages or min(pages) < 1 or max(pages) > total:
            raise ValueError("Páginas fuera de rango.")
    from pdf2docx import Converter

    zero_based = [p - 1 for p in pages] if pages is not None else None
    logging.disable(logging.CRITICAL)  # pdf2docx escribe mucho en el log raíz
    try:
        cv = Converter(str(src))
        try:
            cv.convert(str(dst), pages=zero_based)
        finally:
            cv.close()
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"No se pudo convertir a Word: {exc}") from exc
    finally:
        logging.disable(logging.NOTSET)
    if progress:
        progress(1, 1)
    return len(zero_based) if zero_based is not None else total


# ------------------------------------------------------------ PDF → Excel
PER_TABLE, PER_PAGE = "per_table", "per_page"
GRAPHICS_SHEET = "Gráficos e imágenes"
MIN_GRAPHIC_PT = 40.0  # lado mínimo (pt) para considerar algo un gráfico/imagen y no un adorno
GRAPHIC_DPI = 150


@dataclass(frozen=True)
class TableInfo:
    page: int
    index: int  # 1.ª, 2.ª… tabla de la página
    rows: int
    cols: int


@dataclass(frozen=True)
class GraphicRef:
    page: int
    kind: str  # «imagen» o «gráfico»
    bbox: tuple[float, float, float, float]


@dataclass
class TableScan:
    tables: list[TableInfo] = field(default_factory=list)
    graphics: list[GraphicRef] = field(default_factory=list)

    @property
    def pages_with_tables(self) -> list[int]:
        return sorted({t.page for t in self.tables})


@dataclass(frozen=True)
class XlsxReport:
    tables: int
    sheets: int
    graphics: int


def _table_rows(page: pymupdf.Page, tab) -> list[list[str]]:
    """Filas de la tabla, sin las columnas ni filas totalmente vacías (típicas de la detección por alineación).

    El texto de cada celda sale de `get_textbox` y no de `tab.extract()`: este último separa signos como la
    coma decimal («36,5» → «365\n,»).
    """
    words = page.get_text("words")

    def cell_text(rect: pymupdf.Rect) -> str:
        # Una palabra pertenece a la celda donde cae su centro: así las filas "intermedias" que genera la
        # detección por alineación no se quedan con el texto de las líneas vecinas.
        inside = [w for w in words if rect.x0 <= (w[0] + w[2]) / 2 <= rect.x1 and rect.y0 <= (w[1] + w[3]) / 2 <= rect.y1]
        inside.sort(key=lambda w: (w[5], w[6], w[7]))
        lines: dict[tuple[int, int], list[str]] = {}
        for w in inside:
            lines.setdefault((w[5], w[6]), []).append(w[4])
        return "\n".join(" ".join(v) for v in lines.values()).strip()

    rows: list[list[str]] = []
    for row in tab.rows:
        rows.append([cell_text(pymupdf.Rect(c)) if c else "" for c in row.cells])
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return []
    keep = [j for j in range(max(len(r) for r in rows)) if any(j < len(r) and r[j].strip() for r in rows)]
    return [[r[j] if j < len(r) else "" for j in keep] for r in rows]


Area = tuple[int, tuple[float, float, float, float]]  # (página base 1, rectángulo normalizado sobre la página visible)


def _area_clip(page: pymupdf.Page, rect_norm: tuple[float, float, float, float]) -> pymupdf.Rect:
    """Rectángulo normalizado (página tal como se ve) -> coordenadas de PyMuPDF para `find_tables(clip=...)`."""
    x0, y0, x1, y1 = rect_norm
    r = page.rect
    vis = pymupdf.Rect(r.x0 + x0 * r.width, r.y0 + y0 * r.height, r.x0 + x1 * r.width, r.y0 + y1 * r.height)
    return (vis * page.derotation_matrix).normalize()


def _find_tables(page: pymupdf.Page, clip: pymupdf.Rect | None):
    """Tablas de la página; con `clip` sólo la región elegida (si no tiene líneas visibles se prueba por alineación del texto)."""
    # PyMuPDF 2.x usa por defecto el analizador de diseño (modelo ONNX, muy lento de cargar y no determinista):
    # se desactiva para que la detección sea rápida, local y repetible.
    def run(**kw):
        try:
            return page.find_tables(use_layout=False, **kw).tables
        except TypeError:  # versiones de PyMuPDF sin ese parámetro
            return page.find_tables(**kw).tables

    if clip is None:
        return run()
    tables = run(clip=clip)
    if not any(_table_rows(page, t) for t in tables):
        tables = run(clip=clip, strategy="text")
    return tables


def _overlap(a: pymupdf.Rect, b: pymupdf.Rect) -> float:
    inter = (a & b).get_area()
    return inter / min(a.get_area(), b.get_area()) if min(a.get_area(), b.get_area()) > 0 else 0.0


def _find_graphics(page: pymupdf.Page, table_boxes: list[pymupdf.Rect]) -> list[GraphicRef]:
    """Imágenes embebidas y dibujos vectoriales grandes de la página (fuera de las tablas)."""
    found: list[GraphicRef] = []
    boxes: list[pymupdf.Rect] = []
    page_area = page.rect.get_area()

    def usable(r: pymupdf.Rect) -> bool:
        return (r.width >= MIN_GRAPHIC_PT and r.height >= MIN_GRAPHIC_PT and r.get_area() < 0.85 * page_area
                and not any(_overlap(r, t) > 0.5 for t in table_boxes)
                and not any(_overlap(r, b) > 0.7 for b in boxes))

    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & page.rect
        if not r.is_empty and usable(r):
            boxes.append(r)
            found.append(GraphicRef(page.number + 1, "imagen", tuple(r)))
    try:
        clusters = page.cluster_drawings(x_tolerance=12, y_tolerance=12)  # junta barras/trazos de un mismo gráfico
    except Exception:  # noqa: BLE001
        clusters = []
    for r in clusters:
        r = pymupdf.Rect(r) & page.rect
        if not r.is_empty and usable(r):
            boxes.append(r)
            found.append(GraphicRef(page.number + 1, "gráfico", tuple(r)))
    return found


def scan_tables(src: str | Path, pages: Sequence[int] | None = None,
                progress: ProgressCallback | None = None, area: Area | None = None) -> TableScan:
    """Cuenta las tablas (y los gráficos de esas páginas) sin exportar nada. Con `area`, sólo esa región de una página."""
    scan = TableScan()
    with open_pdf(src) as doc:
        numbers = [area[0]] if area else (list(pages) if pages else list(range(1, doc.page_count + 1)))
        for i, number in enumerate(numbers, start=1):
            page = doc[number - 1]
            tabs = _find_tables(page, _area_clip(page, area[1]) if area else None)
            cleaned = [(tab, _table_rows(page, tab)) for tab in tabs]
            tabs = [t for t, rows in cleaned if rows]
            for k, (tab, rows) in enumerate([(t, r) for t, r in cleaned if r], start=1):
                scan.tables.append(TableInfo(number, k, len(rows), len(rows[0])))
            if tabs:
                scan.graphics.extend(_find_graphics(page, [pymupdf.Rect(t.bbox) for t in tabs]))
            if progress:
                progress(i, len(numbers))
    return scan


_INT = re.compile(r"-?\d+")
_DEC = re.compile(r"-?\d+[.,]\d+")


def _coerce(value):
    """Números escritos como texto pasan a número de Excel; el resto queda como texto."""
    if value is None:
        return None
    s = str(value).strip()
    if _INT.fullmatch(s):
        return int(s)
    if _DEC.fullmatch(s):
        return float(s.replace(",", "."))
    return s


def _safe_sheet_name(name: str) -> str:
    return re.sub(r"[\\/*?:\[\]]", "_", name)[:31]


def pdf_to_xlsx(
    src: str | Path,
    dst: str | Path,
    pages: Sequence[int] | None = None,
    organization: str = PER_TABLE,
    include_graphics: bool = False,
    progress: ProgressCallback | None = None,
    area: Area | None = None,
) -> XlsxReport:
    """Exporta las tablas detectadas a un .xlsx (una hoja por tabla, o tablas consolidadas por página).

    Con `include_graphics`, las imágenes y dibujos grandes de las páginas con tablas se recortan como PNG
    y se insertan en la hoja «Gráficos e imágenes».
    """
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as XLImage
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    header_font, header_fill = Font(bold=True), PatternFill("solid", fgColor="E2E8F0")
    wb = Workbook()
    wb.remove(wb.active)
    n_tables = n_graphics = 0

    def write_table(ws, rows: list[list], start_row: int) -> int:
        for r, row in enumerate(rows):
            for c, value in enumerate(row, start=1):
                cell = ws.cell(row=start_row + r, column=c, value=_coerce(value))
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                if r == 0:
                    cell.font, cell.fill = header_font, header_fill
        return start_row + len(rows)

    def fit_columns(ws) -> None:
        widths: dict[int, int] = {}
        for row in ws.iter_rows():
            for cell in row:
                if cell.value is not None:
                    longest = max(len(line) for line in str(cell.value).split("\n"))
                    widths[cell.column] = max(widths.get(cell.column, 8), min(longest + 2, 50))
        for col, width in widths.items():
            ws.column_dimensions[get_column_letter(col)].width = width

    graphics: list[tuple[GraphicRef, bytes]] = []
    with open_pdf(src) as doc:
        numbers = [area[0]] if area else (list(pages) if pages else list(range(1, doc.page_count + 1)))
        if min(numbers) < 1 or max(numbers) > doc.page_count:
            raise ValueError("Páginas fuera de rango.")
        for i, number in enumerate(numbers, start=1):
            page = doc[number - 1]
            found = [(t, _table_rows(page, t)) for t in _find_tables(page, _area_clip(page, area[1]) if area else None)]
            tabs = [t for t, rows in found if rows]
            data = [rows for _t, rows in found if rows]
            if tabs:
                if organization == PER_PAGE:
                    ws = wb.create_sheet(_safe_sheet_name(f"Página {number}"))
                    row = 1
                    for rows in data:
                        row = write_table(ws, rows, row) + 1  # una fila en blanco entre tablas
                    fit_columns(ws)
                else:
                    for k, rows in enumerate(data, start=1):
                        ws = wb.create_sheet(_safe_sheet_name(f"P{number}_T{k}"))
                        write_table(ws, rows, 1)
                        fit_columns(ws)
                n_tables += len(tabs)
                if include_graphics:
                    for ref in _find_graphics(page, [pymupdf.Rect(t.bbox) for t in tabs]):
                        pix = page.get_pixmap(clip=pymupdf.Rect(ref.bbox), dpi=GRAPHIC_DPI, alpha=False)
                        graphics.append((ref, pix.tobytes("png")))
            if progress:
                progress(i, len(numbers))
    if not n_tables:
        raise ValueError("No se detectaron tablas en las páginas elegidas.")

    if include_graphics:
        ws = wb.create_sheet(GRAPHICS_SHEET)
        if not graphics:
            ws["A1"] = "No se encontraron gráficos ni imágenes en las páginas con tablas."
        row = 1
        for k, (ref, png) in enumerate(graphics, start=1):
            ws.cell(row=row, column=1, value=f"Página {ref.page} · {ref.kind} {k}").font = Font(bold=True)
            img = XLImage(io.BytesIO(png))
            scale = min(1.0, 640 / img.width)
            img.width, img.height = int(img.width * scale), int(img.height * scale)
            ws.add_image(img, f"A{row + 1}")
            row += int(img.height / 20) + 4  # ~20 px por fila
            n_graphics += 1
    wb.save(str(dst))
    return XlsxReport(n_tables, len(wb.sheetnames), n_graphics)
