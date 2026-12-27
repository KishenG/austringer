"""An open_web grant reads any public address, read only, with no login and nothing stored (R20)."""
import asyncio
import os
import sys
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"
sys.path.insert(0, os.path.dirname(__file__))

from tharness import check, done
import http.server
import threading

from chrome import start_chrome
from fixture_site import serve
from austringer import policy as pol
from austringer.audit import Audit
from austringer.registry import PoolSource, Registry
from austringer.server import Runtime, build_server
from austringer.sites import GrantError, parse_grant

OPEN = {"site": "web", "open_web": True}


class ToPrivate(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(302)
        self.send_header("Location", "http://10.1.2.3/")
        self.end_headers()

    def log_message(self, *a):
        pass


def refused(data):
    try:
        parse_grant(data)
        return ""
    except GrantError as e:
        return str(e)


async def call(mcp, tool, args):
    try:
        res = await mcp.call_tool(tool, args)
        content = res[0] if isinstance(res, tuple) else getattr(res, "content", res)
        return "".join(getattr(c, "text", "") for c in content), False
    except Exception as e:
        return str(e), True


WORKER = """() => new Promise(done => {
  const w = new Worker(URL.createObjectURL(new Blob([`const s = new WebSocket("ws://127.0.0.1:%d/");
    s.onopen = () => postMessage("open"); s.onerror = () => postMessage("refused")`])));
  w.onmessage = e => done(e.data); setTimeout(() => done("timeout"), 5000)})"""


async def internal_websockets(mcp, rt):
    """WebSockets to an internal address: the page's go through the policy, a worker's only through Chromium's own rule."""
    from aiohttp import web
    reached = []

    async def ws(request):
        w = web.WebSocketResponse()
        await w.prepare(request)
        reached.append(request.path)
        return w
    app = web.Application()
    app.router.add_get("/", ws)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    out, err = await call(mcp, "browser_session_open", {"site": "web", "session": "s1"})
    s = next(x for x in rt.registry.list() if x.name == "s1")
    s.policy.allow_loopback = False                 # as in real use

    async def fake(route):
        await route.fulfill(status=200, content_type="text/html", body="<p>a public page")
    await s.context.route("https://public.example/**", fake)
    await s.page.goto("https://public.example/")
    out, err = await call(mcp, "browser_evaluate", {"session": "s1", "function": WORKER % port})
    check("O7a a worker on a public page cannot reach an internal address", "refused" in out and not reached, (out, reached))
    for host in ("127.0.0.1", "localhost"):
        await call(mcp, "browser_evaluate", {"session": "s1", "function": """() => new Promise(done => {
            const s = new WebSocket("ws://%s:%d/"); s.onmessage = s.onclose = s.onerror = () => done(1)})""" % (host, port)})
        check(f"O7b nor can the page, by {host}", not reached and any(r["method"] == "WS" and host in r["url"] for r in s.refusals), s.refusals[-1:])
    await s.page.goto("about:blank")
    out, err = await call(mcp, "browser_evaluate", {"session": "s1", "function": WORKER % port})
    check("O7c no script runs in an empty tab, where Chromium has no such rule", err and not reached, (out, reached))
    await runner.cleanup()


async def main():
    # -- grant ----------------------------------------------------------------------------
    g = parse_grant(dict(OPEN))
    check("O1a an open_web grant needs no origins list", g.open_web and g.origins == [], g)
    for key, val in [("origins", ["https://a.example"]), ("subresource_origins", ["https://b.example"]),
                     ("allow_post", ["^https://a.example/x$"]),
                     ("credential", {"ref": "vault:x", "bound_origin": "https://a.example"}),
                     ("code_from", {"mail_sender": "a@b.example"}), ("login", {"submit": "button:Go"}),
                     ("session_cookies", [{"name": "sid", "domain": ".a.example"}]),
                     ("logged_in", {"text": "Sign out"}), ("browser", "headful")]:
        why = refused(dict(OPEN, **{key: val}))
        check(f"O2 open_web with {key} is refused, naming it", key in why, why)
    check("O2b open_web must be true or absent", "open_web" in refused({"site": "web", "open_web": "yes"}))
    check("O2c a normal grant still needs origins", "origins" in refused({"site": "x"}))

    # -- policy ---------------------------------------------------------------------------
    p = g.policy()
    check("O1b any public origin is allowed for navigation", p.decide("GET", "https://one.example/a", True).allow)
    check("O1c and for a sub-resource", p.decide("GET", "https://cdn.two.example/x.js").allow)
    check("O3a POST is refused", not p.decide("POST", "https://one.example/form", True).allow)
    with p.login_window():
        check("O3b no login window opens a POST", not p.decide("POST", "https://one.example/login").allow)
    for url in ["http://127.0.0.1/", "http://10.0.0.5/", "http://192.168.1.1/", "http://100.64.0.1/",
                "http://169.254.169.254/latest", "http://[::ffff:10.0.0.1]/"]:
        check(f"O4a {url} is refused", not p.decide("GET", url, True).allow, p.decide("GET", url, True))
    check("O4b credentials in a URL are refused", not p.decide("GET", "https://u:p@one.example/", True).allow)
    check("O4c a non-web scheme is refused", not p.decide("GET", "file:///etc/passwd", True).allow)

    # -- through the browser and the tools ------------------------------------------------
    _, base_a = serve()
    _, base_b = serve()
    hop = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ToPrivate)
    threading.Thread(target=hop.serve_forever, daemon=True).start()
    base_hop = f"http://127.0.0.1:{hop.server_address[1]}"
    chrome = start_chrome(9431)
    sites = tempfile.mkdtemp()
    os.makedirs(os.path.join(sites, "web"))
    with open(os.path.join(sites, "web", "site.yaml"), "w") as f:
        f.write("site: web\nopen_web: true\nmin_interval_seconds: 1\n")
    with open(os.path.join(sites, "web", "TERMS.md"), "w") as f:
        f.write("- Terms URL: n/a\n- Date read: 2026-12-21\n- Permitted use: public pages\n- Decision: allowed\n")
    profiles = tempfile.mkdtemp()
    rt = Runtime(registry=Registry(source=PoolSource("http://127.0.0.1:9431"), profiles_base=profiles), audit=Audit(tempfile.mktemp()), sites_dir=sites,
                 policy_kwargs={"allow_loopback_for_tests": True})
    mcp = build_server(rt)

    out, err = await call(mcp, "browser_session_open", {"site": "web", "session": "s1"})
    check("O1d browser_session_open on web works", not err and "open_web" in out, out)
    out2, err2 = await call(mcp, "browser_session_open", {"site": "web", "session": "s2"})
    check("O6a two sessions on web are open at once (no profile lock)", not err2, out2)

    out, err = await call(mcp, "browser_navigate", {"url": base_a + "/", "session": "s1"})
    check("O1e navigate to a first origin", not err, out)
    out, err = await call(mcp, "browser_read", {"session": "s1"})
    check("O1f read it as markdown", not err and len(out) > 20, out[:200])
    out, err = await call(mcp, "browser_navigate", {"url": base_b + "/", "session": "s2"})
    check("O1g a second origin with no grant of its own", not err, out)

    out, err = await call(mcp, "browser_navigate", {"url": base_hop + "/", "session": "s1"})
    st, _ = await call(mcp, "browser_session_status", {"session": "s1"})
    check("O4d a redirect to a private address is refused at the hop", "private address" in st, st[-400:])

    for tool, args in [("browser_login", {"session": "s1"}), ("browser_request_human", {"session": "s1"}),
                       ("browser_request_session", {"site": "web"})]:
        out, err = await call(mcp, tool, args)
        check(f"O5 {tool} refuses on an open-web session", err and "open" in out.lower(), out)

    await internal_websockets(mcp, rt)
    await call(mcp, "browser_session_close", {"session": "s1"})
    await call(mcp, "browser_session_close", {"session": "s2"})
    stored = [os.path.join(r, f) for r, _, fs in os.walk(profiles) for f in fs]
    check("O6b nothing is stored after close", stored == [], stored)
    await rt.registry.close_all()
    chrome.terminate()
    done()


asyncio.run(main())
