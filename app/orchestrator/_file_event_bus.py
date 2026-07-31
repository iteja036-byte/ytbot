"""File-backed :class:`JobEventBus`.

Events are appended as newline-delimited JSON (NDJSON) so the file is
both human-readable and machine-parseable.  A :class:`threading.Lock`
prevents line interleaving when multiple threads publish concurrently.

The bus never truncates or rotates the log.  External tools (``logrotate``
on Linux, ``newsyslog`` on macOS, or custom cron jobs) are responsible for
rotation.
"""

from __future__ import annotations

import json
import threading

from app.pipeline.job_manager import JobEvent, JobEventBus


class FileEventBus:
    """Write job lifecycle events to a file as NDJSON.

    Parameters
    ----------
    path
        Filesystem path for the event log.  Parent directories must
        already exist.  The file is created if it does not exist.
    """

    __slots__ = ("_path", "_lock")

    def __init__(self, path: str) -> None:
        if not path:
            raise ValueError("FileEventBus path must be a non-empty string")
        self._path = path
        self._lock = threading.Lock()

    # ---- JobEventBus protocol -------------------------------------------

    def publish(self, event: JobEvent) -> None:
        line = json.dumps(
            event.to_dict(), ensure_ascii=False, default=str,
        )
        with self._lock:
            with open(self._path, "a", encoding="utf-8") as f:
                f.write(line)
                f.write("\n")

    def __repr__(self) -> str:
        return f"FileEventBus(path={self._path!r})"
