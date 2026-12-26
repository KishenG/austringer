"""A person passes a bot check in a plain window: nothing is attached to the browser while they hold it, and the agent
carries on afterwards. The stand-in check refuses a page that shows a trace of Austringer: the policy hides the service worker API, and
a page can see that. What a real check looks at is not known. Needs Xvnc, openbox and noVNC (apt: tigervnc-standalone-server openbox novnc)."""
import asyncio
import atexit
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

os.environ["AUSTRINGER_TEST"] = "1"
os.environ["AUSTRINGER_PROFILES"] = tempfile.mkdtemp(prefix="austringer-prof-")

import aiohttp
from playwright.async_api import async_playwright

from chrome import _die_with_parent, chrome_path
from tharness import check, done
from austringer import devtools, driver, policy, profiles, reader
from austringer.addsite import SiteDrafts
from austringer.handoff import Handoff
from austringer.policy import Policy
from austringer.registry import BrowserAway, Registry
from austringer.sites import load_grant
from austringer.viewer import Viewer
from austringer.window import WindowError, WindowSource, grant_hosts

HERE = os.path.join(os.getcwd(), "tests")
CF = "https://challenges.cloudflare.com"
N=int(os.environ["N"]); SERVICE, VIEW = 3917+N, 9517+N
BIG = "position:fixed;inset:0;width:100%;height:100%;font-size:40px"
CHECK = """<!doctype html><title>Just a moment...</title><script>window._cf_chl_opt = {};
const attached = () => navigator.serviceWorker === undefined;
const early = attached();
for (const t of ['pointerdown','mousedown','mouseup','click','contextmenu','resize','focus','pageshow']) addEventListener(t, e=>{ fetch('/log?'+encodeURIComponent(JSON.stringify([t, Math.round(performance.now()), e.button, e.clientX, e.clientY, innerWidth])));}, true);
function pass() { fetch('/pass?attached=' + (early || attached()), {method: 'POST'}).then(() => location.reload()); }
</script><button style="%s" onclick="pass()">I am human</button>""" % BIG
HOME = "<!doctype html><title>Jobs</title><h1>Job search</h1><p>Twelve jobs</p>"
FORM = "<!doctype html><title>Form</title><input id=q autofocus style='%s'>" % BIG
gets, posts, clean = [], [], []


class Site(http.server.BaseHTTPRequestHandler):
    def _send(self, body, *cookies):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        for c in cookies:
            self.send_header("Set-Cookie", c)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        gets.append(self.path)
        if self.path.startswith("/log"): return self._send("")
        cookie = self.headers.get("Cookie") or ""
        if self.path == "/favicon.ico":   # Chrome asks for it by itself, with the check's cookies
            return self._send("")
        if self.path == "/form":
            return self._send(FORM)
        if "pass=ok" in cookie:
            return self._send(HOME)
        clean.append("__cf_try" not in cookie)
        self._send(CHECK, "__cf_try=1; Path=/")

    def do_POST(self):
        posts.append(self.path)
        ok = self.path == "/pass?attached=false"
        self._send("ok", *(["pass=ok; Path=/; Max-Age=3600"] if ok else []))

    def log_message(self, *a):
        pass


def start_service():
    env = {**os.environ, "CHROME_BIN": chrome_path(), "WINDOW_CHROME_ARGS": "--no-sandbox", "WINDOW_BIND": "127.0.0.1",
           "WINDOW_PORT": str(SERVICE), "WINDOW_MAX": "1"}
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "..", "window", "windowd.py")], env=env,
                         stdout=subprocess.DEVNULL, preexec_fn=_die_with_parent if sys.platform == "linux" else None)
    atexit.register(p.terminate)
    for _ in range(100):
        try:
            return p, json.load(urllib.request.urlopen(f"http://127.0.0.1:{SERVICE}/health", timeout=1))
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("the window service did not start")


def windows():
    return json.load(urllib.request.urlopen(f"http://127.0.0.1:{SERVICE}/health", timeout=5))["windows"]


