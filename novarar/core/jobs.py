"""Progress reporting and cancellation shared by backends and the UI."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from .models import OperationCancelled

ProgressCallback = Callable[[int, int, str], None]


class Job:
    """Handed to every long-running backend call.

    Backends call :meth:`update` with byte counts and :meth:`check` between
    blocks; the UI calls :meth:`cancel` from any thread.
    """

    def __init__(self, on_progress: ProgressCallback | None = None, min_interval: float = 0.05):
        self._cancel = threading.Event()
        self._on_progress = on_progress
        self._min_interval = min_interval
        self._last_emit = 0.0
        self.done = 0
        self.total = 0
        self.current = ""

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check(self) -> None:
        if self._cancel.is_set():
            raise OperationCancelled()

    def update(self, done: int | None = None, total: int | None = None,
               current: str | None = None, force: bool = False) -> None:
        if done is not None:
            self.done = done
        if total is not None:
            self.total = total
        if current is not None:
            self.current = current
        if self._on_progress is None:
            return
        now = time.monotonic()
        if force or current is not None or now - self._last_emit >= self._min_interval:
            self._last_emit = now
            self._on_progress(self.done, self.total, self.current)

    @property
    def fraction(self) -> float:
        return min(1.0, self.done / self.total) if self.total else 0.0
