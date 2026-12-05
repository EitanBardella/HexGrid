"""Diagramas Mermaid / Markmap como SVG vectorial puro (sólo <rect>, <path>, <circle>/<ellipse>, <polygon> y <text>).

Los anchos de texto se miden con Pillow para dimensionar los nodos. Cada función devuelve (svg, ancho, alto) en
unidades del viewBox; `core/md_pdf.py` convierte el SVG a PDF y lo estampa a todo el ancho útil de la hoja.
"""
from __future__ import annotations

import html as html_lib
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field

from PIL import Image, ImageDraw

from . import themes
from .md_extras import (Edge, MNode, Node, Palette, _assign_layers, _font, _hits, _wrap, parse_flowchart,
                        parse_mindmap)

FONT_FAMILY = "Segoe UI, Arial, Helvetica, sans-serif"
_probe = ImageDraw.Draw(Image.new("RGB", (4, 4)))
Pt = tuple[float, float]


def _esc(s: str) -> str:
    return html_lib.escape(s, quote=True)


def _tw(text: str, size: int, bold: bool = False) -> float:
    return _probe.textlength(text, font=_font(size, bold))


def _text(x: float, y: float, lines: list[str], size: int, fill: str, bold: bool = False, anchor: str = "middle",
          lh: float | None = None) -> str:
    """Bloque de texto centrado verticalmente en y (una etiqueta <text> por línea)."""
    lh = lh or size * 1.25
    y0 = y - lh * (len(lines) - 1) / 2 + size * 0.35
    out = []
    for i, ln in enumerate(lines):
        out.append(f'<text x="{x:.1f}" y="{y0 + i * lh:.1f}" font-family="{FONT_FAMILY}" font-size="{size}" '
                   f'text-anchor="{anchor}" fill="{fill}"{" font-weight=\"bold\"" if bold else ""}>{_esc(ln)}</text>')
    return "".join(out)


def _svg(body: str, w: float, h: float, bg: str | None = None) -> tuple[str, float, float]:
    rect = f'<rect x="0" y="0" width="{w:.1f}" height="{h:.1f}" fill="{bg}"/>' if bg else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.1f}" height="{h:.1f}" viewBox="0 0 {w:.1f} {h:.1f}">'
            f'{rect}{body}</svg>', w, h)


def _rounded_path(pts: list[Pt], r: float = 10) -> str:
    """Polilínea con las esquinas redondeadas (curvas cuadráticas)."""
    d = [f"M{pts[0][0]:.1f} {pts[0][1]:.1f}"]
    for i in range(1, len(pts) - 1):
        p0, p1, p2 = pts[i - 1], pts[i], pts[i + 1]
        l1, l2 = math.dist(p0, p1), math.dist(p1, p2)
        rr = min(r, l1 / 2, l2 / 2)
        a = (p1[0] + (p0[0] - p1[0]) * rr / l1, p1[1] + (p0[1] - p1[1]) * rr / l1) if l1 else p1
        b = (p1[0] + (p2[0] - p1[0]) * rr / l2, p1[1] + (p2[1] - p1[1]) * rr / l2) if l2 else p1
        d.append(f"L{a[0]:.1f} {a[1]:.1f} Q{p1[0]:.1f} {p1[1]:.1f} {b[0]:.1f} {b[1]:.1f}")
    d.append(f"L{pts[-1][0]:.1f} {pts[-1][1]:.1f}")
    return " ".join(d)


def _arrow_head(tip: Pt, frm: Pt, color: str, size: float = 10) -> str:
    ang = math.atan2(tip[1] - frm[1], tip[0] - frm[0])
    pts = [tip, (tip[0] - size * math.cos(ang - 0.42), tip[1] - size * math.sin(ang - 0.42)),
           (tip[0] - size * math.cos(ang + 0.42), tip[1] - size * math.sin(ang + 0.42))]
    return f'<path d="M{pts[0][0]:.1f} {pts[0][1]:.1f} L{pts[1][0]:.1f} {pts[1][1]:.1f} L{pts[2][0]:.1f} {pts[2][1]:.1f} Z" fill="{color}"/>'


