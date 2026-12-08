"""Contenido del manual: texto, pasos, consejos, atajos y diagrama de cada herramienta."""
from __future__ import annotations

from ui.widgets.manual_diagram import (
    Scene,
    arrow,
    badge,
    diag_text,
    dot,
    hl,
    icon,
    line,
    pages,
    rect,
    squiggle,
    text,
    window,
)

NAV = 20  # cantidad de ítems de la barra lateral dibujada en los esquemas

KEYS_MULTI = ("Ctrl + clic / Mayús + clic", "Seleccionar varios elementos")
KEYS_DEL = ("Supr", "Quitar o eliminar lo seleccionado")
NO_KEYS = ("—", "Esta herramienta no tiene atajos propios; todo se hace con el mouse.")


def _scene_merge() -> Scene:
    return [*window(0, "Unir PDFs", NAV),
            rect(225, 105, 730, 70, "drop", "Soltá tus PDFs acá", 26), badge(240, 108, 1),
            hl(225, 238, 430, 222, "Reordená arrastrando"), badge(682, 262, 2),
            pages(245, 268, 3, 110, 150, 28, labels=("A.pdf", "B.pdf", "C.pdf")),
            arrow(670, 340, 770, 340),
            pages(790, 258, 1, 130, 160, 0, labels=("unido.pdf",)),
            rect(690, 466, 265, 50, "primary", "Unir y guardar", 24), badge(690, 466, 3)]


def _scene_split() -> Scene:
    return [*window(1, "Dividir PDF", NAV),
            pages(230, 120, 5, 95, 125, 18, selected=(0, 1, 3), labels=("1", "2", "3", "4", "5")), badge(236, 122, 1),
            rect(230, 330, 290, 52, "input", "1-2, 4", 24), badge(236, 332, 2),
            arrow(300, 288, 300, 326),
            text(230, 412, "Selección y rango se sincronizan", 21, "TEXT_MUTED", maxw=315),
            text(230, 442, "Clic, Ctrl o Mayús: varias páginas", 21, "TEXT_MUTED", maxw=315),
            rect(560, 330, 395, 120, "card"), text(580, 362, "● Extraer páginas elegidas", 22),
            text(580, 398, "○ Dividir por rangos", 22, "TEXT_MUTED"), text(580, 434, "○ Una página por archivo", 22, "TEXT_MUTED"),
            badge(566, 332, 3), rect(690, 470, 265, 50, "primary", "Exportar", 24)]


def _scene_organize() -> Scene:
    return [*window(2, "Organizar páginas", NAV),
            pages(245, 202, 4, 120, 150, 30, labels=("1", "2", "3", "4")),
            hl(395, 202, 120, 150, "Rotá o eliminá", lift=10), badge(372, 154, 1),  # el trazo punteado coincide con la tarjeta de la página 2
            rect(398, 210, 34, 34, "primary", "↺", 16), rect(436, 210, 34, 34, "primary", "↻", 16),
            rect(474, 210, 34, 34, "danger", "✕", 16),
            arrow(250, 450, 640, 450, "Arrastrá para reordenar"), badge(240, 450, 2),
            rect(690, 466, 265, 50, "primary", "Guardar PDF", 24), badge(690, 466, 3),
            text(235, 510, "Se guarda como \"documento_organizado.pdf\"", 19, "TEXT_MUTED")]


def _scene_crop() -> Scene:
    return [*window(3, "Recortar márgenes", NAV),
            rect(250, 110, 360, 410, "page"),
            ("hl", 300, 190, 260, 290, "Área a conservar"),
            rect(704, 120, 245, 56, "primary", "Detectar márgenes", 21), badge(704, 120, 1),
            arrow(690, 150, 575, 250), badge(330, 214, 2),
            rect(704, 210, 245, 90, "card"), text(720, 245, "Aplicar a:", 21, "TEXT_MUTED"), text(720, 282, "Todas las páginas", 22),
            rect(704, 455, 245, 56, "primary", "Recortar y guardar", 21), badge(704, 455, 3)]


def _scene_redact() -> Scene:
    return [*window(4, "Censurar", NAV),
            rect(240, 110, 340, 410, "page"),
            ("rect", 262, 175, 220, 34, "danger", "", 20), ("rect", 262, 262, 150, 34, "danger", "", 20),
            badge(250, 150, 1), badge(250, 296, 2),
            dot(700, 150, "A"), arrow(682, 154, 456, 188, "", 0.5), dot(440, 192, "B"),
            text(640, 120, "Dibujá una zona", 22, "TEXT_PRIMARY", True),
            rect(630, 225, 330, 50, "input", "12345678", 24),
            rect(630, 287, 330, 50, "card", "Marcar todas las coincidencias", 19), badge(630, 225, 3),
            rect(630, 352, 330, 84, "danger", "⚠ Irreversible en el\narchivo nuevo", 21),
            rect(630, 464, 330, 52, "primary", "Censurar y guardar", 23), badge(630, 464, 4)]


def _scene_forms() -> Scene:
    return [*window(5, "Rellenar y Anotar", NAV),
            rect(225, 100, 300, 420, "page"), badge(232, 106, 1),
            hl(245, 186, 260, 44, "Campo"), squiggle(262, 252, 190, 36),
            icon(250, 330, 52, "check", "accent"), ("rect", 330, 340, 150, 30, "danger", "", 18),
            rect(560, 100, 190, 46, "selected", "Campos", 20), rect(765, 100, 190, 46, "card", "Anotaciones", 20), badge(566, 104, 2),
            rect(560, 166, 395, 46, "input", "nombre:  María Núñez", 19), rect(560, 224, 395, 46, "input", "☑  acepta las condiciones", 19),
            rect(560, 282, 395, 46, "input", "país:  Chile ▾", 19),
            rect(560, 350, 395, 46, "card", "☑ Aplanar formulario al guardar", 19), badge(566, 354, 3),
            text(560, 438, "Anotaciones: Texto · Resaltar · ✓ · ✗", 20, "TEXT_MUTED"),
            rect(690, 470, 265, 50, "primary", "Guardar PDF", 22), badge(690, 470, 4)]


def _scene_compress() -> Scene:
    return [*window(6, "Comprimir PDF", NAV),
            rect(225, 110, 220, 150, "card", "informe.pdf\n14,2 MB", 22), badge(230, 112, 1),
            arrow(465, 185, 640, 185, "Recomprime"),
            rect(660, 110, 290, 150, "selected", "informe_comprimido.pdf\n2,8 MB (−80 %)", 21),
            rect(225, 300, 230, 110, "card", "Baja\n175 DPI", 21), rect(475, 300, 230, 110, "selected", "Media ✔\n120 DPI", 21),
            rect(725, 300, 230, 110, "card", "Máxima\n80 DPI", 21), badge(230, 302, 2),
            rect(690, 455, 265, 56, "primary", "Comprimir", 24), badge(690, 455, 3)]


