import asyncio
import os
import stat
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

MARKER = {"text": "Sign out"}


async def main():
    srv, base = serve()
    chrome = start_chrome(9409)
    reg = Registry(source=PoolSource("http://127.0.0.1:9409"))
    grant = {"site": "portal-a", "credential": {"ref": "r", "bound_origin": base},
             "login": {"username": "textbox:Username", "password": "textbox:Password", "submit": "button:Sign in"},
             "logged_in": MARKER}
    s1 = await reg.open("agent-a", "main", site="portal-a", identity="user-a", grant=grant)
    await driver.navigate(s1, base + "/login")
    res = await Broker(EnvProvider({"r": {"username": USER, "password": PASSWORD}})).login(s1, grant)
    check("S0 the fixture login worked", res["status"] == "logged_in", res)
    path = await profiles.save_state(s1, site="portal-a", identity="user-a")
    check("S1 state file is mode 0600", stat.S_IMODE(os.stat(path).st_mode) == 0o600)
    check("S2 directory is mode 0700", stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode) == 0o700)
    os.remove(path)
    await reg.close("agent-a", "main")           # closing while logged in stores the state again
    check("S2b closing a logged-in session stores its state", os.path.isfile(path))
    s2 = await reg.open("agent-a", "main", site="portal-a", identity="user-a", grant=grant)
    await driver.navigate(s2, base + "/portal")
    check("S3 a new session starts logged in", await profiles.is_logged_in(s2, MARKER))
    await driver.navigate(s2, base + "/logout")
    await reg.close("agent-a", "main")           # logged out: the stale state is not rewritten from this session
    os.remove(path)
    s3 = await reg.open("agent-a", "other", site="portal-a", identity="second", grant=grant)
    await driver.navigate(s3, base + "/portal")
    check("S4 without state the marker is absent", not await profiles.is_logged_in(s3, MARKER))
    await reg.close("agent-a", "other")
    check("S5 a session that is not logged in stores nothing", profiles.load_state("portal-a", "second") is None)
    try:
        profiles.state_path("../etc", "x")
        traversal = False
    except ValueError:
        traversal = True
    check("S6 a site name cannot climb out of the profiles directory", traversal)
    await reg.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