async def until(cond, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        await asyncio.sleep(0.2)
    return False


async def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    service, _ = start_service()

    check("W1 a window resolves only the grant's hosts, and the check's own names",
          grant_hosts({"origins": ["https://a.example", CF], "subresource_origins": ["https://cdn.example"]})
          == ["*.challenges.cloudflare.com", "a.example", "cdn.example", "challenges.cloudflare.com"])
    async with aiohttp.ClientSession() as web:
        async with web.post(f"http://127.0.0.1:{SERVICE}/sessions", json={"hosts": ["a.example --load-extension=/x"]}) as r:
            check("W2 a host that is not a host name is refused", r.status == 400, r.status)
        async with web.post(f"http://127.0.0.1:{SERVICE}/sessions", json={"hosts": ["127.0.0.1"]}) as r:
            one = f"http://127.0.0.1:{SERVICE}/sessions/" + (await r.json())["id"]
        for host in ("localhost", "127.0.0.1"):
            await (await web.post(one + "/show", json={"url": base.replace("127.0.0.1", host) + "/" + host})).read()
        await until(lambda: "/127.0.0.1" in gets)
        check("W2b a window opens a listed host and no other, with nothing attached",
              "/127.0.0.1" in gets and "/localhost" not in gets, gets)
        await (await web.delete(one)).read()
        clean.clear()

    grant = {"site": "jobs", "origins": [base, CF], "browser": "window"}
    try:
        await Registry().open("a", "main", grant=grant)
        check("W3 without a window service the grant says so", False)
    except WindowError as e:
        check("W3 without a window service the grant says so", "--window" in str(e), e)

    reg = Registry(window=WindowSource(f"http://127.0.0.1:{SERVICE}"))
    h = Handoff(base_url=f"http://127.0.0.1:{VIEW}")
    reg.on_close.append(h.drop_session)
    viewer = Viewer(h, host="127.0.0.1", port=VIEW)
    await viewer.start()

    async def open_(path="/"):
        s = await reg.open("a", "main", site="jobs", identity="default", grant=grant)
        await policy.install(s, Policy(origins=grant["origins"], allow_loopback_for_tests=True))
        devtools.watch(s)
        s.on_attach = [devtools.rewatch]
        await driver.navigate(s, base + path)
        return s

    s = await open_()
    check("W4 the agent meets the check", await s.page.title() == "Just a moment...")
    check("W4b and the check can tell that Austringer is attached", await s.page.evaluate("early || attached()"))
    ua = await s.page.evaluate("[navigator.userAgent, navigator.webdriver]")
    check("W5 in a visible browser with its own user agent", "Headless" not in ua[0] and ua[1] is False, ua)
    tk = await h.request(s, reason="captcha")
    try:
        s.page
        check("W6 Austringer has let go of the browser", False)
    except BrowserAway:
        check("W6 Austringer has let go of the browser", True)
    try:
        await driver.snapshot(s)
        check("W7 and the agent is told to wait", False)
    except driver.HumanInControl:
        check("W7 and the agent is told to wait", True)
    check("W8 the person's check starts from nothing", await until(lambda: len(clean) >= 2) and clean[-1], clean)

    async with async_playwright() as pw:
        b = await pw.chromium.launch(executable_path=chrome_path(), args=["--no-sandbox"])
        phone = await (await b.new_context(viewport={"width": 390, "height": 780}, is_mobile=True, has_touch=True)).new_page()
        await phone.add_init_script("""window.OUT=[];const o=WebSocket.prototype.send;WebSocket.prototype.send=function(d){try{const u=d instanceof ArrayBuffer?new Uint8Array(d):new Uint8Array(d.buffer||[],d.byteOffset||0,d.byteLength||0);if(u[0]!==3)OUT.push([Math.round(performance.now()),[...u.slice(0,40)].join(',')])}catch(e){};return o.call(this,d)};
for(const t of ['touchstart','touchend','touchcancel'])addEventListener(t,e=>OUT.push([Math.round(performance.now()),t,e.target.tagName]),true);""")
        await phone.goto(tk["view"])
        await phone.wait_for_selector("#screen canvas")
        await phone.wait_for_function("document.querySelector('#screen canvas').width < 700")
        size = await phone.evaluate("[innerWidth, document.querySelector('#screen canvas').width]")
        check("W9 the window takes the phone's shape", size[0] == size[1] == 520, size)
        await asyncio.sleep(float(os.environ.get("SETTLE","1.5")))
        if os.environ.get("WINDOW_SHOT"):
            await phone.screenshot(path=os.environ["WINDOW_SHOT"])
        import urllib.parse
        def evs(): return [urllib.parse.unquote(g[5:]) for g in gets if g.startswith("/log")]
        n=len(evs()); t=time.monotonic()
        await phone.touchscreen.tap(195, 500); t=time.monotonic()-t
        ok=await until(lambda: posts, 15)
        print("RESULT tap", ok, "took %.2f"%t, "" if ok else ("before", evs()[:n], "after", evs()[n:]), flush=True)
        if not ok:
            print("WIRE", await phone.evaluate("OUT"), await phone.evaluate("[innerWidth,innerHeight,visualViewport.scale,document.querySelector('#screen canvas').width,document.querySelector('#screen canvas').height,JSON.stringify(document.querySelector('#screen canvas').getBoundingClientRect())]"), flush=True)
            await phone.screenshot(path=f"shots/fail{N}-{int(time.time())}.png")
            await phone.touchscreen.tap(195, 500); print("RESULT second tap", await until(lambda: posts, 5), evs()[n:], flush=True)
        await b.close(); await reg.close_all(); await viewer.stop(); service.terminate(); service.wait(15); os._exit(0)
        check("W10 a tap passes the check, and the page saw nothing attached",
              await until(lambda: posts) and posts == ["/pass?attached=false"], posts)
        await asyncio.sleep(1)
        await phone.click("#done")
        await phone.wait_for_function("document.getElementById('end').textContent.startsWith('Done')")
        check("W11 Done reports the pass", "check passed" in await phone.inner_text("#end"), await phone.inner_text("#end"))
        await phone.goto(tk["view"])
        check("W12 the link is used up", "unknown, used or expired" in await phone.content())
        async with aiohttp.ClientSession() as web:
            async with web.get(tk["view"] + "/novnc/core/rfb.js") as r:
                check("W13 and so are the screen's files", r.status == 404, r.status)

        res = await reader.read(s)
        check("W14 the agent carries on and reads the page", "Twelve jobs" in res.markdown, res.markdown[:200])
        await driver.navigate(s, base + "/")
        check("W15 the pass holds on the next page", await s.page.title() == "Jobs")
        check("W16 the grant's rules are back", await s.page.evaluate(
            "fetch('/x', {method: 'POST'}).then(() => 'sent').catch(() => 'blocked')") == "blocked")
        check("W17 requests are recorded again", base + "/x" in str(devtools.requests(s)))
        check("W18 the pass is stored", profiles.load_state("jobs", "default") is not None)

        # A page with no check keeps what the agent did, and typing on a phone reaches it.
        await driver.navigate(s, base + "/form")
        await s.page.fill("#q", "agent ")
        tk = await h.request(s)
        await phone.goto(tk["view"])
        await phone.wait_for_selector("#screen canvas")
        await asyncio.sleep(1.5)
        await phone.touchscreen.tap(195, 500)
        await phone.click("#kb")
        await phone.keyboard.type("kestrel")
        await phone.keyboard.press("Backspace")
        await asyncio.sleep(1)
        await phone.click("#done")
        await phone.wait_for_function("document.getElementById('end').textContent.startsWith('Done')")
        got = await s.page.input_value("#q")
        check("W19 another page is handed over as it is, and typing works", sorted(got) == sorted("agent kestre"), got)

        # Nobody presses Done.
        h.ttl = 1
        await h.request(s)
        check("W20 an unused link gives the browser back by itself", await until(lambda: s.crawler is not None))
        await driver.snapshot(s)
        h.ttl = 600

        tk = await h.request(s)
        await phone.goto(tk["view"])
        await phone.wait_for_selector("#screen canvas")
        await reg.close("a", "main")
        await phone.wait_for_function("document.getElementById('end').style.display === 'block'")
        check("W21 closing the session ends the view and the window", windows() == 0, windows())
        await b.close()

    s = await open_()
    check("W22 the next session starts with the stored pass", await s.page.title() == "Jobs")
    try:
        await reg.open("a", "second", site="other", identity="default", grant=grant)
        check("W23 a window over the service's limit is refused", False)
    except WindowError as e:
        check("W23 a window over the service's limit is refused", "already open" in str(e), e)
    await reg.close_all()

    sites = tempfile.mkdtemp(prefix="austringer-sites-")
    drafts = SiteDrafts("http://127.0.0.1:1", sites, window=True)
    link = drafts.request("jobs2", {"start_url": "https://jobs.example/", "origins": ["https://jobs.example"],
                                    "subresource_origins": [], "third_party": [{"origin": CF, "kind": "frame"}]})
    drafts.accept(link["view"].rsplit("/", 1)[1], [CF], "", True)
    check("W24 a site added with its check uses the window", load_grant(sites, "jobs2").browser == "window")

    await viewer.stop()
    service.terminate()
    service.wait(15)
    left = subprocess.run(["pgrep", "-f", r"profile --remote-debugging-port=.*austringer|Xvnc.*-desktop austringer"],
                          capture_output=True, text=True).stdout.split()
    check("W25 stopping the service leaves no browser or screen behind", not left, left)
    srv.shutdown()
    done()


asyncio.run(main())
