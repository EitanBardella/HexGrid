"""Markdown → PDF editorial con el motor nativo de PyMuPDF (`pymupdf.Story`), sin navegador ni dependencias pesadas.

Flujo: Markdown → HTML (paquete `markdown`) → CSS generado a partir de un `Style` → `Story` (paginación
automática, tablas, listas, citas y bloques de código en vectores) → encabezado/pie/numeración estampados
en una segunda pasada, cuando ya se sabe cuántas páginas hay.

Los estilos (`Style`) son datos puros: se guardan como JSON en `%APPDATA%\\HexGrid\\templates\\`.
"""
from __future__ import annotations

import functools
import gc
import html as html_lib
import io
import json
import os
import re
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import markdown
import pymupdf
from PIL import Image

from . import md_diagrams, md_extras, md_math, md_obsidian, themes
from .pdf_engine import PdfError, Thumbnail, render_page

ProgressCallback = Callable[[int, int], None]

# --------------------------------------------------------------------------------------- opciones
FONTS = {"sans": "Sans-serif", "serif": "Serif", "mono": "Monospace", "arial": "Arial", "calibri": "Calibri",
         "verdana": "Verdana", "georgia": "Georgia", "times": "Times New Roman", "consolas": "Consolas"}
FONT_CSS = {"sans": "sans-serif", "serif": "serif", "mono": "monospace"}
# Familias reales de Windows: (archivos regular, negrita, cursiva, negrita cursiva, genérica de respaldo)
SYSTEM_FONTS = {
    "arial": ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf", "sans-serif"),
    "calibri": ("calibri.ttf", "calibrib.ttf", "calibrii.ttf", "calibriz.ttf", "sans-serif"),
    "verdana": ("verdana.ttf", "verdanab.ttf", "verdanai.ttf", "verdanaz.ttf", "sans-serif"),
    "georgia": ("georgia.ttf", "georgiab.ttf", "georgiai.ttf", "georgiaz.ttf", "serif"),
    "times": ("times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf", "serif"),
    "consolas": ("consola.ttf", "consolab.ttf", "consolai.ttf", "consolaz.ttf", "monospace"),
}


def _fonts_dir() -> Path:
    return Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"


@functools.lru_cache(maxsize=16)
def resolve_font(key: str) -> tuple[str, str, dict[str, bytes]]:
    """(familia CSS, reglas @font-face, archivos de fuente) para una familia de la plantilla.

    Las genéricas (Sans-serif, Serif, Monospace) usan las fuentes incluidas en el motor. Las familias de Windows se
    incrustan desde C:\\Windows\\Fonts; si el archivo no existe en este equipo se cae a la genérica equivalente.
    """
    if key in FONT_CSS:
        return FONT_CSS[key], "", {}
    spec = SYSTEM_FONTS.get(key)
    if spec is None:
        return "sans-serif", "", {}
    folder = _fonts_dir()
    regular = folder / spec[0]
    if not regular.is_file():
        return spec[4], "", {}
    family = f"HG{key.capitalize()}"
    faces, files = [], {}
    for fname, weight, style_ in zip(spec[:4], ("normal", "bold", "normal", "bold"), ("normal", "normal", "italic", "italic")):
        path = folder / fname
        if path.is_file():
            try:
                files[fname] = path.read_bytes()
            except OSError:
                continue
            faces.append(f"@font-face {{ font-family: {family}; font-weight: {weight}; font-style: {style_}; src: url({fname}); }}")
    if spec[0] not in files:
        return spec[4], "", {}
    return f'{family}, {spec[4]}', "\n".join(faces) + "\n", files


def font_files(style: "Style") -> dict[str, bytes]:
    return resolve_font(style.font)[2]
HEADINGS = {"underline": "Línea inferior", "sidebar": "Barra lateral", "simple": "Simple"}
PAGE_SIZES = {"A4": (595.276, 841.89), "Carta": (612.0, 792.0)}
# etiqueta → (arriba/abajo, izquierda/derecha) en mm
MARGINS = {"Estrecho (12 mm)": (12, 12), "Compacto (14 × 15 mm)": (14, 15), "Normal (20 mm)": (20, 20),
           "Amplio (28 mm)": (28, 28)}
MM = 72.0 / 25.4

BASE_PT_RANGE = (9.0, 13.0)
LINE_HEIGHT_RANGE = (1.2, 1.8)
MARGIN_RANGE = (8, 40)

ACCENT_PRESETS = ["#1E3A8A", "#0F766E", "#0E7490", "#7C3AED", "#B91C1C", "#B45309", "#111827"]
TEXT_PRESETS = ["#111827", "#1F2937", "#374151", "#1E293B", "#2B2118"]

HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
TEXT_EXTENSIONS = (".md", ".markdown", ".txt")


