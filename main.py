"""HexGrid — punto de entrada."""
from __future__ import annotations

import os
import sys
import tempfile
import traceback

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from core import __version__, logs, themes
from core.paths import resource_path
from ui.error_reporter import ErrorReporter
from ui.main_window import MainWindow
from ui.theme import ThemeManager


def load_stylesheet(app: QApplication, name: str | None = None) -> ThemeManager:
    """Aplica un tema (el guardado por defecto) sin persistirlo y devuelve el gestor."""
    manager = ThemeManager(app)
    manager.apply(name or themes.load_config()["theme"], persist=False)
    return manager


def _smoke_out_path() -> str | None:
    for arg in sys.argv:
        if arg.startswith("--smoke-out="):
            return arg.split("=", 1)[1]
    return os.environ.get("HEXGRID_SMOKE_OUT")


def emit(message: str) -> None:
    """Escribe en la consola y, si se pidió con --smoke-out=ARCHIVO, también en ese archivo (el .exe no abre consola)."""
    try:
        print(message, flush=True)
    except (OSError, ValueError, AttributeError):
        pass
    path = _smoke_out_path()
    if path:
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(message + "\n")
        except OSError:
            pass


def _attach_console() -> None:
    """En el .exe sin consola (--windowed), se engancha a la consola desde la que se lo lanzó para que el smoke-test imprima."""
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        try:
            import ctypes

            if ctypes.windll.kernel32.AttachConsole(-1):
                sys.stdout = open("CONOUT$", "w", encoding="utf-8")  # noqa: SIM115
                sys.stderr = sys.stdout
        except Exception:  # noqa: BLE001
            pass


def run_smoke_checks(window: MainWindow, app: QApplication) -> int:
    """Abre cada herramienta y su ficha del manual, las pinta y verifica que no haya errores. Devuelve el código de salida."""
    from ui.tools import TOOLS

    errors: list[str] = []
    previous_hook = sys.excepthook
    sys.excepthook = lambda et, ev, tb: errors.append("".join(traceback.format_exception(et, ev, tb)))
    def one_pass(mode: str) -> None:
        for key, label, _icon in TOOLS:
            try:
                window.show_tool(key)
                app.processEvents()
                window.view_by_key[key].grab()  # fuerza el pintado de la vista
                window.show_manual(key)
                app.processEvents()
                window.manual.grab()  # y el de su ficha con el diagrama
            except Exception:  # noqa: BLE001
                errors.append(f"[{label} · {mode}] " + traceback.format_exc())
        try:  # selector de color temático y loaders animados
            from ui.widgets.themed_color_dialog import ThemedColorDialog
            from ui.widgets.themed_loader import ThemedLoaderWidget
            dlg = ThemedColorDialog("#2563EB", window)
            dlg.grab()
            dlg._from_hex("#FF2A85")  # noqa: SLF001
            assert dlg.selected_color().name().upper() == "#FF2A85", "el selector no tomó el HEX"
            dlg.deleteLater()
            ld = ThemedLoaderWidget("Procesando…", window)
            ld.resize(420, 300)
            ld.grab()
            ld.deleteLater()
        except Exception:  # noqa: BLE001
            errors.append(f"[Selector de color/loader · {mode}] " + traceback.format_exc())
        try:
            window.show_manual()
            window.manual.grab()
            window.show_manual("_legal")  # sección «Licencia, Términos y Privacidad»
            app.processEvents()
            window.manual.grab()
        except Exception:  # noqa: BLE001
            errors.append(f"[Introducción/Licencia · {mode}] " + traceback.format_exc())

    try:
        one_pass("texto normal")
        window.big_check.setChecked(True)  # «Texto extra grande»: mismas pantallas con la letra más grande
        for _ in range(4):
            app.processEvents()
        one_pass("texto extra grande")
        window.big_check.setChecked(False)
        window.show_tool(TOOLS[0][0])
    finally:
        sys.excepthook = previous_hook
    if errors:
        emit(f"FALLÓ la verificación ({len(errors)} error/es):")
        for e in errors:
            emit(e)
        return 1
    emit(f"{len(TOOLS)} herramientas y {len(TOOLS)} fichas del manual (más la sección legal) abren sin errores, en texto normal y en texto extra grande.")
    return 0


