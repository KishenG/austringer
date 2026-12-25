"""The live view on a slow link: old pictures never queue up, and a burst of scrolling reaches the page as one scroll."""
import asyncio
import json
import os
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"
os.environ["AUSTRINGER_PROFILES"] = tempfile.mkdtemp(prefix="austringer-prof-")

import aiohttp

from chrome import start_chrome
from tharness import check, done
from austringer.handoff import Handoff
from austringer.registry import PoolSource, Registry
from austringer.viewer import IN_FLIGHT, Viewer

PORT = 9514
MOVING = "<body style='height:20000px'><h1 id=n>0</h1><script>let i=0;setInterval(()=>n.textContent=++i,20)</script>"


async def pictures(ws, seconds, ack):
    got = []
    end = asyncio.get_running_loop().time() + seconds
    while (left := end - asyncio.get_running_loop().time()) > 0:
        try:
            m = await ws.receive(timeout=left)
        except asyncio.TimeoutError:
            break
        if m.type == aiohttp.WSMsgType.BINARY:
            got.append(m.data)
            if ack:
                await ws.send_str('{"t": "ack"}')
    return got


async def main():
    start_chrome(9423)
    reg = Registry(source=PoolSource("http://127.0.0.1:9423"))
    s = await reg.open("a", "main", site="x", identity="i", grant={"site": "x"})
    await s.page.set_content(MOVING)
    h = Handoff(base_url=f"http://127.0.0.1:{PORT}")
    viewer = Viewer(h, host="127.0.0.1", port=PORT)
    await viewer.start()
    tk = await h.request(s)
    async with aiohttp.ClientSession() as http:
        async with http.ws_connect(tk["view"] + "/ws") as ws:
            got = await pictures(ws, 2, ack=False)
            check("F1 a phone that confirms nothing is sent only a few pictures", len(got) == IN_FLIGHT, len(got))
            check("F2 pictures are raw JPEG", all(g[:2] == b"\xff\xd8" for g in got))
            await ws.send_str('{"t": "ack"}')
            got = await pictures(ws, 2, ack=True)
            check("F3 and they flow once it confirms", len(got) > 5, len(got))
            for bad in ("nonsense", "[]", '{"t": "wheel", "x": 1, "y": 1, "dy": "x"}'):
                await ws.send_str(bad)
            await asyncio.sleep(0.3)
            seen = []
            real = viewer._input

            async def slow(cdp, m):
                seen.append(m)
                await asyncio.sleep(0.05)
                await real(cdp, m)
            viewer._input = slow
            for _ in range(100):
                await ws.send_str(json.dumps({"t": "wheel", "x": 100, "y": 100, "dx": 0, "dy": 10}))
            await pictures(ws, 1.5, ack=True)
            check("F4 a burst of scrolls is combined, with nothing lost",
                  len(seen) < 20 and sum(m["dy"] for m in seen) == 1000, (len(seen), sum(m["dy"] for m in seen)))
            check("F5 and moves the page the whole way", await s.page.evaluate("scrollY") == 1000,
                  await s.page.evaluate("scrollY"))
    await viewer.stop()
    await reg.close_all()
    done()


asyncio.run(main())