# ------------------------------------------------------------------------------------------- estilo
@dataclass(frozen=True)
class Style:
    font: str = "sans"
    base_pt: float = 11.0
    line_height: float = 1.5
    accent: str = "#1E3A8A"
    text_color: str = "#1F2937"
    heading_style: str = "underline"
    page_size: str = "A4"
    margin_mm: int = 20  # márgenes superior e inferior
    margin_h_mm: int = 0  # izquierda y derecha (0 = igual que margin_mm)
    header_text: str = ""
    footer_text: str = ""
    page_numbers: bool = False
    header_rule: bool = False  # línea divisoria bajo el encabezado y sobre el pie
    code_box: bool = True  # bloques de código en caja resaltada
    table_zebra: bool = False  # filas alternas con fondo suave
    compact: bool = False  # listas con sangría reducida

    @property
    def mx_mm(self) -> int:
        return self.margin_h_mm or self.margin_mm

    @staticmethod
    def from_dict(data: dict) -> "Style":
        """Estilo válido a partir de un dict arbitrario: ignora claves desconocidas y corrige valores fuera de rango."""
        base = Style()
        if not isinstance(data, dict):
            return base
        v: dict = {}
        font = data.get("font")
        v["font"] = font if font in FONTS else base.font
        v["base_pt"] = _clamp_num(data.get("base_pt"), *BASE_PT_RANGE, base.base_pt)
        v["line_height"] = _clamp_num(data.get("line_height"), *LINE_HEIGHT_RANGE, base.line_height)
        for key in ("accent", "text_color"):
            c = data.get(key)
            v[key] = c.upper() if isinstance(c, str) and HEX_RE.match(c) else getattr(base, key)
        hs = data.get("heading_style")
        v["heading_style"] = hs if hs in HEADINGS else base.heading_style
        ps = data.get("page_size")
        v["page_size"] = ps if ps in PAGE_SIZES else base.page_size
        v["margin_mm"] = int(_clamp_num(data.get("margin_mm"), *MARGIN_RANGE, base.margin_mm))
        mh = data.get("margin_h_mm")
        v["margin_h_mm"] = int(_clamp_num(mh, *MARGIN_RANGE, 0)) if mh else 0
        for key in ("header_text", "footer_text"):
            t = data.get(key)
            v[key] = t.strip()[:200] if isinstance(t, str) else ""
        for key in ("page_numbers", "header_rule", "code_box", "table_zebra", "compact"):
            v[key] = bool(data.get(key, getattr(base, key)))
        return Style(**v)

    def to_dict(self) -> dict:
        return asdict(self)


def _clamp_num(value, lo: float, hi: float, default: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    if n != n:  # NaN
        return default
    return max(lo, min(hi, n))


PRESETS: dict[str, Style] = {
    "Académico / Apuntes": Style(
        font="serif", base_pt=11, line_height=1.45, accent="#1E3A8A", text_color="#1F2937",
        heading_style="sidebar", margin_mm=20, code_box=True, table_zebra=True,
        header_text="{titulo}", page_numbers=True),
    "Informe Ejecutivo": Style(
        font="sans", base_pt=10.5, line_height=1.4, accent="#0F3D5E", text_color="#1F2937",
        heading_style="underline", margin_mm=20, header_text="Informe Ejecutivo", page_numbers=True,
        header_rule=True, code_box=True, table_zebra=True),
    "Minimalista Moderno": Style(
        font="sans", base_pt=11, line_height=1.75, accent="#111827", text_color="#374151",
        heading_style="simple", margin_mm=28, code_box=False, table_zebra=False),
    "Técnico / Código": Style(
        font="sans", base_pt=10, line_height=1.45, accent="#0E7490", text_color="#1E293B",
        heading_style="underline", margin_mm=20, page_numbers=True, code_box=True, table_zebra=True),
}
DEFAULT_PRESET = "Académico / Apuntes"

EXAMPLE_MARKDOWN = """\
# Guía rápida de Markdown

Un **documento de ejemplo** para probar la plantilla: texto en *cursiva*, **negrita**, `código en línea`
y [enlaces](https://example.com). Cambiá el estilo y mirá cómo se actualiza la vista previa.

## Listas

- Primer punto con **énfasis**
- Segundo punto
  - Subpunto anidado
- Tercer punto

1. Pasos numerados
2. Uno detrás de otro
3. Sin salirse del margen

## Cita

> La simplicidad es la máxima sofisticación.
> — atribuida a Leonardo da Vinci

## Tabla

| Herramienta | Categoría   | Peso aprox. |
|-------------|:-----------:|------------:|
| Unir        | Organizar   |      1,2 MB |
| Comprimir   | Optimizar   |      0,4 MB |
| Firmar      | Estampar    |      0,9 MB |
| Markdown    | Convertir   |      0,2 MB |

## Código

```python
def saludar(nombre: str) -> str:
    return f"Hola, {nombre}"

print(saludar("mundo"))
```

### Subtítulo de tercer nivel

Un párrafo más largo para ver el interlineado y la justificación del texto: Lorem ipsum dolor sit amet,
consectetur adipiscing elit, sed do eiusmod tempor incididunt ut labore et dolore magna aliqua. Ut enim
ad minim veniam, quis nostrud exercitation ullamco laboris nisi ut aliquip ex ea commodo consequat.

---

Fin del documento.
"""


# ---------------------------------------------------------------------------------- plantillas guardadas
def templates_dir() -> Path:
    """%APPDATA%\\HexGrid\\templates (o PDFTOOLKIT_CONFIG_DIR\\templates en pruebas)."""
    return themes.config_dir() / "templates"


def _slug(name: str) -> str:
    s = re.sub(r"[^\w\-]+", "_", name.strip(), flags=re.UNICODE).strip("_")
    return (s or "plantilla")[:60]


def clean_template_name(name: str) -> str:
    """Nombre legible y seguro (sin caracteres de control ni espacios sobrantes)."""
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f]", "", name or "")).strip()[:60]


def list_user_templates() -> dict[str, Style]:
    """Plantillas propias guardadas (ordenadas por nombre). Los archivos ilegibles se ignoran."""
    found: dict[str, Style] = {}
    folder = templates_dir()
    if not folder.is_dir():
        return found
    for path in sorted(folder.glob("*.json")):
        try:
            name, style = _read_template(path)
        except (OSError, ValueError):
            continue
        if name not in PRESETS:
            found[name] = style
    return dict(sorted(found.items(), key=lambda kv: kv[0].casefold()))


def all_styles() -> dict[str, Style]:
    """Presets de fábrica seguidos de las plantillas propias."""
    return {**PRESETS, **list_user_templates()}