_APP: QApplication | None = None


def shortcut_self_test(folder: str) -> int:
    """--shortcut-test=CARPETA: crea HexGrid.lnk en esa carpeta (sin abrir la ventana) y lo lee de vuelta.

    Sirve para comprobar, dentro del .exe empaquetado, que pywin32/WScript.Shell funcionan.
    """
    _attach_console()
    from core import shortcut

    try:
        path = shortcut.create_desktop_shortcut(folder)
        link = shortcut._shell().CreateShortCut(str(path))  # noqa: SLF001
        emit(f"OK {path.name} | destino: {link.TargetPath} | args: {link.Arguments!r} | carpeta: {link.WorkingDirectory} | icono: {link.IconLocation}")
        return 0
    except shortcut.ShortcutError as exc:
        emit(f"ERROR {exc}")
        return 1


def ocr_self_test(folder: str) -> int:
    """--ocr-test=CARPETA: genera una página escaneada sintética, le hace OCR y comprueba que el PDF resultante se pueda buscar.

    Sirve para verificar, dentro del .exe empaquetado, que el motor (modelos ONNX, OpenCV, PyMuPDF) funciona sin sistema extra.
    """
    _attach_console()
    import io

    import pymupdf
    from PIL import Image, ImageDraw, ImageFont

    from core import ocr

    try:
        os.makedirs(folder, exist_ok=True)
        font = ImageFont.load_default(size=36)
        words = ["historia", "universo", "telescopio", "galaxias"]
        img = Image.new("RGB", (1240, 700), "white")
        draw = ImageDraw.Draw(img)
        draw.text((100, 120), "Capítulo uno: historia del universo", fill="black", font=font)
        draw.text((100, 240), "El telescopio observa las galaxias", fill="black", font=font)
        img = img.rotate(4, expand=False, fillcolor="white", resample=Image.BICUBIC)  # levemente torcida
        buf = io.BytesIO()
        img.save(buf, "JPEG")
        src, out = os.path.join(folder, "ocr_test.pdf"), os.path.join(folder, "ocr_test_out.pdf")
        doc = pymupdf.open()
        page = doc.new_page(width=595, height=337)
        page.insert_image(page.rect, stream=buf.getvalue())
        doc.save(src)
        doc.close()
        ocr.build_searchable_pdf(src, out)
        with pymupdf.open(out) as res:
            hits = {w: len(res[0].search_for(w)) for w in words}
        emit(f"OCR {'OK' if all(hits.values()) else 'FALLÓ'} | búsquedas en el PDF resultante: {hits}")
        return 0 if all(hits.values()) else 1
    except Exception as exc:  # noqa: BLE001
        emit(f"ERROR {type(exc).__name__}: {exc}")
        return 1


def math_self_test(folder: str) -> int:
    """--math-test=CARPETA: convierte un Markdown con fórmulas LaTeX y comprueba que salgan vectoriales y buscables.

    Sirve para verificar, dentro del .exe empaquetado, que ziamath, su fuente matemática y el dibujo del SVG funcionan.
    """
    _attach_console()
    import pymupdf

    from core import md_math, md_pdf

    sample = (
        "# Fórmulas\n\nEn línea $\\frac{a}{b}$, raíz $\\sqrt{x^2+1}$ y precio $5 o $10.\n\n"
        "$$\\sum_{i=1}^{n} i = \\frac{n(n+1)}{2}$$\n\n"
        "Química: $\\ce{CaCO3(s) <=> CaO(s) + CO2(g)}$, $\\ce{Fe^{3+}}$, $\\ce{CuSO4.5H2O}$.\n\n"
        "$$\\begin{pmatrix} a & b \\\\ c & d \\end{pmatrix}$$\n"
    )
    try:
        os.makedirs(folder, exist_ok=True)
        out = os.path.join(folder, "math_test.pdf")
        data = md_pdf.render_pdf_bytes(sample, md_pdf.get_style(next(iter(md_pdf.all_styles()))))
        with open(out, "wb") as fh:
            fh.write(data)
        with pymupdf.open(out) as doc:
            text = "".join(p.get_text() for p in doc)
            drawings = sum(len(p.get_drawings()) for p in doc)
        checks = {
            "vectores": drawings > 50,
            "LaTeX buscable": all(k in text for k in ("\\frac{a}{b}", "\\sum_{i=1}", "\\ce{CaCO3(s)", "\\begin{pmatrix}")),
            "precios intactos": "$5 o $10" in text,
            "ziamath cargado": md_math._zm is not None,  # noqa: SLF001
        }
        ok = all(checks.values())
        emit(f"MATEMÁTICA {'OK' if ok else 'FALLÓ'} | {checks} | dibujos vectoriales: {drawings}")
        return 0 if ok else 1
    except Exception as exc:  # noqa: BLE001
        emit(f"ERROR {type(exc).__name__}: {exc}")
        return 1


