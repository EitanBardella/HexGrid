"""OCR 100 % local y offline (RapidOCR + ONNX Runtime) para escaneos y fotos de texto impreso.

Dos salidas:
  * `build_searchable_pdf`: un PDF nuevo con el texto reconocido incrustado como capa invisible (render_mode=3),
    escalado sobre cada palabra: se puede seleccionar y buscar (Ctrl + F).
  * `extract_ocr_text`: el texto ordenado por líneas y párrafos, en .md o .txt, con separadores de página.

Entrada: un PDF (con rango de páginas opcional) o un lote de imágenes (JPG, PNG, WEBP, BMP). Se procesa de a una
página, con progreso `(actual, total)`, cancelación con `cancel_event` y cierre explícito de documentos.

El motor se carga recién en el primer OCR (carga perezosa): abrir HexGrid no gasta tiempo ni RAM en esto. Este módulo
no depende de Qt; numpy, OpenCV y RapidOCR también se importan recién al usarlos.
"""
from __future__ import annotations

import gc
import os
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .metrics import PhaseFn, RunMetrics, Stopwatch, announce_save
from .paths import resource_path
from .pdf_engine import PdfError, open_pdf

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
TEXT_FORMATS = ("md", "txt")
MAX_SKEW_DEG = 10.0  # ángulo máximo de inclinación que se corrige (±)
MIN_SKEW_DEG = 0.4  # por debajo de esto (o si la medición es dudosa) la página no se gira
RENDER_DPI = 200  # resolución a la que se rasterizan las páginas de un PDF para reconocerlas
MAX_SIDE_PX = 3600  # lado máximo de la imagen que se analiza (evita gastar RAM con escaneos enormes)
JPEG_QUALITY = 85
# Líneas que el reconocedor procesa juntas. RapidOCR usa 6 y rellena cada lote hasta la línea más ancha, que es mucho
# cálculo de más: con 1 el texto es idéntico (43/43 líneas en una página de libro) y el reconocimiento tarda 2,5 veces menos.
REC_BATCH = 1
SAVE_GARBAGE = 1  # garbage=3 (fusiona objetos iguales) cuesta mucho en PDFs de cientos de páginas y apenas achica

ProgressFn = Callable[[int, int], None]  # hechos, total

_engine = None
_engine_lock = threading.Lock()


class OcrCancelled(Exception):
    """El usuario canceló el reconocimiento."""


# ================================================================================ motor (perezoso)
def ocr_threads() -> int:
    """Hilos de ONNX Runtime: 2 núcleos libres para la interfaz y el sistema, con tope en 8.

    Con el reconocimiento de a una línea (`REC_BATCH`) el motor sí escala con los hilos: en una página de libro,
    4 hilos = 2,85 s, 8 hilos = 2,38 s y 10 hilos = 2,31 s; más de 8 casi no suma y satura la CPU.
    """
    return max(1, min(8, (os.cpu_count() or 4) - 2))


def get_engine():
    """Motor RapidOCR compartido; se crea la primera vez que se lo pide (tarda ~1 s)."""
    global _engine
    with _engine_lock:
        if _engine is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
            except ImportError as exc:  # pragma: no cover - sólo si falta la dependencia
                raise PdfError("No se encontró el motor de OCR (rapidocr-onnxruntime).") from exc
            rec = resource_path("assets/ocr/latin_PP-OCRv5_rec.onnx")
            keys = resource_path("assets/ocr/ppocrv5_latin_dict.txt")
            if rec.is_file() and keys.is_file():
                # Reconocedor latino (PP-OCRv5): conserva tildes, ñ, ¿ ¡ y mayúsculas acentuadas, y separa bien las
                # palabras. La detección y el clasificador de orientación son los modelos que trae rapidocr.
                _engine = RapidOCR(rec_model_path=str(rec), rec_keys_path=str(keys), intra_op_num_threads=ocr_threads(),
                                   rec_batch_num=REC_BATCH)
            else:  # sin el modelo latino (no debería pasar): el modelo chino/inglés incluido igual funciona
                _engine = RapidOCR(intra_op_num_threads=ocr_threads(), rec_batch_num=REC_BATCH)
        return _engine


