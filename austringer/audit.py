"""Audit trail: one structured JSON line per tool call or auth event. No page text, no secret."""
import json
import os
import threading
import time
from typing import Optional

_ALLOWED = {"session", "namespace", "site", "identity", "tool", "class", "outcome", "ms", "event", "scope",
            "reason", "status", "age_seconds"}


class Audit:
    def __init__(self, path: Optional[str] = None):
        self.path = path
        self._lock = threading.Lock()
        if path:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    def record(self, **fields):
        """Write one line. Only known keys are kept, so page text cannot be passed in by mistake."""
        line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        line.update({k: v for k, v in fields.items() if k in _ALLOWED and v is not None})
        text = json.dumps(line, sort_keys=True)
        if self.path:
            with self._lock, open(self.path, "a") as f:
                f.write(text + "\n")
        return line


def read_events(path: str):
    """The set of `event` names in an audit file (used by tests)."""
    out = set()
    with open(path) as f:
        for l in f:
            try:
                e = json.loads(l).get("event")
            except ValueError:
                continue
            if e:
                out.add(e)
    return out
