"""Registro de errores en `%APPDATA%\\HexGrid\\logs\\hexgrid.log` (sin dependencias de Qt).

El .exe se empaqueta sin consola: sin este archivo, un error inesperado no dejaría ningún rastro para diagnosticarlo.
`setup()` se llama una sola vez al arrancar; el resto del código usa `logging.getLogger("hexgrid")` o `get()`.
"""
from __future__ import annotations

import logging
import platform
import sys
import threading
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import themes

LOGGER_NAME = "hexgrid"
LOG_FILE = "hexgrid.log"
MAX_BYTES = 1_000_000  # ~1 MB por archivo, 3 respaldos: nunca ocupa más de ~4 MB
BACKUPS = 3

_configured = False
_log_path: Path | None = None


def get() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)


def log_dir() -> Path:
    return themes.config_dir() / "logs"


def log_path() -> Path | None:
    """Archivo de registro activo (None si no se pudo crear)."""
    return _log_path


def setup(version: str = "") -> Path | None:
    """Configura el archivo de registro rotativo. Devuelve su ruta, o None si la carpeta no es escribible."""
    global _configured, _log_path
    if _configured:
        return _log_path
    _configured = True
    logger = get()
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        folder = log_dir()
        folder.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(folder / LOG_FILE, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(threadName)s · %(message)s"))
        logger.addHandler(handler)
        _log_path = folder / LOG_FILE
    except OSError:
        logger.addHandler(logging.NullHandler())
        _log_path = None
    frozen = "exe" if getattr(sys, "frozen", False) else "código fuente"
    logger.info("Inicio de HexGrid %s (%s) · Python %s · %s", version, frozen, platform.python_version(), platform.platform())
    return _log_path


def install_excepthooks(on_error: Callable[[str], None] | None = None) -> None:
    """Registra toda excepción no atrapada (hilo principal y secundarios) y avisa con `on_error(resumen)`."""

    def report(exc_type, exc, tb, where: str) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        get().error("Error no controlado (%s)", where, exc_info=(exc_type, exc, tb))
        if on_error is not None:
            try:
                on_error(f"{exc_type.__name__}: {exc}")
            except Exception:  # noqa: BLE001 - el aviso nunca debe provocar otro error
                pass

    sys.excepthook = lambda et, ev, tb: report(et, ev, tb, "hilo principal")
    threading.excepthook = lambda args: report(args.exc_type, args.exc_value, args.exc_traceback,
                                               f"hilo {args.thread.name if args.thread else '?'}")