def release_engine() -> None:
    """Suelta el motor (libera ~150 MB de RAM); se vuelve a crear solo en el próximo OCR."""
    global _engine
    with _engine_lock:
        _engine = None
    gc.collect()


# ================================================================================ preprocesado (OpenCV)
def _to_bgr(img):
    import cv2

    if img.ndim == 2:
        return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    if img.shape[2] == 4:
        return cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
    return img


def _gray(img):
    import cv2

    return img if img.ndim == 2 else cv2.cvtColor(_to_bgr(img), cv2.COLOR_BGR2GRAY)


def _rotate_scaled(binary, angle: float):
    import cv2

    h, w = binary.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(binary, m, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)


def estimate_skew_angle(img, max_deg: float = MAX_SKEW_DEG) -> float:
    """Ángulo (grados, ±max_deg) con el que hay que girar la imagen para dejar el texto horizontal.

    Perfil de proyección: con el ángulo correcto las líneas de texto quedan alineadas y la suma por filas tiene la
    mayor varianza. Se busca sobre una versión reducida y binaria, en dos pasadas (gruesa y fina).
    """
    import cv2
    import numpy as np

    gray = _gray(img)
    scale = 700.0 / max(gray.shape)
    if scale < 1:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    binary = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 12)
    if int(binary.sum() // 255) < 80:  # prácticamente sin texto
        return 0.0
    # sólo cuenta la zona con tinta (descarta bordes oscuros de la foto)
    cache: dict[float, float] = {}

    def score(angle: float) -> float:
        key = round(angle, 2)
        if key not in cache:
            rows = _rotate_scaled(binary, key).sum(axis=1, dtype=np.float64)
            cache[key] = float(np.var(rows))
        return cache[key]

    coarse = np.arange(-max_deg, max_deg + 0.01, 1.0)
    best = max(coarse, key=score)
    fine = np.arange(best - 1.0, best + 1.001, 0.1)
    best = max((a for a in fine if abs(a) <= max_deg), key=score)
    # medición dudosa (portadillas, páginas casi vacías, ruido): la ganancia sobre «sin girar» tiene que ser clara
    if abs(best) < MIN_SKEW_DEG or score(best) <= score(0.0) * 1.12:
        return 0.0
    return float(best)


def rotate_image(img, angle: float):
    """Gira la imagen `angle` grados (antihorario) ampliando el lienzo, con fondo blanco."""
    import cv2

    if abs(angle) < 1e-3:
        return img
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * sin + w * cos), int(h * cos + w * sin)
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    border = 255 if img.ndim == 2 else (255, 255, 255)
    return cv2.warpAffine(img, m, (nw, nh), flags=cv2.INTER_CUBIC, borderValue=border)


