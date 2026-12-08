"""Hilos de trabajo: la UI nunca ejecuta operaciones pesadas de PDF."""
from __future__ import annotations

import inspect
import time
import weakref
from collections.abc import Sequence

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from core import logs
from core.merge import merge_pdfs
from core.pdf_engine import PdfError, info_from_doc, load_info_and_thumbnail, open_pdf, render_page

THUMB_MAX = 320
CANCELLED_TEXT = "Proceso cancelado: no se guardó ningún resultado."

# Todos los hilos de trabajo creados (referencias débiles): al cerrar la ventana se sabe cuáles siguen corriendo.
_LIVE: "weakref.WeakSet[QThread]" = weakref.WeakSet()


def _track(worker: QThread) -> None:
    _LIVE.add(worker)


def running_workers() -> list[QThread]:
    """Hilos de trabajo que todavía están ejecutándose."""
    alive = []
    for w in list(_LIVE):
        try:
            if w.isRunning():
                alive.append(w)
        except RuntimeError:  # el objeto C++ ya se destruyó
            continue
    return alive


class TaskCancelled(Exception):
    """Se lanza desde el callback de progreso cuando se pidió interrumpir el hilo (p. ej. al cerrar la app)."""


class ThumbnailWorker(QThread):
    """Lee metadatos y renderiza la miniatura de la 1.ª página de cada archivo."""

    loaded = Signal(int, object, QImage)  # item_id, PdfInfo, miniatura
    failed = Signal(int, str)  # item_id, mensaje

    def __init__(self, jobs: Sequence[tuple[int, str]], parent=None) -> None:
        super().__init__(parent)
        _track(self)
        self._jobs = list(jobs)

    def run(self) -> None:
        for item_id, path in self._jobs:
            if self.isInterruptionRequested():
                return
            try:
                info, thumb = load_info_and_thumbnail(path, THUMB_MAX)
            except PdfError as exc:
                self.failed.emit(item_id, str(exc))
                continue
            except Exception as exc:  # noqa: BLE001
                logs.get().exception("Miniatura de «%s»", path)
                self.failed.emit(item_id, f"Error inesperado con «{path}»: {exc}")
                continue
            image = QImage(
                thumb.samples, thumb.width, thumb.height, thumb.stride, QImage.Format.Format_RGB888
            ).copy()  # copy(): el buffer de bytes no sobrevive al emit
            self.loaded.emit(item_id, info, image)


class PageThumbWorker(QThread):
    """Abre un PDF y renderiza progresivamente la miniatura de cada página."""

    opened = Signal(object)  # PdfInfo
    page_ready = Signal(int, QImage)  # índice base 0, miniatura
    failed = Signal(str)

    def __init__(self, path: str, max_size: int = 220, parent=None) -> None:
        super().__init__(parent)
        _track(self)
        self._path = path
        self._max_size = max_size

    def run(self) -> None:
        try:
            doc = open_pdf(self._path)
        except PdfError as exc:
            self.failed.emit(str(exc))
            return
        with doc:
            self.opened.emit(info_from_doc(doc, self._path))
            for i in range(doc.page_count):
                if self.isInterruptionRequested():
                    return
                t = render_page(doc, i, self._max_size)
                img = QImage(t.samples, t.width, t.height, t.stride, QImage.Format.Format_RGB888).copy()
                self.page_ready.emit(i, img)