def _scene_security() -> Scene:
    return [*window(7, "Proteger / Desbloquear", NAV),
            rect(225, 110, 230, 150, "card", "contrato.pdf", 22), badge(230, 112, 1),
            rect(500, 110, 260, 50, "input", "Contraseña ••••••••", 20), rect(500, 172, 260, 50, "input", "Confirmar ••••••••", 20),
            badge(506, 112, 2), arrow(780, 190, 850, 190),
            icon(860, 130, 90, "lock", "accent"), text(905, 245, "AES-256", 24, "TEXT_PRIMARY", True, "center"),
            rect(225, 352, 220, 90, "card", "protegido.pdf", 22), badge(230, 354, 3),
            arrow(480, 410, 700, 410, "Quitar contraseña"),
            icon(760, 355, 90, "unlock", "muted"),
            text(225, 505, "Se verifica la clave antes de guardar.", 22, "TEXT_MUTED")]


def _scene_sanitize() -> Scene:
    return [*window(8, "Sanitizar PDF", NAV),
            rect(225, 110, 350, 200, "card"), text(245, 148, "Información detectada", 23, "TEXT_PRIMARY", True),
            text(245, 188, "Autor:  Ana Gómez", 20), text(245, 220, "Creador:  Word", 20), text(245, 252, "Metadatos XMP:  Sí", 20),
            text(245, 284, "Anotaciones: 3 · Campos: 2", 20), badge(236, 112, 1),
            rect(610, 110, 345, 200, "card"), text(630, 148, "Qué limpiar", 23, "TEXT_PRIMARY", True),
            text(630, 190, "☑ Metadatos y XMP", 21), text(630, 228, "☑ Aplanar formularios", 21), text(630, 266, "☑ Limpiar estructura", 21),
            badge(622, 112, 2),
            arrow(400, 318, 478, 396), arrow(780, 318, 612, 396),
            rect(420, 402, 250, 58, "primary", "Limpiar y guardar", 22), badge(420, 402, 3),
            arrow(684, 431, 736, 431), rect(745, 402, 210, 58, "selected", "documento_limpio.pdf", 17)]


def _scene_repair() -> Scene:
    # tres franjas con aire parejo: entrada · antes → después · resultado y botón
    return [*window(9, "Reparar PDF", NAV),
            rect(225, 108, 730, 56, "drop", "Soltá el PDF dañado acá", 24), badge(240, 112, 1),
            rect(225, 192, 250, 140, "card", "informe.pdf\n⚠ dañado", 22),
            arrow(500, 262, 640, 262, "Reparar", 0.42),
            rect(665, 192, 290, 140, "selected", "informe_reparado.pdf\n✔ sano", 20), badge(671, 196, 2),
            rect(225, 366, 730, 92, "card"), badge(232, 370, 3),
            text(250, 408, "Páginas recuperadas:  280 de 282", 22), text(250, 442, "Omitidas (ilegibles):  17, 203", 22, "TEXT_MUTED"),
            rect(690, 474, 265, 50, "primary", "Reparar y guardar", 22), badge(690, 474, 4)]


def _scene_compare() -> Scene:
    return [*window(10, "Comparar PDFs", NAV),
            rect(225, 105, 340, 70, "card", "A — Original", 24), rect(610, 105, 340, 70, "card", "B — Modificado", 24), badge(232, 108, 1),
            rect(225, 200, 160, 190, "page"), rect(405, 200, 160, 190, "page"), ("rect", 412, 270, 60, 22, "danger", "", 18),
            rect(610, 200, 160, 190, "page"), rect(790, 200, 160, 190, "page"),
            ("rect", 800, 270, 60, 22, "danger", "", 18), badge(232, 203, 2),
            text(225, 440, "Similitud de la página: 98,3 %", 24, "TEXT_PRIMARY", True),
            rect(715, 462, 240, 50, "primary", "Siguiente diferencia ⇥", 21), badge(715, 462, 3)]


def _scene_study() -> Scene:
    return [*window(11, "Estudio y Escaneos", NAV),
            rect(225, 105, 235, 50, "primary", "Varias por hoja", 20), rect(470, 105, 200, 50, "card", "Nocturna", 20),
            rect(680, 105, 200, 50, "card", "Fotocopia limpia", 20), badge(232, 108, 1),
            pages(225, 190, 2, 100, 140, 16, labels=("1", "2")), arrow(450, 262, 560, 262, "2 o 4"),
            rect(580, 190, 375, 150, "card"), rect(600, 204, 160, 122, "page"), rect(775, 204, 160, 122, "page"), badge(586, 193, 2),
            rect(225, 372, 330, 86, "dim", "Texto claro sobre fondo oscuro", 20),
            rect(575, 372, 380, 86, "card", "Foto con sombras → PDF limpio", 20),
            rect(690, 478, 265, 44, "primary", "Crear PDF", 22), badge(690, 478, 3)]


def _scene_sign() -> Scene:
    return [*window(12, "Firmar PDF", NAV),
            rect(240, 110, 380, 410, "page"), hl(330, 390, 200, 90, "Arrastrá y escalá"), squiggle(345, 410, 170, 50),
            badge(548, 412, 2),
            rect(660, 110, 290, 220, "card"), text(680, 148, "Tu firma", 24, "TEXT_PRIMARY", True),
            rect(680, 168, 250, 110, "input"), squiggle(700, 195, 200, 50), badge(666, 112, 1),
            rect(760, 342, 190, 44, "card", "Usar firma", 22),
            arrow(750, 364, 560, 432),
            rect(660, 462, 290, 54, "primary", "Firmar y guardar", 23), badge(660, 462, 3)]


def _scene_stamp() -> Scene:
    return [*window(13, "Numerar y Marca de agua", NAV),
            rect(240, 110, 360, 410, "page"), diag_text(420, 310, "BORRADOR", 50, -35, "TEXT_MUTED", 110),
            text(560, 503, "3 / 12", 22, "TEXT_PRIMARY", True, "right"), badge(412, 496, 1),
            rect(640, 110, 310, 210, "card"), text(660, 148, "☑ Numerar páginas", 23, "TEXT_PRIMARY", True),
            rect(660, 168, 150, 120, "input"), rect(830, 178, 100, 100, "dim"),
            ("rect", 880, 242, 30, 26, "primary", "", 16), badge(646, 112, 2),
            rect(640, 335, 310, 100, "card"), text(660, 372, "☑ Marca de agua", 23, "TEXT_PRIMARY", True), text(660, 412, "Opacidad  ▬▬▬▬▬○", 21, "TEXT_MUTED"),
            badge(646, 337, 3), rect(660, 460, 290, 56, "primary", "Estampar y guardar", 22)]