def get_style(name: str) -> Style:
    styles = all_styles()
    if name not in styles:
        raise PdfError(f"No existe la plantilla «{name}».")
    return styles[name]


def _read_template(path: Path) -> tuple[str, Style]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("style"), dict):
        raise ValueError("no es una plantilla de HexGrid")
    name = clean_template_name(str(data.get("name") or path.stem))
    if not name:
        raise ValueError("la plantilla no tiene nombre")
    return name, Style.from_dict(data["style"])


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _template_json(name: str, style: Style) -> str:
    return json.dumps({"app": "HexGrid", "type": "md_pdf_template", "version": 1, "name": name,
                       "style": style.to_dict()}, ensure_ascii=False, indent=2)


def save_template(name: str, style: Style) -> str:
    """Guarda (o reemplaza) una plantilla propia. Devuelve el nombre limpio con el que quedó."""
    name = clean_template_name(name)
    if not name:
        raise ValueError("Escribí un nombre para la plantilla.")
    if name in PRESETS:
        raise ValueError(f"«{name}» es un estilo incorporado: elegí otro nombre.")
    # Si ya había una plantilla con ese nombre, se reutiliza su archivo (evita duplicados por mayúsculas, etc.)
    target = templates_dir() / f"{_slug(name)}.json"
    for path in templates_dir().glob("*.json") if templates_dir().is_dir() else []:
        try:
            if _read_template(path)[0] == name:
                target = path
                break
        except (OSError, ValueError):
            continue
    _atomic_write(target, _template_json(name, style))
    return name


def delete_template(name: str) -> bool:
    folder = templates_dir()
    if not folder.is_dir():
        return False
    for path in folder.glob("*.json"):
        try:
            if _read_template(path)[0] == name:
                path.unlink()
                return True
        except (OSError, ValueError):
            continue
    return False


def export_template(name: str, style: Style, dst: str | Path) -> None:
    _atomic_write(Path(dst), _template_json(clean_template_name(name) or "plantilla", style))


def import_template(src: str | Path) -> tuple[str, Style]:
    """Lee un .json exportado (valida y corrige valores). No lo guarda: lo hace quien llama."""
    try:
        return _read_template(Path(src))
    except (OSError, ValueError) as exc:
        raise PdfError(f"No se pudo importar la plantilla: {exc}") from exc


# --------------------------------------------------------------------------------------- HTML y CSS
_MD_EXTENSIONS = ["tables", "fenced_code", "sane_lists", "attr_list", "def_list", "abbr", "footnotes", "md_in_html"]


_DANGEROUS_BLOCK = re.compile(r"<\s*(script|iframe|object|embed|applet|frameset|frame)\b[^>]*>.*?<\s*/\s*\1\s*>", re.I | re.S)
_DANGEROUS_TAG = re.compile(r"<\s*/?\s*(script|iframe|object|embed|applet|frameset|frame|base|meta|link|form|input|button)\b[^>]*>", re.I)
_EVENT_ATTR = re.compile(r"""\s+on\w+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.I)
_URL_ATTR = re.compile(r"""\s(href|src|xlink:href|poster|data|action|formaction)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_SCHEME = re.compile(r"^\s*([a-z][a-z0-9+.\-]*):", re.I)


def _safe_url(attr: str, url: str) -> bool:
    """Los enlaces sólo pueden ser http(s)/mailto/#ancla; los recursos (src…) sólo relativos a la carpeta del .md o data:image."""
    u = html_lib.unescape(url).strip().replace("\\", "/")
    m = _SCHEME.match(u)
    if attr.lower() == "href":
        return u.startswith("#") or (m is not None and m.group(1).lower() in ("http", "https", "mailto")) or (
            m is None and not u.startswith(("/", "//")) and ".." not in u.split("/"))
    if m is not None:  # recurso con esquema: sólo imágenes incrustadas
        return u.lower().startswith("data:image/") and not u.lower().startswith("data:image/svg")
    return not (u.startswith(("/", "//")) or ".." in u.split("/"))  # nada de rutas absolutas ni de salir de la carpeta


def sanitize_html(body: str) -> str:
    """Quita etiquetas activas, manejadores on*, y URL `file:`/`javascript:`/http(s) remotos usados como recurso."""
    body = _DANGEROUS_BLOCK.sub("", body)
    body = _DANGEROUS_TAG.sub("", body)
    body = _EVENT_ATTR.sub("", body)

    def fix(m: re.Match) -> str:
        url = m.group(2) if m.group(2) is not None else m.group(3)
        return m.group(0) if _safe_url(m.group(1), url) else ""

    return _URL_ATTR.sub(fix, body)


def _md(text: str) -> str:
    return sanitize_html(markdown.markdown(text or "", extensions=_MD_EXTENSIONS, output_format="html"))


@dataclass
class Diagram:
    id: str
    svg: str
    w_pt: float
    h_pt: float


@dataclass
class Prepared:
    html: str
    assets: dict[str, bytes]
    diagrams: list[Diagram]
    title: str
    follow: dict[str, str] = field(default_factory=dict)  # id de título → id del bloque que le sigue
    maths: dict[str, md_math.MathItem] = field(default_factory=dict)  # fórmulas LaTeX (id del hueco → fórmula)


_SPACER = "hx_spacer.png"


def _spacer_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (2, 2), (255, 255, 255, 0)).save(buf, "PNG")
    return buf.getvalue()


def _pop_h1(text: str) -> tuple[str, str]:
    """Saca el primer `# Título` (fuera de bloques de código) del texto."""
    lines = text.split("\n")
    fence = None
    for i, ln in enumerate(lines):
        m = re.match(r"^\s{0,3}(`{3,}|~{3,})", ln)
        if fence is None and m:
            fence = m.group(1)[:3]
        elif fence is not None and ln.strip().startswith(fence):
            fence = None
        elif fence is None:
            h = re.match(r"^#\s+(.+?)\s*#*\s*$", ln)
            if h:
                return "\n".join(lines[:i] + lines[i + 1:]).lstrip("\n"), h.group(1)
    return text, ""