# ===================================================================================== flowchart
def _shape(n: Node, pal: Palette, sw: float = 1.6) -> str:
    x0, y0, x1, y1 = n.x - n.w / 2, n.y - n.h / 2, n.x + n.w / 2, n.y + n.h / 2
    st = f'fill="{pal.fill}" stroke="{pal.border}" stroke-width="{sw}"'
    if n.shape == "diamond":
        return f'<polygon points="{n.x:.1f},{y0:.1f} {x1:.1f},{n.y:.1f} {n.x:.1f},{y1:.1f} {x0:.1f},{n.y:.1f}" {st} stroke-linejoin="round"/>'
    if n.shape == "circle":
        return f'<ellipse cx="{n.x:.1f}" cy="{n.y:.1f}" rx="{n.w / 2:.1f}" ry="{n.h / 2:.1f}" {st}/>'
    if n.shape == "hex":
        k = n.h / 2
        return (f'<polygon points="{x0 + k:.1f},{y0:.1f} {x1 - k:.1f},{y0:.1f} {x1:.1f},{n.y:.1f} {x1 - k:.1f},{y1:.1f} '
                f'{x0 + k:.1f},{y1:.1f} {x0:.1f},{n.y:.1f}" {st} stroke-linejoin="round"/>')
    rx = {"stadium": n.h / 2, "round": n.h * 0.3}.get(n.shape, 8)
    return f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{n.w:.1f}" height="{n.h:.1f}" rx="{rx:.1f}" {st}/>'


