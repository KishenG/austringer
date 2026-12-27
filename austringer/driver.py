"""Driving tools: Playwright's public API on the page the session's crawler holds.

Names and meanings follow Playwright MCP 0.0.88. Tools take an element ref from
the latest snapshot, never a selector: a selector can reach elements the snapshot never showed the
model. Refs come from `page.aria_snapshot(mode="ai")` and resolve through `page.get_by_ref`.
"""
import asyncio
import os
import re
import time
from typing import Optional

from playwright.async_api import Error as PlaywrightError

REF_RE = re.compile(r"^[a-z]*\d+(e\d+)?$")
DIALOG_AUTO_DISMISS_SECONDS = 30.0
ACTION_TIMEOUT_MS = 15000
MAX_REDIRECT_PAGES = 10


from . import steplog


class NoMatch(Exception):
    pass


class RefOnly(Exception):
    """A selector or other non-ref target was given; only refs from a snapshot are accepted."""


class StaleRef(Exception):
    """The ref matches nothing on the page now; take a new snapshot."""


class DialogPending(Exception):
    """A JavaScript dialog is open; answer it with handle_dialog first."""


class HumanInControl(Exception):
    """A human holds the page through the live view."""


class UploadRefused(Exception):
    """The file is outside the allowed upload directory."""


class _DialogState:
    def __init__(self):
        self.pending = []
        self.event = asyncio.Event()
        self.inflight = []

    def add(self, dialog):
        self.pending.append(dialog)
        self.event.set()
        asyncio.get_running_loop().call_later(DIALOG_AUTO_DISMISS_SECONDS, self._auto, dialog)

    def _auto(self, dialog):
        if dialog in self.pending:
            self.pending.remove(dialog)
            if not self.pending:
                self.event.clear()
            asyncio.ensure_future(_safe(dialog.dismiss()))


async def _safe(coro):
    try:
        await coro
    except Exception:
        pass


def _state(s) -> _DialogState:
    """Attach the dialog queue to every page of the session's context, once."""
    if s.dialogs is None:
        st = _DialogState()
        s.dialogs = st

        def attach(page):
            page.on("dialog", st.add)

        for p in s.context.pages:
            attach(p)
        s.context.on("page", attach)
    return s.dialogs


def _guard(s, allow_dialog=False):
    s.touch()
    if s.human_in_control and s.human_until is not None and time.monotonic() > s.human_until:
        s.human_in_control = False          # the live view expired without a Done
    if s.human_in_control:
        raise HumanInControl("a human is holding this page; wait for them to finish")
    if s.crawler is None:
        raise HumanInControl("the browser is on its way back from a person; try again in a few seconds")
    st = _state(s)
    if st.pending and not allow_dialog:
        raise DialogPending(f"a dialog is open: {st.pending[0].message!r}; call browser_handle_dialog")
    return st


def _rec(s, kind, ref, *extra):
    log = steplog.of(s)
    target = log.target(ref)
    if target is None:
        log.gap(f"{kind} on an element with no name in any snapshot was not recorded")
        return
    log.add({kind: [target[0], target[1], *extra]})


async def _is_password(loc) -> bool:
    try:
        return bool(await loc.evaluate("e => e.type === 'password'"))
    except PlaywrightError:
        return False


def _check_ref(ref):
    if isinstance(ref, tuple):
        return ref
    if not isinstance(ref, str) or not REF_RE.match(ref):
        raise RefOnly(f"{ref!r} is not an element ref; take a snapshot and pass a ref such as e5")
    return ref


async def _locator(s, ref):
    if isinstance(ref, tuple):          # a saved routine's step: role and accessible name, never a ref
        role, name = ref
        loc = s.page.get_by_role(role, name=name, exact=True)
        n = await loc.count()
        if n == 0:
            raise NoMatch(f"no {role} named {name!r} on the page")
        if n > 1:
            raise NoMatch(f"{n} elements are a {role} named {name!r}; the step is ambiguous")
        return loc
    _check_ref(ref)
    loc = s.page.get_by_ref(ref)
    try:
        n = await loc.count()
    except PlaywrightError as e:
        raise StaleRef(f"ref {ref} could not be resolved ({_first_line(e)}); take a new snapshot")
    if n == 0:
        raise StaleRef(f"ref {ref} matches nothing on the page now; take a new snapshot")
    return loc


def _first_line(e):
    return str(e).splitlines()[0][:200]


