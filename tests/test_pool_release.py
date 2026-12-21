"""A closed session must release its connection to the shared Chromium.

Found live on 18 December 2026: the pool's sockpuppet starts one Chrome per websocket connection, and a closed
Austringer session left its connection open, so six closed sessions filled a six-slot pool. Crawl4AI disconnects from an
external CDP browser on close only when `cdp_cleanup_on_close` is set. A local Chromium hides the leak (a spare
connection costs nothing there), so this test counts established TCP connections to the debugging port.
"""
import asyncio

from chrome import start_chrome
from tharness import check, done
from austringer.registry import Registry, PoolSource

PORT = 9431


def established_to(port: int) -> int:
    n = 0
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            rows = open(path).read().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            f = row.split()
            if f[3] == "01" and int(f[2].rsplit(":", 1)[1], 16) == port:   # rem_address port, ESTABLISHED
                n += 1
    return n


async def settle(want: int, tries: int = 40) -> int:
    for _ in range(tries):
        got = established_to(PORT)
        if got == want:
            return got
        await asyncio.sleep(0.25)
    return established_to(PORT)


async def main():
    chrome = start_chrome(PORT)
    base = await settle(0, 4)
    reg = Registry(source=PoolSource(f"http://127.0.0.1:{PORT}"))
    await reg.open("agent-a", "main")
    check("R1 an open session holds a connection", established_to(PORT) > base, established_to(PORT))
    await reg.close("agent-a", "main")
    after_one = await settle(base)
    check("R2 closing releases the connection", after_one == base, f"{after_one} vs {base}")
    for i in range(4):
        await reg.open("agent-a", f"s{i}")
        await reg.close("agent-a", f"s{i}")
    after_many = await settle(base)
    check("R3 four more open and close cycles leave none behind", after_many == base, f"{after_many} vs {base}")
    chrome.terminate()
    done()


asyncio.run(main())
