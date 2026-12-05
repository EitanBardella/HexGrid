"""Extensiones de Markdown para HexGrid: callouts estilo Obsidian y diagramas Mermaid dibujados como imagen.

`extract_blocks` recorre el texto (sin tocar el contenido de los bloques de código) y reemplaza cada callout
(`> [!tip]`) y cada bloque ```mermaid por una marca de una línea; después del paso Markdown → HTML las marcas se
sustituyen por una caja HTML estilizada o por una imagen PNG. Sin dependencias de Qt (usa Pillow).
"""
from __future__ import annotations

import html as html_lib
import io
import math
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

from PIL import ImageFont

from . import themes

# ===================================================================================== callouts
# tipo → (clave semántica, color)
CALLOUT_COLORS = {"note": "#2563EB", "abstract": "#9333EA", "tip": "#16A34A", "important": "#7C3AED",
                  "warning": "#E5484D", "danger": "#B91C1C"}
CALLOUT_TITLES = {"note": "Nota", "abstract": "Resumen", "tip": "Consejo", "important": "Importante",
                  "warning": "Advertencia", "danger": "Peligro"}
CALLOUT_ALIASES = {
    "info": "note", "todo": "note", "question": "note", "quote": "note", "example": "abstract", "cite": "note",
    "summary": "abstract", "tldr": "abstract", "hint": "tip", "success": "tip", "check": "tip", "done": "tip",
    "caution": "warning", "attention": "warning", "faq": "warning", "help": "warning",
    "error": "danger", "failure": "danger", "fail": "danger", "bug": "danger", "missing": "danger",
}
_CALLOUT_RE = re.compile(r"^\s{0,3}>\s*\[!([A-Za-z]+)\][+-]?\s*(.*)$")
_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*([\w-]*)")


def callout_kind(raw: str) -> str:
    k = raw.lower()
    k = CALLOUT_ALIASES.get(k, k)
    return k if k in CALLOUT_COLORS else "note"


_LIST_RE = re.compile(r"^\s*([-*+]|\d+[.)])\s+")


def loosen_lists(md: str) -> str:
    """Obsidian admite una lista pegada al párrafo anterior; Markdown estándar pide una línea en blanco antes."""
    out: list[str] = []
    for line in md.split("\n"):
        prev = out[-1] if out else ""
        if _LIST_RE.match(line) and prev.strip() and not _LIST_RE.match(prev) and not prev.startswith((" ", "\t")):
            out.append("")
        out.append(line)
    return "\n".join(out)


def callout_html(kind: str, title: str, inner_html: str) -> str:
    color = CALLOUT_COLORS[kind]
    soft = themes.mix(color, "#FFFFFF", 0.93)
    title = html_lib.escape(title or CALLOUT_TITLES[kind])
    return (f'<div class="callout" style="border-left: 3pt solid {color}; border-top: 3pt solid {soft}; border-bottom: 2pt solid {soft}; background-color: {soft};">'
            f'<p class="callout-title" style="color: {color};"><b>{title}</b></p>{inner_html}</div>')


@dataclass
class Extracted:
    text: str
    callouts: list[tuple[str, str, str]] = field(default_factory=list)  # (tipo, título, markdown interior)
    mermaid: list[tuple[str, str]] = field(default_factory=list)  # (tipo, código) de cada diagrama


def extract_blocks(text: str) -> Extracted:
    """Sustituye callouts y bloques mermaid por marcas HXCALLOUT<n> / HXMERMAID<n> (cada una en su párrafo)."""
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    ex = Extracted("")
    i = 0
    fence: tuple[str, str] | None = None  # (marca de cierre, lenguaje)
    buf: list[str] = []
    while i < len(lines):
        line = lines[i]
        if fence is not None:
            if re.match(rf"^\s{{0,3}}{re.escape(fence[0][0])}{{{len(fence[0])},}}\s*$", line):
                if fence[1].lower() in ("mermaid", "markmap"):
                    ex.mermaid.append((fence[1].lower(), "\n".join(buf)))
                    out += ["", f"HXMERMAID{len(ex.mermaid) - 1}", ""]
                else:
                    out += [fence_open] + buf + [line]
                fence, buf = None, []
            else:
                buf.append(line)
            i += 1
            continue
        m = _FENCE_RE.match(line)
        if m:
            fence = (m.group(1), m.group(2))
            fence_open = line
            buf = []
            i += 1
            continue
        c = _CALLOUT_RE.match(line)
        if c:
            body: list[str] = []
            j = i + 1
            while j < len(lines) and lines[j].lstrip().startswith(">"):
                body.append(re.sub(r"^\s{0,3}>\s?", "", lines[j]))
                j += 1
            ex.callouts.append((callout_kind(c.group(1)), c.group(2).strip(), "\n".join(body)))
            out += ["", f"HXCALLOUT{len(ex.callouts) - 1}", ""]
            i = j
            continue
        out.append(line)
        i += 1
    if fence is not None:  # bloque sin cerrar: se devuelve tal cual
        if fence[1].lower() in ("mermaid", "markmap"):
            ex.mermaid.append((fence[1].lower(), "\n".join(buf)))
            out += ["", f"HXMERMAID{len(ex.mermaid) - 1}", ""]
        else:
            out += [fence_open] + buf
    ex.text = "\n".join(out)
    return ex


