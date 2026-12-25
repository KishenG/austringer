"""A person can pass a bot check in the live view. The check here stands in for a Cloudflare interstitial: a page that
posts as it loads, and needs that post answered before the person's click counts."""
import asyncio
import http.server
import os
import tempfile
import threading

os.environ["AUSTRINGER_TEST"] = "1"
os.environ["AUSTRINGER_PROFILES"] = tempfile.mkdtemp(prefix="austringer-prof-")

from chrome import start_chrome
from tharness import check, done
from austringer import driver, policy, profiles
from austringer.addsite import SiteDrafts, learn
from austringer.handoff import Handoff
from austringer.policy import Policy
from austringer.registry import PoolSource, Registry
from austringer.sites import load_grant

CHECK = """<!doctype html><title>Just a moment...</title><h1>Performing security verification</h1><p id=st>waiting</p>
<button id=b disabled onclick="fetch('/cdn-cgi/challenge-platform/pass', {method: 'POST'}).then(() => location.reload())">I am human</button>
<script>window._cf_chl_opt = {};
fetch('/cdn-cgi/challenge-platform/start', {method: 'POST'}).then(() => { b.disabled = false; st.textContent = 'ready' })
  .catch(() => { st.textContent = 'broken' })</script>"""
HOME = """<!doctype html><title>Jobs</title><h1>Job search</h1>"""
EMBEDS = """<!doctype html><title>Home</title><script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script>"""


class Site(http.server.BaseHTTPRequestHandler):
    def _send(self, body, cookie=False):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        if cookie:
            self.send_header("Set-Cookie", "pass=ok; Path=/; Max-Age=3600")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        if self.path == "/embeds":
            return self._send(EMBEDS)
        self._send(HOME if "pass=ok" in (self.headers.get("Cookie") or "") else CHECK)

    def do_POST(self):
        self._send("ok", cookie=self.path.endswith("/pass"))

    def log_message(self, *a):
        pass


async def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    start_chrome(9422)
    reg = Registry(source=PoolSource("http://127.0.0.1:9422"))
    h = Handoff(base_url="http://127.0.0.1:1")

    async def open_():
        s = await reg.open("a", "main", site="jobs", identity="default", grant={"site": "jobs", "origins": [base]})
        await policy.install(s, Policy(origins=[base], allow_loopback_for_tests=True))
        await driver.navigate(s, base + "/")
        await asyncio.sleep(0.5)
        return s

    s = await open_()
    check("B1 the check breaks while no person is there", await s.page.inner_text("#st") == "broken")
    tk = await h.request(s, reason="captcha")
    await s.page.wait_for_function("document.getElementById('st').textContent !== 'waiting'")
    check("B2 the hand-over starts the check again, and it loads", await s.page.inner_text("#st") == "ready")
    out = await h.complete(tk["token"])
    check("B3 leaving without passing is reported as not passed", out["status"] == "check_not_passed", out)
    check("B3b and nothing is stored", profiles.load_state("jobs", "default") is None)

    tk = await h.request(s, reason="captcha")
    await s.page.click("#b:not([disabled])")
    await s.page.wait_for_selector("text=Job search")
    out = await h.complete(tk["token"])
    check("B4 passing is recognised with no signed-in marker", out["status"] == "check_passed", out)
    check("B5 posting is closed again", not s.policy.decide("POST", base + "/x").allow)
    await reg.close("a", "main")
    s = await open_()
    check("B6 the next session starts past the check", await s.page.title() == "Jobs", await s.page.title())

    tk = await h.request(s, reason="login")
    out = await h.complete(tk["token"])
    check("B7 with no check and no marker, a login is still not claimed", out["status"] == "not_logged_in", out)
    await reg.close("a", "main")

    draft = await learn(reg, "a", base + "/embeds", rounds=1, settle_s=0.5, policy_kwargs={"allow_loopback_for_tests": True})
    sites = tempfile.mkdtemp(prefix="austringer-sites-")
    d = SiteDrafts("http://127.0.0.1:1", sites)
    token = d.request("jobs", draft)["view"].rsplit("/", 1)[1]
    origin = "https://challenges.cloudflare.com"
    d.accept(token, [origin], "", True)
    check("B8 a ticked bot check is saved where its frame may load", origin in load_grant(sites, "jobs").origins,
          load_grant(sites, "jobs"))
    await reg.close_all()
    srv.shutdown()
    done()


asyncio.run(main())