def repair_self_test(folder: str) -> int:
    """--repair-test=CARPETA: daña un PDF de varias formas (xref roto, cortado, basura previa) y comprueba que se repare.

    Sirve para verificar, dentro del .exe empaquetado, que la reparación funciona sin Python instalado.
    """
    _attach_console()
    import re

    import pymupdf

    from core import repair

    try:
        os.makedirs(folder, exist_ok=True)
        doc = pymupdf.open()
        for i in range(8):
            doc.new_page().insert_text((72, 100), f"Pagina numero {i + 1} de prueba", fontsize=14)
        good = doc.tobytes()
        doc.close()
        cases = {
            "xref roto": re.sub(rb"startxref\r?\n\d+", b"startxref\n99999999", good),
            "basura previa": b"BASURA\n" * 40 + good,
            "cortado": good[: int(len(good) * 0.7)],
        }
        results: dict[str, str] = {}
        ok = True
        for name, data in cases.items():
            src, dst = os.path.join(folder, "dañado.pdf"), os.path.join(folder, "reparado.pdf")
            with open(src, "wb") as fh:
                fh.write(data)
            report = repair.repair_pdf(src, dst)
            with pymupdf.open(dst) as fixed:
                text = "".join(p.get_text() for p in fixed)
                pages = fixed.page_count
            good_case = pages == report.recovered and report.recovered >= 5 and "Pagina numero 1 " in text
            ok &= good_case
            results[name] = f"{report.recovered}/{report.total} páginas"
        emit(f"REPARACIÓN {'OK' if ok else 'FALLÓ'} | {results}")
        return 0 if ok else 1
    except Exception as exc:  # noqa: BLE001
        emit(f"ERROR {type(exc).__name__}: {exc}")
        return 1


def forms_self_test(folder: str) -> int:
    """--forms-test=CARPETA: rellena un formulario, lo aplana y agrega texto, resaltado y marcas; comprueba el resultado.

    Sirve para verificar, dentro del .exe empaquetado, que los campos, el aplanado y las anotaciones funcionan.
    """
    _attach_console()
    import pymupdf

    from core import forms

    try:
        os.makedirs(folder, exist_ok=True)
        doc = pymupdf.open()
        page = doc.new_page()
        for name, kind, rect, extra in (
            ("nombre", pymupdf.PDF_WIDGET_TYPE_TEXT, (72, 100, 300, 120), {}),
            ("acepta", pymupdf.PDF_WIDGET_TYPE_CHECKBOX, (72, 140, 90, 158), {}),
            ("pais", pymupdf.PDF_WIDGET_TYPE_COMBOBOX, (72, 180, 250, 200), {"choice_values": ["Argentina", "Chile"]}),
        ):
            w = pymupdf.Widget()
            w.field_name, w.field_type, w.rect, w.text_fontsize = name, kind, pymupdf.Rect(*rect), 11
            for k, v in extra.items():
                setattr(w, k, v)
            page.add_widget(w)
        src = os.path.join(folder, "forms_test.pdf")
        doc.save(src)
        doc.close()
        fields = forms.list_fields(src)
        keys = {f.name: f.key for f in fields}
        values = {keys["nombre"]: "María Núñez", keys["acepta"]: True, keys["pais"]: "Chile"}
        annots = [
            forms.Annot("text", 0, 0.12, 0.30, text="Texto libre", size=14, color="#1D4ED8"),
            forms.Annot("highlight", 0, 0.10, 0.36, 0.5, 0.03, color="#FFEB3B"),
            forms.Annot("check", 0, 0.12, 0.45, 0.05, 0.035, size=20, color="#C62828"),
            forms.Annot("cross", 0, 0.30, 0.45, 0.05, 0.035, size=20, color="#C62828"),
        ]
        out_flat, out_edit = os.path.join(folder, "forms_flat.pdf"), os.path.join(folder, "forms_edit.pdf")
        report = forms.apply_changes(src, out_flat, values, annots, True)
        forms.apply_changes(src, out_edit, values, annots, False)
        with pymupdf.open(out_flat) as flat, pymupdf.open(out_edit) as edit:
            text = flat[0].get_text()
            checks = {
                "3 campos detectados": len(fields) == 3,
                "aplanado (sin campos)": not list(flat[0].widgets() or []),
                "datos visibles": "María Núñez" in text and "Chile" in text,
                "texto libre buscable": bool(flat[0].search_for("Texto libre")),
                "marcas y resaltado": len(flat[0].get_drawings()) >= 3 and report.marks == 2 and report.highlights == 1,
                "sin aplanar: editable": len(list(edit[0].widgets() or [])) == 3,
            }
        ok = all(checks.values())
        emit(f"FORMULARIOS {'OK' if ok else 'FALLÓ'} | {checks}")
        return 0 if ok else 1
    except Exception as exc:  # noqa: BLE001
        emit(f"ERROR {type(exc).__name__}: {exc}")
        return 1