class TaskWorker(QThread):
    """Ejecuta `fn(progress_cb)` fuera del hilo de la UI y devuelve su resultado."""

    progress = Signal(int, int)  # hechos, total (con límite de frecuencia: ver PROGRESS_INTERVAL)
    phase = Signal(str)  # cambio de fase, p. ej. «Guardando y optimizando PDF…»
    succeeded = Signal(object)
    failed = Signal(str)

    PROGRESS_INTERVAL = 0.12  # s: como mucho ~8 actualizaciones por segundo hacia la UI

    def __init__(self, fn, parent=None) -> None:
        super().__init__(parent)
        _track(self)
        self._fn = fn
        try:  # `fn(progress)` o `fn(progress, on_phase)`
            self._takes_phase = len(inspect.signature(fn).parameters) >= 2
        except (TypeError, ValueError):
            self._takes_phase = False
        self._last_emit = 0.0

    def _throttled_progress(self, done: int, total: int) -> None:
        """Sólo reenvía a la UI cada PROGRESS_INTERVAL; el primer y el último valor pasan siempre.

        También es el punto de cancelación: si se pidió interrumpir el hilo, corta la operación lanzando
        TaskCancelled (las funciones de `core/` guardan al final, así que no queda ningún archivo a medias).
        """
        if self.isInterruptionRequested():
            raise TaskCancelled
        now = time.monotonic()
        if done <= 0 or done >= total or now - self._last_emit >= self.PROGRESS_INTERVAL:
            self._last_emit = now
            self.progress.emit(done, total)

    def run(self) -> None:
        try:
            if self._takes_phase:
                result = self._fn(self._throttled_progress, self.phase.emit)
            else:
                result = self._fn(self._throttled_progress)
        except TaskCancelled:
            logs.get().info("Tarea cancelada")
            self.failed.emit(CANCELLED_TEXT)
            return
        except Exception as exc:  # noqa: BLE001
            if not isinstance(exc, PdfError):  # los PdfError son mensajes previstos para el usuario
                logs.get().exception("La tarea falló")
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(result)


class MergeWorker(QThread):
    progress = Signal(int, int)  # hechos, total
    succeeded = Signal(str, int)  # ruta de salida, páginas
    failed = Signal(str)

    def __init__(self, paths: Sequence[str], output: str, parent=None) -> None:
        super().__init__(parent)
        _track(self)
        self._paths = list(paths)
        self._output = output

    def _progress(self, done: int, total: int) -> None:
        if self.isInterruptionRequested():
            raise TaskCancelled
        self.progress.emit(done, total)

    def run(self) -> None:
        try:
            pages = merge_pdfs(self._paths, self._output, progress=self._progress)
        except TaskCancelled:
            self.failed.emit(CANCELLED_TEXT)
            return
        except Exception as exc:  # noqa: BLE001
            if not isinstance(exc, PdfError):
                logs.get().exception("La unión falló")
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(self._output, pages)


class ImageThumbWorker(QThread):
    """Miniaturas de imágenes (con orientación EXIF aplicada) y sus dimensiones reales."""

    loaded = Signal(int, QImage, int, int)  # item_id, miniatura, ancho, alto (px)
    failed = Signal(int, str)

    def __init__(self, jobs: Sequence[tuple[int, str]], parent=None) -> None:
        super().__init__(parent)
        _track(self)
        self._jobs = list(jobs)

    def run(self) -> None:
        from pathlib import Path

        from PIL import Image, ImageOps

        for item_id, path in self._jobs:
            if self.isInterruptionRequested():
                return
            try:
                img = ImageOps.exif_transpose(Image.open(path))
                img.load()
                w, h = img.size
                img.thumbnail((THUMB_MAX, THUMB_MAX))
                rgba = img.convert("RGBA")
                qimg = QImage(rgba.tobytes(), rgba.width, rgba.height, rgba.width * 4,
                              QImage.Format.Format_RGBA8888).copy()
            except Exception as exc:  # noqa: BLE001
                logs.get().warning("Miniatura de imagen «%s»: %s", path, exc)
                self.failed.emit(item_id, f"No se pudo abrir la imagen «{Path(path).name}»: {exc}")
                continue
            self.loaded.emit(item_id, qimg, w, h)


class RecipeWorker(QThread):
    """Ejecuta una receta (pipeline) completa fuera del hilo de la UI, informando paso a paso."""

    progress = Signal(int, int, str)  # hechos, total, mensaje
    succeeded = Signal(object, object)  # list[RecipeResult], list[str] errores por archivo
    failed = Signal(str)

    def __init__(self, recipe, inputs: Sequence[str], password: str | None = None, parent=None) -> None:
        super().__init__(parent)
        _track(self)
        import copy

        self._recipe = copy.deepcopy(recipe)  # la UI puede seguir editando la original sin afectar la corrida
        self._inputs = list(inputs)
        self._password = password

    def run(self) -> None:
        from core.pipelines import RecipeCancelled, run_recipe

        try:
            results, errors = run_recipe(self._recipe, self._inputs, progress=self.progress.emit,
                                         password=self._password, cancelled=self.isInterruptionRequested)
        except RecipeCancelled:
            self.failed.emit("Receta cancelada: no se guardó ningún resultado.")
            return
        except Exception as exc:  # noqa: BLE001
            logs.get().exception("La receta falló")
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(results, errors)