def flowchart_svg(code: str, pal: Palette) -> tuple[str, float, float] | None:
    direction, nodes, edges = parse_flowchart(code)
    if not nodes:
        return None
    size = 14
    lh = size * 1.3
    wrapped: dict[str, list[str]] = {}
    for n in nodes.values():
        lines = _wrap(n.label, 24)
        wrapped[n.id] = lines
        tw = max(_tw(ln, size) for ln in lines)
        th = lh * len(lines)
        extra = {"diamond": 1.75, "circle": 1.3, "hex": 1.2, "stadium": 1.15}.get(n.shape, 1.0)
        n.w = max(70, (tw + 30) * extra)
        n.h = max(40, (th + 18) * (1.5 if n.shape == "diamond" else 1.0))
        if n.shape == "circle":
            n.w = n.h = max(n.w, n.h)
    layers = _assign_layers(nodes, edges)
    horizontal = direction in ("LR", "RL")
    gap_main, gap_cross, pad = 44, 28, 18
    layer_of = {n.id: li for li, L in enumerate(layers) for n in L}
    label_need: dict[int, float] = defaultdict(float)
    for e in edges:
        if e.label and e.b in layer_of:
            label_need[layer_of[e.b]] = max(label_need[layer_of[e.b]], _tw(e.label, 12) + 14)
    gaps = [max(gap_cross, label_need[li] + 14) if not horizontal else gap_cross for li in range(len(layers))]  # ramas con etiquetas largas se separan más
    if horizontal:
        col_w = [max(n.w for n in L) for L in layers]
        col_h = [sum(n.h for n in L) + gap_cross * (len(L) - 1) for L in layers]
        total = max(col_h)
        x = pad
        for L, cw, ch in zip(layers, col_w, col_h):
            y = pad + (total - ch) / 2
            for n in L:
                n.x, n.y = x + cw / 2, y + n.h / 2
                y += n.h + gap_cross
            x += cw + gap_main
        W, H = x - gap_main + pad, total + 2 * pad
    else:
        row_h = [max(n.h for n in L) for L in layers]
        row_w = [sum(n.w for n in L) + gaps[li] * (len(L) - 1) for li, L in enumerate(layers)]
        total = max(row_w)
        y = pad
        for li, (L, rh, rw) in enumerate(zip(layers, row_h, row_w)):
            x = pad + (total - rw) / 2
            for n in L:
                n.x, n.y = x + n.w / 2, y + rh / 2
                x += n.w + gaps[li]
            y += rh + gap_main
        W, H = total + 2 * pad, y - gap_main + pad

    # ---- aristas (en el espacio sin espejar; luego se refleja para RL / BT)
    def flow(n: Node) -> float:  # medio tamaño del nodo a lo largo del flujo
        return n.w / 2 if horizontal else n.h / 2

    def side(n: Node) -> float:  # medio tamaño perpendicular al flujo
        return n.h / 2 if horizontal else n.w / 2

    def xy(f: float, p: float) -> Pt:
        return (f, p) if horizontal else (p, f)

    def fpos(n: Node) -> float:
        return n.x if horizontal else n.y

    def ppos(n: Node) -> float:
        return n.y if horizontal else n.x

    paths: list[tuple[Edge, str, Pt, Pt, Pt]] = []  # (arista, d del trazo, punta, punto previo, centro de etiqueta)
    bypass_count = 0
    seen = set()
    for e in edges:
        if e.a not in nodes or e.b not in nodes or e.a == e.b or (e.a, e.b, e.label) in seen:
            continue
        seen.add((e.a, e.b, e.label))
        a, b = nodes[e.a], nodes[e.b]
        same = a.layer == b.layer
        back = b.layer < a.layer
        if same:  # vecinos de la misma capa: de costado a costado
            sgn = 1 if ppos(b) > ppos(a) else -1
            p0 = xy(fpos(a), ppos(a) + sgn * side(a))
            p1 = xy(fpos(b), ppos(b) - sgn * side(b))
            paths.append((e, f"M{p0[0]:.1f} {p0[1]:.1f} L{p1[0]:.1f} {p1[1]:.1f}", p1, p0,
                          ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2)))
            continue
        lo, hi = sorted((fpos(a), fpos(b)))
        between = [n for n in nodes.values() if lo - 1 <= fpos(n) <= hi + 1]
        s0 = (a.x, a.y + flow(a)) if not horizontal else (a.x + flow(a), a.y)
        s1 = (b.x, b.y - flow(b)) if not horizontal else (b.x - flow(b), b.y)
        blocked = any(n is not a and n is not b and _hits(s0, s1, n, 8) for n in between)
        if back or blocked:
            bypass_count += 1
            off = max(ppos(n) + side(n) for n in between) + 26 + 14 * (bypass_count - 1)
            if horizontal:
                pts = [(a.x, a.y + side(a)), (a.x, off), (b.x, off), (b.x, b.y + side(b))]
            else:
                pts = [(a.x + side(a), a.y), (off, a.y), (off, b.y), (b.x + side(b), b.y)]
            W, H = (W, max(H, off + pad)) if horizontal else (max(W, off + pad), H)
            mid = ((pts[1][0] + pts[2][0]) / 2, (pts[1][1] + pts[2][1]) / 2)
            paths.append((e, _rounded_path(pts), pts[-1], pts[-2], mid))
            continue
        d = abs(fpos(b) - fpos(a)) / 2
        c1 = (s0[0], s0[1] + d) if not horizontal else (s0[0] + d, s0[1])
        c2 = (s1[0], s1[1] - d) if not horizontal else (s1[0] - d, s1[1])
        tt = 0.5  # más cerca del nodo destino: ahí las ramas ya están separadas
        mid = tuple((1 - tt) ** 3 * s0[i] + 3 * (1 - tt) ** 2 * tt * c1[i] + 3 * (1 - tt) * tt ** 2 * c2[i] + tt ** 3 * s1[i]
                    for i in (0, 1))
        paths.append((e, f"M{s0[0]:.1f} {s0[1]:.1f} C{c1[0]:.1f} {c1[1]:.1f} {c2[0]:.1f} {c2[1]:.1f} {s1[0]:.1f} {s1[1]:.1f}",
                      s1, c2, mid))

    def mirror(p: Pt) -> Pt:
        return (W - p[0], p[1]) if direction == "RL" else (p[0], H - p[1]) if direction == "BT" else p

    def mirror_d(d: str) -> str:  # refleja los pares de coordenadas de un trazo M/L/Q/C
        if direction not in ("RL", "BT"):
            return d
        nums = re.findall(r"[MLQC]|-?\d+\.?\d*", d)
        out, buf = [], []
        for tkn in nums:
            if tkn in "MLQC":
                out.append(tkn)
                continue
            buf.append(float(tkn))
            if len(buf) == 2:
                q = mirror((buf[0], buf[1]))
                out.append(f"{q[0]:.1f} {q[1]:.1f}")
                buf = []
        return " ".join(out)

    body = []
    labels = []
    for e, d, tip, prev, mid in paths:
        dash = ' stroke-dasharray="6 5"' if e.style == "dotted" else ""
        sw = 2.6 if e.style == "thick" else 1.7
        body.append(f'<path d="{mirror_d(d)}" fill="none" stroke="{pal.edge}" stroke-width="{sw}"{dash} stroke-linecap="round"/>')
        if e.arrow:
            body.append(_arrow_head(mirror(tip), mirror(prev), pal.edge))
        if e.label:
            labels.append((mirror(mid), e.label))
    for n in nodes.values():
        mx, my = mirror((n.x, n.y))
        n.x, n.y = mx, my
        body.append(_shape(n, pal))
        body.append(_text(n.x, n.y, wrapped[n.id], size, pal.text, lh=lh))
    boxes = [[lx, ly, _tw(text, 12) + 14] for (lx, ly), text in labels]
    for _ in range(6):  # separa las píldoras que se pisan (a lo ancho, o a lo alto si están en el mismo eje)
        moved = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                if abs(a[1] - b[1]) < 22 and abs(a[0] - b[0]) < (a[2] + b[2]) / 2 + 4:
                    push = ((a[2] + b[2]) / 2 + 4 - abs(a[0] - b[0])) / 2 + 1
                    left, right = (a, b) if a[0] <= b[0] else (b, a)
                    left[0] -= push
                    right[0] += push
                    moved = True
        if not moved:
            break
    labels = [((bx[0], bx[1]), lab[1]) for bx, lab in zip(boxes, labels)]
    for (lx, ly), text in labels:
        w = _tw(text, 12) + 14
        body.append(f'<rect x="{lx - w / 2:.1f}" y="{ly - 10:.1f}" width="{w:.1f}" height="20" rx="8" fill="{pal.bg}" '
                    f'stroke="{pal.edge}" stroke-width="1"/>')
        body.append(_text(lx, ly, [text], 12, pal.text))
    return _svg("".join(body), W, H)


