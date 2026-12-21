"""Saved routines: a site's steps that worked, replayed without the model.

A routine is `sites/<site>/routines/<name>.yaml`: role-and-name steps, never refs (refs change with every
snapshot), and never a secret. Replay finds each element with `get_by_role(role, name=..., exact=True)`.
The first step that matches nothing, or matches more than one thing, stops the replay and hands back the
step and a fresh snapshot, so the agent takes over from exactly there.
"""
import os
import re
import time
from typing import Awaitable, Callable, Dict, Optional

import yaml

from . import driver, steplog
from .scrub import scrubber

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
PARAM_RE = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*)$")
ELEMENT_STEPS = {"click", "dblclick", "hover", "fill", "check", "select"}
PLAIN_STEPS = {"navigate", "press", "wait_for", "wait_gone", "wait", "dialog", "login"}


class RoutineError(Exception):
    pass


def _path(sites_dir: Optional[str], site: Optional[str], name: str) -> str:
    if not sites_dir or not site:
        raise RoutineError("routines belong to a site: open the session with a site name")
    if not NAME_RE.match(name or ""):
        raise RoutineError(f"{name!r} is not a routine name; use lower-case letters, digits, - and _")
    return os.path.join(sites_dir, site, "routines", f"{name}.yaml")


def _strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from _strings(k)
            yield from _strings(v)
    elif isinstance(node, (list, tuple)):
        for v in node:
            yield from _strings(v)


def _parametrise(step: dict, params: Dict[str, str]) -> dict:
    """Replace a recorded value that equals a parameter's example value with `$name`."""
    (kind, body), = step.items()
    by_value = {v: f"${k}" for k, v in params.items() if v}
    if kind == "fill":
        role, name, value = body
        return {"fill": [role, name, by_value.get(value, value)]}
    if kind in ("navigate", "wait_for", "wait_gone"):
        return {kind: by_value.get(body, body)}
    return step


def save(s, sites_dir: Optional[str], name: str, params: Optional[Dict[str, str]] = None) -> dict:
    """Write the session's successful steps as a routine. Returns what was saved, never a value that
    looks like a secret: the save is refused if the scrubber knows any string in the file."""
    path = _path(sites_dir, getattr(s, "site", None), name)
    log = steplog.of(s)
    if log.tainted:
        raise RoutineError(f"{log.tainted}; log in with browser_login so the broker types it, then save again")
    if not log.steps:
        raise RoutineError("this session has taken no steps to save")
    params = dict(params or {})
    for k in params:
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", k):
            raise RoutineError(f"{k!r} is not a parameter name")
    steps = [_parametrise(st, params) for st in log.steps]
    doc = {"name": name, "site": s.site, "saved": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "params": sorted(params), "steps": steps}
    for text in _strings(doc):
        if scrubber.scrub(text) != text:
            raise RoutineError("a step holds a value the broker is hiding; it cannot be saved in a routine")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        yaml.safe_dump(doc, f, sort_keys=False, allow_unicode=True)
    warnings = list(log.gaps)
    log.reset()
    out = {"saved": name, "steps": len(steps), "params": doc["params"], "path": os.path.relpath(path, sites_dir)}
    if warnings:
        out["warnings"] = warnings
    return out


def load(sites_dir: Optional[str], site: Optional[str], name: str) -> dict:
    path = _path(sites_dir, site, name)
    if not os.path.isfile(path):
        raise RoutineError(f"no routine {name!r} for site {site!r}")
    doc = yaml.safe_load(open(path))
    if not isinstance(doc, dict) or not isinstance(doc.get("steps"), list):
        raise RoutineError(f"routine {name!r} is not a list of steps")
    for st in doc["steps"]:
        if not isinstance(st, dict) or len(st) != 1:
            raise RoutineError(f"routine {name!r} has a malformed step: {st!r}")
        (kind, body), = st.items()
        if kind not in ELEMENT_STEPS | PLAIN_STEPS:
            raise RoutineError(f"routine {name!r} has an unknown step {kind!r}")
    return doc


def _fill_in(value, params):
    if isinstance(value, str):
        m = PARAM_RE.match(value)
        if m:
            if m.group(1) not in params:
                raise RoutineError(f"the routine needs a value for ${m.group(1)}")
            return str(params[m.group(1)])
    return value


async def run(s, sites_dir: Optional[str], name: str, params: Optional[Dict[str, str]] = None,
              login: Optional[Callable[..., Awaitable[dict]]] = None) -> dict:
    doc = load(sites_dir, getattr(s, "site", None), name)
    params = dict(params or {})
    # every parameter is checked before the first step, so a replay never stops half-parametrised
    steps = []
    for st in doc["steps"]:
        (kind, body), = st.items()
        if kind in ELEMENT_STEPS:
            role, el, *rest = body
            steps.append((kind, (role, el), [_fill_in(v, params) for v in rest]))
        else:
            steps.append((kind, None, [_fill_in(body, params)]))
    log = steplog.of(s)
    log.paused = True
    done = 0
    try:
        for i, (kind, target, rest) in enumerate(steps):
            try:
                await _step(s, kind, target, rest, login)
            except Exception as e:      # any step failure hands the page back, with where it stopped
                try:
                    snap = await driver.snapshot(s)
                except Exception:
                    snap = None
                reason = str(e).splitlines()[0][:300] if str(e) else type(e).__name__
                out = {"status": "stopped", "step": i + 1, "of": len(steps), "action": doc["steps"][i],
                       "reason": scrubber.scrub(reason), "url": s.page.url}
                if snap is not None:
                    out["snapshot"] = snap
                return out
            done += 1
    finally:
        log.paused = False
    return {"status": "done", "steps": done, "url": s.page.url}


async def _step(s, kind, target, rest, login):
    if kind == "click":
        await driver.click(s, target)
    elif kind == "dblclick":
        await driver.click(s, target, double=True)
    elif kind == "hover":
        await driver.hover(s, target)
    elif kind == "fill":
        await driver.type_text(s, target, rest[0])
    elif kind == "check":
        await driver.fill_form(s, [{"ref": target, "value": bool(rest[0])}])
    elif kind == "select":
        await driver.select_option(s, target, rest[0])
    elif kind == "navigate":
        await driver.navigate(s, rest[0])
    elif kind == "press":
        await driver.press_key(s, rest[0])
    elif kind == "wait_for":
        await driver.wait_for(s, text=rest[0])
    elif kind == "wait_gone":
        await driver.wait_for(s, text_gone=rest[0])
    elif kind == "wait":
        await driver.wait_for(s, seconds=float(rest[0]))
    elif kind == "dialog":
        await driver.handle_dialog(s, accept=bool(rest[0]))
    elif kind == "login":
        if login is None:
            raise RoutineError("this routine logs in and the session has no credential configured")
        res = await login(s)
        if res.get("status") != "logged_in":
            raise RoutineError(f"login did not complete: {res.get('status')} {res.get('reason', '')}".strip())