async def _act(s, st, coro):
    """Run an action; if a dialog opens first, return while it is pending (the action finishes
    when the dialog is answered). Playwright blocks an action while a dialog is unanswered."""
    task = asyncio.ensure_future(coro)
    waiter = asyncio.ensure_future(st.event.wait())
    try:
        done_, _ = await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        waiter.cancel()
    if task in done_:
        task.result()
        return {"dialog": None}
    st.inflight.append(task)
    return {"dialog": st.pending[0].message if st.pending else None}


async def _settle(page):
    """Wait for the page to be usable, following the policy's redirect pages (see policy.install)."""
    for _ in range(MAX_REDIRECT_PAGES):
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=5000)
            marker = await page.evaluate("!!document.querySelector('meta[name=austringer-redirect]')")
        except PlaywrightError:
            return
        if not marker:
            return
        before = page.url
        try:
            await page.wait_for_function("!document.querySelector('meta[name=austringer-redirect]')", timeout=5000)
        except PlaywrightError:
            if page.url == before:
                return


# -- tools -----------------------------------------------------------------------------------
async def snapshot(s) -> str:
    _guard(s)
    text = await s.page.aria_snapshot(mode="ai")
    steplog.of(s).refs.update(steplog.index(text))
    return text


async def navigate(s, url: str):
    _guard(s)
    from austringer import policy
    policy.check_navigation(s, url)
    if s.min_interval:
        wait = s.last_nav + s.min_interval - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)       # pace set from the portal's terms
    s.last_nav = time.monotonic()
    resp = await s.page.goto(url, wait_until="domcontentloaded")
    await _settle(s.page)
    steplog.of(s).add({"navigate": url})
    return {"url": s.page.url, "status": resp.status if resp else None}


async def back(s):
    _guard(s)
    # "commit": a page restored from the back/forward cache never fires domcontentloaded again,
    # so waiting for it would hang until the timeout.
    await s.page.go_back(wait_until="commit")
    await _settle(s.page)
    return {"url": s.page.url}


async def click(s, ref, double: bool = False):
    st = _guard(s)
    loc = await _locator(s, ref)
    res = await _act(s, st, loc.dblclick(timeout=ACTION_TIMEOUT_MS) if double
                     else loc.click(timeout=ACTION_TIMEOUT_MS))
    if res["dialog"] is None:
        await _settle(s.page)
    _rec(s, "dblclick" if double else "click", ref)
    return {"url": s.page.url, **res}


async def hover(s, ref):
    st = _guard(s)
    loc = await _locator(s, ref)
    await loc.hover(timeout=ACTION_TIMEOUT_MS)
    _rec(s, "hover", ref)
    return {"url": s.page.url}


async def type_text(s, ref, text: str, submit: bool = False, slowly: bool = False):
    st = _guard(s)
    loc = await _locator(s, ref)
    password = await _is_password(loc)
    if slowly:
        await loc.press_sequentially(text, timeout=ACTION_TIMEOUT_MS)
    else:
        await loc.fill(text, timeout=ACTION_TIMEOUT_MS)
    if password:
        steplog.of(s).taint("a password was typed by the agent")
    else:
        _rec(s, "fill", ref, text)
    if submit:
        await loc.press("Enter", timeout=ACTION_TIMEOUT_MS)
        await _settle(s.page)
        steplog.of(s).add({"press": "Enter"})
    return {"url": s.page.url}


async def fill_form(s, fields):
    """fields: [{"ref": "e5", "value": "text"}]; a value of true or false ticks a checkbox."""
    _guard(s)
    for f in fields:
        loc = await _locator(s, f["ref"])
        v = f["value"]
        if isinstance(v, bool):
            await loc.set_checked(v, timeout=ACTION_TIMEOUT_MS)
            _rec(s, "check", f["ref"], v)
        else:
            password = await _is_password(loc)
            await loc.fill(str(v), timeout=ACTION_TIMEOUT_MS)
            if password:
                steplog.of(s).taint("a password was typed by the agent")
            else:
                _rec(s, "fill", f["ref"], str(v))
    return {"url": s.page.url, "filled": len(fields)}


async def select_option(s, ref, values):
    _guard(s)
    loc = await _locator(s, ref)
    vals = values if isinstance(values, list) else [values]
    await loc.select_option(vals, timeout=ACTION_TIMEOUT_MS)
    _rec(s, "select", ref, vals)
    return {"url": s.page.url}