def enhance_page_contrast(img):
    """Quita sombras y degradados de iluminación (fotos de hojas) y realza el contraste del texto."""
    import cv2

    gray = _gray(img)
    h, w = gray.shape
    k = max(1, int(round(max(h, w) / 800)))
    small = cv2.resize(gray, (max(1, w // k), max(1, h // k)), interpolation=cv2.INTER_AREA) if k > 1 else gray
    # fondo = «papel» sin tinta: se dilata el texto oscuro y se suaviza
    bg = cv2.dilate(small, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    bg = cv2.medianBlur(bg, 21 if min(bg.shape) > 21 else 3)
    bg = cv2.resize(bg, (w, h), interpolation=cv2.INTER_LINEAR) if k > 1 else bg
    flat = cv2.divide(gray, bg, scale=255)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    return cv2.cvtColor(clahe.apply(flat), cv2.COLOR_GRAY2BGR)


def preprocess_page_image(img, deskew: bool = True, enhance_contrast: bool = True):
    """Mejora una página (array BGR/gris de OpenCV) antes del OCR.

    deskew: corrige inclinaciones leves (entre −15° y +15°).
    enhance_contrast: elimina sombras y mejora el contraste (útil en fotos de hojas).
    Devuelve un array BGR nuevo; no modifica el original.
    """
    out = _to_bgr(img)
    if deskew:
        out = rotate_image(out, estimate_skew_angle(out))
    if enhance_contrast:
        out = enhance_page_contrast(out)
    return out


# ================================================================================ entrada de páginas
@dataclass
class PageImage:
    number: int  # 1-based dentro del origen (n.º de página del PDF o posición de la imagen)
    image: object  # numpy BGR
    width_pt: float  # tamaño de la página «real» en puntos
    height_pt: float
    pdf_page: int | None = None  # índice 0-based en el PDF de origen si se puede conservar la página original


def is_pdf(path: str | Path) -> bool:
    return str(path).lower().endswith(".pdf")


def _normalize_source(source) -> list[str]:
    if isinstance(source, (str, Path)):
        return [str(source)]
    return [str(p) for p in source]


def count_pages(source, pages: Sequence[int] | None = None) -> int:
    """Cantidad de páginas que se procesarían (rango 1-based opcional, sólo para un PDF)."""
    paths = _normalize_source(source)
    if len(paths) == 1 and is_pdf(paths[0]):
        with open_pdf(paths[0]) as doc:
            return len(pages) if pages else doc.page_count
    return len(paths)


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise OcrCancelled


def _fit_a4(w_px: int, h_px: int) -> tuple[float, float]:
    """Tamaño de página en puntos para una imagen: cabe en A4 respetando su orientación y proporción."""
    long_side, short_side = 842.0, 595.0
    box_w, box_h = (short_side, long_side) if h_px >= w_px else (long_side, short_side)
    s = min(box_w / w_px, box_h / h_px)
    return w_px * s, h_px * s


def _load_image_file(path: str):
    import numpy as np
    from PIL import Image, ImageOps

    try:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            im.load()
            rgb = im.convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"No se pudo abrir la imagen «{Path(path).name}»: {exc}") from exc
    arr = np.asarray(rgb)[:, :, ::-1]  # RGB → BGR
    h, w = arr.shape[:2]
    if max(h, w) > MAX_SIDE_PX:
        import cv2

        s = MAX_SIDE_PX / max(h, w)
        arr = cv2.resize(arr, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(arr)


def iter_pages(source, pages: Sequence[int] | None = None) -> Iterator[PageImage]:
    """Rasteriza de a una las páginas del origen (el documento se cierra siempre al terminar o abortar)."""
    import numpy as np

    paths = _normalize_source(source)
    if len(paths) == 1 and is_pdf(paths[0]):
        doc = open_pdf(paths[0])
        try:
            wanted = list(pages) if pages else list(range(1, doc.page_count + 1))
            for n in wanted:
                page = doc[n - 1]
                rect = page.rect
                zoom = RENDER_DPI / 72.0
                longest = max(rect.width, rect.height) * zoom
                if longest > MAX_SIDE_PX:
                    zoom *= MAX_SIDE_PX / longest
                pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False)
                arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)[:, :, ::-1]
                arr = np.ascontiguousarray(arr)
                pymupdf.TOOLS.store_shrink(100)  # vacía la caché global de MuPDF (imágenes decodificadas): si no, crece página a página
                keep = n - 1 if page.rotation == 0 else None
                yield PageImage(n, arr, rect.width, rect.height, keep)
                del arr, pix, page
        finally:
            doc.close()
            gc.collect()
        return
    for i, path in enumerate(paths, start=1):
        if not path.lower().endswith(IMAGE_EXTENSIONS):
            raise PdfError(f"Formato no admitido: «{Path(path).name}». Usá JPG, PNG, WEBP o BMP.")
        arr = _load_image_file(path)
        wpt, hpt = _fit_a4(arr.shape[1], arr.shape[0])
        yield PageImage(i, arr, wpt, hpt, None)


# ================================================================================ reconocimiento
@dataclass
class OcrLine:
    text: str
    box: tuple[tuple[float, float], ...]  # 4 puntos (x, y) en píxeles de la imagen analizada
    score: float
    words: tuple[tuple[str, float, float], ...] | None = None  # (palabra, x0, x1) medidos por el motor

    @property
    def x0(self) -> float:
        return min(p[0] for p in self.box)

    @property
    def x1(self) -> float:
        return max(p[0] for p in self.box)

    @property
    def y0(self) -> float:
        return min(p[1] for p in self.box)

    @property
    def y1(self) -> float:
        return max(p[1] for p in self.box)

    @property
    def height(self) -> float:
        return max(1.0, self.y1 - self.y0)


def recognize(img) -> list[OcrLine]:
    """OCR de una imagen BGR: líneas con su caja y texto (vacío si no hay texto)."""
    result, _elapse = get_engine()(img, return_word_box=True)
    lines: list[OcrLine] = []
    for item in result or []:
        box, text, score = item[0], str(item[1]).strip(), float(item[2])
        if not text:
            continue
        words = _words_from_chars(item[3], item[4]) if len(item) >= 5 else None
        lines.append(OcrLine(text, tuple((float(x), float(y)) for x, y in box), score, words))
    return lines


def _words_from_chars(boxes, chars) -> tuple[tuple[str, float, float], ...] | None:
    """Une las cajas por carácter del motor en palabras (se cortan en los espacios)."""
    if not boxes or not chars or len(boxes) != len(chars):
        return None
    words: list[tuple[str, float, float]] = []
    acc, x0, x1 = "", 0.0, 0.0
    for ch, b in zip(chars, boxes):
        if str(ch).isspace():
            if acc:
                words.append((acc, x0, x1))
            acc = ""
            continue
        bx0, bx1 = min(p[0] for p in b), max(p[0] for p in b)
        if not acc:
            x0 = bx0
        acc, x1 = acc + str(ch), bx1
    if acc:
        words.append((acc, x0, x1))
    return tuple(words) or None


def _char_weight(ch: str) -> float:
    if ch.isspace():
        return 0.35
    if ord(ch) > 0x2E7F:  # CJK y similares: el doble de ancho
        return 2.0
    if ch in "il.,;:'|!¡":
        return 0.45
    if ch in "mwMW":
        return 1.45
    if ch.isupper():
        return 1.15
    return 1.0


def split_words(line: OcrLine) -> list[tuple[str, float, float]]:
    """Palabras de la línea con su tramo horizontal [(palabra, x0, x1)] en píxeles.

    Usa las cajas por carácter que mide el motor; si no están, reparte el ancho de la línea proporcionalmente al
    ancho estimado de cada letra.
    """
    if line.words:
        return list(line.words)
    text = line.text
    total = sum(_char_weight(c) for c in text) or 1.0
    width = line.x1 - line.x0
    out: list[tuple[str, float, float]] = []
    pos, start, acc = 0.0, None, ""
    for ch in text + " ":
        w = _char_weight(ch)
        if ch.isspace():
            if acc:
                out.append((acc, line.x0 + width * start / total, line.x0 + width * pos / total))
                acc, start = "", None
        else:
            if start is None:
                start = pos
            acc += ch
        pos += w
    return out


# ================================================================================ PDF buscable
_SYMBOL_FIX = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "..."}
_FONT = "helv"  # Helvetica estándar del PDF (no se incrusta): cubre el español; lo que no es Latin-1 queda como «?»


def _latin1(word: str) -> str:
    word = "".join(_SYMBOL_FIX.get(c, c) for c in word)
    return word.encode("latin-1", "replace").decode("latin-1")


def _insert_invisible_text(page, lines: list[OcrLine], sx: float, sy: float, ox: float = 0.0, oy: float = 0.0) -> int:
    """Escribe cada palabra como texto invisible (render_mode=3: sin relleno ni trazo) sobre su caja en la página.

    (x, y) de la imagen analizada → (ox + x·sx, oy + y·sy) en puntos de la página. Cada palabra se escala en horizontal
    para ocupar exactamente su tramo. Devuelve la cantidad de palabras escritas.
    """
    count = 0
    # Un solo `Shape` para toda la página: `page.insert_text` por palabra vuelve a recorrer el contenido de la página en
    # cada llamada (1,7 ms × ~700 palabras por página = la mitad del tiempo total del OCR).
    shape = page.new_shape()
    for line in lines:
        y_top, y_bot = oy + line.y0 * sy, oy + line.y1 * sy
        box_h = max(2.0, y_bot - y_top)
        fontsize = max(2.0, min(box_h * 0.82, 96.0))
        base_y = y_bot - box_h * 0.2  # línea base ≈ borde inferior menos el descenso típico
        for word, wx0, wx1 in split_words(line):
            word = _latin1(word)
            target = (wx1 - wx0) * sx
            natural = pymupdf.get_text_length(word, fontname=_FONT, fontsize=fontsize)
            if target <= 0.1 or natural <= 0.01:
                continue
            origin = pymupdf.Point(ox + wx0 * sx, base_y)
            shape.insert_text(origin, word, fontname=_FONT, fontsize=fontsize, render_mode=3,
                              morph=(origin, pymupdf.Matrix(target / natural, 1)))
            count += 1
    shape.commit()
    return count


def _strip_text_layer(page) -> None:
    """Quita el texto que ya tuviera la página (capa de un OCR anterior) para no duplicarlo; imágenes y dibujos quedan."""
    if page.get_text("text").strip():
        page.add_redact_annot(page.rect, fill=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)


def _jpeg(img) -> bytes:
    import cv2

    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        raise PdfError("No se pudo codificar la imagen de la página.")
    return buf.tobytes()


def build_searchable_pdf(
    source,
    out_path: str | Path,
    pages: Sequence[int] | None = None,
    deskew: bool = True,
    enhance_contrast: bool = True,
    progress: ProgressFn | None = None,
    cancel_event: threading.Event | None = None,
    metrics: RunMetrics | None = None,
    on_phase: PhaseFn | None = None,
) -> int:
    """Crea `out_path`: el mismo contenido con una capa de texto invisible, seleccionable y buscable.

    - Si la página es de un PDF y no hizo falta enderezarla, se conserva tal cual (sólo se le agrega el texto).
      El PDF se edita *en el lugar* sobre una copia en memoria (el original no se toca): así no se duplican fuentes
      ni recursos compartidos, como pasaba al copiar página por página con insert_pdf.
    - Si se enderezó, o el origen es una imagen, la página nueva es la imagen (JPEG) ya derecha, sin el filtro de
      contraste (éste se usa sólo para reconocer mejor y no altera lo que se ve).
    `metrics` recibe el tiempo total y por página; `on_phase` avisa «Guardando…» antes de la escritura final.
    Devuelve la cantidad de páginas escritas. Si se cancela, no deja ningún archivo.
    """
    paths = _normalize_source(source)
    total = count_pages(paths, pages)
    if total == 0:
        raise PdfError("No hay páginas para procesar.")
    if metrics is not None:
        metrics.start()
    out_path = Path(out_path)
    in_place = len(paths) == 1 and is_pdf(paths[0])
    doc = open_pdf(paths[0]) if in_place else pymupdf.open()
    position: dict[int, int] = {}  # índice original → posición actual en `doc`
    if in_place:
        wanted = [n - 1 for n in pages] if pages else list(range(doc.page_count))
        if pages:
            doc.select(wanted)  # sólo quedan las páginas pedidas, en el orden pedido
        position = {orig: pos for pos, orig in enumerate(wanted)}
    done = 0
    try:
        if progress:
            progress(0, total)
        for page_img in iter_pages(paths, pages):
            _check_cancel(cancel_event)
            img = page_img.image
            angle = estimate_skew_angle(img) if deskew else 0.0
            work = rotate_image(img, angle) if angle else img
            ocr_img = enhance_page_contrast(work) if enhance_contrast else work
            lines = recognize(ocr_img)
            _check_cancel(cancel_event)
            ph, pw = work.shape[:2]
            if in_place:
                pos = position[page_img.number - 1]
            if in_place and page_img.pdf_page is not None and not angle:
                # página original intacta (se ve exactamente igual); sólo se le suma la capa de texto invisible
                page = doc[pos]
                _strip_text_layer(page)
                _insert_invisible_text(page, lines, page.rect.width / pw, page.rect.height / ph)
            else:
                # página enderezada / imagen suelta: la imagen visual es la original girada, SIN el filtro de contraste
                # (éste vive sólo en la copia que se le dio al motor). Se mantiene el tamaño de página original.
                if in_place:
                    # delete_page invalida los objetos Page ya obtenidos: se borra primero y se crea la nueva después
                    doc.delete_page(pos)
                    page = doc.new_page(pno=pos if pos < doc.page_count else -1,
                                        width=page_img.width_pt, height=page_img.height_pt)
                else:
                    page = doc.new_page(width=page_img.width_pt, height=page_img.height_pt)
                k = min(page_img.width_pt / pw, page_img.height_pt / ph)  # el lienzo girado es algo mayor: entra completo
                ox, oy = (page_img.width_pt - pw * k) / 2, (page_img.height_pt - ph * k) / 2
                page.insert_image(pymupdf.Rect(ox, oy, ox + pw * k, oy + ph * k), stream=_jpeg(work))
                _insert_invisible_text(page, lines, k, k, ox, oy)
            done += 1
            del img, work, ocr_img, lines, page
            if done % 5 == 0:
                gc.collect()
            if progress:
                progress(done, total)
        _check_cancel(cancel_event)
        announce_save(on_phase)
        with Stopwatch(metrics):
            doc.save(str(out_path), garbage=SAVE_GARBAGE, deflate=True)
    except BaseException:
        doc.close()
        doc = None
        out_path.unlink(missing_ok=True)
        gc.collect()
        raise
    finally:
        if doc is not None:
            doc.close()
        gc.collect()
    if metrics is not None:
        metrics.finish(done)
    return done


# ================================================================================ texto editable
def lines_to_paragraphs(lines: list[OcrLine]) -> list[str]:
    """Ordena las cajas en orden de lectura y las agrupa en párrafos (texto de cada línea visual unido por espacios)."""
    if not lines:
        return []
    ordered = sorted(lines, key=lambda l: (l.y0 + l.y1) / 2)
    rows: list[list[OcrLine]] = []
    for ln in ordered:  # cajas con el mismo centro vertical = misma línea visual
        center = (ln.y0 + ln.y1) / 2
        if rows:
            last = rows[-1]
            ref = sum((l.y0 + l.y1) / 2 for l in last) / len(last)
            if abs(center - ref) <= 0.5 * min(ln.height, min(l.height for l in last)):
                last.append(ln)
                continue
        rows.append([ln])
    heights = sorted(max(l.height for l in r) for r in rows)
    median_h = heights[len(heights) // 2]
    paragraphs: list[list[str]] = []
    prev_bottom: float | None = None
    for row in rows:
        row.sort(key=lambda l: l.x0)
        text = " ".join(l.text for l in row)
        top = min(l.y0 for l in row)
        if prev_bottom is None or top - prev_bottom > 0.9 * median_h:
            paragraphs.append([text])
        else:
            paragraphs[-1].append(text)
        prev_bottom = max(l.y1 for l in row)
    return [" ".join(p) for p in paragraphs]


def page_marker(number: int, fmt: str) -> str:
    return f"*Página {number}*" if fmt == "md" else f"===== Página {number} ====="


def extract_ocr_text(
    source,
    out_path: str | Path | None = None,
    fmt: str = "md",
    pages: Sequence[int] | None = None,
    deskew: bool = True,
    enhance_contrast: bool = True,
    progress: ProgressFn | None = None,
    cancel_event: threading.Event | None = None,
    metrics: RunMetrics | None = None,
) -> str:
    """Texto reconocido, por páginas (separadas con una marca) y párrafos. Si se da `out_path`, también lo guarda."""
    if fmt not in TEXT_FORMATS:
        raise ValueError(f"Formato desconocido: {fmt}")
    paths = _normalize_source(source)
    total = count_pages(paths, pages)
    if total == 0:
        raise PdfError("No hay páginas para procesar.")
    if metrics is not None:
        metrics.start()
    chunks: list[str] = []
    done = 0
    if progress:
        progress(0, total)
    for page_img in iter_pages(paths, pages):
        _check_cancel(cancel_event)
        img = page_img.image
        work = rotate_image(img, estimate_skew_angle(img)) if deskew else img
        ocr_img = enhance_page_contrast(work) if enhance_contrast else work
        paragraphs = lines_to_paragraphs(recognize(ocr_img))
        body = "\n\n".join(paragraphs) if paragraphs else "(sin texto reconocido)"
        chunks.append(f"{page_marker(page_img.number, fmt)}\n\n{body}")
        done += 1
        del img, work, ocr_img
        if done % 5 == 0:
            gc.collect()
        if progress:
            progress(done, total)
    sep = "\n\n---\n\n" if fmt == "md" else "\n\n"
    text = sep.join(chunks).strip() + "\n"
    gc.collect()
    if out_path is not None:
        Path(out_path).write_text(text, encoding="utf-8")
    if metrics is not None:
        metrics.finish(done)
    return text