def _inline_html(md: str) -> str:
    out = _md(md).strip()
    return re.sub(r"^<p>(.*)</p>$", r"\1", out, flags=re.S)


def _callout_is_short(inner: str) -> bool:
    return len(inner) <= 150 and inner.count("\n") <= 2 and "|" not in inner and "```" not in inner


def prepare_html(text: str, style: Style | None = None, title: str = "", fallback_title: bool = False) -> Prepared:
    """HTML del cuerpo y recursos para `Story`.

    - Frontmatter fuera (sus `tags:` y `title:` se conservan), #tags iniciales como etiquetas, emojis a ASCII,
      ==resaltado==, [[wikilinks]] y fórmulas `$...$`.
    - El primer `# H1` (o `title:` del frontmatter, o el nombre del archivo si `fallback_title`) es el título centrado.
    - Callouts `> [!tipo]` en cajas con borde de color; dos cortos seguidos van lado a lado.
    - Bloques ```mermaid (graph/flowchart/mindmap) y ```markmap → SVG vectorial (los diagramas que no se pueden
      interpretar quedan como código). Se reserva un hueco en la página y `render_pdf_bytes` dibuja el SVG encima.
    """
    style = style or Style()
    text, fm_tags, fm_title = md_obsidian.strip_frontmatter(text or "")
    text, lead_tags = md_obsidian.extract_leading_tags(text)
    text, h1 = _pop_h1(text)
    content = page_geometry(style)[1]
    # fórmulas LaTeX: sólo se prepara el compositor si el texto tiene algún «$» (sin él no se carga nada)
    math = md_math.MathHandler(style.base_pt, style.text_color, content.width, style.accent) if "$" in text or "$" in h1 else None
    if math is not None:
        math.default_level = 0  # el título del documento (letra grande y color de acento)
        math.set_heading(None)
    doc_title = _inline_html(md_obsidian.convert_inline(h1, math)) if h1 else html_lib.escape(
        fm_title or (title if fallback_title else ""))
    plain_title = re.sub(r"<[^>]+>", "", html_lib.unescape(doc_title)).strip()
    if math is not None:
        math.default_level = None
        math.set_heading(None)
    text = md_obsidian.convert_inline(text, math)
    ex = md_extras.extract_blocks(text)
    pal = md_extras.Palette.from_style(style.accent, style.text_color)
    replacements: dict[str, str] = {}

    # --- callouts (con pares cortos consecutivos en dos columnas)
    htmls = [md_extras.callout_html(k, t, _md(md_extras.loosen_lists(inner))) for k, t, inner in ex.callouts]
    i = 0
    while i < len(ex.callouts):
        paired = (i + 1 < len(ex.callouts) and _callout_is_short(ex.callouts[i][2]) and _callout_is_short(ex.callouts[i + 1][2])
                  and re.search(rf"HXCALLOUT{i}\s+HXCALLOUT{i + 1}(?!\d)", ex.text))
        if paired:
            replacements[f"HXCALLOUT{i}"] = (f'<table class="calltable"><tr><td>{htmls[i]}</td><td>{htmls[i + 1]}</td></tr></table>')
            replacements[f"HXCALLOUT{i + 1}"] = ""
            i += 2
        else:
            replacements[f"HXCALLOUT{i}"] = htmls[i]
            i += 1

    # --- diagramas
    assets: dict[str, bytes] = {}
    diagrams: list[Diagram] = []
    dh: dict[int, float] = {}
    for n, (kind, code) in enumerate(ex.mermaid):
        rendered = md_diagrams.render_diagram(kind, code, pal)
        if rendered is None:
            replacements[f"HXMERMAID{n}"] = f"<pre><code>{html_lib.escape(code)}</code></pre>"
            continue
        svg, w, h = rendered
        k = min(content.width / w, content.height * 0.88 / h, 1.1)  # a todo el ancho útil y hasta el 88 % del alto; sin agrandar el texto de más
        diagrams.append(Diagram(f"dg{n}", svg, w * k, h * k))
        dh[n] = h * k
        assets[_SPACER] = _spacer_png()
        replacements[f"HXMERMAID{n}"] = (
            f'<div id="dg{n}" style="text-align: center; margin: 2pt 0 4pt 0;">'
            f'<img src="{_SPACER}" alt="dg{n}" style="width: {w * k:.1f}pt; height: {h * k:.1f}pt;"/></div>')
    body = markdown_to_html(ex.text, style.table_zebra, style)
    counter = iter(range(10_000))

    def tag(m: re.Match) -> str:  # todos los títulos llevan id: render_pdf_bytes los usa para no dejarlos huérfanos al pie
        return f'<h{m.group(1)} id="hh{next(counter)}"{m.group(2)}>'

    body = re.sub(r"<h([1-6])(?![^>]*\bid=)([^>]*)>", tag, body)
    for key, html in replacements.items():
        body = re.sub(rf"<p>{key}</p>", lambda _m, h=html: h, body)
    follow: dict[str, str] = {}
    nb = iter(range(10_000))

    def mark_next(m: re.Match) -> str:
        attrs = m.group(4)
        found = re.search(r'id="([^"]+)"', attrs)
        nid = found.group(1) if found else f"nb{next(nb)}"
        follow[m.group(2)] = nid
        if not found:
            attrs = f' id="{nid}"{attrs}'
        return f"{m.group(1)}<{m.group(3)}{attrs}>"

    body = re.sub(r'(<h[1-6] id="(hh\d+)"[^>]*>.*?</h[1-6]>\s*)<(h[1-6]|p|ul|ol|div|table|blockquote|pre)\b([^>]*)>',
                  mark_next, body, flags=re.S)
    head = md_obsidian.tags_html(fm_tags + lead_tags)
    if doc_title:
        head += f'<h1 class="doc-title">{doc_title}</h1>'
    html_all = head + body
    maths: dict[str, md_math.MathItem] = {}
    if math is not None and math.items:
        html_all = math.finish(html_all, _SPACER)  # marcadores → huecos (imagen espaciadora con el tamaño de la fórmula)
        plain_title = math.plain_text(  # encabezado y metadatos: símbolos Unicode en lugar del LaTeX crudo
            plain_title, lambda tex: html_lib.unescape(re.sub(r"<[^>]+>", "", md_obsidian.latex_to_html(tex))))
        assets[_SPACER] = _spacer_png()
        maths = dict(math.items)
    if math is not None:
        math.release()  # el caché de fórmulas no sobrevive a la conversión
    return Prepared(html_all, assets, diagrams, plain_title, follow, maths)


