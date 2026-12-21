"""The steps a session has taken, as role-and-name actions, for saved routines.

Refs change with every snapshot, so a step records the element's role and accessible name, read from the
snapshot the ref came from. The driver appends to the log after each action that worked. A password typed
by the agent is never recorded; it marks the log, and saving is refused until the agent logs in with the
broker instead.
"""
import json
import re
from typing import Dict, List, Optional, Tuple

MAX_STEPS = 200
SNAP_RE = re.compile(r'^\s*-\s+([a-z]+)\s+"((?:[^"\\]|\\.)*)"[^\n]*?\[ref=((?:f\d+)?e\d+)\]', re.M)


def index(snapshot: str) -> Dict[str, Tuple[str, str]]:
    """{ref: (role, name)} for every named element in an ARIA snapshot."""
    out = {}
    for role, name, ref in SNAP_RE.findall(snapshot):
        try:
            name = json.loads(f'"{name}"')
        except ValueError:
            pass
        out[ref] = (role, name)
    return out


class StepLog:
    def __init__(self):
        self.steps: List[dict] = []
        self.refs: Dict[str, Tuple[str, str]] = {}
        self.gaps: List[str] = []
        self.tainted: Optional[str] = None
        self.paused = False         # replay does not record itself

    def add(self, step: dict):
        if self.paused:
            return
        if len(self.steps) >= MAX_STEPS:
            self.gap(f"more than {MAX_STEPS} steps; the earliest were dropped")
            self.steps.pop(0)
        self.steps.append(step)

    def gap(self, note: str):
        if not self.paused and note not in self.gaps:
            self.gaps.append(note)

    def taint(self, note: str):
        if not self.paused:
            self.tainted = note

    def target(self, ref) -> Optional[Tuple[str, str]]:
        return ref if isinstance(ref, tuple) else self.refs.get(ref)

    def reset(self):
        self.steps, self.gaps, self.tainted = [], [], None


def of(s) -> StepLog:
    log = getattr(s, "_steplog", None)
    if log is None:
        log = s._steplog = StepLog()
    return log
