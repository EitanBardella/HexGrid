"""Sintaxis de apuntes de Obsidian: frontmatter YAML, #tags iniciales, [[wikilinks]] y fórmulas inline `$...$`.

Todo se resuelve antes de Markdown → HTML y sin tocar los bloques de código (``` ... ``` ni `código en línea`).
Sin dependencias de Qt.
"""
from __future__ import annotations

import html as html_lib
import re
from collections.abc import Callable

from .md_math import looks_like_math

# ------------------------------------------------------------------------------------ frontmatter
_TAG_TOKEN = r"#[\wÀ-ɏ][\wÀ-ɏ/_-]*"
_TAG_LINE = re.compile(rf"^\s*{_TAG_TOKEN}(?:\s+{_TAG_TOKEN})*\s*$")


def strip_frontmatter(text: str) -> tuple[str, list[str], str]:
    """Quita el bloque `--- ... ---` inicial. Devuelve (texto, tags de `tags:`, `title:` si lo había)."""
    t = text.lstrip("﻿")
    lines = t.split("\n")
    if not lines or lines[0].strip() != "---":
        return text, [], ""
    end = next((i for i in range(1, min(len(lines), 200)) if lines[i].strip() in ("---", "...")), None)
    if end is None:
        return text, [], ""
    tags: list[str] = []
    title = ""
    block = lines[1:end]
    for i, ln in enumerate(block):
        mt = re.match(r"^\s*title\s*:\s*(.+?)\s*$", ln, re.I)
        if mt:
            title = mt.group(1).strip("'\"")
        m = re.match(r"^\s*tags?\s*:\s*(.*)$", ln, re.I)
        if not m:
            continue
        rest = m.group(1).strip()
        if rest:
            tags += [x.strip().strip("'\"#") for x in re.split(r"[,\s]+", rest.strip("[]")) if x.strip().strip("'\"#")]
        else:
            for nxt in block[i + 1:]:
                mm = re.match(r"^\s*-\s*(.+?)\s*$", nxt)
                if not mm:
                    break
                tags.append(mm.group(1).strip("'\"#"))
    return "\n".join(lines[end + 1:]).lstrip("\n"), tags, title


def extract_leading_tags(text: str) -> tuple[str, list[str]]:
    """Líneas iniciales formadas sólo por #tags (sin espacio tras el #): se sacan del texto para mostrarlas como etiquetas."""
    lines = text.split("\n")
    tags: list[str] = []
    i = 0
    while i < len(lines) and (not lines[i].strip() or _TAG_LINE.match(lines[i])):
        if lines[i].strip():
            tags += [tok.lstrip("#") for tok in lines[i].split()]
        i += 1
    if not tags:
        return text, []
    return "\n".join(lines[i:]), tags


def tags_html(tags: list[str]) -> str:
    seen, chips = set(), []
    for t in tags:
        if t and t.lower() not in seen:
            seen.add(t.lower())
            chips.append(f'<span class="tag">&nbsp;#{html_lib.escape(t)}&nbsp;</span>')
    return f'<p class="tags">{"  ".join(chips)}</p>' if chips else ""