def markdown_to_html(text: str, zebra: bool = False, style: "Style | None" = None) -> str:
    """HTML del cuerpo. Las tablas reciben sus estilos *en línea* en cada celda (encabezado de color sólido, bordes
    completos, columnas iguales y filas alternas): así no dependen de reglas CSS sobre <tr> que el motor ignora."""
    body = _md(text)
    if "<table" in body:
        body = _style_tables(body, zebra, style or Style())
    return _wrap_code(body)


def _style_tables(body: str, zebra: bool, style: "Style") -> str:
    th_bg = themes.mix(style.accent, "#000000", 0.12)
    th_fg = "#FFFFFF" if themes.contrast_ratio("#FFFFFF", th_bg) >= 3 else "#111827"
    alt_bg = _tint(style.accent, 0.955)
    grid = "#CBD5E1"

    def add_style(attrs: str, css: str) -> str:
        found = re.search(r'style="([^"]*)"', attrs)
        if found:
            return attrs.replace(found.group(0), f'style="{css} {found.group(1)}"', 1)
        return f' style="{css}"{attrs}'

    def one_table(m: re.Match) -> str:
        table = m.group(0)
        first = re.search(r"<tr[^>]*>.*?</tr>", table, re.S)
        n = len(re.findall(r"<th\b", first.group(0))) if first else 0
        width = f"width: {100 / n:.2f}%;" if n >= 2 else ""
        out, row = [], 0
        for part in re.split(r"(<tr[^>]*>)", table):
            if part.startswith("<tr"):
                row += 1
                out.append("<tr>")
                continue
            # row 1 = encabezado; zebra en las filas pares del cuerpo (la 2.ª, 4.ª…, contando la 1.ª del cuerpo como impar)
            shade = zebra and row >= 3 and (row - 1) % 2 == 0
            part = re.sub(r"<th\b([^>]*)>", lambda t: "<th" + add_style(
                t.group(1), f"{width} background-color: {th_bg}; color: {th_fg}; border: 0.5pt solid {th_bg};") + ">", part)
            part = re.sub(r"<td\b([^>]*)>", lambda t: "<td" + add_style(
                t.group(1), f"border: 0.5pt solid {grid};" + (f" background-color: {alt_bg};" if shade else "")) + ">", part)
            out.append(part)
        return "".join(out)

    return re.sub(r"<table.*?</table>", one_table, body, flags=re.S)


def _wrap_code(body: str, width: int = 88) -> str:
    """El motor no parte líneas dentro de <pre>: se cortan en `width` columnas para que no se salgan de la caja."""
    def fix(m: re.Match) -> str:
        pre_open, inner, pre_close = m.group(1), m.group(2), m.group(3)
        code_open = re.match(r"<code[^>]*>", inner)
        code_close = inner.endswith("</code>") or inner.rstrip().endswith("</code>")
        head = code_open.group(0) if code_open else ""
        text = inner[len(head):]
        tail = ""
        if code_close:
            idx = text.rindex("</code>")
            text, tail = text[:idx], text[idx:]
        lines = []
        for line in text.split("\n"):
            while len(html_lib.unescape(line)) > width:
                plain = html_lib.unescape(line)
                lines.append(html_lib.escape(plain[:width], quote=False))
                line = html_lib.escape(plain[width:], quote=False)
            lines.append(line)
        return pre_open + head + "\n".join(lines) + tail + pre_close

    return re.sub(r"(<pre[^>]*>)(.*?)(</pre>)", fix, body, flags=re.S)


def _tint(hex_color: str, t: float) -> str:
    """Mezcla `hex_color` con blanco (t = fracción de blanco)."""
    return themes.mix(hex_color, "#FFFFFF", t)