def _scene_imgpdf() -> Scene:
    return [*window(14, "Imágenes ↔ PDF", NAV),
            rect(225, 105, 250, 44, "primary", "Imágenes → PDF", 21), rect(485, 105, 250, 44, "card", "PDF → Imágenes", 21),
            hl(215, 222, 515, 118, "Reordená las tarjetas", dx=42), badge(232, 222, 1),
            rect(225, 232, 150, 98, "card", "JPG", 22), rect(395, 232, 150, 98, "card", "PNG", 22), rect(565, 232, 150, 98, "card", "WEBP", 22),
            arrow(740, 281, 800, 281), pages(820, 205, 1, 120, 150, 0, labels=("imagenes.pdf",)),
            rect(225, 372, 330, 96, "card"), text(245, 408, "Tamaño: A4 automático", 22, maxw=295), text(245, 444, "Márgenes: Pequeño (10 mm)", 22, maxw=295), badge(232, 378, 2),
            rect(690, 466, 265, 50, "primary", "Crear PDF", 24), badge(690, 466, 3)]


def _scene_ocr() -> Scene:
    return [*window(15, "OCR PDF", NAV),
            # Cuatro franjas con aire parejo (≥ 16 px entre filas, ≥ 24 px entre badges, píldoras y etiquetas):
            # entrada (y 108) · documento → formatos (y 190-340) · opciones (y 374-486) · botón (y 470)
            rect(225, 108, 730, 56, "drop", "Soltá un PDF escaneado o tus fotos", 24), badge(240, 112, 1),
            pages(235, 190, 1, 92, 118, 0, labels=("escaneo.pdf",)),  # la etiqueta (ancha) no roza la barra lateral
            arrow(352, 250, 492, 250, "OCR local", 0.42),  # la píldora queda a ≥ 18 px del documento y del badge 2
            rect(516, 190, 439, 48, "primary", "PDF con texto buscable (.pdf)", 21), badge(522, 194, 2),
            rect(516, 254, 439, 48, "card", "Texto editable (.md / .txt)", 21),
            rect(225, 374, 330, 48, "card", "☑ Enderezar páginas torcidas", 20), badge(232, 378, 3),
            rect(225, 438, 330, 48, "card", "☑ Mejorar contraste de escaneo", 20),
            rect(580, 374, 375, 48, "input", "Páginas: 1-15, 20", 21),
            rect(690, 470, 265, 50, "primary", "Crear PDF buscable", 22), badge(690, 470, 4)]


def _scene_extract() -> Scene:
    return [*window(16, "Extraer contenido", NAV),
            rect(225, 105, 150, 175, "page"), badge(232, 108, 1), arrow(390, 192, 470, 192),
            rect(485, 105, 470, 175, "card"), text(505, 150, "# Informe anual", 26, "TEXT_PRIMARY", True),
            text(505, 190, "### Resumen", 22, "TEXT_PRIMARY", True), text(505, 230, "Texto extraído en orden de lectura…", 21, "TEXT_MUTED"),
            hl(485, 340, 230, 56, "Pegalo donde quieras"), rect(490, 346, 220, 44, "card", "Copiar texto", 22), badge(462, 368, 2),
            rect(735, 346, 220, 44, "primary", "Guardar .md", 22),
            rect(225, 440, 730, 74, "card", "Imágenes incrustadas → carpeta \"documento_imagenes/\"", 24), badge(232, 443, 3)]


def _scene_office() -> Scene:
    return [*window(17, "Office ↔ PDF y Excel", NAV),
            rect(225, 105, 160, 52, "primary", "Office → PDF", 20), rect(395, 105, 160, 52, "card", "PDF → Word", 20),
            rect(565, 105, 190, 52, "card", "PDF → Excel", 20),
            rect(225, 190, 110, 100, "card", "W", 44), rect(350, 190, 110, 100, "card", "X", 44), rect(475, 190, 110, 100, "card", "P", 44),
            badge(232, 193, 1), arrow(610, 240, 740, 240, "Convertí"), pages(780, 165, 1, 120, 140, 0, labels=("PDF",)),
            rect(225, 360, 400, 100, "card", "PDF → tablas → hojas de .xlsx", 22), badge(232, 363, 2),
            rect(660, 360, 295, 100, "card", "PDF → .docx editable", 22), badge(666, 363, 3),
            text(225, 505, "Usa Microsoft Office (COM) o LibreOffice si están instalados.", 21, "TEXT_MUTED")]


def _scene_md_pdf() -> Scene:
    return [*window(18, "Markdown → PDF", NAV),
            rect(225, 110, 235, 290, "input"), badge(232, 113, 1),
            text(242, 152, "# Informe", 24, "TEXT_PRIMARY", True), text(242, 192, "Un párrafo con", 20, "TEXT_MUTED"),
            text(242, 222, "**negrita** y una", 20, "TEXT_MUTED"), text(242, 252, "- lista", 20, "TEXT_MUTED"),
            text(242, 292, "| tabla | dato |", 20, "TEXT_MUTED"), text(242, 332, "```código```", 20, "TEXT_MUTED"),
            rect(480, 110, 205, 290, "card"), badge(487, 113, 2),
            text(498, 152, "Estilo", 24, "TEXT_PRIMARY", True),
            rect(496, 170, 172, 40, "input", "Informe ▾", 19),
            text(498, 242, "Fuente   Sans", 19, "TEXT_MUTED", maxw=172), text(498, 276, "Color    ●●●", 19, "TEXT_MUTED", maxw=172),
            text(498, 310, "Márgenes 20 mm", 19, "TEXT_MUTED", maxw=172), text(498, 344, "☑ Numerar páginas", 19, "TEXT_MUTED", maxw=172),
            rect(720, 110, 150, 210, "page"), badge(727, 113, 3),
            text(795, 360, "‹  Página 1 de 3  ›", 19, "TEXT_MUTED", False, "center"),
            rect(880, 110, 75, 210, "dim", "", 16),
            rect(225, 430, 300, 50, "card", "Guardar como plantilla nueva", 19),
            rect(690, 466, 265, 50, "primary", "Exportar PDF", 24), badge(690, 466, 4)]


