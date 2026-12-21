import asyncio
import os
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"
PROFILES = tempfile.mkdtemp(prefix="austringer-prof-")
os.environ["AUSTRINGER_PROFILES"] = PROFILES

from playwright.async_api import async_playwright

from chrome import start_chrome
from fixture_site import serve, USER, PASSWORD, CODE
from tharness import check, done
from austringer import driver, policy, profiles
from austringer.broker import Broker, EnvProvider
from austringer.handoff import Handoff
from austringer.policy import Policy
from austringer.registry import Registry, PoolSource
from austringer.viewer import Viewer

MARKER = {"text": "Sign out"}


async def main():
    srv, base = serve()
    chrome = start_chrome(9410)
    reg = Registry(source=PoolSource("http://127.0.0.1:9410"))
    grant = {"site": "portal-a", "credential": {"ref": "r", "bound_origin": base},
             "login": {"username": "textbox:Username", "password": "textbox:Password", "submit": "button:Sign in"},
             "logged_in": MARKER}
    s = await reg.open("agent-a", "main", site="portal-a", identity="user-a", grant=grant)
    await policy.install(s, Policy(origins=[base], allow_loopback_for_tests=True))
    broker = Broker(EnvProvider({"r": {"username": USER, "password": PASSWORD}}))
    h = Handoff(base_url="http://127.0.0.1:9500", ttl_seconds=60)
    await driver.navigate(s, base + "/login2")
    res = await broker.login(s, grant)
    check("H1 broker reports needs_human", res["status"] == "needs_human" and res["reason"] == "code", res)
    ticket = await h.request(s, site="portal-a")
    check("H2 ticket carries a view url and expiry", ticket["view"].startswith("http://127.0.0.1:9500/v/")
          and ticket["expires_in_s"], ticket)
    try:
        await driver.click(s, "e1")
        held = False
    except driver.HumanInControl:
        held = True
    check("H3 driving is refused while a human holds the page", held)
    await s.page.locator("input[name=u]").fill(USER)
    await s.page.locator("input[name=p]").fill(PASSWORD)
    await s.page.locator("input[name=code]").fill(CODE)
    await s.page.get_by_role("button", name="Sign in").click()
    await s.page.wait_for_url("**/portal")
    out = await h.complete(ticket["token"])
    check("H4 control returns and the marker is present",
          out["status"] == "logged_in" and await profiles.is_logged_in(s, MARKER) and not s.human_in_control, out)
    check("H4b the logged-in state was stored", profiles.load_state("portal-a", "user-a") is not None)
    check("H5 a used token is dead", not h.valid(ticket["token"]))
    # expiry returns control
    t = [0.0]
    h2 = Handoff(base_url="http://127.0.0.1:9500", ttl_seconds=5, clock=lambda: t[0])
    tk = await h2.request(s, site="portal-a")
    t[0] = 6.0
    check("H5b an expired token is dead and control returns", not h2.valid(tk["token"]) and not s.human_in_control)

    # the viewer end to end: a second browser plays the phone, driving the page only through the view
    await reg.close("agent-a", "main")
    s = await reg.open("agent-a", "main", site="portal-a", identity="viewer-test", grant=grant)
    await policy.install(s, Policy(origins=[base], allow_loopback_for_tests=True))
    await driver.navigate(s, base + "/login2")
    h3 = Handoff(base_url="http://127.0.0.1:9500", ttl_seconds=120)
    viewer = Viewer(h3, host="127.0.0.1", port=9500)
    await viewer.start()
    tk = await h3.request(s, site="portal-a")
    async with async_playwright() as p:
        vb = await p.chromium.launch(executable_path=os.environ["CHROME"], args=["--no-sandbox"])
        vp = await vb.new_page(viewport={"width": 900, "height": 700})
        await vp.goto(tk["view"])
        await vp.wait_for_function("document.getElementById('v').src.startsWith('data:image/jpeg')", timeout=15000)
        check("H6 the view shows frames of the page", True)

        async def tap(selector):
            box = await s.page.locator(selector).bounding_box()
            cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            r = await vp.evaluate("(() => { const r = document.getElementById('v').getBoundingClientRect(); return {l: r.left, t: r.top, w: r.width, h: r.height, dw: dev.w, dh: dev.h}; })()")
            await vp.mouse.click(r["l"] + cx * r["w"] / r["dw"], r["t"] + cy * r["h"] / r["dh"])
            await asyncio.sleep(0.4)

        await tap("input[name=u]")
        await vp.keyboard.type(USER)
        await tap("input[name=p]")
        await vp.keyboard.type(PASSWORD)
        await tap("input[name=code]")
        await vp.keyboard.type(CODE)
        await vp.keyboard.press("Enter")
        await s.page.wait_for_url("**/portal", timeout=10000)
        check("H7 typing and Enter through the view logs in", s.page.url.endswith("/portal"), s.page.url)
        await vp.click("#done")
        await vp.wait_for_function("document.getElementById('st').textContent.startsWith('Done')", timeout=10000)
        check("H8 Done through the view returns control and stores the login",
              not s.human_in_control and await profiles.is_logged_in(s, MARKER)
              and profiles.load_state("portal-a", "viewer-test") is not None)
        await vp.goto(tk["view"])
        check("H9 the used link serves nothing", "unknown" in (await vp.inner_text("body")).lower())
        await vb.close()
    await viewer.stop()
    await reg.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