def build_css(style: Style) -> str:
    # Ojo: sin padding vertical en th/td. Con él, MuPDF vuelve a dibujar los fondos de las celdas en las páginas
    # siguientes (barras fantasma); el alto de las filas sale del interlineado.
    a, tx = style.accent, style.text_color
    soft = _tint(a, 0.92)
    rule = _tint(a, 0.75)
    muted = themes.mix(tx, "#FFFFFF", 0.35)
    heading = {
        "underline": {
            1: f"border-bottom: 1.5pt solid {a}; padding-bottom: 3pt;",
            2: f"border-bottom: 0.6pt solid {rule}; padding-bottom: 2pt;",
        },
        "sidebar": {
            1: f"border-left: 4pt solid {a}; padding-left: 8pt;",
            2: f"border-left: 3pt solid {a}; padding-left: 7pt;",
            3: f"border-left: 2pt solid {rule}; padding-left: 6pt;",
        },
        "simple": {},
    }[style.heading_style]
    # Sin padding vertical en cajas con fondo (MuPDF las re-dibuja como barras fantasma al inicio de las páginas
    # siguientes): el aire de arriba y abajo se hace con bordes del mismo color del fondo.
    code_block = (f"background-color: {soft}; border: 0.6pt solid {rule}; border-top: 5pt solid {soft}; "
                  f"border-bottom: 5pt solid {soft}; padding: 0 6pt;"
                  if style.code_box else "padding: 0 0 0 10pt;")
    gap = 7  # aire cómodo entre bloques, igual en todos los estilos (se prioriza leer a gusto sobre ahorrar hojas)
    li_gap = 3
    list_pad = "padding-left: 14pt; margin-left: 0;" if style.compact else ""
    grid = "#CBD5E1"
    th_bg = themes.mix(a, "#000000", 0.12)  # encabezado de tabla oscuro (color principal de la plantilla)
    th_fg = "#FFFFFF" if themes.contrast_ratio("#FFFFFF", th_bg) >= 3 else "#111827"
    family_css, faces_css, _files = resolve_font(style.font)
    parts = [faces_css, f"""
body {{ font-family: {family_css}; font-size: {style.base_pt:g}pt; line-height: {style.line_height:g}; color: {tx}; }}
p {{ margin-top: 0; margin-bottom: {gap:g}pt; }}
h1, h2, h3, h4, h5, h6 {{ color: {a}; font-weight: bold; line-height: 1.2; margin-top: 8pt; margin-bottom: 3pt; }}
h1 {{ font-size: 1.8em; margin-top: 14pt; margin-bottom: 10pt; }}
h2 {{ font-size: 1.4em; margin-top: 14pt; margin-bottom: 6pt; }}
h3 {{ font-size: 1.18em; margin-top: 10pt; margin-bottom: 4pt; }}
h4 {{ font-size: 1.05em; margin-top: 8pt; margin-bottom: 3pt; }}
h5, h6 {{ font-size: 1em; color: {tx}; }}
a {{ color: {a}; text-decoration: underline; }}
strong, b {{ font-weight: bold; }}
em, i {{ font-style: italic; }}
ul, ol {{ margin-top: 0; margin-bottom: {gap:g}pt; {list_pad} }}
li {{ margin-bottom: {li_gap:g}pt; }}
blockquote {{ margin: 6pt 0 9pt 0; padding: 1pt 0 1pt 9pt; border-left: 3pt solid {a}; color: {muted}; font-style: italic; }}
code {{ font-family: monospace; font-size: 0.92em; color: {a}; }}
pre {{ font-family: monospace; font-size: 0.88em; line-height: 1.3; color: {tx}; margin: 4pt 0 10pt 0; {code_block} }}
pre code {{ color: {tx}; font-size: 1em; }}
hr {{ border-top: 0.8pt solid {rule}; margin: 12pt 0; }}
table {{ width: 100%; border-collapse: collapse; margin: 8pt 0 10pt 0; }}
th {{ background-color: {th_bg}; color: {th_fg}; font-weight: bold; padding: 0 5pt; line-height: 1.75; border: 0.5pt solid {th_bg}; }}
td {{ padding: 0 5pt; line-height: 1.75; border: 0.5pt solid {grid}; }}
img {{ max-width: 100%; }}
.callout {{ margin: 8pt 0 10pt 0; padding: 0 8pt; }}
.callout p {{ margin: 0 0 4pt 0; }}
.callout-title {{ margin: 0 0 2pt 0; }}
.tags {{ margin: 0 0 {gap:g}pt 0; font-size: 0.85em; line-height: 1.6; text-align: center; }}
.doc-title {{ text-align: center; font-size: 2em; color: {a}; margin: 0 0 12pt 0; border-bottom: 1.5pt solid {a}; padding-bottom: 3pt; }}
.hl {{ background-color: #FEF08A; color: #1F2937; }}
.calltable {{ width: 100%; margin: 8pt 0 10pt 0; border-collapse: collapse; }}
.calltable .callout {{ margin: 0; }}
.calltable td {{ width: 50%; vertical-align: top; padding: 0 4pt; border: 0; line-height: {style.line_height:g}; }}
.tag {{ color: {a}; background-color: {soft}; }}
.wikilink {{ color: {a}; }}
.math {{ font-family: serif; }}
"""]
    for level, css in heading.items():
        parts.append(f"h{level} {{ {css} }}\n")
    if style.heading_style == "simple":
        parts.append(f"h1 {{ color: {tx}; }}\nh2, h3, h4 {{ color: {tx}; }}\n")
    return "".join(parts)


# ----------------------------------------------------------------------------------------- render
def page_geometry(style: Style) -> tuple[pymupdf.Rect, pymupdf.Rect]:
    """(página, área de contenido) en puntos."""
    w, h = PAGE_SIZES[style.page_size]
    my, mx = style.margin_mm * MM, style.mx_mm * MM
    return pymupdf.Rect(0, 0, w, h), pymupdf.Rect(mx, my, w - mx, h - my)


class RenderCancelled(Exception):
    """La vista previa quedó obsoleta (el usuario cambió algo): se abandona el render a medias."""


def release_engine_memory() -> None:
    """Devuelve a Windows la memoria que el motor (MuPDF) y Python retienen tras un render pesado."""
    gc.collect()
    try:
        pymupdf.TOOLS.store_shrink(100)  # vacía la caché interna de MuPDF (fuentes, imágenes decodificadas)
    except Exception:  # noqa: BLE001
        pass