# --------------------------------------------------------------------------------------- LaTeX
SYMBOLS = {
    "rightarrow": "→", "to": "→", "Rightarrow": "⇒", "implies": "⇒", "leftarrow": "←", "gets": "←", "Leftarrow": "⇐",
    "leftrightarrow": "↔", "Leftrightarrow": "⇔", "iff": "⇔", "rightleftharpoons": "⇌", "leftrightharpoons": "⇌",
    "uparrow": "↑", "downarrow": "↓", "longrightarrow": "⟶", "approx": "≈", "ge": "≥", "geq": "≥", "le": "≤",
    "leq": "≤", "neq": "≠", "ne": "≠", "equiv": "≡", "sim": "∼", "simeq": "≃", "propto": "∝", "pm": "±", "mp": "∓",
    "times": "×", "cdot": "·", "div": "÷", "infty": "∞", "degree": "°", "circ": "°", "ldots": "…", "dots": "…",
    "cdots": "⋯", "partial": "∂", "nabla": "∇", "sum": "Σ", "prod": "∏", "int": "∫", "in": "∈", "subset": "⊂",
    "cup": "∪", "cap": "∩", "forall": "∀", "exists": "∃", "therefore": "∴", "because": "∵", "angle": "∠",
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ", "eta": "η",
    "theta": "θ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ",
    "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ",
    "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}
_SPACES = {",", ";", ":", " ", "!", "quad", "qquad", "enspace"}
_STYLE_CMDS = {"text", "mathrm", "textrm", "mathit", "mathbf", "textbf", "operatorname", "mathsf", "boldsymbol", "bf"}
_ESCAPED = {"%": "%", "$": "$", "_": "_", "&": "&amp;", "#": "#", "{": "{", "}": "}"}
_CMD = re.compile(r"\\([A-Za-z]+|.)", re.S)


def _group(s: str, i: int) -> tuple[str, int]:
    """Argumento que empieza en s[i]: un {grupo} (con llaves anidadas) o un solo símbolo/comando."""
    while i < len(s) and s[i] == " ":
        i += 1
    if i >= len(s):
        return "", i
    if s[i] == "{":
        depth, j = 0, i
        while j < len(s):
            depth += {"{": 1, "}": -1}.get(s[j], 0)
            if depth == 0:
                return s[i + 1:j], j + 1
            j += 1
        return s[i + 1:], len(s)
    if s[i] == "\\":
        m = _CMD.match(s, i)
        return m.group(0), m.end()
    return s[i], i + 1


def _chem(arg: str) -> str:
    arg = re.sub(r"(?<=[A-Za-z)\]])(\d+)", r"_{\1}", arg)  # H2SO4 → H_{2}SO_{4}
    return arg.replace("->", r"\rightarrow ").replace("<=>", r"\rightleftharpoons ")


def latex_to_html(s: str) -> str:
    """LaTeX sencillo (química y fórmulas cortas) → HTML con <sup>/<sub> y símbolos Unicode."""
    out: list[str] = []
    i = 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            m = _CMD.match(s, i)
            name = m.group(1)
            i = m.end()
            if name in _STYLE_CMDS:
                arg, i = _group(s, i)
                inner = latex_to_html(arg)
                out.append(f"<b>{inner}</b>" if name in ("mathbf", "textbf", "boldsymbol", "bf") else inner)
            elif name == "ce":
                arg, i = _group(s, i)
                out.append(latex_to_html(_chem(arg)))
            elif name == "frac":
                a, i = _group(s, i)
                b, i = _group(s, i)
                out.append(f"{latex_to_html(a)}/{latex_to_html(b)}")
            elif name == "sqrt":
                a, i = _group(s, i)
                out.append(f"√({latex_to_html(a)})")
            elif name in SYMBOLS:
                out.append(SYMBOLS[name])
            elif name in _SPACES:
                out.append(" ")
            elif name in _ESCAPED:
                out.append(_ESCAPED[name])
            elif name == "\\":
                out.append(" ")
            elif name in ("left", "right", "displaystyle", "limits", "big", "Big", "mathcal"):
                continue
            else:
                out.append(html_lib.escape(name))  # comando desconocido: sin la barra
        elif c in "^_":
            arg, i = _group(s, i + 1)
            tag = "sup" if c == "^" else "sub"
            out.append(f"<{tag}>{latex_to_html(arg)}</{tag}>")
        elif c in "{}":
            i += 1
        elif c == "*":
            out.append("&#42;")
            i += 1
        elif c == "&":
            out.append(" ")
            i += 1
        elif c == "~":
            out.append("&nbsp;")
            i += 1
        elif c == "<":
            out.append("&lt;")
            i += 1
        elif c == ">":
            out.append("&gt;")
            i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


MathHandler = Callable[[str, bool], "str | None"]  # (latex, es_bloque) → marcador del hueco, o None para usar el respaldo


def math_span(expr: str, block: bool = False, handler: MathHandler | None = None) -> str:
    """Fórmula → marcador de hueco (si hay `handler` y logra componerla) o, de respaldo, HTML con símbolos Unicode."""
    if handler is not None:
        mark = handler(expr, block)
        if mark is not None:
            return mark
    inner = latex_to_html(expr.strip())
    if block:
        return f'<p class="math-block" style="text-align: center;">{inner}</p>'
    return f'<span class="math">{inner}</span>'


# ------------------------------------------------------------------------------------ wikilinks
_WIKI = re.compile(r"(!?)\[\[([^\]\|]+?)(?:\|([^\]]+?))?\]\]")
_IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg")
_INLINE_MATH = re.compile(r"(?<![\\$\w])\$(?=[^\s$])([^$\n]+?)(?<=[^\s$\\])\$(?!\d)")
_CODE_SPAN = re.compile(r"(`+)(.+?)\1")


def _wiki_sub(m: re.Match) -> str:
    embed, target, alias = m.group(1), m.group(2).strip(), m.group(3)
    if embed and target.lower().split("|")[0].endswith(_IMG_EXT):
        return f"![{html_lib.escape(alias or '')}]({target.replace(' ', '%20')})"
    label = (alias or target).strip()
    if not alias:  # [[Archivo#Sección]] → «Archivo › Sección»; [[Archivo#^bloque]] → «Archivo»
        label = re.sub(r"#\^.*$", "", label).replace("#", " › ")
    return f'<span class="wikilink">{html_lib.escape(label)}</span>'


def _inline(line: str, handler: MathHandler | None = None) -> str:
    parts = []
    last = 0
    for m in _CODE_SPAN.finditer(line):  # el código en línea no se toca
        parts.append(_convert_plain(line[last:m.start()], handler))
        parts.append(m.group(0))
        last = m.end()
    parts.append(_convert_plain(line[last:], handler))
    return "".join(parts)


# Emojis frecuentes → equivalentes ASCII claros; los demás se quitan (la fuente del PDF no los dibuja)
EMOJI_MAP = {
    "⚠️": "[!]", "⚠": "[!]", "❗": "[!]", "‼️": "[!]", "🔥": "[!]", "🚨": "[!]", "ℹ️": "[i]", "ℹ": "[i]",
    "💡": "[*]", "⭐": "[*]", "🌟": "[*]", "✨": "[*]", "✅": "[OK]", "✔️": "[OK]", "✔": "[OK]", "☑️": "[OK]", "🟢": "[OK]",
    "❌": "[X]", "✖️": "[X]", "✖": "[X]", "🚫": "[X]", "⛔": "[X]", "🔴": "[X]", "📌": "[>]", "📍": "[>]", "👉": "[>]",
    "➡️": "->", "➡": "->", "⬅️": "<-", "❓": "[?]", "❔": "[?]", "📝": "[nota]", "📖": "[lib]", "🎯": "[obj]",
}
_EMOJI_RE = re.compile("|".join(re.escape(k) for k in sorted(EMOJI_MAP, key=len, reverse=True)))
_EMOJI_LEFT = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")
_MARK = re.compile(r"(?<![=\\])==(?!=)(\S(?:.*?\S)?)(?<!=)==(?!=)")


def replace_emojis(s: str) -> str:
    s = _EMOJI_RE.sub(lambda m: EMOJI_MAP[m.group(0)], s)
    return _EMOJI_LEFT.sub("", s)


def _convert_plain(s: str, handler: MathHandler | None = None) -> str:
    s = replace_emojis(s)
    if "==" in s:
        s = _MARK.sub(lambda m: f'<span class="hl">{m.group(1)}</span>', s)
    if "[[" in s:
        s = _WIKI.sub(_wiki_sub, s)
    if "$" in s:
        s = _INLINE_MATH.sub(
            lambda m: math_span(m.group(1), False, handler) if looks_like_math(m.group(1)) else m.group(0), s)
    return s


def convert_inline(text: str, math_handler: MathHandler | None = None) -> str:
    """Wikilinks y fórmulas fuera de bloques de código (los bloques ``` y ~~~ pasan intactos).

    Con `math_handler` las fórmulas se componen como vectores (ver `md_math`); sin él, o si una no se puede componer,
    quedan como texto con símbolos Unicode.
    """
    out: list[str] = []
    fence: str | None = None
    math_block: list[str] | None = None
    set_heading = getattr(math_handler, "set_heading", None)  # el compositor ajusta tamaño y color dentro de un título
    for line in text.split("\n"):
        stripped = line.strip()
        if set_heading is not None and math_block is None and fence is None:
            h = re.match(r"^\s{0,3}(#{1,6})\s", line)
            set_heading(len(h.group(1)) if h else None)
        if fence is not None:
            out.append(line)
            if stripped.startswith(fence):
                fence = None
            continue
        if math_block is not None:
            if stripped.endswith("$$"):
                math_block.append(stripped[:-2])
                out += ["", math_span(" ".join(math_block), True, math_handler), ""]
                math_block = None
            else:
                math_block.append(stripped)
            continue
        m = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if m:
            fence = m.group(1)[:3]
            out.append(line)
            continue
        one = re.match(r"^\s*\$\$(.+)\$\$\s*$", line)
        if one:
            out += ["", math_span(one.group(1), True, math_handler), ""]
        elif stripped.startswith("$$"):
            math_block = [stripped[2:]]
        else:
            out.append(_inline(line, math_handler))
    if math_block is not None:  # $$ sin cerrar: se devuelve como texto
        out += ["$$ " + " ".join(math_block)]
    return "\n".join(out)
