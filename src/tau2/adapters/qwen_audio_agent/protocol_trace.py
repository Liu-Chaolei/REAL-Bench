"""Write optional Qwen protocol diagnostics outside the media event loop."""

import os
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Thread

from loguru import logger


class ProtocolTrace:
    """Buffer diagnostic JSON lines without blocking the media receiver."""

    def __init__(self, path: Path):
        self._path = path
        self._lines: Queue[str] = Queue(maxsize=4096)
        self._closing = Event()
        self._dropped = 0
        self._thread = Thread(
            target=self._write, name="qwen-protocol-trace", daemon=True
        )
        self._thread.start()

    def record(self, line: str) -> None:
        """Queue one redacted event, dropping it if the writer falls behind."""
        if self._closing.is_set():
            return
        try:
            self._lines.put_nowait(line)
        except Full:
            self._dropped += 1

    def close(self) -> None:
        """Drain queued events, with a bounded wait if storage is unavailable."""
        self._closing.set()
        self._thread.join(timeout=2)
        if self._thread.is_alive():
            logger.warning("Qwen protocol trace is still draining after disconnect")
        if self._dropped:
            logger.warning(f"Dropped {self._dropped} Qwen protocol trace events")

    def _write(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(
                self._path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                os.fchmod(stream.fileno(), 0o600)
                while True:
                    try:
                        line = self._lines.get(timeout=0.1)
                    except Empty:
                        if self._closing.is_set() and self._lines.empty():
                            return
                        continue
                    stream.write(line + "\n")
                    if self._lines.empty():
                        stream.flush()
        except OSError as exc:
            logger.warning(f"Failed to write Qwen protocol trace: {exc}")
        finally:
            self._closing.set()