def render_pdf_bytes(text: str, style: Style, base_dir: str | Path | None = None, title: str = "",
                     fallback_title: bool = False, should_cancel: Callable[[], bool] | None = None) -> bytes:
    """PDF completo (paginado, con diagramas vectoriales, encabezado/pie y numeración) como bytes.

    `should_cancel` se consulta entre páginas y pasadas: si devuelve True se lanza `RenderCancelled`.
    """
    try:
        return _render_pdf_bytes(text, style, base_dir, title, fallback_title, should_cancel)
    finally:
        release_engine_memory()


def _render_pdf_bytes(text: str, style: Style, base_dir, title: str, fallback_title: bool, should_cancel) -> bytes:
    def check() -> None:
        if should_cancel is not None and should_cancel():
            raise RenderCancelled()

    if not (text or "").strip():
        raise PdfError("No hay texto para convertir.")
    mediabox, where = page_geometry(style)
    prep = prepare_html(text, style, title, fallback_title)
    css = build_css(style)
    by_id = {d.id: d for d in prep.diagrams}

    def rectfn(_n: int, _filled) -> tuple:
        check()
        return mediabox, where, None

    breaks: set[str] = set()
    placed: dict[str, tuple[int, pymupdf.Rect]] = {}
    buf = io.BytesIO()
    min_room = 3.2 * style.base_pt * style.line_height + 10  # debajo del título tienen que entrar al menos ~3 líneas
    for _attempt in range(40):
        check()
        current = prep.html
        for hid in breaks:
            current = current.replace(f'id="{hid}"', f'id="{hid}" style="page-break-before: always"', 1)
        archive = pymupdf.Archive(str(base_dir)) if base_dir else pymupdf.Archive()
        for name, data in {**font_files(style), **prep.assets}.items():
            archive.add(data, name)
        story = pymupdf.Story(html=current, user_css=css, em=style.base_pt, archive=archive)
        opened: dict[str, tuple[int, pymupdf.Rect]] = {}
        closed: dict[str, tuple[int, pymupdf.Rect]] = {}
        placed = {}
        buf = io.BytesIO()
        writer = pymupdf.DocumentWriter(buf)

        def on_pos(pos) -> None:
            if pos.id:
                (opened if pos.open_close & 1 else closed)[pos.id] = (pos.page_num, pymupdf.Rect(pos.rect))
            if pos.id in by_id and pos.open_close & 1:
                placed[pos.id] = (pos.page_num, pymupdf.Rect(pos.rect))

        try:
            story.write(writer, rectfn, on_pos)
        finally:
            writer.close()
            del story, writer, archive, on_pos  # corta referencias cruzadas para que MuPDF libere ya cada pasada
        # Título huérfano: el bloque que le sigue empieza en otra página, o quedan menos de ~3 líneas debajo.
        # Se pasa completo (título + bloque) a la página siguiente.
        # Se corrige de a un título por pasada, de arriba hacia abajo: un salto nunca queda obsoleto por cambios posteriores.
        new: set[str] = set()
        for hid, nid in prep.follow.items():  # en orden de documento
            if hid in breaks or hid not in closed or nid not in opened:
                continue
            page, rect = closed[hid]
            if rect.y0 <= where.y0 + 4:  # ya está arriba de la página
                continue
            if opened[nid][0] > page or where.y1 - rect.y1 < min_room:
                new.add(hid)
                break  # sólo el primero: lo que viene después se vuelve a medir con el nuevo reparto (así no sobran saltos)
        if not new:
            break
        breaks |= new
    doc = pymupdf.open("pdf", buf.getvalue())
    try:
        if doc.page_count == 0:
            raise PdfError("El documento quedó vacío.")
        spots = _spacer_boxes(doc)
        # huecos reservados (diagramas y fórmulas) en orden de documento: cada imagen espaciadora lleva su id en `alt`
        order = re.findall(r'<img src="%s" alt="([^"]+)"' % re.escape(_SPACER), prep.html)
        sizes = {**{d.id: (d.w_pt, d.h_pt) for d in prep.diagrams}, **{k: (m.w, m.h) for k, m in prep.maths.items()}}
        paired = _pair_spots(order, spots, sizes)
        if paired is not None:  # lo normal: el hueco real de cada imagen espaciadora
            targets = [(by_id[did], pn, r) for did, pn, r in paired if did in by_id]
            formulas = [(prep.maths[did], pn, r) for did, pn, r in paired if did in prep.maths]
        else:  # respaldo: posiciones informadas por el motor al maquetar (sólo diagramas)
            targets = [(by_id[did], pn, r) for did, (pn, r) in placed.items() if 1 <= pn <= doc.page_count]
            formulas = []
        for item, page_num, rect in formulas:  # fórmulas LaTeX: vectoriales, con su LaTeX como texto invisible
            try:
                md_math.draw_formula(doc[page_num - 1], item, rect)
            except Exception:  # noqa: BLE001 - una fórmula defectuosa no debe tirar el PDF
                continue
        for d, page_num, rect in targets:  # diagramas: SVG → PDF vectorial sobre el hueco reservado
            try:
                with pymupdf.open("svg", d.svg.encode("utf-8")) as svg_doc:
                    src = pymupdf.open("pdf", svg_doc.convert_to_pdf())
                x0 = rect.x0 + (rect.width - d.w_pt) / 2
                doc[page_num - 1].show_pdf_page(pymupdf.Rect(x0, rect.y0, x0 + d.w_pt, rect.y0 + d.h_pt), src, 0)
                src.close()
            except Exception:  # noqa: BLE001 - un diagrama defectuoso no debe tirar el PDF
                continue
        _stamp_header_footer(doc, style, prep.title)
        meta_title = prep.title or title
        doc.set_metadata({"title": meta_title, "producer": "HexGrid"} if meta_title else {"producer": "HexGrid"})
        return doc.tobytes(garbage=3, deflate=True)
    finally:
        doc.close()