# ======================================================================================= mindmap
def _branch_colors(pal: Palette) -> list[str]:
    hues = ["#0EA5E9", "#10B981", "#F59E0B", "#EC4899", "#8B5CF6", "#EF4444"]
    return [themes.mix(pal.border, h, 0.5) for h in hues]


@dataclass
class _MN:
    node: MNode
    side: int = 1  # +1 derecha, -1 izquierda
    depth: int = 0
    color: str = "#000000"
    lines: list[str] = field(default_factory=list)
    w: float = 0
    h: float = 0
    x: float = 0
    y: float = 0
    kids: list["_MN"] = field(default_factory=list)
    subtree_h: float = 0


def _mm_size(depth: int) -> tuple[int, bool]:
    return (19 if depth == 0 else 15 if depth == 1 else 13), depth <= 1


def mindmap_svg_from_tree(root: MNode, pal: Palette) -> tuple[str, float, float] | None:
    colors = _branch_colors(pal)
    gap_x, gap_y = 46, 8

    def build(n: MNode, depth: int, side: int, color: str) -> _MN:
        m = _MN(n, side, depth, color)
        sz, bold = _mm_size(depth)
        m.lines = _wrap(n.label, 26 if depth >= 2 else 22)
        tw = max(_tw(ln, sz, bold) for ln in m.lines)
        lh = sz * 1.25
        if depth == 0:
            m.w, m.h = tw + 44, lh * len(m.lines) + 26
        elif depth == 1:
            m.w, m.h = tw + 30, lh * len(m.lines) + 14
        else:  # hoja subrayada: sin caja
            m.w, m.h = tw + 6, lh * len(m.lines) + 8
        m.kids = [build(c, depth + 1, side, color) for c in n.children]
        m.subtree_h = max(m.h, sum(k.subtree_h for k in m.kids) + gap_y * max(len(m.kids) - 1, 0))
        return m

    top = [build(c, 1, 1, "") for c in root.children]
    # reparte las ramas de nivel 1 entre izquierda y derecha equilibrando la altura
    left_h = right_h = 0.0
    for i, m in enumerate(top):
        side = 1 if right_h <= left_h else -1
        if side == 1:
            right_h += m.subtree_h + gap_y
        else:
            left_h += m.subtree_h + gap_y
        m.side = side
    for i, m in enumerate(top):
        col = colors[i % len(colors)]

        def paint(x: _MN, side: int = m.side, col: str = col) -> None:
            x.side, x.color = side, col
            for k in x.kids:
                paint(k, side, col)

        paint(m)
    rootm = _MN(root, 0, 0, pal.border)
    rootm.lines = _wrap(root.label, 22)
    sz0, _ = _mm_size(0)
    rootm.w = max(_tw(ln, sz0, True) for ln in rootm.lines) + 44
    rootm.h = sz0 * 1.25 * len(rootm.lines) + 26

    def col_widths(side: int) -> dict[int, float]:
        cw: dict[int, float] = defaultdict(float)

        def walk(x: _MN) -> None:
            cw[x.depth] = max(cw[x.depth], x.w)
            for k in x.kids:
                walk(k)

        for m in top:
            if m.side == side:
                walk(m)
        return cw

    cws = {1: col_widths(1), -1: col_widths(-1)}
    depth_x: dict[int, dict[int, float]] = {}
    ext = {}
    for side in (1, -1):
        acc = gap_x
        xs = {}
        for dpt in sorted(cws[side]):
            xs[dpt] = acc
            acc += cws[side][dpt] + gap_x
        depth_x[side] = xs
        ext[side] = acc - gap_x if cws[side] else 0
    pad = 20
    cx = pad + ext[-1] + rootm.w / 2
    W = cx + rootm.w / 2 + ext[1] + pad

    def layout_side(side: int) -> float:
        kids = [m for m in top if m.side == side]
        total = sum(k.subtree_h for k in kids) + gap_y * max(len(kids) - 1, 0)
        cursor = [0.0]

        def place(x: _MN, y0: float) -> None:
            x.y = y0 + x.subtree_h / 2
            xs = depth_x[side][x.depth]
            x.x = (cx + rootm.w / 2 + xs + x.w / 2) if side == 1 else (cx - rootm.w / 2 - xs - x.w / 2)
            y = y0 + (x.subtree_h - (sum(k.subtree_h for k in x.kids) + gap_y * max(len(x.kids) - 1, 0))) / 2
            for k in x.kids:
                place(k, y)
                y += k.subtree_h + gap_y

        y = 0.0
        for k in kids:
            place(k, y)
            y += k.subtree_h + gap_y
        return total

    th = max(layout_side(1), layout_side(-1), rootm.h)
    # centra verticalmente cada lado respecto de la altura total
    def shift(x: _MN, dy: float) -> None:
        x.y += dy
        for k in x.kids:
            shift(k, dy)

    for side in (1, -1):
        kids = [m for m in top if m.side == side]
        if kids:
            total = sum(k.subtree_h for k in kids) + gap_y * (len(kids) - 1)
            for k in kids:
                shift(k, pad + (th - total) / 2)
    rootm.x, rootm.y = cx, pad + th / 2
    H = th + 2 * pad
    body: list[str] = []

    def connector(p: _MN, c: _MN) -> None:
        if p.depth == 0:
            x0 = p.x + c.side * p.w / 2
        else:
            x0 = p.x + c.side * p.w / 2
        x1 = c.x - c.side * c.w / 2
        y0 = p.y if p.depth < 2 else p.y + p.h / 2 - 2  # desde la línea de subrayado de las hojas
        y1 = c.y if c.depth < 2 else c.y + c.h / 2 - 2
        mx = (x0 + x1) / 2
        sw = 2.6 if c.depth == 1 else 1.7
        body.append(f'<path d="M{x0:.1f} {y0:.1f} C{mx:.1f} {y0:.1f} {mx:.1f} {y1:.1f} {x1:.1f} {y1:.1f}" fill="none" '
                    f'stroke="{c.color}" stroke-width="{sw}" stroke-linecap="round"/>')

    def draw(m: _MN) -> None:
        for k in m.kids:
            connector(m, k)
            draw(k)
        sz, bold = _mm_size(m.depth)
        if m.depth == 1:
            body.append(f'<rect x="{m.x - m.w / 2:.1f}" y="{m.y - m.h / 2:.1f}" width="{m.w:.1f}" height="{m.h:.1f}" '
                        f'rx="{m.h / 2:.1f}" fill="{themes.mix(m.color, "#FFFFFF", 0.78)}" stroke="{m.color}" stroke-width="1.8"/>')
            body.append(_text(m.x, m.y, m.lines, sz, pal.text, bold=True))
        else:
            body.append(_text(m.x, m.y - 1, m.lines, sz, pal.text))
            ly = m.y + m.h / 2 - 2
            body.append(f'<path d="M{m.x - m.w / 2:.1f} {ly:.1f} L{m.x + m.w / 2:.1f} {ly:.1f}" stroke="{m.color}" '
                        f'stroke-width="1.6" stroke-linecap="round"/>')

    for m in top:
        connector(rootm, m)
    for m in top:
        draw(m)
    dark = themes.mix(pal.border, "#000000", 0.35)
    body.append(f'<rect x="{rootm.x - rootm.w / 2:.1f}" y="{rootm.y - rootm.h / 2:.1f}" width="{rootm.w:.1f}" '
                f'height="{rootm.h:.1f}" rx="{min(rootm.h / 2, 24):.1f}" fill="{dark}"/>')
    body.append(_text(rootm.x, rootm.y, rootm.lines, sz0, "#FFFFFF", bold=True))
    return _svg("".join(body), W, H)