# ===================================================================================== mermaid
@dataclass
class Palette:
    fill: str
    border: str
    text: str
    edge: str
    bg: str = "#FFFFFF"

    @staticmethod
    def from_style(accent: str, text_color: str) -> "Palette":
        return Palette(fill=themes.mix(accent, "#FFFFFF", 0.88), border=accent, text=text_color,
                       edge=themes.mix(accent, "#475569", 0.45))


_FONT_FILES = ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf", "Arial.ttf")
_font_cache: dict[tuple[int, bool], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _font(size: int, bold: bool = False):
    key = (size, bold)
    if key not in _font_cache:
        names = (("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else ()) + _FONT_FILES
        for n in names:
            try:
                _font_cache[key] = ImageFont.truetype(n, size)
                break
            except OSError:
                continue
        else:
            _font_cache[key] = ImageFont.load_default(size)
    return _font_cache[key]


def _wrap(text: str, width: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return lines or [""]


@dataclass
class Node:
    id: str
    label: str
    shape: str = "rect"  # rect | round | stadium | diamond | circle | hex
    w: float = 0
    h: float = 0
    x: float = 0
    y: float = 0
    layer: int = 0


@dataclass
class Edge:
    a: str
    b: str
    label: str = ""
    style: str = "solid"  # solid | dotted | thick
    arrow: bool = True


_SHAPES = [(r"\(\(", r"\)\)", "circle"), (r"\(\[", r"\]\)", "stadium"), (r"\[\[", r"\]\]", "rect"),
           (r"\{\{", r"\}\}", "hex"), (r"\[", r"\]", "rect"), (r"\(", r"\)", "round"), (r"\{", r"\}", "diamond"),
           (r">", r"\]", "rect")]
_NODE_RE = re.compile(r"^\s*([A-Za-z0-9_À-ɏ]+)\s*(.*?)\s*$", re.S)
_ARROW_RE = re.compile(
    r"\s*(?:--\s+(?P<t1>[^>\-|][^>]*?)\s+-->|==\s+(?P<t2>[^>|]+?)\s+==>|-\.\s+(?P<t3>[^>|]+?)\s+\.->"
    r"|(?P<arrow><-->|-->|==>|===|-\.->|-\.-|---|--[ox]|~~~))(?:\s*\|(?P<t4>[^|]*)\|)?\s*")


def _clean_label(s: str) -> str:
    s = s.strip().strip('"').strip("'")
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    s = re.sub(r"</?\w+[^>]*>", "", s)
    return html_lib.unescape(s).strip()


def _parse_node(token: str) -> tuple[str, str | None, str | None]:
    """'A[Texto]' → (id, texto, forma). Un id solo → (id, None, None)."""
    m = _NODE_RE.match(token)
    if not m:
        return "", None, None
    nid, rest = m.group(1), m.group(2)
    if not rest:
        return nid, None, None
    for o, c, shape in _SHAPES:
        mm = re.match(rf"^{o}(.*){c}$", rest, re.S)
        if mm:
            return nid, _clean_label(mm.group(1)), shape
    return nid, None, None


def parse_flowchart(code: str) -> tuple[str, dict[str, Node], list[Edge]]:
    lines = [ln.split("%%")[0].rstrip() for ln in code.strip().split("\n")]
    head = lines[0].strip().split() if lines else []
    direction = (head[1].upper() if len(head) > 1 else "TD").rstrip(";")
    direction = {"TB": "TD"}.get(direction, direction)
    if direction not in ("TD", "LR", "RL", "BT"):
        direction = "TD"
    nodes: dict[str, Node] = {}
    edges: list[Edge] = []

    def touch(token: str) -> list[str]:
        ids = []
        for part in token.split("&"):
            nid, label, shape = _parse_node(part)
            if not nid:
                continue
            n = nodes.setdefault(nid, Node(nid, nid))
            if label:
                n.label = label
            if shape:
                n.shape = shape
            ids.append(nid)
        return ids

    skip = re.compile(r"^\s*(subgraph\b|end\s*$|classDef\b|class\b|style\b|linkStyle\b|click\b|direction\b)")
    for raw in lines[1:]:
        for stmt in raw.split(";"):
            if not stmt.strip() or skip.match(stmt):
                continue
            parts = _ARROW_RE.split(stmt)
            # re.split con grupos con nombre devuelve: texto, t1, t2, t3, arrow, t4, texto, ...
            tokens = [parts[0]]
            arrows = []
            for k in range(1, len(parts), 6):
                t1, t2, t3, arrow, t4 = parts[k:k + 5]
                label = _clean_label(t1 or t2 or t3 or t4 or "")
                glyph = arrow or ("-->" if t1 else "==>" if t2 else "-.->")
                arrows.append((label, glyph))
                tokens.append(parts[k + 5])
            prev: list[str] | None = None
            for idx, tok in enumerate(tokens):
                ids = touch(tok) if tok.strip() else []
                if prev is not None and ids and idx - 1 < len(arrows):
                    label, glyph = arrows[idx - 1]
                    style = "dotted" if "." in glyph else "thick" if "=" in glyph else "solid"
                    for a in prev:
                        for b in ids:
                            edges.append(Edge(a, b, label, style, arrow=">" in glyph or "o" in glyph or "x" in glyph))
                prev = ids or prev
    return direction, nodes, edges


def _assign_layers(nodes: dict[str, Node], edges: list[Edge]) -> list[list[Node]]:
    """Capas por camino más largo desde las raíces, ignorando aristas que cierran ciclos."""
    out_adj: dict[str, list[str]] = defaultdict(list)
    indeg: dict[str, int] = defaultdict(int)
    for e in edges:
        if e.a in nodes and e.b in nodes and e.a != e.b:
            out_adj[e.a].append(e.b)
            indeg[e.b] += 1
    order, state = [], {}

    def visit(n: str) -> None:  # DFS para ordenar topológicamente y descartar aristas de retorno
        state[n] = 1
        for m in out_adj[n]:
            if state.get(m) is None:
                visit(m)
        state[n] = 2
        order.append(n)

    for nid in nodes:
        if indeg[nid] == 0 and state.get(nid) is None:
            visit(nid)
    for nid in nodes:
        if state.get(nid) is None:
            visit(nid)
    pos = {n: i for i, n in enumerate(reversed(order))}
    layer = {n: 0 for n in nodes}
    for n in reversed(order):
        for m in out_adj[n]:
            if pos[m] > pos[n]:
                layer[m] = max(layer[m], layer[n] + 1)
    layers: dict[int, list[Node]] = defaultdict(list)
    for nid, node in nodes.items():
        node.layer = layer[nid]
        layers[node.layer].append(node)
    return [layers[k] for k in sorted(layers)]


def _border_point(n: Node, tx: float, ty: float) -> tuple[float, float]:
    """Punto donde la recta del centro de `n` hacia (tx, ty) corta el borde (caja de n; rombo y elipse aproximados)."""
    dx, dy = tx - n.x, ty - n.y
    if dx == 0 and dy == 0:
        return n.x, n.y
    hw, hh = n.w / 2, n.h / 2
    if n.shape in ("circle", "diamond"):
        k = 1 / math.sqrt((dx / hw) ** 2 + (dy / hh) ** 2) if n.shape == "circle" else 1 / (abs(dx) / hw + abs(dy) / hh)
    else:
        k = min(hw / abs(dx) if dx else 1e9, hh / abs(dy) if dy else 1e9)
    return n.x + dx * k, n.y + dy * k


def _hits(p0, p1, n: Node, margin: float) -> bool:
    """¿La recta p0→p1 atraviesa la caja de `n` (con un margen)?"""
    for k in range(1, 40):
        t = k / 40
        x, y = p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t
        if abs(x - n.x) < n.w / 2 + margin and abs(y - n.y) < n.h / 2 + margin:
            return True
    return False


# ----------------------------------------------------------------------------------------- mindmap
@dataclass
class MNode:
    label: str
    children: list["MNode"] = field(default_factory=list)
    x: float = 0
    y: float = 0
    w: float = 0
    h: float = 0
    depth: int = 0


def _mind_label(s: str) -> str:
    s = s.strip()
    s = re.sub(r"^[\wÀ-ɏ-]*\s*(\(\(|\)\)|\(|\[|\{\{|\{)\s*(.*?)\s*(\)\)|\(\(|\)|\]|\}\}|\})\s*$", r"\2", s)
    return _clean_label(s)


def parse_mindmap(code: str) -> MNode | None:
    items: list[tuple[int, str]] = []
    for raw in code.split("\n")[1:]:
        if not raw.strip() or raw.strip().startswith(("%%", "::icon", ":::")):
            continue
        indent = len(raw.expandtabs(4)) - len(raw.expandtabs(4).lstrip())
        items.append((indent, _mind_label(raw)))
    if not items:
        return None
    root = MNode(items[0][1])
    stack = [(items[0][0], root)]
    for indent, label in items[1:]:
        node = MNode(label)
        while len(stack) > 1 and stack[-1][0] >= indent:
            stack.pop()
        stack[-1][1].children.append(node)
        stack.append((indent, node))
    return root