def _scene_pipelines() -> Scene:
    return [*window(19, "Recetas (Pipelines)", NAV),
            rect(225, 110, 500, 48, "input", "Receta:  Entrega facultad ▾", 21), badge(232, 113, 1),
            rect(745, 110, 210, 48, "card", "+ Nueva", 21),
            rect(225, 182, 330, 44, "card", "1.  Unir archivos", 20), rect(225, 236, 330, 44, "card", "2.  Eliminar hojas en blanco", 20),
            rect(225, 290, 330, 44, "selected", "3.  Comprimir · Media", 20), rect(225, 344, 330, 44, "card", "4.  Numerar páginas", 20),
            badge(232, 185, 2),
            rect(580, 182, 375, 206, "card"), text(600, 222, "Parámetros del paso 3", 22, "TEXT_PRIMARY", True),
            text(600, 270, "Nivel", 20, "TEXT_MUTED"), rect(600, 286, 335, 44, "input", "Media (recomendada) ▾", 19), badge(586, 185, 3),
            rect(225, 414, 330, 62, "drop", "Soltá tus archivos", 21), badge(232, 417, 4),
            arrow(572, 445, 650, 445), rect(660, 414, 295, 62, "primary", "Ejecutar receta", 24),
            text(225, 520, "→ resultado_entrega.pdf · los archivos temporales se borran solos", 21, "TEXT_MUTED")]


def _scene_intro() -> Scene:
    return [*window(0, "", NAV),
            rect(225, 105, 215, 90, "card", "1. Elegí una\nherramienta", 21), arrow(455, 150, 520, 150),
            rect(535, 105, 215, 90, "card", "2. Cargá\ntus archivos", 21), arrow(765, 150, 830, 150),
            rect(845, 105, 115, 90, "primary", "3.\nExportá", 21),
            rect(225, 300, 215, 80, "selected", "resultado.pdf", 22), arrow(455, 340, 520, 340),
            hl(525, 262, 235, 160, "Encadená herramientas"),
            rect(545, 274, 195, 50, "card", "Seguir editando ▾", 21), rect(555, 332, 175, 38, "input", "Comprimir", 19),
            rect(555, 376, 175, 38, "dim", "Firmar", 19),
            arrow(775, 340, 836, 340), rect(845, 300, 115, 80, "card", "Se abre\nya cargado", 18),
            text(225, 480, "Tus originales nunca se modifican: cada resultado se guarda aparte.", 23, "TEXT_MUTED")]


def welcome_scenes() -> list[tuple[str, str, Scene]]:
    """Recorrido de bienvenida: (título, texto, diagrama)."""
    return [
        ("1 · Cargá tus archivos",
         "Arrastrá uno o varios PDF a la zona punteada, o hacé clic para elegirlos desde el explorador. "
         "Todo se procesa en tu equipo.",
         [*window(0, "Unir PDFs", NAV), hl(225, 170, 730, 130, "Zona de arrastre"),
          rect(235, 180, 710, 110, "drop", "Soltá tus PDFs acá", 30),
          pages(260, 345, 3, 100, 135, 26, labels=("A.pdf", "B.pdf", "C.pdf")), arrow(800, 470, 800, 310, "Arrastrá")]),
        ("2 · Elegí la herramienta",
         "La barra lateral agrupa las 20 herramientas por categoría: Organizar y editar, Optimizar y seguridad, "
         "Estampar, Convertir y Automatizar.",
         [*window(3, "Recortar márgenes", NAV), hl(24, 52, 162, 190), hl(24, 250, 162, 120),
          arrow(205, 150, 440, 190, "Elegí una"), rect(450, 150, 500, 190, "card", "Cada herramienta tiene\nsu propia vista", 28),
          text(450, 400, "Organizar y editar · Optimizar y seguridad", 22, "TEXT_MUTED"),
          text(450, 436, "Estampar · Convertir · Automatizar", 22, "TEXT_MUTED")]),
        ("3 · Ajustá y exportá",
         "Elegí las opciones del panel y tocá el botón principal. El resultado se guarda al lado del original "
         "con un sufijo, por ejemplo \"documento_firmado.pdf\", y nunca lo pisa.",
         [*window(6, "Comprimir PDF", NAV), rect(225, 120, 330, 120, "card", "Opciones\n(preset, rango…)", 26),
          arrow(570, 180, 690, 180), rect(700, 150, 255, 60, "primary", "Comprimir", 26),
          arrow(827, 215, 827, 300, "Se guarda aparte"), rect(690, 310, 275, 80, "selected", "documento_comprimido.pdf", 17),
          rect(225, 280, 330, 60, "card", "Limpiar / Cerrar archivo", 22), text(225, 380, "Un clic y vuelve todo al inicio.", 22, "TEXT_MUTED")]),
        ("4 · Seguí editando",
         "Cuando termina una exportación aparece \"Seguir editando ▾\": enviá el resultado a otra herramienta, "
         "ya cargado, y encadená pasos sin buscar el archivo.",
         [*window(2, "Organizar páginas", NAV), rect(225, 120, 240, 90, "selected", "resultado.pdf", 24),
          arrow(480, 165, 560, 165), rect(575, 135, 230, 60, "card", "Seguir editando ▾", 22),
          rect(590, 205, 200, 44, "input", "Comprimir", 20), rect(590, 251, 200, 44, "dim", "Firmar", 20), rect(590, 297, 200, 44, "dim", "Proteger", 20),
          arrow(810, 227, 880, 227), rect(890, 190, 65, 80, "primary", "✔", 34), text(225, 420, "Después, Ayuda / Manual (F1) tiene todo explicado.", 23, "TEXT_MUTED")]),
    ]


INTRO = {
    "title": "Cómo funciona HexGrid",
    "lead": "Diecisiete herramientas para trabajar con PDF en tu equipo, sin subir nada a internet.",
    "steps": [
        "Elegí una herramienta en la barra lateral (están agrupadas por categoría).",
        "Cargá tu archivo: arrastralo a la zona punteada o tocá para elegirlo.",
        "Ajustá las opciones y presioná el botón principal para exportar.",
        "El resultado se guarda junto al original con un sufijo (por ejemplo \"documento_firmado.pdf\"). Si el nombre ya existe, "
        "se agrega (1): nunca se pisa nada.",
        "Tocá \"Seguir editando ▾\" para mandar ese resultado a otra herramienta, ya cargado.",
    ],
    "tips": [
        "\"Limpiar todo\" o \"Cerrar archivo\" deja la vista como recién abierta y cancela lo que esté cargando.",
        "Cambiá el aspecto con el selector \"Tema\" al pie de la barra lateral; se recuerda para la próxima vez.",
        "El asistente de bienvenida se abrió solo la primera vez; podés volver a esta ayuda cuando quieras.",
    ],
    "shortcuts": [("F1", "Abrir Ayuda / Manual"), KEYS_DEL, KEYS_MULTI],
    "scene": _scene_intro,
}

