"""Acceso directo de HexGrid en el Escritorio de Windows (con WScript.Shell).

Usa `SpecialFolders("Desktop")`, que devuelve el Escritorio *real* del usuario aunque esté redirigido a OneDrive.
"""
from __future__ import annotations

import sys
from pathlib import Path

from .paths import resource_path

SHORTCUT_NAME = "HexGrid.lnk"


class ShortcutError(Exception):
    """Mensaje legible para mostrar al usuario."""


def _shell():
    try:
        from win32com.client import Dispatch

        return Dispatch("WScript.Shell")
    except Exception as exc:  # noqa: BLE001 - pywin32 ausente o COM no disponible
        raise ShortcutError(f"No se pudo acceder al sistema de accesos directos de Windows: {exc}") from exc


def desktop_dir() -> Path:
    """Carpeta real del Escritorio del usuario (sigue a OneDrive si el Escritorio está sincronizado)."""
    folder = _shell().SpecialFolders("Desktop")
    if not folder:
        raise ShortcutError("Windows no informó la ubicación del Escritorio.")
    return Path(folder)


def _launch_spec() -> tuple[str, str, str, str]:
    """(destino, argumentos, carpeta de trabajo, ícono) del acceso directo."""
    if getattr(sys, "frozen", False):  # el .exe empaquetado: apunta a sí mismo y usa su ícono incrustado
        exe = Path(sys.executable)
        return str(exe), "", str(exe.parent), f"{exe},0"
    # En desarrollo: pythonw (sin consola) ejecutando main.py, con el ícono del proyecto
    py = Path(sys.executable)
    pyw = py.with_name("pythonw.exe")
    main = Path(__file__).resolve().parent.parent / "main.py"
    return str(pyw if pyw.is_file() else py), f'"{main}"', str(main.parent), str(resource_path("assets/app_icon.ico"))


def create_desktop_shortcut(folder: str | Path | None = None) -> Path:
    """Crea (o reemplaza) `HexGrid.lnk` en el Escritorio y devuelve su ruta. `folder` permite usar otra carpeta (pruebas)."""
    if sys.platform != "win32":
        raise ShortcutError("Los accesos directos de Escritorio sólo están disponibles en Windows.")
    shell = _shell()
    target_dir = Path(folder) if folder else desktop_dir()
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        path = target_dir / SHORTCUT_NAME
        target, args, workdir, icon = _launch_spec()
        link = shell.CreateShortCut(str(path))
        link.TargetPath = target
        link.Arguments = args
        link.WorkingDirectory = workdir
        link.IconLocation = icon
        link.Description = "HexGrid - Suite de Gestión PDF y Documentos"
        link.Save()
    except ShortcutError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ShortcutError(f"No se pudo crear el acceso directo: {exc}") from exc
    if not path.is_file():
        raise ShortcutError("Windows no creó el archivo del acceso directo.")
    return path
