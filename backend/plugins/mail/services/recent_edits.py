"""When each cached message was last changed from here, so that a check already under way can't
undo the change with an older answer."""

from __future__ import annotations

import threading
import time

#: Well past the longest a check can take, which is every request of one timing out.
_KEPT_S = 3600.0


class RecentEdits:
    """Written from the worker threads that database work runs on."""

    def __init__(self) -> None:
        self._at: dict[str, float] = {}
        self._lock: threading.Lock = threading.Lock()

    def note(self, message_id: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._at = {id_: at for id_, at in self._at.items() if now - at < _KEPT_S}
            self._at[message_id] = now

    def since(self, message_id: str, moment: float) -> bool:
        """Whether the message was changed after ``moment``, on the monotonic clock."""
        with self._lock:
            return self._at.get(message_id, moment) > moment
