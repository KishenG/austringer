import asyncio
import os
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"

import aiohttp
from aiohttp import web

from chrome import start_chrome
from fixture_site import serve, USER, PASSWORD
from tharness import check, done
from austringer import driver, policy
from austringer.approval import Approvals, add_routes
from austringer.audit import Audit, read_events
from austringer.broker import Broker, EnvProvider
from austringer.policy import Policy
from austringer.registry import Registry, PoolSource

LOGFILE = tempfile.mktemp(prefix="austringer-audit-")


async def main():
    srv, base = serve()
    chrome = start_chrome(9408)
    reg = Registry(source=PoolSource("http://127.0.0.1:9408"))
    s = await reg.open("agent-a", "main")
    await policy.install(s, Policy(origins=[base], allow_loopback_for_tests=True))
    grant = {"site": "portal-a", "credential": {"ref": "vault:portal-a", "bound_origin": base},
             "login": {"username": "textbox:Username", "password": "textbox:Password", "submit": "button:Sign in"},
             "logged_in": {"text": "Sign out"}}
    audit = Audit(LOGFILE)
    appr = Approvals(base_url="http://127.0.0.1:9500", ttl_seconds=600)
    calls = []
    provider = EnvProvider({"vault:portal-a": {"username": USER, "password": PASSWORD}},
                           on_read=lambda ref: calls.append(ref))
    broker = Broker(provider, approvals=appr, audit=audit)
    await driver.navigate(s, base + "/login")
    res = await broker.login(s, grant)
    check("A1 no grant: needs_approval and the vault is not read", res["status"] == "needs_approval" and calls == [], res)
    check("A2 the reply carries an approve link and no secret",
          res["approve"].startswith("http://127.0.0.1:9500/a/") and PASSWORD not in repr(res))
    await appr.decide(res["token"], "refuse")
    again = await broker.login(s, grant)
    check("A3 refused: still nothing read", again["status"] == "needs_approval" and calls == [], again)
    try:
        await appr.decide(res["token"], "once")
        replay = False
    except Exception:
        replay = True
    check("A3b a used approval link is dead", replay)
    await appr.decide(again["token"], "once")
    res2 = await broker.login(s, grant)
    check("A4 approved once: logged in, one vault read", res2["status"] == "logged_in" and calls == ["vault:portal-a"], res2)
    await driver.navigate(s, base + "/login")
    spent = await broker.login(s, grant)
    check("A5 a one-time grant is spent", spent["status"] == "needs_approval", spent)
    await appr.decide(spent["token"], "site-12h")
    await broker.login(s, grant)
    await driver.navigate(s, base + "/logout")
    await driver.navigate(s, base + "/login")
    res3 = await broker.login(s, grant)
    check("A6 a 12 hour site grant covers the next login", res3["status"] == "logged_in", res3)
    check("A7 audit has request, decision and use lines",
          {"approval_requested", "approval_decided", "credential_used"} <= read_events(LOGFILE), read_events(LOGFILE))
    check("A7b the audit file holds no secret", PASSWORD not in open(LOGFILE).read())
    # expiry
    t = [0.0]
    appr2 = Approvals(base_url="http://127.0.0.1:9500", ttl_seconds=10, clock=lambda: t[0])
    r = appr2.request("agent-a", "portal-a", "default", base + "/login")
    t[0] = 11.0
    try:
        await appr2.decide(r["token"], "once")
        expired = False
    except Exception:
        expired = True
    check("A8 an expired link cannot approve", expired)
    # the approve page over HTTP
    appr3 = Approvals(base_url="http://127.0.0.1:9501")
    app = web.Application()
    add_routes(app, appr3)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 9501).start()
    r = appr3.request("agent-a", "portal-a", "default", "https://portal-a.example/login?x=<b>")
    async with aiohttp.ClientSession() as cs:
        async with cs.get(r["approve"]) as resp:
            page = await resp.text()
        check("A9 the approve page names site, identity and agent, escaped",
              "portal-a" in page and "agent-a" in page and "<b>" not in page and "&lt;b&gt;" in page)
        async with cs.post(r["approve"], data={"decision": "once"}) as resp:
            check("A9b posting a decision records it", resp.status == 200 and appr3.consume("agent-a", "portal-a", "default"))
        async with cs.get(r["approve"]) as resp:
            check("A9c the link is dead after use", resp.status == 404)
    await runner.cleanup()
    await reg.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