def _spacer_boxes(doc: pymupdf.Document) -> list[tuple[int, pymupdf.Rect]]:
    """(página 1-based, rectángulo) de cada imagen espaciadora, en el orden en que el motor las dibujó (= orden de documento)."""
    found: list[tuple[int, pymupdf.Rect]] = []
    for i, page in enumerate(doc, start=1):
        found += [(i, pymupdf.Rect(info["bbox"])) for info in page.get_image_info()
                  if info.get("width") == 2 and info.get("height") == 2]
    return found


def _pair_spots(order: list[str], spots: list[tuple[int, pymupdf.Rect]],
                sizes: dict[str, tuple[float, float]]) -> list[tuple[str, int, pymupdf.Rect]] | None:
    """Une cada id de hueco (orden de documento) con su rectángulo real. Cada pareja se valida por tamaño: si el orden de
    dibujo no coincidiera con el del documento se prueba ordenando por posición, y si tampoco, se devuelve None."""
    if not order or len(order) != len(spots):
        return None

    def fits(cands: list[tuple[int, pymupdf.Rect]]) -> bool:
        return all(abs(r.width - sizes[i][0]) < 2.0 and abs(r.height - sizes[i][1]) < 2.0
                   for i, (_pn, r) in zip(order, cands) if i in sizes)

    if fits(spots):
        return [(i, pn, r) for i, (pn, r) in zip(order, spots)]
    by_pos = sorted(spots, key=lambda t: (t[0], round(t[1].y0), t[1].x0))
    if fits(by_pos):
        return [(i, pn, r) for i, (pn, r) in zip(order, by_pos)]
    return None


def _stamp_header_footer(doc: pymupdf.Document, style: Style, doc_title: str = "") -> None:
    """Encabezado discreto arriba a la derecha (cursiva gris), pie con texto a la izquierda y «Página X de Y» a la derecha.

    `{titulo}` en el encabezado o el pie se reemplaza por el título del documento.
    """
    header = style.header_text.replace("{titulo}", doc_title).strip()
    footer = style.footer_text.replace("{titulo}", doc_title).strip()
    if not (header or footer or style.page_numbers):
        return
    total = doc.page_count
    m = style.margin_mm * MM
    mx = style.mx_mm * MM
    band = min(m * 0.62, 26.0)  # alto de la franja de encabezado/pie dentro del margen
    muted = themes.mix(style.text_color, "#FFFFFF", 0.42)
    size = max(7.0, min(8.5, style.base_pt - 2))
    css = f"* {{ font-family: sans-serif; font-size: {size:g}pt; color: {muted}; }}"
    rule_color = tuple(c / 255 for c in themes._rgb(_tint(style.accent, 0.6)))  # noqa: SLF001
    for i, page in enumerate(doc):
        r = page.rect
        left, right = mx, r.width - mx
        if header:
            box = pymupdf.Rect(left, max(4.0, m - band - 4), right, m - 6)
            page.insert_htmlbox(
                box, f"<p style='margin:0; text-align:right; font-style:italic'>{html_lib.escape(header)}</p>", css=css)
            if style.header_rule:
                page.draw_line((left, m - 4), (right, m - 4), color=rule_color, width=0.7)
        if footer or style.page_numbers:
            top = r.height - m + 6
            if style.header_rule:
                page.draw_line((left, r.height - m + 4), (right, r.height - m + 4), color=rule_color, width=0.7)
            if footer:
                box = pymupdf.Rect(left, top, right if not style.page_numbers else right - 120, top + band)
                page.insert_htmlbox(box, f"<p style='margin:0'>{html_lib.escape(footer)}</p>", css=css)
            if style.page_numbers:
                box = pymupdf.Rect(right - 120 if footer else left, top, right, top + band)
                page.insert_htmlbox(
                    box, f"<p style='margin:0; text-align:right'>Página {i + 1} de {total}</p>", css=css)


def export_pdf(text: str, dst: str | Path, style: Style, base_dir: str | Path | None = None,
               title: str = "", fallback_title: bool = False) -> int:
    """Escribe el PDF en `dst` y devuelve la cantidad de páginas."""
    data = render_pdf_bytes(text, style, base_dir, title, fallback_title)
    Path(dst).write_bytes(data)
    with pymupdf.open("pdf", data) as doc:
        return doc.page_count


def read_text_file(path: str | Path) -> str:
    """Lee un .md/.txt probando UTF-8 (con o sin BOM) y, si no, cp1252/latin-1 (Notepad antiguo)."""
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def markdown_file_to_pdf(src: str | Path, dst: str | Path, style: Style,
                         progress: ProgressCallback | None = None) -> int:
    """Convierte un .md/.txt a PDF (las imágenes relativas se buscan junto al archivo)."""
    p = Path(src)
    try:
        text = read_text_file(p)
    except OSError as exc:
        raise PdfError(f"No se pudo leer «{p.name}»: {exc}") from exc
    pages = export_pdf(text, dst, style, base_dir=p.parent, title=p.stem, fallback_title=True)
    if progress:
        progress(1, 1)
    return pages


def render_preview_page(doc: pymupdf.Document, index: int, max_size: int = 1400) -> Thumbnail:
    return render_page(doc, index, max_size)


__all__ = [
    "Style", "PRESETS", "DEFAULT_PRESET", "EXAMPLE_MARKDOWN", "FONTS", "HEADINGS", "PAGE_SIZES", "MARGINS",
    "ACCENT_PRESETS", "TEXT_PRESETS", "TEXT_EXTENSIONS", "all_styles", "get_style", "list_user_templates",
    "save_template", "delete_template", "export_template", "import_template", "clean_template_name",
    "markdown_to_html", "build_css", "render_pdf_bytes", "export_pdf", "markdown_file_to_pdf", "read_text_file",
]
