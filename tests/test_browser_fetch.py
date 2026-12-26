"""On a site with a bot check the browser sends its own requests, and a redirect out of the grant is still stopped."""
import asyncio
import http.server
import os
import re
import threading

os.environ["AUSTRINGER_TEST"] = "1"

from playwright.async_api import Route

from chrome import start_chrome
from tharness import check, done
from austringer import driver, policy
from austringer.policy import Policy
from austringer.registry import PoolSource, Registry

CF = "https://challenges.cloudflare.com"
FETCHED = []
real_fetch = Route.fetch


async def counted(self, **kw):
    FETCHED.append(self.request.url)
    return await real_fetch(self, **kw)


Route.fetch = counted
GET = "fetch(%r).then(r => r.text()).catch(() => 'blocked')"


def serve(pages):
    hits, heads = [], {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            heads[self.path] = {k.lower(): v for k, v in self.headers.items()}
            to, body = pages.get(self.path, (None, "none"))
            self.send_response(302 if to else 200)
            if to:
                self.send_header("Location", to)
            self.send_header("Content-Type", "text/html")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body.encode())

        do_POST = do_GET

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    hits.append(heads)
    return hits, srv.server_address[1], srv


async def main():
    out_hits, out, srv_out = serve({"/secret": (None, "SECRET")})
    B = f"http://localhost:{out}"
    f_hits, fport, srv_f = serve({"/frame": (None, "<h1>frame</h1>"), "/leave": (B + "/secret", ""), "/data": (None, "data")})
    F = f"http://localhost:{fport}"
    a_hits, aport, srv_a = serve({"/": (None, "<h1>home</h1>"), "/leave": (B + "/secret", ""), "/hop": ("/hop2", ""),
                                  "/hop2": ("/", ""), "/late": ("/leave", ""), "/data": (None, "data"),
                                  "/framed": (None, f"<iframe src='{F}/frame'></iframe>"),
                                  "/pop": (None, "<a id=a target=_blank href='/leave'>x</a>")})
    A = f"http://127.0.0.1:{aport}"
    chrome = start_chrome(9497)
    reg = Registry(source=PoolSource("http://127.0.0.1:9497"))
    s = await reg.open("a", "main")
    await policy.install(s, Policy(origins=[A, F, CF], allow_loopback_for_tests=True))
    await driver.navigate(s, A + "/")
    check("F1 the page loads", "home" in await s.page.inner_text("body"))
    check("F2 a fetch works", await s.page.evaluate(GET % "/data") == "data")
    await driver.navigate(s, A + "/hop")
    check("F3 redirects inside the grant are followed", s.page.url == A + "/", s.page.url)
    check("F4 and none of it went through Playwright's own client", not FETCHED, FETCHED)
    check("F5 a fetch redirected out of the grant is stopped", await s.page.evaluate(GET % "/leave") == "blocked")
    check("F6 also at the second hop", await s.page.evaluate(GET % "/late") == "blocked")
    for path in ("/leave", "/late"):
        try:
            await driver.navigate(s, A + path)
        except Exception:
            pass
        await asyncio.sleep(0.5)        # the browser's own error page finishes loading
    check("F7 the refusals are recorded", sum(r["url"] == B + "/secret" for r in s.refusals) >= 4, s.refusals)
    await driver.navigate(s, A + "/")
    r = await s.page.evaluate("fetch('/data', {method: 'POST'}).then(r => r.status).catch(() => 'blocked')")
    check("F8 posting is still refused", r == "blocked", r)

    await driver.navigate(s, A + "/framed")
    await asyncio.sleep(0.5)
    frame = next(f for f in s.page.frames if f.url == F + "/frame")
    FETCHED.clear()
    check("F9 a fetch in another site's frame works", await frame.evaluate(GET % "/data") == "data")
    check("F10 and its redirect out of the grant is stopped", await frame.evaluate(GET % "/leave") == "blocked")
    check("F11 the frame's requests are the browser's own", not FETCHED, FETCHED)

    await driver.navigate(s, A + "/pop")
    await s.page.click("#a")
    await asyncio.sleep(1)
    check("F12 a new tab cannot redirect out of the grant either", out_hits.count("/secret") == 0, out_hits)

    s2 = await reg.open("a", "plain")
    await policy.install(s2, Policy(origins=[A], allow_loopback_for_tests=True))
    FETCHED.clear()
    await driver.navigate(s2, A + "/")
    check("F13 a grant with no bot check works as before", FETCHED == [A + "/"], FETCHED)
    await reg.close("a", "plain")

    # A browser of its own, as a pool gives each session: on one shared Chrome, an earlier session's headers reach later pages.
    own_chrome = start_chrome(9496)
    own_reg = Registry(source=PoolSource("http://127.0.0.1:9496"))

    async def versions(name, origins):
        x = await own_reg.open("a", name, grant={"site": "x", "origins": origins})
        await policy.install(x, Policy(origins=origins, allow_loopback_for_tests=True))
        await driver.navigate(x, A + "/data")
        page = await x.page.evaluate("navigator.userAgentData.brands.find(b => b.brand === 'Chromium').version")
        h = a_hits[0]["/data"]
        await own_reg.close("a", name)
        return page, re.search(r"Chrome/(\d+)", h["user-agent"]).group(1), h.get("sec-ch-ua", "")

    page, ua, hint = await versions("own", [A, CF])
    check("F14 with a bot check, the headers and the page name the same version", page == ua and f'"Chromium";v="{page}"' in hint,
          (page, ua, hint))
    check("F15 and the browser does not claim to be Google Chrome", "Google Chrome" not in hint, hint)
    await reg.close_all()
    chrome.terminate()
    own_chrome.terminate()
    for x in (srv_out, srv_f, srv_a):
        x.shutdown()
    done()


asyncio.run(main())
