"""Site policy: which origins a session may reach, with which methods, and never an internal address.

Playwright MCP's own origin flags are documented as "not a security boundary" and as not applying to
redirects, so the boundary is built here (design P7, section 6). A `context.route` handler checks
every request, including each redirect hop and every sub-request. Defaults deny.

A second line, not this tool's job: the container's network must have no route to private or tailnet
ranges. This module cannot close a DNS name that changes its answer between check and use.
"""
import asyncio
import ipaddress
import os
import re
import socket
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterable, Optional
from urllib.parse import urlsplit

TAILNET = ipaddress.ip_network("100.64.0.0/10")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
MAX_REFUSALS = 200
NO_NETWORK_SCHEMES = {"about", "data", "blob"}
# Where a bot check runs its own page. It is a frame that posts, so it belongs in a grant's `origins`.
CHECK_ORIGINS = {"https://challenges.cloudflare.com"}
CHECK_SUBDOMAINS = ".challenges.cloudflare.com"     # the check calls names under its own host; they come with it


class Refused(Exception):
    """The policy refuses this request."""


@dataclass
class Decision:
    allow: bool
    reason: str = ""


def blocked_address(ip, allow_loopback=False) -> Optional[str]:
    """Why an IP address may not be reached, or None. 100.64.0.0/10 is not 'private' to Python."""
    if isinstance(ip, str):
        ip = ipaddress.ip_address(ip)
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return None if allow_loopback else "loopback address"
    if ip in TAILNET:
        return "tailnet address"
    if ip.is_private:
        return "private address"
    if ip.is_link_local:
        return "link-local address"
    if ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        return "non-routable address"
    return None


def _origin(parts):
    port = parts.port
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    host = (parts.hostname or "").rstrip(".").lower()
    return (parts.scheme, host, port)


def _norm_origin(o: str):
    return _origin(urlsplit(o))


class Policy:
    def __init__(self, origins: Iterable[str], subresource_origins: Iterable[str] = (), mode: str = "read",
                 allow_post: Iterable[str] = (), allow_loopback_for_tests: bool = False, any_public: bool = False):
        if mode != "read":
            raise ValueError("only read mode exists in version 0.1")
        if allow_loopback_for_tests and os.environ.get("AUSTRINGER_TEST") != "1":
            raise ValueError("allow_loopback_for_tests needs AUSTRINGER_TEST=1")
        self.origins = {_norm_origin(o) for o in origins}
        self.subresource_origins = {_norm_origin(o) for o in subresource_origins}
        self.has_check = any(_norm_origin(o) in self.origins for o in CHECK_ORIGINS)
        self.mode = mode
        self.allow_post = [re.compile(p) for p in allow_post]
        self.allow_loopback = allow_loopback_for_tests
        # open_web: every public origin is listed; the address rules and the method rule still apply in full
        self.any_public = bool(any_public)
        self._login_open = 0
        self._dns = {}

    def open_login_window(self):
        self._login_open += 1

    def close_login_window(self):
        self._login_open = max(0, self._login_open - 1)

    @contextmanager
    def login_window(self):
        """While open, POST to a listed origin is allowed: the login form's own submit."""
        self._login_open += 1
        try:
            yield
        finally:
            self._login_open -= 1

    def decide(self, method: str, url: str, navigation: bool = False) -> Decision:
        try:
            parts = urlsplit(url)
            parts.port  # raises ValueError on a bad port
        except ValueError:
            return Decision(False, "unparseable URL")
        scheme = parts.scheme.lower()
        if scheme in NO_NETWORK_SCHEMES:
            return Decision(True, "no network")
        if scheme not in ("http", "https"):
            return Decision(False, f"scheme {scheme!r} is not allowed")
        if parts.username or parts.password:
            return Decision(False, "credentials in the URL")
        host = (parts.hostname or "").rstrip(".").lower()
        if not host:
            return Decision(False, "no host")
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        o = _origin(parts)
        if self.has_check and scheme == "https" and o[2] == 443 and host.endswith(CHECK_SUBDOMAINS):
            o = _norm_origin("https://challenges.cloudflare.com")
        listed = self.any_public or o in self.origins or (not navigation and o in self.subresource_origins)
        if ip is not None:
            why = blocked_address(ip, self._loopback_ok(o))
            if why:
                return Decision(False, why)
        if not listed:
            return Decision(False, "origin not in the site grant")
        m = method.upper()
        if m in SAFE_METHODS:
            return Decision(True)
        if self.any_public:
            return Decision(False, f"{m} is refused on the open web")
        if o not in self.origins:
            return Decision(False, f"{m} to a sub-resource origin")
        if m == "POST" and self._login_open:
            return Decision(True, "login form")
        if m == "POST" and any(p.search(url) for p in self.allow_post):
            return Decision(True, "allow_post")
        return Decision(False, f"{m} is refused in read mode")

    def _loopback_ok(self, o) -> bool:
        return self.allow_loopback and (self.any_public or o in self.origins)

    async def decide_resolving(self, method, url, navigation=False) -> Decision:
        """decide(), then resolve a host name and refuse if any address it answers is internal."""
        d = self.decide(method, url, navigation)
        if not d.allow or d.reason == "no network":
            return d
        host = (urlsplit(url).hostname or "").rstrip(".").lower()
        try:
            ipaddress.ip_address(host)
            return d
        except ValueError:
            pass
        addrs = self._dns.get(host)
        if addrs is None:
            try:
                infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
            except OSError:
                return Decision(False, "host did not resolve")
            addrs = {i[4][0].split("%")[0] for i in infos}
            self._dns[host] = addrs
        o = _origin(urlsplit(url))
        for a in addrs:
            why = blocked_address(a, self._loopback_ok(o))
            if why:
                return Decision(False, f"{host} resolves to a {why}")
        return d