def main() -> int:
    for arg in sys.argv[1:]:
        if arg.startswith("--repair-test="):
            return repair_self_test(arg.split("=", 1)[1])
        if arg.startswith("--forms-test="):
            return forms_self_test(arg.split("=", 1)[1])
        if arg.startswith("--math-test="):
            return math_self_test(arg.split("=", 1)[1])
        if arg.startswith("--ocr-test="):
            return ocr_self_test(arg.split("=", 1)[1])
        if arg.startswith("--shortcut-test="):
            return shortcut_self_test(arg.split("=", 1)[1])
    smoke = "--smoke-test" in sys.argv
    if smoke:
        _attach_console()
    if smoke and not os.environ.get("PDFTOOLKIT_CONFIG_DIR"):  # la verificación no toca la configuración real
        smoke_dir = tempfile.mkdtemp(prefix="pdftoolkit_smoke_")
        os.environ["PDFTOOLKIT_CONFIG_DIR"] = smoke_dir
        import atexit
        import shutil
        atexit.register(shutil.rmtree, smoke_dir, True)  # la carpeta temporal de la verificación no queda huérfana
    global _APP
    app = _APP = QApplication(sys.argv)  # referencia global: QApplication se destruye al final del intérprete, no al salir de main()
    app.setApplicationName("HexGrid")
    # Registro de errores: el .exe no tiene consola, así que todo error no atrapado queda en %APPDATA%\HexGrid\logs
    # y se avisa con un diálogo (en la verificación automática sólo se registra).
    logs.setup(__version__)
    reporter = ErrorReporter(app)
    logs.install_excepthooks(None if smoke else reporter.report)
    icon_file = resource_path("assets/app_icon.ico")
    if icon_file.is_file():
        app.setWindowIcon(QIcon(str(icon_file)))
    app.setFont(QFont("Segoe UI", 10))  # fuente explícita (también la fija el QSS)
    app.setStyle("Fusion")  # base consistente sobre la que actúa el QSS

    manager = load_stylesheet(app)

    window = MainWindow(manager)
    window.show()

    code = {"value": 0}
    if smoke:  # abre cada herramienta y su ficha del manual y cierra (sin asistente ni escribir configuración)
        emit("Ventana iniciada correctamente.")

        def finish() -> None:
            code["value"] = run_smoke_checks(window, app)
            import gc

            gc.collect()  # suelta los pixmaps de las capturas antes de cerrar
            app.processEvents()
            app.quit()

        QTimer.singleShot(800, finish)
    else:
        QTimer.singleShot(0, window.maybe_show_welcome)  # primer inicio: asistente de bienvenida
    result = app.exec()
    # Cierre ordenado: la ventana y el gestor de temas se destruyen *antes* que QApplication. Si Python suelta las
    # variables en otro orden, Qt puede caer (violación de acceso) al salir, de forma intermitente.
    window.close()
    window.deleteLater()
    app.processEvents()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    del window, manager
    return code["value"] or result


if __name__ == "__main__":
    sys.exit(main())
