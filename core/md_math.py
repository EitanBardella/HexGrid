"""Fórmulas LaTeX (`$…$` en línea y `$$…$$` en bloque) como SVG vectorial para el Markdown → PDF.

`pymupdf.Story` no sabe componer matemática, así que cada fórmula se compone con `ziamath` (Python puro, fuente
STIX Two Math incluida, 100 % local), se reserva su hueco en el texto con una imagen espaciadora y `md_pdf` dibuja el
SVG encima como PDF vectorial. Sobre cada fórmula se escribe además el LaTeX original como texto invisible, para poder
buscarlo (Ctrl + F) y copiarlo.

`ziamath` se importa recién al componer la primera fórmula (carga perezosa): un documento sin fórmulas no paga nada.
El caché de fórmulas es por conversión y acotado (`CACHE_MAX`); termina junto con el `MathHandler` que lo creó.
"""
from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass

import pymupdf

CACHE_MAX = 256  # fórmulas distintas que se recuerdan por conversión
MAX_FORMULAS = 2000  # tope por documento: pasadas las primeras, el resto usa el respaldo en texto
INLINE_SCALE = 1.0  # tamaño de la fórmula en línea respecto de la letra base
DISPLAY_SCALE = 1.18  # y el de las ecuaciones en bloque

_zm = None


def _engine():
    """Importa `ziamath` la primera vez que se necesita."""
    global _zm
    if _zm is None:
        import ziafont
        import ziamath

        ziafont.config.svg2 = False  # el SVG2 (<symbol>/<use>) no lo dibuja MuPDF: se piden los glifos como trazados
        _zm = ziamath
    return _zm


# ------------------------------------------------------------------------------------------ preprocesado de LaTeX
def _group(s: str, i: int) -> tuple[str, int]:
    """Contenido del {grupo} que empieza en s[i] (con llaves anidadas) y posición siguiente."""
    while i < len(s) and s[i] == " ":
        i += 1
    if i >= len(s) or s[i] != "{":
        return (s[i], i + 1) if i < len(s) else ("", i)
    depth = 0
    for j in range(i, len(s)):
        depth += {"{": 1, "}": -1}.get(s[j], 0)
        if depth == 0:
            return s[i + 1:j], j + 1
    return s[i + 1:], len(s)


_ARROW = re.compile(r"(<=>|<->|->|<-)(?:\[([^\]]*)\])?(?:\[([^\]]*)\])?")
_ARROW_TEX = {"<=>": r"\rightleftharpoons", "<->": r"\leftrightarrow", "->": r"\rightarrow", "<-": r"\leftarrow"}
_LONG_TEX = {"<=>": r"\rightleftharpoons", "<->": r"\longleftrightarrow", "->": r"\longrightarrow", "<-": r"\longleftarrow"}
_PLAIN_NUMBER = re.compile(r"^[+-]?\d*[.,]?\d+$")


def _arrow(m: re.Match) -> str:
    kind, top, bottom = m.group(1), m.group(2), m.group(3)
    if not top and not bottom:
        return rf"\,{_ARROW_TEX[kind]}\,"
    sym = _LONG_TEX[kind]
    if bottom:
        sym = rf"\underset{{\mathrm{{{bottom}}}}}{{{sym}}}"
    if top:
        sym = rf"\overset{{\mathrm{{{top}}}}}{{{sym}}}"
    return rf"\,{sym}\,"


def _sub_digits(s: str) -> str:
    """H2SO4 → H_{2}SO_{4}: los dígitos que siguen a una letra o a un paréntesis son subíndices (un coeficiente inicial no)."""
    return re.sub(r"(?<=[A-Za-z)\]])(\d+)", r"_{\1}", s)


def _charge(c: str) -> str:
    c = c.strip("{}")
    m = re.fullmatch(r"(\d*)([+-]+)", c)
    if m and len(m.group(2)) > 1:  # «++» / «--» → 2+ / 2-
        return f"{len(m.group(2))}{m.group(2)[0]}"
    return c


