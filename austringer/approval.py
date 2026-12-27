"""Approved vault login: nothing is read from the vault until a human approves this login.

The agent calls browser_login; with no live grant the broker returns `needs_approval` and an approve
link, and reads nothing. The human opens the link, sees the site, identity,
agent and page, and chooses: approve this login (default), approve this site for 12 hours, or refuse.
A refusal or expiry fills nothing.

First use of a vault item: when the host reports the item is not on its allow-list,
the same page also asks to add it, showing the item's name as the vault holds it; a yes adds it on the host before the login
is granted. The page answers only to the approver, who is known either by a password (gate.py) or by a tailnet identity:
Tailscale Serve puts Tailscale-User-Login on requests from a person, never from a tagged device, and strips copies sent
by a client. Any client can send that header, so it counts only on a connection from the proxy itself (trusted_proxies):
a browser or container that reaches this port directly, such as a Chrome an agent drives, is never the approver.
"""
import html
import ipaddress
import logging
import secrets
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

ONCE = "once"
SITE_12H = "site-12h"
REFUSE = "refuse"
DECISIONS = (ONCE, SITE_12H, REFUSE)


class ApprovalError(Exception):
    pass


@dataclass
class Grant:
    scope: str
    expires: float


class Approvals:
    def __init__(self, base_url: str, ttl_seconds: float = 600.0, site_ttl_seconds: float = 12 * 3600.0,
                 audit=None, clock=time.monotonic, approver_login: Optional[str] = None,
                 require_identity: bool = False, gate=None, proxies=None, devices=None):
        self.base_url = base_url.rstrip("/")
        self.ttl = ttl_seconds
        self.site_ttl = site_ttl_seconds
        self.audit = audit
        self.clock = clock
        self.approver_login = approver_login        # the one Tailscale user who may answer
        self.require_identity = require_identity    # True: with no approver_login configured, nobody may answer
        self.gate = gate                            # a PasswordGate, or None: the other way to be the approver
        self.proxies = trusted_proxies("") if proxies is None else proxies     # who may name the approver in a header
        self.devices = devices      # the approver's own devices, when not every machine signed in as them may answer
        self.allower = None                         # async (ref): adds an item to the host's allow-list
        self._pending = {}      # token -> request dict
        self._grants = {}       # (namespace, site, identity) -> Grant

    def _record(self, **fields):
        if self.audit is not None:
            self.audit.record(**fields)

    def request(self, namespace, site, identity, page_url, allow=None) -> dict:
        """allow: {"ref", "name"} when the vault item is not yet on the host's allow-list."""
        token = secrets.token_urlsafe(24)
        expires = self.clock() + self.ttl
        self._pending[token] = {"namespace": namespace, "site": site, "identity": identity,
                                "page_url": page_url, "expires": expires, "allow": allow}
        return {"token": token, "approve": f"{self.base_url}/a/{token}", "expires_in_s": int(self.ttl)}

    def pending(self, token) -> Optional[dict]:
        req = self._pending.get(token)
        if req is None or req["expires"] < self.clock():
            self._pending.pop(token, None)
            return None
        return req

    async def decide(self, token, decision):
        if decision not in DECISIONS:
            raise ApprovalError(f"unknown decision {decision!r}")
        req = self.pending(token)
        if req is None:
            raise ApprovalError("this approval link is unknown, used or expired")
        allow = req.get("allow")
        if allow and decision != REFUSE:
            if self.allower is None:
                raise ApprovalError("this item cannot be added to the allow-list here")
            try:
                await self.allower(allow["ref"])
            except Exception:
                self._record(event="allow_list_add", site=req["site"], outcome="failed")
                raise ApprovalError("the host did not add the item to the allow-list; try the login again")
            self._record(event="allow_list_add", site=req["site"], outcome="added")
        del self._pending[token]
        key = (req["namespace"], req["site"], req["identity"])
        scope = None
        if decision == ONCE:
            self._grants[key] = Grant(ONCE, self.clock() + self.ttl)
            scope = ONCE
        elif decision == SITE_12H:
            self._grants[key] = Grant(SITE_12H, self.clock() + self.site_ttl)
            scope = SITE_12H
        self._record(event="approval_decided", site=req["site"], identity=req["identity"],
                     namespace=req["namespace"], outcome=decision, scope=scope)
        return {"decision": decision}

    def consume(self, namespace, site, identity) -> bool:
        """True when a live grant covers this login; a one-time grant is spent by this call."""
        key = (namespace, site, identity)
        g = self._grants.get(key)
        if g is None or g.expires < self.clock():
            self._grants.pop(key, None)
            return False
        if g.scope == ONCE:
            del self._grants[key]
        return True


PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Approve a login</title>
<style>body{{font:18px system-ui;margin:1.2rem;max-width:30rem}}button{{font:inherit;padding:.8rem 1rem;
margin:.4rem 0;width:100%}}dd{{margin:0 0 .6rem 0;font-weight:600;word-break:break-all}}dt{{color:#555}}</style>
<h1>Approve a login?</h1>
<dl><dt>Site</dt><dd>{site}</dd><dt>Identity</dt><dd>{identity}</dd><dt>Agent</dt><dd>{namespace}</dd>
<dt>Page</dt><dd>{page}</dd>{first_use}</dl>
<form method=post>
<button name=decision value=once>{once}</button>
<button name=decision value=site-12h>{site12}</button>
<button name=decision value=refuse>Refuse</button></form>"""

FIRST_USE = "<dt>First use</dt><dd>Add the vault item &ldquo;{name}&rdquo; to the allow-list, so Austringer may use it from now on</dd>"


def trusted_proxies(setting: str, routes="/proc/net/route") -> list:
    """The networks whose connections may carry the identity header: addresses or ranges, separated by commas. Empty means
    this machine. `gateway` means the default gateway, which is where a published port's traffic from the host comes
    from inside a container. An unusable value raises, so a typing mistake never opens the pages."""
    return [ipaddress.ip_network(default_gateway(routes) if part == "gateway" else part)
            for part in _parts(setting) or ("127.0.0.0/8", "::1")]


def approver_devices(setting: str) -> Optional[list]:
    """The approver's phone and computers, by address. A server signed in with the approver's own account gets the same
    identity header as their phone, so an agent with a shell there could answer. None (empty) allows them all."""
    return [ipaddress.ip_network(part) for part in _parts(setting)] or None


def _parts(setting: str) -> list:
    return [p.strip() for p in (setting or "").split(",") if p.strip()]


def default_gateway(routes="/proc/net/route") -> str:
    try:
        with open(routes) as f:
            rows = [line.split() for line in f][1:]
        raw = next(r[2] for r in rows if r[1] == r[7] == "00000000" and int(r[3], 16) & 2)
    except (OSError, StopIteration, IndexError):
        raise ValueError("`gateway` needs a Linux default route, and there is none") from None
    return str(ipaddress.ip_address(bytes.fromhex(raw)[::-1]))      # the kernel prints it in little-endian order


def _within(text, networks) -> bool:
    try:
        address = ipaddress.ip_address(text.strip().partition("%")[0])
    except (AttributeError, ValueError):
        return False
    address = getattr(address, "ipv4_mapped", None) or address
    return any(address in net for net in networks)


def _from_proxy(approvals, request) -> bool:
    peer = request.transport.get_extra_info("peername") if request.transport else None
    return _within(peer[0] if peer else None, approvals.proxies)


def _from_device(approvals, request) -> bool:
    """The last address in X-Forwarded-For is the one the proxy itself saw; anything before it came from the client."""
    if approvals.devices is None:
        return True
    seen = ",".join(request.headers.getall("X-Forwarded-For", []))
    return _within(seen.rpartition(",")[2], approvals.devices)


def _authorised(approvals, request):
    """None when the caller may answer, else the refusal text."""
    if approvals.gate is not None and approvals.gate.signed_in(request):
        return None
    want = approvals.approver_login
    if not want and approvals.gate is not None:
        return "sign in first"
    if not want:
        return "approver identity is not configured" if approvals.require_identity else None
    if request.headers.get("Tailscale-User-Login", "") != want:
        return "this page answers only to the approver's own device"
    if not _from_proxy(approvals, request):
        logging.getLogger("austringer").warning(
            "refused the approver's identity header from %s: not in AUSTRINGER_APPROVER_PROXY", request.remote)
        return "this page answers only through the approver's proxy"
    if not _from_device(approvals, request):
        return "this page answers only to the approver's own devices"
    return None


def refusal(approvals, request):
    """None when the caller may go on, else the answer to send: the sign-in page when a password would let them in."""
    from aiohttp import web
    why = _authorised(approvals, request)
    if why is None:
        return None
    if approvals.gate is not None and request.method == "GET":
        return approvals.gate.page(request.path)
    return web.Response(status=403, text=why)


def protect(app, base_url):
    """Browser rules for every page here. A post or a websocket must come from these pages themselves: a cookie, or an
    identity header that a proxy adds, goes along with what any other site makes the approver's browser send. Browsers
    always name the origin on both; a client that is no browser sends none and carries nobody's sign-in."""
    from aiohttp import web

    @web.middleware
    async def same_origin(request, handler):
        origin = request.headers.get("Origin")
        acts = request.method not in ("GET", "HEAD") or "Upgrade" in request.headers
        if acts and origin is not None and origin != own_origin(base_url()):
            return web.Response(status=403, text="this request came from another site")
        return await handler(request)

    async def headers(request, response):
        response.headers["Cache-Control"] = "no-store"
        # not no-referrer: with that a browser sends a form's origin as "null"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"

    app.middlewares.append(same_origin)
    app.on_response_prepare.append(headers)


def own_origin(url: str) -> str:
    """The origin a browser names for this address: lower case, and no port when it is the scheme's own."""
    p = urlsplit(url)
    host = f"[{p.hostname}]" if ":" in (p.hostname or "") else p.hostname
    usual = p.port is None or p.port == {"http": 80, "https": 443}.get(p.scheme)
    return f"{p.scheme}://{host}" + ("" if usual else f":{p.port}")


def add_routes(app, approvals: Approvals):
    """Register the approve page on an aiohttp application (the viewer server hosts it)."""
    from aiohttp import web

    async def show(request):
        if (refused := refusal(approvals, request)) is not None:
            return refused
        req = approvals.pending(request.match_info["token"])
        if req is None:
            return web.Response(status=404, text="This approval link is unknown, used or expired.")
        allow = req.get("allow")
        first_use = FIRST_USE.format(name=html.escape(allow.get("name") or "unnamed item")) if allow else ""
        body = PAGE.format(site=html.escape(req["site"]), identity=html.escape(req["identity"]),
                           namespace=html.escape(req["namespace"]), page=html.escape(req["page_url"]),
                           first_use=first_use,
                           once="Allow it and approve this login" if allow else "Approve this login",
                           site12="Allow it and approve this site for 12 hours" if allow
                           else "Approve this site for 12 hours")
        return web.Response(text=body, content_type="text/html")

    async def decide(request):
        if (refused := refusal(approvals, request)) is not None:
            return refused
        form = await request.post()
        try:
            res = await approvals.decide(request.match_info["token"], form.get("decision", ""))
        except ApprovalError as e:
            return web.Response(status=400, text=str(e))
        return web.Response(text=f"Recorded: {res['decision']}. You can close this page.")

    if approvals.gate is not None:
        app.router.add_post("/login", approvals.gate.login)
    app.router.add_get("/a/{token}", show)
    app.router.add_post("/a/{token}", decide)


def approval_app(approvals: Approvals):
    """An aiohttp application holding only the approve page, for the server process to host."""
    from aiohttp import web
    app = web.Application()
    protect(app, lambda: approvals.base_url)
    if approvals.gate is not None:
        approvals.gate.live = lambda path: approvals.pending(path.rsplit("/", 1)[1]) is not None
    add_routes(app, approvals)
    return app
