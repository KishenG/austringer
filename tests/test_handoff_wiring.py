"""Hand login is wired into the server: make_runtime builds a Handoff beside the approvals, `_serve` hosts the live view
and the approve page on one port, and both answer only to the approver's tailnet identity. No browser is needed."""
import asyncio
import os
import socket

os.environ["AUSTRINGER_TEST"] = "1"

import aiohttp

from tharness import check, done
from austringer import cli
from austringer.handoff import Handoff


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeSession:
    name = "main"
    namespace = "agent-a"
    site = "portal-a"
    identity = "main"
    grant = None
    policy = None
    window = None
    human_in_control = False
    human_until = None


class FakeServer:
    """Stands in for uvicorn's server: serve() makes the requests, then returns."""

    def __init__(self, port, rt, results):
        self.port, self.rt, self.results = port, rt, results

    async def serve(self):
        base = f"http://127.0.0.1:{self.port}"
        ticket = await self.rt.handoff.request(FakeSession(), site="portal-a")
        path = "/v/" + ticket["token"]
        good = {"Tailscale-User-Login": "approver@example.com"}
        async with aiohttp.ClientSession() as cs:
            for name, headers in (("none", {}), ("other", {"Tailscale-User-Login": "other@example.com"}), ("good", good)):
                async with cs.get(base + path, headers=headers) as r:
                    self.results["view-" + name] = r.status
                async with cs.post(base + path + "/done", headers=headers) as r:
                    self.results["done-" + name] = r.status
            async with cs.get(base + "/v/unknown-token", headers=good) as r:
                self.results["view-unknown"] = r.status
            req = self.rt.approvals.request("agent-a", "portal-a", "main", "https://portal-a.example/login")
            async with cs.get(req["approve"].replace(self.rt.approvals.base_url, base), headers=good) as r:
                self.results["approve-good"] = r.status
            async with cs.get(req["approve"].replace(self.rt.approvals.base_url, base)) as r:
                self.results["approve-none"] = r.status
        self.results["ticket"] = ticket


async def main():
    port = free_port()
    os.environ["AUSTRINGER_CRED_COMMAND"] = "true"
    os.environ["AUSTRINGER_APPROVE_URL"] = f"http://127.0.0.1:{port}"
    os.environ["AUSTRINGER_APPROVER_LOGIN"] = "approver@example.com"
    os.environ["AUSTRINGER_APPROVE_BIND"] = f"127.0.0.1:{port}"
    import tempfile
    args = cli.build_parser().parse_args(["--stdio", "--sites", tempfile.mkdtemp(prefix="austringer-sites-")])
    rt = cli.make_runtime(args)
    check("W1 make_runtime builds a Handoff beside the approvals", isinstance(rt.handoff, Handoff), rt.handoff)
    from austringer.cookies import CookieDrop
    check("W1c make_runtime builds the session paste beside the approvals, on the same address",
          isinstance(rt.cookies, CookieDrop) and rt.cookies.base_url == rt.approvals.base_url, rt.cookies)
    from austringer.addsite import SiteDrafts
    check("W1d make_runtime builds the add-a-site page beside the approvals, on the same address and sites folder",
          isinstance(rt.site_drafts, SiteDrafts) and rt.site_drafts.base_url == rt.approvals.base_url
          and rt.site_drafts.sites_dir == args.sites, rt.site_drafts)
    check("W1b closing a session drops its live-view links", rt.handoff.drop_session in rt.registry.on_close,
          rt.registry.on_close)
    check("W2 the live view link is on the approve page's own address",
          rt.handoff is not None and rt.handoff.base_url == rt.approvals.base_url)
    results = {}
    closed = []

    async def close_all():
        closed.append(True)
    rt.registry.close_all = close_all
    await cli._serve(FakeServer(port, rt, results).serve, rt)
    check("W11 sessions are closed, so their state is saved, when the server stops", closed == [True], closed)
    t = results.get("ticket", {})
    check("W3 the link carries a one-time token and a 600 s expiry",
          t.get("view", "").startswith(f"http://127.0.0.1:{port}/v/") and t.get("expires_in_s") == 600, t)
    check("W4 the live view refuses a caller with no identity", results.get("view-none") == 403, results)
    check("W5 the live view refuses another person", results.get("view-other") == 403, results)
    check("W6 the live view answers the approver", results.get("view-good") == 200, results)
    check("W7 Done refuses a caller with no identity or another person",
          results.get("done-none") == 403 and results.get("done-other") == 403, results)
    check("W8 an unknown token is a 404 even for the approver", results.get("view-unknown") == 404, results)
    check("W9 the approve page is still served on the same port",
          results.get("approve-good") == 200 and results.get("approve-none") == 403, results)

    del os.environ["AUSTRINGER_CRED_COMMAND"], os.environ["AUSTRINGER_APPROVER_LOGIN"]
    rt2 = cli.make_runtime(cli.build_parser().parse_args(["--stdio"]))
    check("W10 with no credential command and no approver there is no hand login (fails closed)", rt2.handoff is None)
    done()


asyncio.run(main())