# Orden y agrupación del manual (clave de herramienta → ficha)
TOOL_DOCS: dict[str, dict] = {
    "merge": {
        "lead": "Combina varios PDF en uno, en el orden que elijas.",
        "steps": ["Arrastrá los PDF a la zona de carga o usá \"Agregar PDFs\".",
                  "Reordená las tarjetas arrastrándolas; el número indica la posición final.",
                  "Quitá las que sobren con \"Quitar selección\".",
                  "Presioná \"Unir y guardar\" y elegí el nombre del archivo."],
        "tips": ["Cada tarjeta muestra la primera página, cuántas tiene y su peso.",
                 "Los PDF con contraseña no se pueden unir: desbloquealos antes en Proteger."],
        "shortcuts": [KEYS_DEL, KEYS_MULTI],
        "scene": _scene_merge,
    },
    "split": {
        "lead": "Extrae páginas o rangos de un PDF, o lo separa página por página.",
        "steps": ["Cargá un PDF: verás todas sus páginas como miniaturas.",
                  "Elegí páginas con clic (Ctrl o Mayús para varias) o escribí un rango como 1-3, 5, 8-10.",
                  "Elegí el modo: un solo PDF con lo elegido, un PDF por rango, una página por archivo, partir cada página a la mitad o dividir por peso máximo.",
                  "Partir a la mitad: elegí el corte vertical (izquierda y derecha) u horizontal (arriba y abajo); sirve para libros escaneados de dos páginas por hoja.",
                  "Por peso máximo: indicá los MB (por ejemplo 2,0 o 5,0) y se generan documento_parte_1.pdf, documento_parte_2.pdf…",
                  "Presioná \"Exportar\"."],
        "tips": ["La selección y el campo de rango se mantienen sincronizados.",
                 "Si una página sola pesa más que el límite, queda en su propia parte y se avisa.",
                 "Los modos por rango, por página y por peso guardan en la carpeta que elijas."],
        "shortcuts": [KEYS_MULTI],
        "scene": _scene_split,
    },
    "organize": {
        "lead": "Reordená, rotá y eliminá páginas de un PDF.",
        "steps": ["Cargá un PDF.",
                  "Pasá el mouse sobre una página para rotarla 90° o eliminarla.",
                  "Arrastrá las páginas para cambiar su orden.",
                  "Tocá \"Detectar hojas en blanco\" para marcar como eliminadas las hojas vacías; ajustá la tolerancia entre 98 % y 99,9 %.",
                  "Guardá: se crea \"documento_organizado.pdf\"."],
        "tips": ["\"Restablecer cambios\" vuelve al orden original sin recargar.",
                 "Las hojas en blanco se marcan, no se borran del archivo: revisalas antes de guardar.",
                 "El título muestra cuántas páginas quedan, eliminadas y rotadas."],
        "shortcuts": [KEYS_DEL, KEYS_MULTI],
        "scene": _scene_organize,
    },
    "crop": {
        "lead": "Recorta márgenes con un recuadro visual y detección automática.",
        "steps": ["Cargá un PDF y navegá hasta una página.",
                  "Tocá \"Detectar márgenes\" o arrastrá los bordes y esquinas del recuadro.",
                  "Elegí a qué páginas aplicar el recorte y el modo (CropBox estándar o estricto).",
                  "Presioná \"Recortar y guardar\"."],
        "tips": ["Con \"Todas las páginas\", la detección usa el contenido de todas juntas.",
                 "El modo estricto también reduce el MediaBox, pero no borra el contenido: para eliminarlo usá Censurar."],
        "shortcuts": [NO_KEYS],
        "scene": _scene_crop,
    },
    "redact": {
        "lead": "Elimina de forma permanente texto, imágenes y gráficos de las zonas marcadas.",
        "steps": ["Cargá un PDF.",
                  "Dibujá rectángulos sobre lo que quieras censurar (en cualquier página).",
                  "O buscá un texto y tocá \"Marcar todas las coincidencias\".",
                  "Para datos personales, usá los botones DNI, CUIT/CUIL, Emails o Teléfonos: marcan todo el documento sin duplicar.",
                  "Elegí el color de relleno y, si querés, un texto sobre la caja.",
                  "Revisá la lista de marcas y presioná \"Censurar y guardar\"."],
        "tips": ["La censura es irreversible en el archivo nuevo; el original no se toca.",
                 "Con \"Limpiar también fuera de las páginas\" (activada por defecto) el dato tampoco queda en metadatos, "
                 "marcadores, notas, enlaces, formularios ni adjuntos.",
                 "Si el PDF es un escaneo no hay texto para buscar: marcá las zonas a mano."],
        "shortcuts": [("Supr", "Borrar la marca seleccionada"), ("Enter", "Buscar y marcar (en el cuadro de búsqueda)")],
        "scene": _scene_redact,
    },
    "forms": {
        "lead": "Completá los campos de un formulario PDF o escribí, resaltá y tildá a mano sobre cualquier PDF, incluso un escaneo.",
        "steps": ["Cargá un PDF. Si tiene campos de formulario se abre la pestaña \"Campos\" con la lista; si no, la de \"Anotaciones\".",
                  "Campos: escribí en los de texto, tildá las casillas y elegí en los desplegables. Al hacer clic en uno se marca en la página.",
                  "Activá \"Aplanar formulario al guardar\" si querés que los datos queden fijos y los campos dejen de ser editables.",
                  "Anotaciones: elegí una herramienta (Texto, Resaltar, ✓ o ✗) y hacé clic en la página. Con Texto, escribí y presioná Enter; con Resaltar, arrastrá sobre la zona.",
                  "Elegí el tamaño y el color en el panel. Con \"Mover\" podés seleccionar una anotación, arrastrarla o cambiarle el color; Supr la quita y Ctrl + Z deshace.",
                  "Presioná \"Guardar PDF\": se crea \"documento_completado.pdf\" junto al original."],
        "tips": ["El texto que escribís queda como texto real del PDF: se puede buscar y copiar. Se usa la fuente Helvetica; los caracteres fuera del español se reemplazan por \"?\".",
                 "Las anotaciones se aplican al guardar y quedan como contenido fijo de la página.",
                 "Aplanar quita los campos editables, pero no oculta nada: quien tenga el PDF original sigue viendo lo que había.",
                 "Los cálculos automáticos de algunos formularios (JavaScript) no se ejecutan: completá esos valores a mano."],
        "shortcuts": [("Supr", "Quitar la anotación seleccionada"), ("Ctrl + Z", "Deshacer la última anotación"),
                      ("Doble clic", "Editar un texto ya colocado (herramienta Mover)"), ("Enter", "Confirmar el texto (Mayús + Enter: nueva línea)")],
        "scene": _scene_forms,
    },
    "compress": {
        "lead": "Reduce el peso bajando la resolución y recomprimiendo las imágenes.",
        "steps": ["Cargá uno o varios PDF.",
                  "Elegí el nivel: Baja (alta calidad), Media (recomendada) o Máxima (menor peso).",
                  "Presioná \"Comprimir\" y elegí la carpeta de destino.",
                  "Mirá el ahorro de cada archivo, por ejemplo 14,2 MB → 2,8 MB (−80 %)."],
        "tips": ["Los PDF sin imágenes grandes casi no bajan de peso; si no mejora, se conserva el original.",
                 "Nunca queda más pesado que el original."],
        "shortcuts": [KEYS_MULTI],
        "scene": _scene_compress,
    },
    "security": {
        "lead": "Cifra un PDF con contraseña (AES-256) o genera una copia sin contraseña.",
        "steps": ["Cargá un PDF.",
                  "Proteger: escribí la contraseña y confirmala (con el ojo la ves).",
                  "Quitar contraseña: ingresá la clave actual; se verifica antes de guardar.",
                  "Presioná el botón principal: se crea \"documento_protegido.pdf\" o \"documento_desbloqueado.pdf\"."],
        "tips": ["Guardá la contraseña: si se pierde, el archivo no se puede recuperar.",
                 "Un PDF cifrado no se puede enviar a otras herramientas hasta desbloquearlo."],
        "shortcuts": [NO_KEYS],
        "scene": _scene_security,
    },
    "sanitize": {
        "lead": "Muestra la información oculta de un PDF y la elimina antes de compartirlo.",
        "steps": ["Cargá un PDF: verás autor, creador, fechas, XMP, anotaciones, formularios y adjuntos.",
                  "Elegí qué limpiar: metadatos, aplanar formularios y anotaciones, y/o la estructura interna.",
                  "Presioná \"Limpiar y guardar\"."],
        "tips": ["Aplanar convierte los campos en contenido fijo: ya no se pueden editar.",
                 "Para ocultar contenido visible usá Censurar."],
        "shortcuts": [NO_KEYS],
        "scene": _scene_sanitize,
    },
    "repair": {
        "lead": "Reabre un PDF dañado, cortado o con la estructura rota y lo guarda sano en un archivo nuevo. Todo en tu equipo.",
        "steps": ["Soltá el PDF que no abre o que da errores.",
                  "Presioná \"Reparar y guardar\": se reconstruye la estructura interna, se prueba cada página y se reescribe todo en un archivo nuevo.",
                  "Si el archivo estaba cortado, se rearma con las páginas que quedaban. Las páginas ilegibles se omiten y se te dice cuáles.",
                  "Mirá el resultado: páginas encontradas y recuperadas, omitidas, con avisos y el tamaño antes y después."],
        "tips": ["El archivo original no se toca: el resultado se guarda aparte como \"documento_reparado.pdf\".",
                 "\"Con avisos\" son páginas que se pudieron dibujar pero tenían datos dañados: revisalas, pueden estar incompletas.",
                 "Si no se puede leer ninguna página, no se crea ningún archivo y se explica el motivo.",
                 "Un PDF con contraseña hay que desbloquearlo primero, en Proteger.",
                 "Está disponible también como paso \"Reparar PDF\" dentro de Recetas (Pipelines)."],
        "shortcuts": [NO_KEYS],
        "scene": _scene_repair,
    },
    "compare": {
        "lead": "Compara dos versiones de un PDF, de forma visual o de texto.",
        "steps": ["Cargá el Documento A (original) y el B (modificado).",
                  "Diff visual: los píxeles distintos se marcan en magenta, con el % de similitud de la página.",
                  "Diff de texto: lo eliminado sale tachado en rojo y lo agregado en verde.",
                  "Usá \"Siguiente diferencia\" para saltar a la próxima página con cambios.",
                  "Opcional: exportá un reporte en PDF con las páginas modificadas."],
        "tips": ["Elegí \"Superpuesto\" o \"Lado a lado\" según prefieras.",
                 "Las páginas se comparan por posición; si una falta en un documento se indica."],
        "shortcuts": [NO_KEYS],
        "scene": _scene_compare,
    },
    "study": {
        "lead": "Imprimí varias páginas por hoja, leé de noche con fondo oscuro o limpiá fotos de documentos.",
        "steps": ["Elegí el modo arriba: Varias páginas por hoja, Lectura nocturna o Fotocopia limpia.",
                  "Varias por hoja: cargá un PDF y elegí 2 por hoja (A4 apaisado) o 4 por hoja (grilla de 2 × 2), con borde fino si querés.",
                  "Lectura nocturna: fondo gris oscuro y texto claro; las fotos e imágenes conservan sus colores.",
                  "Fotocopia limpia: sumá fotos o PDFs escaneados, elegí grises o blanco y negro, y ajustá contraste y brillo.",
                  "Presioná el botón principal: el resultado se guarda al lado del original, sin pisar nada."],
        "tips": ["En lectura nocturna el texto sigue siendo buscable, pero el archivo puede pesar más que el original.",
                 "Blanco y negro puro da el PDF más liviano, ideal para trámites y formularios.",
                 "\"Limpiar el fondo y las sombras\" corrige fotos tomadas con el celular bajo luz despareja."],
        "shortcuts": [KEYS_DEL, KEYS_MULTI],
        "scene": _scene_study,
    },
    "sign": {
        "lead": "Dibujá o cargá tu firma y estampala en la posición exacta.",
        "steps": ["Cargá un PDF y elegí una página.",
                  "Dibujá tu firma en el recuadro (negro o azul tinta) o subí una imagen; tocá \"Usar firma\".",
                  "Arrastrala sobre la página y escalala con el cuadrito de la esquina.",
                  "Elegí si va en la página actual, en todas o en un rango, y presioná \"Firmar y guardar\"."],
        "tips": ["\"Guardar firma\" la deja como predeterminada para reutilizarla.",
                 "Con \"Quitar fondo blanco\", una foto de tu firma queda transparente.",
                 "Es una firma visual, no una firma digital con certificado."],
        "shortcuts": [NO_KEYS],
        "scene": _scene_sign,
    },
    "stamp": {
        "lead": "Numerá las páginas y/o agregá una marca de agua de texto, con vista previa.",
        "steps": ["Cargá un PDF.",
                  "Numeración: elegí el formato ({n} y {total}), la posición en la grilla de 9 puntos, desde qué página y el estilo.",
                  "Marca de agua: escribí el texto, la rotación, el color y la opacidad.",
                  "Mirá la vista previa y presioná \"Estampar y guardar\"."],
        "tips": ["Podés usar solo la numeración, solo la marca de agua, o las dos.",
                 "\"Primer número\" permite que la portada no cuente."],
        "shortcuts": [NO_KEYS],
        "scene": _scene_stamp,
    },
    "imgpdf": {
        "lead": "Convertí imágenes en un PDF, o exportá las páginas de un PDF como imágenes.",
        "steps": ["Imágenes → PDF: arrastrá JPG, PNG, WEBP o BMP y reordenalas.",
                  "Elegí el tamaño de página (ajustado a cada imagen o A4) y los márgenes; presioná \"Crear PDF\".",
                  "PDF → Imágenes: cargá un PDF, elegí páginas, formato, resolución y calidad.",
                  "Las imágenes se guardan en una carpeta nueva junto al PDF."],
        "tips": ["La orientación EXIF de las fotos se respeta sola.",
                 "300 DPI es calidad de impresión; 72 DPI alcanza para pantalla."],
        "shortcuts": [KEYS_DEL, KEYS_MULTI],
        "scene": _scene_imgpdf,
    },
    "ocr": {
        "lead": "Reconocé el texto de escaneos y fotos de libros, apuntes o diapositivas impresas, para buscarlo y copiarlo. Todo en tu equipo, sin conexión.",
        "steps": ["Soltá un PDF escaneado, o varias imágenes (JPG, PNG, WEBP, BMP); las imágenes se pueden reordenar arrastrándolas.",
                  "Elegí el resultado: \"PDF con texto buscable\" (se ve igual, pero podés seleccionar y buscar con Ctrl + F) o \"Texto editable\" (.md o .txt).",
                  "Dejá activadas las mejoras si las fotos salieron torcidas o con sombras: \"Enderezar\" corrige hasta ±15° y \"Mejorar contraste\" limpia el fondo.",
                  "Si cargaste un PDF, podés limitar las páginas (por ejemplo 1-15, 20).",
                  "Presioná el botón principal y seguí el avance página por página; \"Cancelar\" detiene el proceso sin dejar archivos a medias.",
                  "Con texto editable, revisá la vista previa y usá \"Copiar texto\" o \"Abrir en Markdown → PDF\" para maquetarlo."],
        "tips": ["Está optimizado para texto impreso (libros, fotocopias, diapositivas). La letra manuscrita casi no se reconoce.",
                 "Revisá siempre el resultado: el OCR puede confundir letras en escaneos borrosos o de baja resolución.",
                 "La primera vez tarda unos segundos en cargar el motor; después va más rápido.",
                 "Está disponible también como paso \"OCR: PDF con texto buscable\" dentro de Recetas (Pipelines)."],
        "shortcuts": [KEYS_DEL, KEYS_MULTI],
        "scene": _scene_ocr,
    },
    "extract": {
        "lead": "Sacá el texto (plano o Markdown) y las imágenes incrustadas de un PDF.",
        "steps": ["Cargá un PDF.",
                  "Texto: elegí .txt o Markdown; revisá la vista previa y usá \"Copiar texto\" o \"Guardar archivo\".",
                  "Imágenes: elegí omitir duplicados y un tamaño mínimo; presioná \"Extraer imágenes\".",
                  "Las imágenes se guardan en su formato original en una carpeta nueva."],
        "tips": ["Si el PDF es un escaneo no tiene capa de texto y se avisa: usá \"OCR PDF\" para reconocerlo.",
                 "Los encabezados de Markdown se detectan por el tamaño de la letra."],
        "shortcuts": [NO_KEYS],
        "scene": _scene_extract,
    },
    "office": {
        "lead": "Pasá Word, Excel y PowerPoint a PDF, un PDF a Word, o sus tablas a Excel.",
        "steps": ["Office → PDF: agregá archivos .docx, .xlsx o .pptx; usa Microsoft Office o LibreOffice si están instalados.",
                  "PDF → Word: cargá un PDF, elegí las páginas y convertí a un .docx editable.",
                  "PDF → Excel: se cuentan las tablas detectadas; elegí una hoja por tabla o tablas por página.",
                  "Si una tabla no se detecta, activá \"Seleccionar área manualmente\" y dibujá un rectángulo sobre ella.",
                  "Opcional: incluí los gráficos e imágenes en la hoja \"Gráficos e imágenes\"."],
        "tips": ["Si no hay Office ni LibreOffice, la vista lo avisa sin fallar.",
                 "PDF → Word y PDF → Excel son conversiones aproximadas: revisá el resultado."],
        "shortcuts": [KEYS_DEL],
        "scene": _scene_office,
    },
    "md_pdf": {
        "lead": "Convertí texto o archivos Markdown en un PDF con diseño editorial: elegí una plantilla, ajustá el estilo y mirá la vista previa real antes de exportar.",
        "steps": ["Cargá uno o varios archivos .md o .txt, o pegá y editá tu texto en el editor. \"Cargar ejemplo\" te deja probar al instante.",
                  "Elegí una plantilla arriba: Académico / Apuntes, Informe Ejecutivo, Minimalista Moderno o Técnico / Código.",
                  "En la pestaña \"Estilo\" ajustá tipografía, colores, estilo de títulos, tamaño de página, márgenes, encabezado, pie y numeración; la vista previa se actualiza sola.",
                  "Recorré las páginas con \"‹ Anterior\" y \"Siguiente ›\": es el PDF tal como se va a exportar.",
                  "Guardá tu estilo con \"Guardar como plantilla nueva\", cloná uno existente con \"Copiar estilo de…\" o compartilo con \"Exportar / Importar\" (.json).",
                  "Presioná \"Exportar PDF\". Si cargaste varios archivos, se crea un PDF por cada uno con la misma plantilla."],
        "tips": ["Tus plantillas se guardan en %APPDATA%\\HexGrid\\templates y aparecen con ★ en el selector.",
                 "Las imágenes con ruta relativa (![](foto.png)) se buscan junto al archivo .md.",
                 "El PDF es vectorial: el texto se puede seleccionar y buscar, y las tablas y listas se parten solas entre páginas.",
                 "Las líneas muy largas de los bloques de código se cortan para que no se salgan de la caja."],
        "shortcuts": [("Ctrl + Z / Ctrl + Y", "Deshacer y rehacer en el editor de texto"), ("Ctrl + A", "Seleccionar todo el texto")],
        "sections": [
            ("Plantillas de estilo (.json)", [
                "Una plantilla es un archivo .json con todo el aspecto del PDF. Los cuatro estilos de fábrica no se pueden borrar ni pisar; "
                "tus plantillas se guardan en %APPDATA%\\HexGrid\\templates y aparecen con ★ en el selector.",
                "Campos que contiene: font (sans, serif o mono), base_pt (tamaño base, 9 a 13), line_height (interlineado, 1,2 a 1,8), "
                "compact (espaciado ajustado para apuntes), margin_mm y margin_h_mm (márgenes arriba/abajo e izquierda/derecha), "
                "accent y text_color (colores hex como #1E3A8A), heading_style (underline = línea inferior, sidebar = barra lateral, simple), "
                "page_size (A4 o Carta), header_text y footer_text (encabezado y pie), page_numbers "
                "(\"Página X de Y\"), header_rule (línea divisoria), code_box (cajas de código) y table_zebra (tablas con filas alternadas).",
                "Para compartir una plantilla usá Exportar / Importar → \"Exportar plantilla actual\" y mandá el .json; quien lo reciba elige "
                "\"Importar plantilla\" y queda guardada en su selector. Si el nombre ya existe, podés reemplazarla o guardarla con otro nombre.",
                "Los valores fuera de rango se corrigen solos al importar, y un archivo que no sea una plantilla se rechaza con un aviso.",
            ]),
            ("Apuntes de Obsidian", [
                "Se ignora el bloque frontmatter (--- ... ---) del principio; sus tags aparecen como etiquetas discretas arriba. "
                "Las líneas iniciales con #tags (sin espacio después del #) también se muestran como etiquetas y no como título.",
                "Los [[wikilinks]] se imprimen como texto limpio: [[Texto]] → Texto y [[Archivo|Alias]] → Alias. "
                "Las fórmulas LaTeX se dibujan como matemática de verdad, sin internet: $...$ en línea y $$...$$ en bloque centrado. "
                "Entienden fracciones (\\frac), raíces (\\sqrt), subíndices y superíndices, sumatorias e integrales con límites, "
                "letras griegas, matrices, sistemas (cases) y ecuaciones alineadas (aligned). En química, \\ce{CaCO3(s) <=> CaO(s) + CO2(g)}, "
                "\\ce{Fe^{3+}} y \\ce{CuSO4.5H2O}. Son vectores (no se pixelan) y el LaTeX queda como texto invisible: se puede buscar con Ctrl + F "
                "y copiar. Un signo $ suelto (como en un precio: $5 y $10) no se toca, y una fórmula que no se entienda se imprime como texto simple.",
                "El preset Académico / Apuntes usa márgenes de 14 × 15 mm, interlineado compacto, tablas a ancho completo y avisos "
                "ajustados para que entre mucha información por página.",
            ]),
            ("Avisos (callouts) y diagramas", [
                "Avisos estilo Obsidian: empezá una cita con > [!tip], > [!note], > [!abstract], > [!important], > [!warning] o > [!danger] "
                "(opcionalmente seguido de un título) y se dibuja como una caja con borde grueso de color y título en negrita.",
                "Diagramas: un bloque ```mermaid con graph TD / graph LR / flowchart o mindmap se dibuja como imagen nítida con los colores de la plantilla. "
                "Soporta nodos [rectángulo], (redondeado), {decisión} y ((círculo)), flechas --> con etiqueta |texto| y jerarquías por sangría en los mapas mentales. "
                "Otros tipos de diagrama se muestran como código.",
            ]),
        ],
        "scene": _scene_md_pdf,
    },
    "pipelines": {
        "lead": "Armá una receta con varios pasos y ejecutala de un clic: cada archivo recorre los pasos solo, sin ir herramienta por herramienta.",
        "steps": ["Elegí una receta del selector (vienen tres de ejemplo: Entrega facultad, Pack trámites < 2 MB y Apuntes limpios) o creá una con \"Nueva\".",
                  "Agregá pasos con \"Agregar paso ▾\" y ordenalos con ↑ ↓ o arrastrándolos. Tocá un paso para ajustar sus parámetros.",
                  "Ponele nombre a la receta y elegí el sufijo del archivo final (por ejemplo _entrega). Todo se guarda solo.",
                  "Soltá uno o varios archivos en la zona de carga y presioná \"Ejecutar receta\".",
                  "Seguí el avance paso a paso. Al terminar queda solo el resultado final junto al original; los archivos intermedios se borran solos."],
        "tips": ["\"Unir\" junta todos los archivos en uno; los demás pasos se aplican a cada archivo por separado.",
                 "\"Convertir Markdown → PDF\" tiene que ser el primer paso y permite cargar archivos .md o .txt.",
                 "\"Proteger con contraseña\" va siempre al final: la clave se pide al ejecutar y nunca se guarda.",
                 "Si un archivo falla, los demás se procesan igual y el error se informa al final.",
                 "\"OCR: PDF con texto buscable\" reconoce escaneos y fotos; es lento, así que conviene ponerlo al principio (antes de comprimir o numerar).",
                 "Las recetas se guardan en %APPDATA%\\HexGrid\\recipes.json."],
        "shortcuts": [("Arrastrar", "Reordenar pasos o archivos (el orden de los archivos importa al unir)"), KEYS_MULTI],
        "scene": _scene_pipelines,
    },
}


