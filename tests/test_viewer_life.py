"""The live view's rough edges from a hand sign-in on a phone:
the driven page is phone-sized while a person holds it, a view whose session has gone says so instead of going blank,
and each view leaves a count of taps, scrolls and keys in the audit, never what was typed."""
import asyncio
import json
import os
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"
os.environ["AUSTRINGER_PROFILES"] = tempfile.mkdtemp(prefix="austringer-prof-")

import aiohttp
from playwright.async_api import async_playwright

from chrome import start_chrome
from fixture_site import serve
from tharness import check, done
from austringer import driver, policy
from austringer.handoff import Handoff
from austringer.policy import Policy
from austringer.registry import Registry, PoolSource
from austringer.viewer import Viewer

PORT = 9513
PHONE = {"viewport": {"width": 412, "height": 915}, "device_scale_factor": 2.625, "is_mobile": True, "has_touch": True,
         "user_agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/130 Mobile Safari/537.36"}
SECRET = "typed-in-the-view"


class Audit:
    def __init__(self):
        self.rows = []

    def record(self, **fields):
        self.rows.append(fields)


async def main():
    srv, base = serve()
    chrome = start_chrome(9413)
    reg = Registry(source=PoolSource("http://127.0.0.1:9413"))
    audit = Audit()
    h = Handoff(base_url=f"http://127.0.0.1:{PORT}", ttl_seconds=120, audit=audit)
    reg.on_close.append(h.drop_session)
    grant = {"site": "portal-a", "credential": {"ref": "r", "bound_origin": base}}
    s = await reg.open("agent-a", "main", site="portal-a", identity="life-test", grant=grant)
    await policy.install(s, Policy(origins=[base], allow_loopback_for_tests=True))
    await driver.navigate(s, base + "/login2")
    before = await s.page.evaluate("window.innerWidth")
    viewer = Viewer(h, host="127.0.0.1", port=PORT)
    await viewer.start()
    tk = await h.request(s, site="portal-a")
    async with async_playwright() as p:
        vb = await p.chromium.launch(executable_path=os.environ["CHROME"], args=["--no-sandbox"])
        ctx = await vb.new_context(**PHONE)
        vp = await ctx.new_page()
        await vp.goto(tk["view"])
        await vp.wait_for_function("document.getElementById('v').src.startsWith('data:image/jpeg')", timeout=15000)
        await asyncio.sleep(1.0)
        during = await s.page.evaluate("window.innerWidth")
        check("L1 while the phone holds the view, the driven page is phone-sized", during == 412, (before, during))
        # The first frame can predate the resize; wait for the phone-sized frames to arrive (flaked once on Python 3.10).
        try:
            await vp.wait_for_function("dev.w === 412", timeout=5000)
        except Exception:
            pass
        frame_w = await vp.evaluate("dev.w")
        check("L2 the frames the phone gets are phone-sized too", frame_w == 412, frame_w)

        # taps, a scroll and typing, then Done: the audit counts them and holds none of the text
        box = await s.page.locator("input[name=u]").bounding_box()
        r = await vp.evaluate("(() => { const r = document.getElementById('v').getBoundingClientRect(); "
                              "return {l: r.left, t: r.top, w: r.width, h: r.height, dw: dev.w, dh: dev.h}; })()")
        await vp.touchscreen.tap(r["l"] + (box["x"] + 5) * r["w"] / r["dw"], r["t"] + (box["y"] + 5) * r["h"] / r["dh"])
        await asyncio.sleep(0.4)
        await vp.keyboard.type(SECRET)
        await vp.keyboard.press("Tab")
        await asyncio.sleep(0.4)
        typed = await s.page.locator("input[name=u]").input_value()
        check("L3 the phone-sized page still takes a tap and typing", typed == SECRET, typed)
        await vp.close()
        await asyncio.sleep(1.0)
        after = await s.page.evaluate("window.innerWidth")
        check("L4 when the view closes the driven page goes back to its own size", after == before, (before, after))
        rows = [r for r in audit.rows if r.get("event") == "handoff_view_closed"]
        row = rows[-1] if rows else {}
        check("L5 a closed view leaves one audit row with counts", row.get("taps", 0) >= 1 and row.get("keys", 0) >= 1
              and row.get("text", 0) >= 1, row)
        check("L6 no audit row holds what was typed", SECRET not in json.dumps(audit.rows), audit.rows)

        # the session closes under a live view: the view says so, and the link answers expired
        vp = await ctx.new_page()
        await vp.goto(tk["view"])
        await vp.wait_for_function("document.getElementById('v').src.startsWith('data:image/jpeg')", timeout=15000)
        await reg.close("agent-a", "main")
        try:
            await vp.wait_for_function("document.getElementById('st').textContent.includes('ended')", timeout=8000)
            said = await vp.evaluate("document.getElementById('st').textContent")
        except Exception:
            said = await vp.evaluate("document.getElementById('st').textContent")
        check("L7 a view whose session closed says the session ended", "ended" in said, said)
        check("L8 closing the session kills its link", not h.valid(tk["token"]))
        async with aiohttp.ClientSession() as http:
            async with http.get(tk["view"]) as resp:
                body = await resp.text()
                check("L9 opening a dead link answers expired, not a blank view",
                      resp.status == 404 and "expired" in body, (resp.status, body[:80]))
            async with http.ws_connect(tk["view"] + "/ws") as ws:
                msg = await ws.receive(timeout=5)
                check("L10 the live socket on a dead link answers with an ended message, not a crash",
                      msg.type == aiohttp.WSMsgType.TEXT and json.loads(msg.data).get("t") == "end", msg)
        await vb.close()
    await viewer.stop()
    await reg.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
