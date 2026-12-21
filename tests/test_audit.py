import asyncio
import json
import os
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"

from chrome import start_chrome
from fixture_site import serve, USER, PASSWORD
from tharness import check, done
from sitefix import write_site
from austringer.audit import Audit
from austringer.broker import Broker, EnvProvider
from austringer.registry import Registry, PoolSource
from austringer.server import Runtime, build_server


def text_of(res):
    return "".join(getattr(c, "text", "") for c in res.content)


async def main():
    srv, base = serve()
    chrome = start_chrome(9416)
    sites = tempfile.mkdtemp(prefix="austringer-sites-")
    write_site(sites, base)
    logf = tempfile.mktemp(prefix="austringer-audit-")
    rt = Runtime(registry=Registry(source=PoolSource("http://127.0.0.1:9416")), audit=Audit(logf), sites_dir=sites,
                 broker=Broker(EnvProvider({"r": {"username": USER, "password": PASSWORD}})),
                 policy_kwargs={"allow_loopback_for_tests": True})
    mcp = build_server(rt)
    r = await mcp.call_tool("browser_session_open", {"site": "portal-a"})
    check("T1 a session opens on a named site", "portal-a" in text_of(r), text_of(r))
    await mcp.call_tool("browser_navigate", {"url": base + "/login"})
    r = await mcp.call_tool("browser_login", {})
    check("T2 login through the tool surface", "logged_in" in text_of(r) and PASSWORD not in text_of(r), text_of(r))
    r = await mcp.call_tool("browser_read", {})
    check("T3 read returns the logged-in page as markdown", "Senior roles" in text_of(r), text_of(r)[:200])
    r = await mcp.call_tool("browser_snapshot", {})
    check("T3b snapshot carries refs and a provenance line", "[ref=" in text_of(r) and text_of(r).startswith("<!-- austringer:"))
    try:
        await mcp.call_tool("browser_navigate", {"url": "https://evil.example/"})
        refused = False
    except Exception as e:
        refused = "navigation refused" in str(e)
    check("T4 a navigation outside the grant is refused with a readable error", refused)
    r = await mcp.call_tool("browser_session_status", {})
    check("T4b the refusal is listed for review", "origin not in the site grant" in text_of(r), text_of(r))
    try:
        await mcp.call_tool("browser_click", {"ref": "css=#d"})
        selector = False
    except Exception as e:
        selector = "RefOnly" in str(e)
    check("T5 a selector is refused", selector)
    img = await mcp.call_tool("browser_take_screenshot", {})
    check("T5b a screenshot comes back as an image", any(getattr(c, "type", "") == "image" for c in img.content))
    await mcp.call_tool("browser_session_close", {})
    everything = [json.loads(l) for l in open(logf)]
    check("T6a the broker's own events share the trail", any(l.get("event") == "credential_used" for l in everything))
    lines = [l for l in everything if "ms" in l and l.get("tool") != "browser_login" or l.get("tool") == "browser_login" and "ms" in l]
    tools = [l["tool"] for l in lines]
    check("T6 one audit line per call", tools[:3] == ["browser_session_open", "browser_navigate", "browser_login"]
          and len(lines) == 10, tools)
    check("T6b lines carry session, site, tool, class, outcome, ms",
          all({"session", "tool", "class", "outcome", "ms"} <= set(l) for l in lines) and lines[1]["site"] == "portal-a", lines[1])
    raw = open(logf).read()
    check("T6c neither page text nor the password is in the audit file", "Senior roles" not in raw and PASSWORD not in raw)
    check("T6d refused and failed calls are in the trail",
          any(l["tool"] == "browser_navigate" and l["outcome"] == "Refused" for l in lines), lines)
    # the terms gate: no TERMS.md, no session
    os.remove(os.path.join(sites, "portal-a", "TERMS.md"))
    try:
        await mcp.call_tool("browser_session_open", {"site": "portal-a", "session": "x"})
        gated = False
    except Exception as e:
        gated = "TERMS.md is missing" in str(e)
    check("T7 a site without recorded terms cannot be opened", gated)
    await rt.registry.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
