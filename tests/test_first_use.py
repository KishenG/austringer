"""First use of a vault item: the host's allow-list decides whether a login asks
the approver to add the item, a listed login in regular use does not ask again, and the approve page answers only to the approver's own
tailnet identity. The host is faked by a provider that records every call; no real vault is touched."""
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
from austringer.approval import Approvals, approval_app
from austringer.audit import Audit
from austringer.broker import Broker, ProviderError
from austringer.policy import Policy
from austringer.registry import Registry, PoolSource

REF = "11111111-1111-4111-8111-111111111111"


class FakeHost:
    """Stands in for the host wrapper: an allow-list with a last-use freshness flag, and a record of calls."""

    def __init__(self):
        self.listed = False
        self.fresh = False
        self.fail_allow = False
        self.calls = []

    async def status(self, ref):
        self.calls.append(("status", ref))
        if not self.listed:
            return {"listed": False, "name": "Portal <b>login</b>"}
        return {"listed": True, "fresh": self.fresh}

    async def allow(self, ref):
        self.calls.append(("allow", ref))
        if self.fail_allow:
            raise ProviderError("the credential command exited 1")
        self.listed, self.fresh = True, True
        return {"listed": True}

    async def get(self, ref):
        self.calls.append(("get", ref))
        if not self.listed:
            raise ProviderError("the credential command exited 1")
        self.fresh = True
        return {"username": USER, "password": PASSWORD}