def _species(tok: str) -> str:
    """Una especie química (CaCO3(s), SO4^2-, Fe^{3+}, CuSO4.5H2O, ^{14}C …) → LaTeX con \\mathrm."""
    lead = ""
    m = re.match(r"\^\{?(\d+)\}?(?=[A-Za-z])", tok)  # isótopo: ^{14}C
    if m:
        lead, tok = f"{{}}^{{{m.group(1)}}}", tok[m.end():]
    # hidrato: CuSO4.5H2O (el punto va tras una fórmula: letra o paréntesis, con dígitos opcionales; «0.5H2» no lo es)
    tok = re.sub(r"(?<=[A-Za-z)\]])(\d*)[.*](?=\d*[A-Z(])", "\\1\x00", tok)
    parts = []
    for piece in tok.split("\x00"):
        # cargas explícitas con ^ (se protegen para que sus dígitos no se vuelvan subíndices)
        pieces = re.split(r"(\^\{[^}]*\}|\^\d*[+-]+|\^[+-])", piece)
        buf = []
        for k, seg in enumerate(pieces):
            if k % 2:  # ^…
                body = seg[1:]
                buf.append("^{" + _charge(body.strip("{}")) + "}")
            else:
                trailing = re.search(r"(?<=[A-Za-z0-9)\]])([+-]+)$", seg)  # NH4+ , Na+ , Cl-
                if trailing and k == len(pieces) - 1:
                    seg = seg[:trailing.start()]
                    buf.append(_sub_digits(seg) + "^{" + _charge(trailing.group(1)) + "}")
                else:
                    buf.append(_sub_digits(seg))
        parts.append(r"\mathrm{" + "".join(buf) + "}")
    return lead + r"\cdot ".join(parts)


def ce_to_latex(src: str) -> str:
    """Notación química al estilo mhchem (`\\ce{…}`) → LaTeX que `ziamath` sabe componer.

    Cubre fórmulas con subíndices, estados de agregación `(s) (l) (g) (aq)`, cargas (`Fe^{3+}`, `SO4^2-`, `Na+`),
    hidratos (`CuSO4.5H2O`), isótopos (`^{14}C`), coeficientes y flechas (`->`, `<-`, `<=>`, `<->`, con texto
    encima/debajo: `->[\\Delta]`).
    """
    src = src.strip()
    out: list[str] = []
    buf = ""
    i, n = 0, len(src)

    def flush() -> None:
        nonlocal buf
        if buf:
            out.append(_species(buf))
            buf = ""

    while i < n:
        m = _ARROW.match(src, i)
        if m:
            flush()
            out.append(_arrow(m))
            i = m.end()
            continue
        c = src[i]
        if c.isspace():
            flush()
        elif c == "{":  # grupo (p. ej. ^{3+}): se copia completo
            _, j = _group(src, i)
            buf += src[i:j]
            i = j
            continue
        elif c == "+" and not buf:
            out.append("+")
        elif c == "+" and i + 1 < n and src[i + 1] not in " +-)" and not _ARROW.match(src, i + 1):
            flush()  # H2+O2: el + separa especies
            out.append("+")
        elif c == "=" and not buf:
            out.append("=")
        else:
            buf += c
        i += 1
    flush()
    return " ".join(out)


_ENV = re.compile(r"\\begin\{(align\*?|aligned|split|alignat\*?|flalign\*?|gather\*?|gathered|equation\*?|multline\*?)\}(.*?)\\end\{\1\}", re.S)