def _record(s, method, url, reason, navigation, resource_type=None):
    parts = urlsplit(url)
    shown = f"{parts.scheme}://{parts.hostname or ''}{':%d' % parts.port if parts.port else ''}{parts.path}"
    row = {"method": method, "url": shown, "reason": reason, "navigation": navigation}
    if resource_type:
        row["type"] = resource_type
    s.refusals.append(row)
    del s.refusals[:-MAX_REFUSALS]


def check_navigation(s, url):
    """Refuse a top-level navigation the grant does not allow, before the browser is asked."""
    pol = getattr(s, "policy", None)
    if pol is None:
        return
    d = pol.decide("GET", url, navigation=True)
    if not d.allow:
        _record(s, "GET", url, d.reason, True)
        raise Refused(f"navigation refused: {d.reason}")


STATIC_TYPES = {"image", "stylesheet", "font", "media", "script", "manifest", "texttrack", "ping"}
MAX_HOPS = 10
REDIRECT_PAGE = (
    "<!doctype html><meta charset=utf-8><meta name=austringer-redirect content={target_attr}>"
    "<script>location.replace({target_js})</script>"
)


def _redirect_body(target: str) -> str:
    import html
    import json
    return REDIRECT_PAGE.format(target_attr='"%s"' % html.escape(target, quote=True), target_js=json.dumps(target))


def _passthrough_headers(headers: dict) -> dict:
    drop = {"location", "content-length", "content-encoding", "content-type", "transfer-encoding"}
    return {k: v for k, v in headers.items() if k.lower() not in drop}


class BrowserFetch:
    """Let the browser send its own requests on a site with a bot check, and still check every redirect hop.

    A check compares what the page reports with the connection it arrives on, and `route.fetch` sends requests from
    Playwright's own HTTP client, not from Chromium. DevTools' Fetch domain pauses each hop of a redirect as a new
    event (measured 25 December 2026, Chromium 1259), which `context.route` does not show. A frame in its own process
    needs its own guard, and a request that no guard has seen goes the old way, through `route.fetch`.
    """

    def __init__(self, s, policy):
        self.s, self.policy, self.ctx = s, policy, s.context
        self.seen = {}          # page or frame -> {(method, url): how many the guard has paused}
        self.tasks = set()

    def _spawn(self, coro):
        t = asyncio.ensure_future(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    async def start(self):
        self.ctx.on("page", lambda p: self._spawn(self.watch(p)))
        for p in self.ctx.pages:
            await self.watch(p)

    async def watch(self, page):
        page.on("framenavigated", lambda f: f.parent_frame and self._spawn(self.guard(f, f)))
        await self.guard(page, page.main_frame)

    async def guard(self, target, frame):
        try:
            cdp = await self.ctx.new_cdp_session(target)
        except Exception:
            return              # the frame shares its parent's process and its guard, or is gone
        seen = {}
        cdp.on("Fetch.requestPaused", lambda e: self._spawn(self._paused(cdp, seen, e)))
        try:
            await cdp.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})
        except Exception:
            return
        self.seen[frame] = seen

    async def _paused(self, cdp, seen, e):
        req, rid = e["request"], e["requestId"]
        why = None
        if e.get("redirectedRequestId"):
            if e.get("resourceType") in ("Document", "XHR", "Fetch"):
                nav = e["resourceType"] == "Document"
                try:
                    d = await self.policy.decide_resolving(req["method"], req["url"], nav)
                except Exception:
                    d = Decision(False, "policy error")
                if not d.allow:
                    why = f"redirect: {d.reason}"
                    _record(self.s, req["method"], req["url"], why, nav, e["resourceType"].lower())
        else:
            k = (req["method"], req["url"])
            seen[k] = seen.get(k, 0) + 1
        try:
            if why:
                await cdp.send("Fetch.failRequest", {"requestId": rid, "errorReason": "BlockedByClient"})
            else:
                await cdp.send("Fetch.continueRequest", {"requestId": rid})
        except Exception:
            pass                # the page has gone

    def holds(self, request) -> bool:
        """A guard has paused this request, so it will pause its redirects too."""
        try:
            f = request.frame
        except Exception:
            return False
        k = (request.method, request.url)
        while f is not None:
            seen = self.seen.get(f)
            if seen and seen.get(k):
                seen[k] -= 1
                return True
            f = f.parent_frame
        return False