async def main():
    srv, base = serve()
    chrome = start_chrome(9411)
    reg = Registry(source=PoolSource("http://127.0.0.1:9411"))
    s = await reg.open("agent-a", "main")
    await policy.install(s, Policy(origins=[base], allow_loopback_for_tests=True))
    grant = {"site": "portal-a", "credential": {"ref": REF, "bound_origin": base},
             "login": {"username": "textbox:Username", "password": "textbox:Password", "submit": "button:Sign in"},
             "logged_in": {"text": "Sign out"}}
    host = FakeHost()
    audit_file = tempfile.mktemp(prefix="austringer-audit-")
    appr = Approvals(base_url="http://127.0.0.1:9500")
    broker = Broker(host, approvals=appr, audit=Audit(audit_file))
    check("F0 the broker hands the approvals the provider's allow call", appr.allower == host.allow)

    async def fresh_login_page():
        await driver.navigate(s, base + "/logout")
        await driver.navigate(s, base + "/login")

    await fresh_login_page()
    r1 = await broker.login(s, grant)
    check("F1 an unlisted item asks first, as a first use, and reads nothing",
          r1["status"] == "needs_approval" and r1.get("first_use") is True
          and [c[0] for c in host.calls] == ["status"], (r1, host.calls))
    check("F2 the pending request carries the vault's name for the item", appr.pending(r1["token"])["allow"]["name"].startswith("Portal"))
    await appr.decide(r1["token"], "refuse")
    check("F3 a refusal adds nothing to the list and reads nothing", not host.listed and "allow" not in [c[0] for c in host.calls]
          and "get" not in [c[0] for c in host.calls], host.calls)

    r2 = await broker.login(s, grant)
    await appr.decide(r2["token"], "once")
    check("F4 approving a first use adds the item on the host, once", [c[0] for c in host.calls].count("allow") == 1, host.calls)
    r3 = await broker.login(s, grant)
    check("F5 the login then runs and reads the credential once",
          r3["status"] == "logged_in" and [c[0] for c in host.calls].count("get") == 1, (r3, host.calls))

    await fresh_login_page()
    n = len(host.calls)
    r4 = await broker.login(s, grant)
    check("F6 a listed login in regular use does not ask again",
          r4["status"] == "logged_in" and [c[0] for c in host.calls[n:]] == ["status", "get"], (r4, host.calls[n:]))

    await fresh_login_page()
    host.fresh = False
    n = len(host.calls)
    r5 = await broker.login(s, grant)
    check("F7 a listed login unused for 30 days asks again", r5["status"] == "needs_approval" and not r5.get("first_use"), r5)
    await appr.decide(r5["token"], "once")
    check("F8 approving it does not touch the allow-list again", "allow" not in [c[0] for c in host.calls[n:]], host.calls[n:])

    # a host that cannot add the item: nothing is granted
    host2 = FakeHost()
    host2.fail_allow = True
    appr2 = Approvals(base_url="http://127.0.0.1:9500")
    b2 = Broker(host2, approvals=appr2, audit=Audit(audit_file))
    await fresh_login_page()
    q = await b2.login(s, grant)
    try:
        await appr2.decide(q["token"], "once")
        raised = False
    except Exception:
        raised = True
    check("F9 when the host cannot add the item, the approval fails and grants nothing",
          raised and not appr2.consume("agent-a", "portal-a", "main") and "get" not in [c[0] for c in host2.calls])
    check("F10 the audit file holds the add and no secret",
          "allow_list_add" in open(audit_file).read() and PASSWORD not in open(audit_file).read())

    # the approve page and the approver's identity
    host3 = FakeHost()
    appr3 = Approvals(base_url="http://127.0.0.1:9502", approver_login="approver@example.test", require_identity=True)
    Broker(host3, approvals=appr3)
    runner = web.AppRunner(approval_app(appr3), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 9502).start()
    req = appr3.request("agent-a", "portal-a", "main", "https://portal-a.example/login",
                        allow={"ref": REF, "name": "Portal <b>login</b>"})
    good = {"Tailscale-User-Login": "approver@example.test"}
    async with aiohttp.ClientSession() as cs:
        async with cs.get(req["approve"]) as resp:
            check("F11 no identity header: the page refuses", resp.status == 403)
        async with cs.get(req["approve"], headers={"Tailscale-User-Login": "someone@example.test"}) as resp:
            check("F12 another user's identity: the page refuses", resp.status == 403)
        async with cs.post(req["approve"], data={"decision": "once"}) as resp:
            check("F13 no identity header: a decision is refused and nothing is allowed",
                  resp.status == 403 and not host3.listed and appr3.pending(req["token"]) is not None)
        async with cs.get(req["approve"], headers=good) as resp:
            page = await resp.text()
            check("F14 the approver sees the first-use line with the name escaped",
                  resp.status == 200 and "allow-list" in page and "Portal &lt;b&gt;login&lt;/b&gt;" in page
                  and "<b>login" not in page and "Allow it and approve this login" in page, page[:300])
        async with cs.post(req["approve"], headers=good, data={"decision": "once"}) as resp:
            check("F15 the approver can approve: the item is added", resp.status == 200 and host3.listed)
    await runner.cleanup()

    # the same header from somewhere other than the proxy: a browser or container that reaches the port directly
    from austringer.approval import approver_devices, trusted_proxies
    appr5 = Approvals(base_url="http://127.0.0.1:9504", approver_login="approver@example.test", require_identity=True,
                      proxies=trusted_proxies("192.0.2.1"))
    runner = web.AppRunner(approval_app(appr5), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 9504).start()
    req = appr5.request("agent-a", "portal-a", "main", "https://portal-a.example/login")
    async with aiohttp.ClientSession() as cs:
        async with cs.get(req["approve"], headers=good) as resp:
            check("F16 the approver's name from an address that is not the proxy: the page refuses", resp.status == 403)
        async with cs.post(req["approve"], headers={**good, "X-Forwarded-For": "192.0.2.1", "Forwarded": "for=192.0.2.1"},
                           data={"decision": "once"}) as resp:
            check("F17 the same for a decision, with a forged forwarding header too",
                  resp.status == 403 and appr5.pending(req["token"]) is not None
                  and not appr5.consume("agent-a", "portal-a", "main"))
        appr5.proxies, appr5.devices = trusted_proxies(""), approver_devices("192.0.2.7, 2001:db8::7")
        for name, seen, want in (("the approver's phone", "192.0.2.7", 200), ("its other address", "2001:db8::7", 200),
                                 ("a server signed in as the approver", "192.0.2.9", 403), ("no address", None, 403),
                                 ("a phone's address the client wrote itself", "192.0.2.7, 192.0.2.9", 403)):
            async with cs.get(req["approve"], headers={**good, **({"X-Forwarded-For": seen} if seen else {})}) as resp:
                check(f"F20 devices named: {name} gets {want}", resp.status == want, resp.status)
    await runner.cleanup()
    with tempfile.NamedTemporaryFile("w", suffix=".route") as f:
        f.write("Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
                "eth1 000014AC 00000000 0001 0 0 0 0000FFFF 0 0 0\neth0 00000000 010012AC 0003 0 0 0 00000000 0 0 0\n")
        f.flush()
        check("F18 `gateway` is the default route's gateway",
              [str(n) for n in trusted_proxies("gateway, 10.0.0.0/8", f.name)] == ["172.18.0.1/32", "10.0.0.0/8"])
    for bad in ("gatewya", "0.0.0.0.0", "10.0.0.1/8"):
        try:
            trusted_proxies(bad)
            check(f"F19 {bad!r} is refused", False)
        except ValueError:
            check(f"F19 {bad!r} is refused", True)

    appr4 = Approvals(base_url="http://127.0.0.1:9503", require_identity=True)
    runner = web.AppRunner(approval_app(appr4), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 9503).start()
    req4 = appr4.request("agent-a", "portal-a", "main", "https://portal-a.example/login")
    async with aiohttp.ClientSession() as cs:
        async with cs.get(req4["approve"], headers=good) as resp:
            check("F16 no approver configured: the page refuses everyone", resp.status == 403)
    await runner.cleanup()

    await reg.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
