"""A successful login stores its state at once: the marker was a URL that is true only on
the page the login lands on, so a session that read other pages before closing stored nothing and the next session
had to log in again. The state is written when the marker is confirmed, not left to the session's last page."""
import asyncio
import os
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"
PROFILES = tempfile.mkdtemp(prefix="austringer-prof-")
os.environ["AUSTRINGER_PROFILES"] = PROFILES

from chrome import start_chrome
from fixture_site import serve, USER, PASSWORD
from tharness import check, done
from austringer import driver, profiles
from austringer.broker import Broker, EnvProvider
from austringer.registry import Registry, PoolSource

MARKER = {"url_contains": "/portal"}      # true only on the landing page, as with a ?logged_in=1 marker


async def main():
    srv, base = serve()
    chrome = start_chrome(9413)
    reg = Registry(source=PoolSource("http://127.0.0.1:9413"))
    grant = {"site": "portal-a", "credential": {"ref": "r", "bound_origin": base},
             "login": {"username": "textbox:Username", "password": "textbox:Password", "submit": "button:Sign in"},
             "logged_in": MARKER}
    s1 = await reg.open("agent-a", "main", site="portal-a", identity="user-a", grant=grant)
    await driver.navigate(s1, base + "/login")
    res = await Broker(EnvProvider({"r": {"username": USER, "password": PASSWORD}})).login(s1, grant)
    check("L0 the fixture login worked", res["status"] == "logged_in", res)
    check("L1 the state is stored as soon as the login succeeds", profiles.load_state("portal-a", "user-a") is not None)
    await driver.navigate(s1, base + "/jobs")
    check("L2 the marker is gone from the page the session ends on", not await profiles.is_logged_in(s1, MARKER))
    await reg.close("agent-a", "main")
    check("L3 closing off the marker page keeps the stored state", profiles.load_state("portal-a", "user-a") is not None)
    s2 = await reg.open("agent-a", "main", site="portal-a", identity="user-a", grant=grant)
    await driver.navigate(s2, base + "/portal")
    check("L4 a new session starts logged in", await profiles.is_logged_in(s2, MARKER), s2.page.url)
    await reg.close_all()
    # the login is stored where the session's own registry keeps logins, never in the default folder
    own = tempfile.mkdtemp(prefix="austringer-own-")
    reg2 = Registry(source=PoolSource("http://127.0.0.1:9413"), profiles_base=own)
    s3 = await reg2.open("agent-b", "main", site="portal-b", identity="user-a", grant=grant)
    await driver.navigate(s3, base + "/login")
    await Broker(EnvProvider({"r": {"username": USER, "password": PASSWORD}})).login(s3, grant)
    check("L5 the login is stored in the registry's own folder", profiles.load_state("portal-b", "user-a", own) is not None)
    check("L6 and not in the default folder", profiles.load_state("portal-b", "user-a") is None)
    await reg2.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