async def press_key(s, key: str):
    _guard(s)
    await s.page.keyboard.press(key)
    steplog.of(s).add({"press": key})
    return {"url": s.page.url}


async def wait_for(s, text: Optional[str] = None, text_gone: Optional[str] = None,
                   seconds: Optional[float] = None):
    _guard(s)
    log = steplog.of(s)
    if seconds:
        await asyncio.sleep(min(float(seconds), 30.0))
        log.add({"wait": min(float(seconds), 30.0)})
    if text:
        await s.page.get_by_text(text).first.wait_for(state="visible", timeout=ACTION_TIMEOUT_MS)
        log.add({"wait_for": text})
    if text_gone:
        await s.page.get_by_text(text_gone).first.wait_for(state="hidden", timeout=ACTION_TIMEOUT_MS)
        log.add({"wait_gone": text_gone})
    return {"url": s.page.url}


async def dialogs(s):
    st = _state(s)
    return [d.message for d in st.pending]


async def handle_dialog(s, accept: bool = True, prompt_text: Optional[str] = None):
    st = _guard(s, allow_dialog=True)
    if not st.pending:
        return {"handled": False}
    d = st.pending.pop(0)
    if not st.pending:
        st.event.clear()
    if accept:
        await d.accept(prompt_text) if prompt_text is not None else await d.accept()
    else:
        await d.dismiss()
    inflight, st.inflight = st.inflight, []
    for t in inflight:
        try:
            await asyncio.wait_for(t, timeout=10)
        except Exception:
            pass
    steplog.of(s).add({"dialog": bool(accept)})
    return {"handled": True, "accepted": accept}


def _upload_dir():
    return os.path.realpath(os.environ.get("UPLOAD_DIR", ""))


def upload_paths(paths):
    """The real paths of files inside the upload directory, the only files an agent may hand to a page."""
    base = _upload_dir()
    if not base or base == os.path.realpath(""):
        raise UploadRefused("uploads are disabled: UPLOAD_DIR is not set")
    real = []
    for p in paths:
        rp = os.path.realpath(p)
        if os.path.commonpath([rp, base]) != base or not os.path.isfile(rp):
            raise UploadRefused(f"{p!r} is not a file inside the upload directory")
        real.append(rp)
    return real


async def file_upload(s, ref, paths):
    _guard(s)
    real = upload_paths(paths)
    loc = await _locator(s, ref)
    async with s.page.expect_file_chooser(timeout=ACTION_TIMEOUT_MS) as fc:
        await loc.click(timeout=ACTION_TIMEOUT_MS)
    chooser = await fc.value
    await chooser.set_files(real)
    steplog.of(s).gap("a file upload is not recorded; a routine cannot replay it")
    return {"uploaded": [os.path.basename(p) for p in real]}


async def tabs(s, action: str = "list", index: Optional[int] = None):
    _guard(s)
    pages = s.context.pages
    if action != "list":
        steplog.of(s).gap("a tab change is not recorded; a routine replays on the current tab")
    if action == "select":
        s.set_page(pages[index])
        await pages[index].bring_to_front()
    elif action == "close":
        target = pages[index if index is not None else -1]
        was_current = target is s.page
        await target.close()
        pages = s.context.pages
        if was_current and pages:
            s.set_page(pages[0])
    elif action == "new":
        p = await s.context.new_page()
        s.set_page(p)
        pages = s.context.pages
    cur = s.page
    out = []
    for i, p in enumerate(pages):
        try:
            title = await p.title()
        except PlaywrightError:
            title = ""
        out.append({"index": i, "url": p.url, "title": title, "current": p is cur})
    return out


FILLED = "data-austringer-filled"       # on a box that holds a password from the vault


async def screenshot(s, full_page: bool = False) -> bytes:
    """PNG bytes. Password inputs are hidden during the capture: typed values have been seen
    leaking through screenshots in other tools. So is the box the broker filled, which a page's "show password"
    button turns into plain text."""
    _guard(s)
    return await s.page.screenshot(type="png", full_page=full_page,
                                   style=f"input[type=password],[{FILLED}]{{visibility:hidden !important}}")


async def find(s, text: str, limit: int = 50):
    """Search the snapshot, as Playwright MCP's browser_find does."""
    snap = await snapshot(s)
    needle = text.lower()
    hits = [l.strip() for l in snap.splitlines() if needle in l.lower()]
    return "\n".join(hits[:limit])