async def install(s, policy: Policy):
    """Install the policy on the session's context. Every request passes through it.

    Chromium follows redirect hops inside its network stack and Playwright does not route them
    (measured 16 December 2026: a 302 to a second server loaded with the route handler never called
    for the hop). So requests that can carry readable content (documents, frames, fetch, XHR) are
    fetched with `max_redirects=0` and each Location is checked here. A document redirect that is
    allowed is answered with a small page that navigates to the target, so the browser issues the
    next hop as a new, routed request. A fetch or XHR redirect is followed here, hop by hop, and the
    final response is returned. Images, styles, fonts, media and scripts are checked on their first
    URL only: their responses are not readable by the page across origins.
    """
    from urllib.parse import urljoin
    s.policy = policy
    ctx = s.context
    own = BrowserFetch(s, policy) if policy.has_check else None
    if own is not None:
        await own.start()

    async def refuse(route, request, url, reason, navigation):
        _record(s, request.method, url, reason, navigation, request.resource_type)
        await route.abort("blockedbyclient")

    async def handler(route, request):
        nav = request.is_navigation_request()
        try:
            d = await policy.decide_resolving(request.method, request.url, nav)
        except Exception:
            d = Decision(False, "policy error")
        if not d.allow:
            return await refuse(route, request, request.url, d.reason, nav)
        if request.resource_type in STATIC_TYPES or d.reason == "no network":
            return await route.continue_()
        if own is not None and own.holds(request):
            return await route.continue_()
        url, method = request.url, request.method
        try:
            resp = await route.fetch(max_redirects=0)
            for _ in range(MAX_HOPS):
                loc = resp.headers.get("location")
                if not (300 <= resp.status < 400 and loc):
                    break
                target = urljoin(url, loc)
                d2 = await policy.decide_resolving("GET", target, nav)
                if not d2.allow:
                    return await refuse(route, request, target, f"redirect: {d2.reason}", nav)
                if nav:
                    return await route.fulfill(status=200, headers={
                        **_passthrough_headers(resp.headers), "content-type": "text/html; charset=utf-8",
                        "cache-control": "no-store"}, body=_redirect_body(target))
                url, method = target, "GET"
                resp = await route.fetch(url=target, method="GET", max_redirects=0)
            else:
                return await refuse(route, request, url, "too many redirects", nav)
            await route.fulfill(response=resp)
        except Exception as e:  # network failure, aborted page, closed context
            _record(s, request.method, request.url, f"fetch failed: {type(e).__name__}", nav)
            try:
                await route.abort("failed")
            except Exception:
                pass

    await ctx.route("**/*", handler)

    async def ws_handler(ws):
        try:
            d = await policy.decide_resolving("GET", ws.url.replace("ws://", "http://", 1).replace("wss://", "https://", 1))
        except Exception:
            d = Decision(False, "policy error")
        if d.allow:
            ws.connect_to_server()
        else:
            _record(s, "WS", ws.url, d.reason, False)
            await ws.close()

    await ctx.route_web_socket("**/*", ws_handler)
    # Service workers can answer requests outside the route handler; the context cannot be created
    # with service_workers="block" because Crawl4AI creates it, so the page never sees the API.
    kill_sw = "Object.defineProperty(Navigator.prototype, 'serviceWorker', {get: () => undefined});"
    await ctx.add_init_script(kill_sw)
    for p in ctx.pages:
        try:
            await p.evaluate(kill_sw)
        except Exception:
            pass
