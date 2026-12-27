"""The tools that look under the page (script, console, network) and the ones that reshape it
(viewport, media, drag and drop). Names follow Playwright MCP 0.0.88.

What can carry a secret is gated by the site grant, not by the agent's asking:
- script and console need `allow_evaluate` / `allow_console`, or an open_web grant (which never signs in);
- a grant with a credential can never allow script, or an agent could read the password the broker typed;
- script and a person never share a session: a planted listener could read the keys, or script the field they filled;
- headers and bodies are shown only on an open_web grant.
"""
import asyncio
import json
import re
from collections import deque
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from austringer import driver, steplog

MAX_EVENTS = 1000
MAX_BODY_CHARS = 20000
EVALUATE_TIMEOUT_S = 15.0
VIEWPORT_MIN, VIEWPORT_MAX = 200, 4000
LEVELS = ("error", "warning", "info", "debug")      # each includes the ones before it
STATIC = {"image", "stylesheet", "font", "media", "script", "manifest", "texttrack", "ping"}
SECRET_PARAM = re.compile(r"(?i)(token|secret|passw|pwd|auth|session|sig|api[-_]?key|^key$|^code$|^sid$|jwt|otp)")


class NotGranted(Exception):
    """The site grant does not allow this tool."""


def _grant(s) -> dict:
    return s.grant if isinstance(s.grant, dict) else {}


def open_web(s) -> bool:
    return bool(_grant(s).get("open_web"))


def require(s, flag: str, what: str):
    if not (open_web(s) or _grant(s).get(flag)):
        raise NotGranted(f"{what} needs `{flag}: true` in this site's grant, or an open_web grant")


class _Recorder:
    def __init__(self):
        self.console = deque(maxlen=MAX_EVENTS)    # (navigation number, level, text)
        self.requests = deque(maxlen=MAX_EVENTS)   # [index, navigation number, request, response, failure]
        self.navigation = 0
        self.count = 0

    def on_request(self, request):
        try:
            if request.is_navigation_request() and request.frame.parent_frame is None:
                self.navigation += 1
        except Exception:
            pass                                    # a request with no frame (a worker) starts no navigation
        self.count += 1
        self.requests.append([self.count, self.navigation, request, None, None])

    def _row(self, request):
        return next((r for r in reversed(self.requests) if r[2] == request), None)

    def on_response(self, response):
        row = self._row(response.request)
        if row:
            row[3] = response

    def on_failed(self, request):
        row = self._row(request)
        if row:
            row[4] = request.failure or "failed"

    def on_console(self, message):
        level = {"error": "error", "assert": "error", "warning": "warning", "debug": "debug"}.get(message.type, "info")
        self.console.append((self.navigation, level, message.text))

    def on_error(self, error):
        self.console.append((self.navigation, "error", str(getattr(error, "error", error))))


def watch(s) -> _Recorder:
    """Start recording this session's console and requests, once."""
    rec = getattr(s, "_recorder", None)
    if rec is None:
        rec = s._recorder = _Recorder()
        ctx = s.context
        ctx.on("request", rec.on_request)
        ctx.on("response", rec.on_response)
        ctx.on("requestfailed", rec.on_failed)
        ctx.on("console", rec.on_console)
        ctx.on("weberror", rec.on_error)
    return rec


def rewatch(s) -> _Recorder:
    """A new connection to the browser has a new context: record that one."""
    s._recorder = None
    return watch(s)


# -- script ------------------------------------------------------------------------------------
async def evaluate(s, function: str, ref=None):
    st = driver._guard(s)
    require(s, "allow_evaluate", "browser_evaluate")
    if _grant(s).get("credential"):
        raise NotGranted("page script never runs on a site with a credential: it could read the password")
    if getattr(s, "human_typed", False):
        raise NotGranted("a person has had this page, and script could read what they typed; close the session and "
                         "open a new one (a completed sign-in is kept)")
    if not s.page.url.startswith(("http://", "https://")):
        # On a web page Chromium itself refuses a script's connection to an internal address, from a worker too, which
        # the policy cannot see. An empty tab has no such rule (measured 27 December 2026, Chromium 1259).
        raise NotGranted("page script runs on a web page only: go to an address first")
    target = await driver._locator(s, ref) if ref else s.page
    s.evaluated = True
    steplog.of(s).gap("page script is not recorded; a routine cannot replay it")
    task = asyncio.ensure_future(target.evaluate(function))
    dialog = asyncio.ensure_future(st.event.wait())
    done, _ = await asyncio.wait({task, dialog}, timeout=EVALUATE_TIMEOUT_S, return_when=asyncio.FIRST_COMPLETED)
    dialog.cancel()
    if task in done:
        return json.dumps(task.result(), indent=1, default=str)
    if dialog in done:
        st.inflight.append(task)
        return {"dialog": st.pending[0].message if st.pending else None}
    task.cancel()
    raise TimeoutError(f"the script did not finish in {EVALUATE_TIMEOUT_S:.0f}s")