# Página «Licencia, Términos y Privacidad» (sin diagrama), al final del índice del manual
LEGAL = {
    "title": "Licencia, Términos y Privacidad",
    "lead": "Información legal de HexGrid v1.0: quién lo hizo, cómo se puede usar y qué pasa con tus documentos.",
    "sections": [
        ("Autoría y licencia de uso", [
            "HexGrid v1.0 — © 2026 Eitan Bardella. Todos los derechos reservados.",
            "Se autoriza su uso personal y gratuito. Queda prohibida su venta, sublicencia, monetización o redistribución "
            "comercial sin autorización expresa del autor.",
        ]),
        ("Términos de uso y descargo de responsabilidad", [
            "HexGrid se entrega \"tal cual\" (\"AS IS\"), sin garantías explícitas ni implícitas de ningún tipo, incluidas las de "
            "comerciabilidad, idoneidad para un fin particular y ausencia de errores.",
            "Es responsabilidad exclusiva de quien lo usa verificar los resultados y conservar copias de respaldo de sus documentos "
            "originales antes de aplicar operaciones irreversibles, como la censura permanente o la sanitización. El autor no responde "
            "por pérdidas de datos ni por daños derivados del uso del programa.",
        ]),
        ("Política de privacidad", [
            "HexGrid opera 100 % de forma local en tu equipo. No recopila telemetría, no envía documentos ni metadatos a servidores "
            "externos y no necesita conexión a internet.",
            "Lo único que guarda son tus preferencias locales (tema, tamaño del texto, plantillas de estilo y recetas) en "
            "%APPDATA%\\HexGrid\\. Podés borrar esa carpeta cuando quieras.",
        ]),
        ("Componentes de terceros", [
            "HexGrid se apoya en bibliotecas de código abierto, que conservan sus propias licencias y a cuyos autores y comunidades "
            "se agradece: PySide6 (Qt for Python), PyMuPDF, Pillow, openpyxl, pdf2docx y Python-Markdown.",
        ]),
    ],
}
