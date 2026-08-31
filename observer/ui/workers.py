"""Background polling, so the GUI thread never touches the filesystem.

A cold start reads hundreds of megabytes of transcripts and a process scan can
take seconds on its first call; both happen here, on a worker thread, and reach
the UI only as a finished Snapshot.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from ..engine import Engine


class PollWorker(QObject):
    """Owns the Engine and polls it on a timer inside the worker thread."""

    snapshot = Signal(object)          # Snapshot
    failed = Signal(str)

    def __init__(self, engine: Engine):
        super().__init__()
        self.engine = engine
        self._timer: QTimer | None = None
        self._busy = False

    @Slot()
    def start(self) -> None:
        # Created here (not in __init__) so the timer belongs to this thread.
        self._timer = QTimer()
        self._timer.setInterval(max(250, int(self.engine.config.poll_interval_ms)))
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._tick()                   # don't wait a full interval for first data

    @Slot()
    def _tick(self) -> None:
        # A slow poll must not queue up behind itself.
        if self._busy:
            return
        self._busy = True
        try:
            self.snapshot.emit(self.engine.poll())
        except Exception as exc:                      # noqa: BLE001 - keep polling
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self._busy = False

    @Slot(int)
    def set_interval(self, ms: int) -> None:
        if self._timer is not None:
            self._timer.setInterval(max(250, int(ms)))

    @Slot()
    def poll_now(self) -> None:
        self._tick()

    @Slot()
    def stop(self) -> None:
        if self._timer is not None:
            self._timer.stop()


def spawn(engine: Engine) -> tuple[QThread, PollWorker]:
    """Start a worker thread for ``engine`` and return (thread, worker)."""
    thread = QThread()
    thread.setObjectName("agent-observer-poll")
    worker = PollWorker(engine)
    worker.moveToThread(thread)
    thread.started.connect(worker.start)
    thread.start()
    return thread, worker
