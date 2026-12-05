"""Métricas de tiempo de los procesos pesados (OCR, modo nocturno, fotocopia limpia).

Cada proceso acepta un `RunMetrics` opcional y lo completa al terminar: así los llamadores (UI, pruebas, benchmarks)
pueden mostrar o comparar «N páginas en X s (Y s/pág)» sin cambiar lo que devuelven las funciones.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

SAVE_PHASE_TEXT = "Guardando y optimizando PDF…"
PhaseFn = Callable[[str], None]


@dataclass
class RunMetrics:
    pages: int = 0
    seconds: float = 0.0  # tiempo total (incluye el guardado)
    save_seconds: float = 0.0  # sólo la fase final de escritura a disco
    _t0: float = 0.0

    def start(self) -> None:
        self._t0 = time.perf_counter()

    def finish(self, pages: int) -> None:
        self.pages = pages
        self.seconds = time.perf_counter() - self._t0

    @property
    def per_page(self) -> float:
        return self.seconds / self.pages if self.pages else 0.0

    def summary(self, noun_one: str = "página", noun_many: str = "páginas") -> str:
        """«282 páginas en 42,3 s (0,15 s/pág)» (coma decimal, como el resto de la interfaz)."""
        noun = noun_one if self.pages == 1 else noun_many
        return f"{self.pages} {noun} en {_fmt_seconds(self.seconds)} ({self.per_page:.2f} s/pág)".replace(".", ",")


def _fmt_seconds(s: float) -> str:
    if s >= 120:
        m, sec = divmod(int(round(s)), 60)
        return f"{m} min {sec:02d} s"
    return f"{s:.1f} s"


class Stopwatch:
    """Cronómetro de la fase de guardado: `with Stopwatch(metrics): doc.save(...)`."""

    def __init__(self, metrics: RunMetrics | None) -> None:
        self._m = metrics

    def __enter__(self) -> "Stopwatch":
        self._t = time.perf_counter()
        return self

    def __exit__(self, *exc) -> None:
        if self._m is not None:
            self._m.save_seconds = time.perf_counter() - self._t


def announce_save(on_phase: PhaseFn | None) -> None:
    """Avisa «Guardando…» y deja una pausa breve: PyMuPDF retiene el GIL en save(), así que la interfaz tiene que
    alcanzar a pintar el aviso *antes* de que empiece."""
    if on_phase is not None:
        on_phase(SAVE_PHASE_TEXT)
        time.sleep(0.25)