# -- console and network -----------------------------------------------------------------------
def console(s, level: str = "info", all_: bool = False) -> str:
    driver._guard(s, allow_dialog=True)
    require(s, "allow_console", "browser_console_messages")
    if level not in LEVELS:
        raise ValueError(f"level is one of {', '.join(LEVELS)}")
    rec = watch(s)
    wanted = LEVELS[:LEVELS.index(level) + 1]
    rows = [f"[{lv}] {text}" for nav, lv, text in rec.console if lv in wanted and (all_ or nav == rec.navigation)]
    return "\n".join(rows) or "no console messages"


def shown_url(url: str, raw: bool) -> str:
    """The URL with the values of secret-looking parameters removed, unless the session is anonymous."""
    if raw:
        return url
    p = urlsplit(url)

    def clean(q):
        if "=" not in q:
            return q
        return urlencode([(k, "[redacted]" if SECRET_PARAM.search(k) else v)
                          for k, v in parse_qsl(q, keep_blank_values=True)], safe="[]/:,")

    return urlunsplit((p.scheme, p.netloc.rpartition("@")[2], p.path, clean(p.query), clean(p.fragment)))


def requests(s, static: bool = False, filter_: str = None, all_: bool = False) -> str:
    driver._guard(s, allow_dialog=True)
    rec, raw = watch(s), open_web(s)
    rows = []
    for index, nav, req, resp, failure in rec.requests:
        if not all_ and nav != rec.navigation:
            continue
        ok = resp is not None and resp.status < 400
        if not static and req.resource_type in STATIC and ok:
            continue
        url = shown_url(req.url, raw)
        if filter_ and filter_.lower() not in url.lower():     # plain text: an agent's regex could stall the server
            continue
        status = resp.status if resp is not None else (failure or "pending")
        rows.append(f"{index}. [{req.method}] {url} => {status} ({req.resource_type})")
    return "\n".join(rows) or "no requests"


async def request_detail(s, index: int, part: str = None):
    driver._guard(s, allow_dialog=True)
    if not open_web(s):
        raise NotGranted("headers and bodies are shown only on an open_web grant, which never signs in")
    row = next((r for r in watch(s).requests if r[0] == index), None)
    if row is None:
        raise driver.NoMatch(f"no request {index}; list them with browser_network_requests")
    _, _, req, resp, failure = row

    async def body():
        if resp is None:
            return None
        try:
            return (await resp.body()).decode("utf-8", "replace")[:MAX_BODY_CHARS]
        except Exception as e:
            return f"[not available: {type(e).__name__}]"

    parts = {
        "request-headers": lambda: req.all_headers(),
        "request-body": lambda: _value(req.post_data),
        "response-headers": lambda: resp.all_headers() if resp else _value(None),
        "response-body": body,
    }
    if part:
        if part not in parts:
            raise ValueError(f"part is one of {', '.join(parts)}")
        return {part: await parts[part]()}
    out = {"url": req.url, "method": req.method, "status": resp.status if resp else failure}
    for name, get in parts.items():
        out[name] = await get()
    return out


async def _value(v):
    return v


# -- shape and drag ------------------------------------------------------------------------------
async def resize(s, width: int, height: int):
    driver._guard(s)
    if not all(VIEWPORT_MIN <= v <= VIEWPORT_MAX for v in (width, height)):
        raise ValueError(f"width and height are between {VIEWPORT_MIN} and {VIEWPORT_MAX}")
    await s.page.set_viewport_size({"width": int(width), "height": int(height)})
    steplog.of(s).gap("a resize is not recorded; a routine replays at the default size")
    return {"width": int(width), "height": int(height)}


async def emulate_media(s, **features):
    """None leaves a feature as it is; the string "null" clears an override."""
    driver._guard(s)
    wanted = {k: v for k, v in features.items() if v is not None}
    await s.page.emulate_media(**wanted)
    steplog.of(s).gap("media emulation is not recorded")
    return {"set": wanted}


async def drag(s, start_ref: str, end_ref: str):
    st = driver._guard(s)
    start, end = await driver._locator(s, start_ref), await driver._locator(s, end_ref)
    out = await driver._act(s, st, start.drag_to(end, timeout=driver.ACTION_TIMEOUT_MS))
    steplog.of(s).gap("a drag is not recorded; a routine cannot replay it")
    return out


async def drop(s, ref: str, paths=None, data=None):
    st = driver._guard(s)
    if not paths and not data:
        raise ValueError("give paths or data")
    payload = {}
    if paths:
        payload["files"] = driver.upload_paths(paths)
    if data:
        payload["data"] = data
    loc = await driver._locator(s, ref)
    out = await driver._act(s, st, loc.drop(payload, timeout=driver.ACTION_TIMEOUT_MS))
    steplog.of(s).gap("a drop is not recorded; a routine cannot replay it")
    return out