def mindmap_svg(code: str, pal: Palette) -> tuple[str, float, float] | None:
    root = parse_mindmap(code)
    if root is None:
        return None
    if not root.children:  # un mapa de un solo nodo
        root.children = []
    return mindmap_svg_from_tree(root, pal)


# ======================================================================================= markmap
def parse_markmap(md: str) -> MNode | None:
    """Markdown (títulos # y listas con sangría) → árbol. El primer título es la raíz."""
    stack: list[tuple[int, MNode]] = []  # (nivel, nodo); los ítems de lista cuelgan del último título
    root: MNode | None = None
    last_heading: tuple[int, MNode] | None = None
    list_stack: list[tuple[int, MNode]] = []
    for raw in md.split("\n"):
        if not raw.strip():
            continue
        h = re.match(r"^(#{1,6})\s+(.*)$", raw)
        if h:
            level, label = len(h.group(1)), re.sub(r"[*_`]", "", h.group(2)).strip()
            node = MNode(label)
            if root is None:
                root = node
                stack = [(level, node)]
            else:
                while len(stack) > 1 and stack[-1][0] >= level:
                    stack.pop()
                if stack[-1][0] >= level:  # otro título del nivel de la raíz
                    root.children.append(node)
                    stack = [(stack[0][0], root), (level, node)]
                else:
                    stack[-1][1].children.append(node)
                    stack.append((level, node))
            last_heading = stack[-1]
            list_stack = []
            continue
        b = re.match(r"^(\s*)[-*+]\s+(.*)$|^(\s*)\d+[.)]\s+(.*)$", raw)
        if b and root is not None:
            indent = len((b.group(1) or b.group(3) or "").expandtabs(4))
            label = re.sub(r"[*_`]|\[\[|\]\]", "", b.group(2) or b.group(4) or "").strip()
            node = MNode(label)
            while list_stack and list_stack[-1][0] >= indent:
                list_stack.pop()
            parent = list_stack[-1][1] if list_stack else (last_heading[1] if last_heading else root)
            parent.children.append(node)
            list_stack.append((indent, node))
    return root


def markmap_svg(code: str, pal: Palette) -> tuple[str, float, float] | None:
    root = parse_markmap(code)
    if root is None:
        return None
    return mindmap_svg_from_tree(root, pal)


def render_diagram(kind: str, code: str, pal: Palette) -> tuple[str, float, float] | None:
    """(svg, ancho, alto) de un bloque ```mermaid o ```markmap; None si no se puede interpretar."""
    try:
        if kind == "markmap":
            return markmap_svg(code, pal)
        first = (code.strip().split("\n", 1)[0].strip().split() or [""])[0].lower()
        if first in ("graph", "flowchart", "flowchart-elk"):
            return flowchart_svg(code, pal)
        if first == "mindmap":
            return mindmap_svg(code, pal)
    except Exception:  # noqa: BLE001 - un diagrama raro no debe romper el documento
        return None
    return None
