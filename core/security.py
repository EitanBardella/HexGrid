"""Protección con contraseña (AES-256) y desbloqueo."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .pdf_engine import PdfError


@dataclass(frozen=True)
class SecurityInfo:
    path: str
    name: str
    size_bytes: int
    pages: int  # 0 si no se puede saber sin la contraseña
    needs_password: bool  # hay que ingresar una clave para abrirlo
    encrypted: bool  # tiene cifrado (aunque abra sin clave)


def inspect(path: str | Path) -> SecurityInfo:
    p = Path(path)
    try:
        doc = pymupdf.open(str(p))
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"No se pudo abrir «{p.name}»: {exc}") from exc
    with doc:
        needs = bool(doc.needs_pass)
        return SecurityInfo(str(p), p.name, p.stat().st_size, 0 if needs else doc.page_count, needs,
                            bool(doc.is_encrypted))


def protect_pdf(src: str | Path, dst: str | Path, password: str, owner_password: str | None = None) -> None:
    """Cifra `src` con AES-256. Quien abra el archivo necesitará `password`."""
    if not password:
        raise ValueError("La contraseña no puede estar vacía.")
    info = inspect(src)
    if info.encrypted:
        raise PdfError(f"«{info.name}» ya tiene contraseña. Desbloquealo primero.")
    with pymupdf.open(str(src)) as doc:
        doc.save(
            str(dst),
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw=password,
            owner_pw=owner_password or password,
            permissions=pymupdf.PDF_PERM_ACCESSIBILITY | pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_COPY,
            garbage=3,
            deflate=True,
        )


def unlock_pdf(src: str | Path, dst: str | Path, password: str) -> int:
    """Guarda una copia sin contraseña. Verifica la clave antes de escribir nada."""
    name = Path(src).name
    try:
        doc = pymupdf.open(str(src))
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"No se pudo abrir «{name}»: {exc}") from exc
    with doc:
        if not doc.is_encrypted:
            raise PdfError(f"«{name}» no tiene contraseña.")
        if doc.needs_pass and not doc.authenticate(password):
            raise PdfError("Contraseña incorrecta.")
        if doc.page_count == 0:
            raise PdfError("No se pudo leer el contenido con esa contraseña.")
        doc.save(str(dst), encryption=pymupdf.PDF_ENCRYPT_NONE, garbage=3, deflate=True)
        return doc.page_count
