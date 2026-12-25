"""Short-lived, tab-scoped Keep logins for the loopback workbench."""
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from flask import request


def local_page() -> bool:
    return (request.remote_addr in {"127.0.0.1", "::1"}
            and urlsplit(request.host_url).hostname in {"127.0.0.1", "::1", "localhost"})


def local_post() -> bool:
    return (local_page() and request.is_json
            and request.headers.get("Origin") == request.host_url.rstrip("/"))


class KeepLogins:
    """Keep credentials stay on the server. The page holds only a temporary handle."""

    def __init__(self):
        self._lock = Lock()
        self._entries = {}

    def add(self, headers: dict) -> str:
        handle = token_urlsafe(32)
        with self._lock:
            self._prune()
            if len(self._entries) >= 16:
                del self._entries[next(iter(self._entries))]
            self._entries[handle] = (monotonic() + 900, headers)
        return handle

    def get(self, handle: str) -> dict | None:
        with self._lock:
            self._prune()
            entry = self._entries.get(handle)
            return entry[1].copy() if entry else None

    def discard(self, handle: str):
        with self._lock:
            self._entries.pop(handle, None)

    def _prune(self):
        now = monotonic()
        for key, (deadline, _) in list(self._entries.items()):
            if deadline <= now:
                del self._entries[key]
