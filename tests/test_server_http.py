import asyncio
import hashlib
import json
import os
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"

import httpx
import uvicorn

from chrome import start_chrome
from fixture_site import serve, USER, PASSWORD
from tharness import check, done
from sitefix import write_site
from austringer.audit import Audit
from austringer.broker import Broker, EnvProvider
from austringer.registry import Registry, PoolSource
from austringer.server import BearerNamespaceMiddleware, Runtime, build_server

HDR = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def rpc(i, method, params=None):
    return {"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}


async def call(client, token, tool, args=None):
    h = dict(HDR)
    if token:
        h["Authorization"] = f"Bearer {token}"
    r = await client.post("/mcp", headers=h, content=json.dumps(rpc(1, "tools/call", {"name": tool, "arguments": args or {}})))
    return r


def body_text(r):
    try:
        data = r.json()
    except ValueError:
        return r.text
    res = data.get("result", {})
    return "".join(c.get("text", "") for c in res.get("content", [])) or json.dumps(data)


async def main():
    srv, base = serve()
    chrome = start_chrome(9417)
    sites = tempfile.mkdtemp(prefix="austringer-sites-")
    write_site(sites, base)
    write_site(sites, base, site="portal-b")
    rt = Runtime(registry=Registry(source=PoolSource("http://127.0.0.1:9417")), audit=Audit(tempfile.mktemp()),
                 sites_dir=sites, broker=Broker(EnvProvider({"r": {"username": USER, "password": PASSWORD}})),
                 policy_kwargs={"allow_loopback_for_tests": True})
    agents = {hashlib.sha256(b"tok-helper").hexdigest(): "helper", hashlib.sha256(b"tok-claude").hexdigest(): "claude"}
    app = BearerNamespaceMiddleware(build_server(rt).streamable_http_app(stateless_http=True, json_response=True), agents)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=9611, log_level="error"))
    task = asyncio.create_task(server.serve())
    for _ in range(50):
        if server.started:
            break
        await asyncio.sleep(0.1)
    async with httpx.AsyncClient(base_url="http://127.0.0.1:9611", timeout=60) as c:
        r = await call(c, None, "browser_session_status")
        check("N1 no token gets 401", r.status_code == 401, r.status_code)
        r = await call(c, "wrong", "browser_session_status")
        check("N2 an unknown token gets 401", r.status_code == 401, r.status_code)
        r = await call(c, "tok-helper", "browser_session_open", {"site": "portal-a"})
        check("N3 a known token opens a session", r.status_code == 200 and "portal-a" in body_text(r), body_text(r))
        await call(c, "tok-helper", "browser_navigate", {"url": base + "/login"})
        r = await call(c, "tok-helper", "browser_login")
        check("N4 login for one agent", "logged_in" in body_text(r), body_text(r))
        r = await call(c, "tok-claude", "browser_snapshot")
        check("N5 another agent has no session of its own", "SessionNotFound" in body_text(r) or "no session" in body_text(r), body_text(r))
        r = await call(c, "tok-claude", "browser_session_open", {"site": "portal-a"})
        check("N5b a second agent cannot take the same site and identity at once", "ProfileBusy" in body_text(r), body_text(r))
        r = await call(c, "tok-claude", "browser_session_open", {"site": "portal-b"})
        await call(c, "tok-claude", "browser_navigate", {"url": base + "/portal"})
        r = await call(c, "tok-claude", "browser_snapshot")
        check("N6 the other agent is not logged in by the first", "Sign in" in body_text(r) and "Senior roles" not in body_text(r), body_text(r)[:200])
        r = await call(c, "tok-helper", "browser_read")
        check("N7 the first agent still is", "Senior roles" in body_text(r), body_text(r)[:200])
        st = await call(c, "tok-claude", "browser_session_status")
        check("N8 status lists only the caller's sessions", '"namespace": "claude"' in body_text(st) and '"helper"' not in body_text(st), body_text(st))
    server.should_exit = True
    await task
    await rt.registry.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
