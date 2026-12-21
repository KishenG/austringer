"""The live view on a phone: a tap on the
view must click the driven page, and typing after a tap must reach the focused field. A phone-sized emulated touch
device plays the phone; the page behind the view is the login fixture."""
import asyncio
import os
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"
os.environ["AUSTRINGER_PROFILES"] = tempfile.mkdtemp(prefix="austringer-prof-")

from playwright.async_api import async_playwright

from chrome import start_chrome
from fixture_site import serve
from tharness import check, done
from austringer import driver, policy
from austringer.handoff import Handoff
from austringer.policy import Policy
from austringer.registry import Registry, PoolSource
from austringer.viewer import Viewer

PORT = 9512
PHONE = {"viewport": {"width": 412, "height": 915}, "device_scale_factor": 2.625, "is_mobile": True, "has_touch": True,
         "user_agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/130 Mobile Safari/537.36"}


async def main():
    srv, base = serve()
    chrome = start_chrome(9411)
    reg = Registry(source=PoolSource("http://127.0.0.1:9411"))
    grant = {"site": "portal-a", "credential": {"ref": "r", "bound_origin": base}}
    s = await reg.open("agent-a", "main", site="portal-a", identity="phone-test", grant=grant)
    await policy.install(s, Policy(origins=[base], allow_loopback_for_tests=True))
    await driver.navigate(s, base + "/login2")
    h = Handoff(base_url=f"http://127.0.0.1:{PORT}", ttl_seconds=120)
    viewer = Viewer(h, host="127.0.0.1", port=PORT)
    await viewer.start()
    tk = await h.request(s, site="portal-a")
    async with async_playwright() as p:
        vb = await p.chromium.launch(executable_path=os.environ["CHROME"], args=["--no-sandbox"])
        ctx = await vb.new_context(**PHONE)
        vp = await ctx.new_page()
        await vp.goto(tk["view"])
        await vp.wait_for_function("document.getElementById('v').src.startsWith('data:image/jpeg')", timeout=15000)

        async def tap(selector):
            box = await s.page.locator(selector).bounding_box()
            cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            r = await vp.evaluate("(() => { const r = document.getElementById('v').getBoundingClientRect(); "
                                  "return {l: r.left, t: r.top, w: r.width, h: r.height, dw: dev.w, dh: dev.h}; })()")
            await vp.touchscreen.tap(r["l"] + cx * r["w"] / r["dw"], r["t"] + cy * r["h"] / r["dh"])
            await asyncio.sleep(0.5)

        await tap("input[name=u]")
        focused = await s.page.evaluate("document.activeElement && document.activeElement.name")
        check("T1 a touch tap on the view focuses the field under it", focused == "u", focused)
        await vp.keyboard.type("someone")
        await asyncio.sleep(0.5)
        value = await s.page.locator("input[name=u]").input_value()
        check("T2 typing after the tap reaches that field", value == "someone", value)
        await tap("input[name=p]")
        focused = await s.page.evaluate("document.activeElement && document.activeElement.name")
        check("T3 a second tap moves focus to the next field", focused == "p", focused)
        await vb.close()
    await viewer.stop()
    await reg.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
