"""Scrubber: removes registered secret values (raw, URL-encoded, JSON-escaped) from any string."""
import json
import logging
import threading
import urllib.parse

MIN_LENGTH = 4


class Scrubber:
    def __init__(self):
        self._values = set()
        self._lock = threading.Lock()

    def add(self, value):
        if not value or len(str(value)) < MIN_LENGTH:
            return
        v = str(value)
        forms = {v, urllib.parse.quote(v, safe=""), urllib.parse.quote_plus(v), json.dumps(v)[1:-1]}
        with self._lock:
            self._values |= forms

    def scrub(self, text):
        if not isinstance(text, str):
            return text
        with self._lock:
            values = sorted(self._values, key=len, reverse=True)
        for v in values:
            if v in text:
                text = text.replace(v, "[redacted]")
        return text

    def clear(self):
        with self._lock:
            self._values.clear()


scrubber = Scrubber()
_installed = False


def install_log_scrubbing():
    """Scrub every log record: wraps the record factory so no handler sees a secret."""
    global _installed
    if _installed:
        return
    old = logging.getLogRecordFactory()

    def factory(*a, **kw):
        rec = old(*a, **kw)
        try:
            rec.msg = scrubber.scrub(rec.getMessage())
            rec.args = ()
        except Exception:
            pass
        return rec

    logging.setLogRecordFactory(factory)
    _installed = True
