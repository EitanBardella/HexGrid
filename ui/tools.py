"""Catálogo de herramientas agrupadas por categoría (orden de la barra lateral y del menú «Seguir editando»)."""
from __future__ import annotations

# (título de la sección, [(clave, nombre visible, ícono), ...])
SECTIONS: list[tuple[str, list[tuple[str, str, str]]]] = [
    ("Organizar y editar", [
        ("merge", "Unir", "merge"),
        ("split", "Dividir", "split"),
        ("organize", "Organizar", "organize"),
        ("crop", "Recortar márgenes", "crop"),
        ("redact", "Censurar", "redact"),
        ("forms", "Rellenar y Anotar", "forms"),
    ]),
    ("Optimizar y seguridad", [
        ("compress", "Comprimir", "compress"),
        ("security", "Proteger", "lock"),
        ("sanitize", "Sanitizar", "eraser"),
        ("repair", "Reparar PDF", "repair"),
        ("compare", "Comparar PDFs", "compare"),
        ("study", "Estudio y Escaneos", "study"),
    ]),
    ("Estampar", [
        ("sign", "Firmar", "sign"),
        ("stamp", "Numerar y Marca", "stamp"),
    ]),
    ("Convertir", [
        ("imgpdf", "Imágenes ↔ PDF", "image"),
        ("ocr", "OCR PDF", "ocr"),
        ("extract", "Extraer contenido", "file-text"),
        ("office", "Office ↔ PDF y Excel", "office"),
        ("md_pdf", "Markdown → PDF", "markdown"),
    ]),
    ("Automatizar", [
        ("pipelines", "Recetas (Pipelines)", "workflow"),
    ]),
]

# Herramientas que no tiene sentido ofrecer en «Seguir editando» (trabajan con .md/.txt, no con el PDF resultante)
NOT_CHAIN_TARGETS = {"md_pdf"}

# Lista plana en el mismo orden (el índice es el de la pila de vistas)
TOOLS: list[tuple[str, str, str]] = [tool for _, tools in SECTIONS for tool in tools]
TOOL_LABELS = {key: label for key, label, _ in TOOLS}
