import asyncio
import sys

from chrome import start_chrome
from fixture_site import serve, USER, PASSWORD
from tharness import check, done
from austringer.registry import Registry, PoolSource, CapExceeded, ProfileBusy, SessionInUse

URL = "http://127.0.0.1:9401"


async def main():
    srv, base = serve()
    chrome = start_chrome(9401)
    reg = Registry(source=PoolSource(URL), max_total=3, max_per_agent=2)
    a = await reg.open("agent-a", "main")
    b = await reg.open("agent-b", "main")
    await a.page.goto(base + "/login")
    await a.page.locator("input[name=u]").fill(USER)
    await a.page.locator("input[name=p]").fill(PASSWORD)
    await a.page.get_by_role("button", name="Sign in").click()
    await a.page.wait_for_url("**/portal")
    await b.page.goto(base + "/portal")
    check("I1 agent B is not logged in by agent A", b.page.url.endswith("/login"), b.page.url)
    check("I2 sessions have separate contexts", a.context is not b.context)
    await reg.open("agent-a", "second")
    try:
        await reg.open("agent-a", "third")
        capped = False
    except CapExceeded:
        capped = True
    check("I3 per-agent cap of 2 holds", capped)
    await reg.close("agent-a", "second")
    await reg.open("agent-c", "main")
    try:
        await reg.open("agent-d", "main")
        total = False
    except CapExceeded:
        total = True
    check("I4 total cap of 3 holds", total)
    await reg.close("agent-c", "main")
    await reg.open("agent-d", "main")
    check("I5 closing frees a slot", len(reg.list()) == 3)
    await reg.close_all()
    reg2 = Registry(source=PoolSource(URL), max_total=3, max_per_agent=2)
    await reg2.open("agent-a", "main", site="portal-a", identity="user-a")
    try:
        await reg2.open("agent-b", "main", site="portal-a", identity="user-a")
        busy = False
    except ProfileBusy:
        busy = True
    check("I6 one session per site and identity", busy)
    held = await reg2.open("agent-a", "main", site="portal-a", identity="user-a")
    check("I6b the same site under the same name is the same session", held is reg2.get("agent-a", "main"))
    for site, identity in (("web", None), ("portal-a", "user-b")):
        try:
            await reg2.open("agent-a", "main", site=site, identity=identity)
            other = ""
        except SessionInUse as e:
            other = str(e)
        check(f"I6c a name in use is not handed over to {site}/{identity}", "portal-a" in other, other)
    await reg2.close("agent-a", "main")
    await reg2.open("agent-b", "main", site="portal-a", identity="user-a")
    check("I7 closing releases the profile", True)
    await reg2.close_all()
    # expiry: a session older than the hard limit, or idle past the idle limit, is closed
    reg3 = Registry(source=PoolSource(URL), idle_seconds=1.0, hard_seconds=30.0, reap_interval=0.5)
    await reg3.open("agent-a", "main")
    await asyncio.sleep(3.0)
    check("I8 an idle session expires", reg3.list() == [], reg3.list())
    await reg3.close_all()
    # memory guard: refuse a new session when container memory is above the limit
    reg4 = Registry(source=PoolSource(URL), memory_fraction=lambda: 0.95)
    try:
        await reg4.open("agent-a", "main")
        refused = False
    except CapExceeded:
        refused = True
    check("I9 memory guard refuses a session above 80 percent", refused)
    # the defaults the server runs with: four agents at once
    reg5 = Registry(source=PoolSource(URL), memory_fraction=lambda: 0.0)
    opened = []
    for agent in ("agent-a", "agent-b", "agent-c", "agent-d", "agent-e"):
        try:
            await reg5.open(agent, "main")
            opened.append(agent)
        except CapExceeded:
            pass
    check("I10 the default admits four agents at once and refuses a fifth", len(opened) == 4, opened)
    await reg5.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