def _env(m: re.Match) -> str:
    name, body = m.group(1).rstrip("*"), m.group(2)
    if name == "equation" or name == "multline":
        return body
    rows = [r for r in re.split(r"\\\\", body) if r.strip()]
    if name in ("gather", "gathered"):
        spec = "c"
    else:
        cols = max(r.count("&") for r in rows) + 1 if rows else 2
        spec = ("rl" * (cols // 2 + 1))[:cols]
    return rf"\begin{{array}}{{{spec}}}{body}\end{{array}}"


def _expand_ce(tex: str) -> str:
    out, i = [], 0
    for m in re.finditer(r"\\ce\s*\{", tex):
        if m.start() < i:
            continue
        arg, end = _group(tex, m.end() - 1)
        out.append(tex[i:m.start()])
        out.append("{" + ce_to_latex(arg) + "}")
        i = end
    out.append(tex[i:])
    return "".join(out)


def normalize_latex(tex: str) -> str:
    """Deja el LaTeX en la variante que entiende el compositor (entornos alineados, \\ce, \\tag, comandos de texto)."""
    tex = tex.strip()
    if "\\ce" in tex:
        tex = _expand_ce(tex)
    if "\\begin" in tex:
        tex = _ENV.sub(_env, tex)
    tex = re.sub(r"\\tag\*?\s*\{([^}]*)\}", r"\\qquad(\1)", tex)
    tex = re.sub(r"\\(?:label\s*\{[^}]*\}|nonumber|notag)", "", tex)
    tex = tex.replace("\\operatorname*", "\\operatorname").replace("\\operatorname", "\\mathrm")
    tex = re.sub(r"\\(?:displaystyle|textstyle|limits|nolimits)\b", "", tex)
    tex = re.sub(r"\\(?:mathbf|boldsymbol|bm)\b", r"\\mathbf", tex)
    tex = re.sub(r"\\(?:text|textrm|textit|textbf|mbox)\b", r"\\text", tex)
    return tex


# --------------------------------------------------------------------------------------------- composición
@dataclass
class MathItem:
    key: str  # "m3": id del hueco en el HTML
    svg: str
    w: float  # puntos (ya con el tamaño final)
    h: float
    depth: float  # cuánto baja la fórmula por debajo de la línea base del texto
    tex: str  # LaTeX original (texto invisible)
    block: bool
    line_height: float | None = None  # interlineado de la línea que contiene una fórmula en línea que baja de la base


_VIEWBOX = re.compile(r'viewBox="\s*([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s*"')


def compose(tex: str, size_pt: float, color: str, block: bool) -> tuple[str, float, float, float]:
    """(svg, ancho, alto, profundidad) de una fórmula. Lanza una excepción si no se puede componer."""
    zm = _engine()
    z = zm.Latex(normalize_latex(tex), size=size_pt, mathstyle="display" if block else "text", color=color)
    svg = z.svg()
    m = _VIEWBOX.search(svg)
    if not m:
        raise ValueError("SVG sin viewBox")
    _x, y, w, h = (float(v) for v in m.groups())
    if w <= 0 or h <= 0:
        raise ValueError("fórmula vacía")
    # MuPDF lee mal los caracteres no ASCII de <text> (\text{energía}): se escapan como entidades numéricas
    svg = svg.encode("ascii", "xmlcharrefreplace").decode("ascii")
    return svg, w, h, max(0.0, y + h)  # el origen y=0 del SVG es la línea base


class MathHandler:
    """Compone las fórmulas de un documento y reparte los huecos. Se usa una vez por conversión."""

    def __init__(self, base_pt: float, color: str, max_width: float, heading_color: str | None = None) -> None:
        self.base_pt = base_pt
        self.text_color = color
        self.heading_color = heading_color or color
        self.color = color
        self.scale = 1.0
        self.default_level: int | None = None  # contexto cuando la línea no es un título (0 = título del documento)
        self.max_width = max_width
        self.items: dict[str, MathItem] = {}
        self._cache: OrderedDict[tuple, tuple[str, float, float, float]] = OrderedDict()
        self._n = 0

    HEADING_SCALE = {0: 2.0, 1: 1.8, 2: 1.4, 3: 1.18, 4: 1.05}  # 0 = título del documento; igual que el CSS de los títulos

    def set_heading(self, level: int | None) -> None:
        """Las fórmulas dentro de un título toman su tamaño y su color (None = texto normal)."""
        if level is None:
            level = self.default_level
        self.scale = self.HEADING_SCALE.get(level, 1.0) if level is not None else 1.0
        self.color = self.heading_color if level is not None and level <= 4 else self.text_color

    def __call__(self, tex: str, block: bool) -> str | None:
        """Marcador (texto plano) que luego `finish` cambia por el hueco real; None si hay que usar el respaldo."""
        tex = tex.strip()
        if not tex or self._n >= MAX_FORMULAS:
            return None
        k = (tex, block, round(self.scale, 2), self.color)
        got = self._cache.get(k)
        if got is None:
            try:
                size = self.base_pt * (DISPLAY_SCALE if block else INLINE_SCALE) * self.scale
                got = compose(tex, size, self.color, block)
            except Exception:  # noqa: BLE001 - LaTeX que no se entiende: el llamador usa el respaldo en texto
                return None
            self._cache[k] = got
            if len(self._cache) > CACHE_MAX:
                self._cache.popitem(last=False)
        else:
            self._cache.move_to_end(k)
        svg, w, h, depth = got
        if block and w > self.max_width:  # ecuación más ancha que la página: se reduce proporcionalmente
            s = self.max_width / w
            w, h, depth = w * s, h * s, depth * s
        key = f"m{self._n}"
        self._n += 1
        # Story reserva en la línea lo que el hueco sube sobre la base, pero no lo que baja (fracciones, sumatorias): se
        # agranda el interlineado de esa línea (medido: la línea crece (L - alto)/2 por debajo de la base)
        need = depth - 0.3 * self.base_pt * self.scale
        lh = h + 2 * need + 2 if (not block and need > 0) else None
        self.items[key] = MathItem(key, svg, w, h, depth, tex, block, lh)
        return f"HXMB{key}Z" if block else f"HXMI{key}Z"

    def html_for(self, key: str, spacer: str) -> str:
        it = self.items[key]
        img = (f'<img src="{spacer}" alt="{key}" '
               f'style="width: {it.w:.2f}pt; height: {it.h:.2f}pt;{"" if it.block else f" vertical-align: -{it.depth:.2f}pt;"}"/>')
        if it.block:
            return f'<div id="{key}" style="text-align: center; margin: 5pt 0 7pt 0;">{img}</div>'
        if it.line_height is not None:
            img = f'<span style="line-height: {it.line_height:.1f}pt;">{img}</span>'
        return img

    def finish(self, body: str, spacer: str) -> str:
        """Cambia los marcadores del HTML por los huecos."""
        def block(m: re.Match) -> str:
            return self.html_for(m.group(1), spacer)

        body = re.sub(r"<p>\s*HXMB(m\d+)Z\s*</p>", block, body)  # bloque solo en su párrafo
        body = re.sub(r"HXMB(m\d+)Z", block, body)  # bloque dentro de otro elemento (celda, cita)
        return re.sub(r"HXMI(m\d+)Z", lambda m: self.html_for(m.group(1), spacer), body)

    def plain_text(self, s: str, to_text=None) -> str:
        """Marcadores → texto plano (para el encabezado y los metadatos): `to_text(latex)` o el LaTeX original."""
        def one(m: re.Match) -> str:
            it = self.items.get(m.group(1))
            return "" if it is None else (to_text(it.tex) if to_text else it.tex)
        return re.sub(r"HXM[BI](m\d+)Z", one, s)

    def release(self) -> None:
        self.items.clear()
        self._cache.clear()


# ------------------------------------------------------------------------------------------ dibujo en la página
_SYMBOL_FIX = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-"}


def draw_formula(page: pymupdf.Page, item: MathItem, rect: pymupdf.Rect) -> None:
    """Dibuja la fórmula (vectorial) sobre su hueco y escribe su LaTeX como texto invisible alineado."""
    with pymupdf.open("svg", item.svg.encode("utf-8")) as svg_doc:
        src = pymupdf.open("pdf", svg_doc.convert_to_pdf())
    try:
        left = rect.x0 + (rect.width - item.w) / 2 if item.block else rect.x0
        box = pymupdf.Rect(left, rect.y0, left + item.w, rect.y0 + item.h)
        page.show_pdf_page(box, src, 0)
    finally:
        src.close()
    _invisible_source(page, item, box)


def _invisible_source(page: pymupdf.Page, item: MathItem, box: pymupdf.Rect) -> None:
    text = re.sub(r"\s+", " ", item.tex).strip()
    text = "".join(_SYMBOL_FIX.get(c, c) for c in text).encode("latin-1", "replace").decode("latin-1")
    text = f"$${text}$$" if item.block else f"${text}$"
    fontsize = max(3.0, min(box.height * 0.7, 24.0))
    natural = pymupdf.get_text_length(text, fontname="helv", fontsize=fontsize)
    if natural <= 0.01 or box.width <= 0.5:
        return
    origin = pymupdf.Point(box.x0, box.y1 - max(0.0, item.depth) - 0.1 * fontsize)
    try:
        page.insert_text(origin, text, fontname="helv", fontsize=fontsize, render_mode=3,
                         morph=(origin, pymupdf.Matrix(box.width / natural, 1)))
    except Exception:  # noqa: BLE001 - el texto invisible es un extra: nunca debe tirar el PDF
        pass


def looks_like_math(expr: str) -> bool:
    """Descarta lo que, entre signos `$`, es sólo un número o una cifra de dinero (`$50$`, `$5.99$`)."""
    return not re.fullmatch(r"[\d.,\s%]+", expr.strip())


__all__ = ["MathHandler", "MathItem", "ce_to_latex", "compose", "draw_formula", "looks_like_math", "normalize_latex"]
