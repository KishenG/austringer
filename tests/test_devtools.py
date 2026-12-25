"""Script, console, network, resize, media, drag and drop: each works where the grant allows it and is refused
where a secret could leak."""
import asyncio
import http.server
import json
import os
import sys
import tempfile
import threading

os.environ["AUSTRINGER_TEST"] = "1"
os.environ["AUSTRINGER_PROFILES"] = tempfile.mkdtemp(prefix="austringer-prof-")
UPLOADS = os.environ["UPLOAD_DIR"] = tempfile.mkdtemp(prefix="austringer-up-")
sys.path.insert(0, os.path.dirname(__file__))

from chrome import start_chrome
from tharness import check, done
from austringer.handoff import Handoff
from austringer.registry import PoolSource, Registry
from austringer.server import Runtime, build_server
from austringer.sites import GrantError, parse_grant


PAGE = """<!doctype html><body><h1>Fixture</h1>
<button id=card draggable=true>Drag me</button>
<button id=zone style="display:block;margin-top:60px;width:300px;height:120px">Drop here</button>
<script>
console.log('fixture ready'); console.error('fixture broke'); fetch('/api?q=x');
card.addEventListener('dragstart', e => e.dataTransfer.setData('text/plain', 'card'));
zone.addEventListener('dragover', e => e.preventDefault());
zone.addEventListener('drop', e => { e.preventDefault(); const f = e.dataTransfer.files[0];
  zone.textContent = f ? 'file:' + f.name : 'dropped:' + e.dataTransfer.getData('text/plain'); });
</script>"""


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        api = self.path.startswith("/api")
        body = json.dumps({"roles": 2}) if api else PAGE
        self.send_response(200)
        self.send_header("Content-Type", "application/json" if api else "text/html; charset=utf-8")
        self.send_header("X-Fixture", "yes")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


def refused(data):
    try:
        parse_grant(data)
        return ""
    except GrantError as e:
        return str(e)


def write_site(root, name, grant):
    d = os.path.join(root, name)
    os.makedirs(d)
    with open(os.path.join(d, "site.yaml"), "w") as f:
        json.dump(dict(grant, site=name), f)            # JSON is YAML
    with open(os.path.join(d, "TERMS.md"), "w") as f:
        f.write("- Terms URL: https://example.com\n- Date read: 2026-12-25\n- Permitted use: test\n- Decision: allowed\n")


async def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    cred = {"ref": "r", "bound_origin": base}

    check("D1 allow_evaluate beside a credential is refused when the grant is read",
          "credential" in refused({"site": "x", "origins": [base], "credential": cred, "allow_evaluate": True}))
    check("D2 a flag that is not true or false is refused", "allow_console" in refused(
        {"site": "x", "origins": [base], "allow_console": "yes"}))

    sites = tempfile.mkdtemp(prefix="austringer-sites-")
    write_site(sites, "plain", {"origins": [base]})
    write_site(sites, "flagged", {"origins": [base], "allow_evaluate": True, "allow_console": True})
    write_site(sites, "web", {"open_web": True})
    start_chrome(9421)
    handoff = Handoff(base_url="http://127.0.0.1:1")
    reg = Registry(source=PoolSource("http://127.0.0.1:9421"), max_total=4, max_per_agent=4)
    mcp = build_server(Runtime(registry=reg, sites_dir=sites, policy_kwargs={"allow_loopback_for_tests": True},
                               handoff=handoff))

    async def call(tool, **args):
        try:
            res = await mcp.call_tool(tool, args)
            content = res[0] if isinstance(res, tuple) else getattr(res, "content", res)
            text = "".join(getattr(c, "text", "") for c in content)
            return text, bool(getattr(res, "is_error", False) or getattr(res, "isError", False))
        except Exception as e:
            return str(e), True

    async def ref(session, name):
        snap, _ = await call("browser_find", text=name, session=session)
        return snap.split("[ref=")[1].split("]")[0]

    for site in ("plain", "flagged", "web"):
        out, bad = await call("browser_session_open", site=site, session=site)
        assert not bad, out
        out, bad = await call("browser_navigate", url=base + "/?token=abc123&page=2", session=site)
        assert not bad, out
    await asyncio.sleep(1)

    # -- script
    out, bad = await call("browser_evaluate", function="() => 1 + 1", session="plain")
    check("D3 script is refused on a grant that does not allow it", bad and "allow_evaluate" in out, out)
    for site in ("flagged", "web"):
        out, bad = await call("browser_evaluate", function="() => ({n: 1 + 1})", session=site)
        check(f"D4 script runs on the {site} grant", not bad and json.loads(out) == {"n": 2}, out)
    out, bad = await call("browser_evaluate", function="e => e.textContent", ref=await ref("flagged", "Drag me"),
                          session="flagged")
    check("D5 script runs on one element", not bad and "Drag me" in out, out)
    out, bad = await call("browser_request_human", session="flagged")
    check("D6 a person is not asked to type a login where script has run", bad and "script" in out, out)
    out, bad = await call("browser_request_human", session="plain")
    check("D6b and is asked where it has not", not bad and "needs_human" in out, out)
    out, bad = await call("browser_network_requests", session="plain")
    check("D6c requests are not listed while the person holds the page", bad and "HumanInControl" in out, out)
    await call("browser_session_close", session="plain")
    await call("browser_session_open", site="plain", session="plain")
    await call("browser_navigate", url=base + "/?token=abc123&page=2", session="plain")
    await asyncio.sleep(1)
    out, bad = await call("browser_evaluate", function="() => { fetch('/api', {method: 'POST'}).catch(() => 0); return 1 }",
                          session="flagged")
    await asyncio.sleep(0.5)
    out, _ = await call("browser_session_status", session="flagged")
    check("D7 script stays inside the policy: its POST is refused", "POST is refused" in out, out)
    out, bad = await call("browser_evaluate", function="() => { alert('hi'); return 1 }", session="flagged")
    check("D8 a dialog opened by script is reported", not bad and "hi" in out, out)
    await call("browser_handle_dialog", session="flagged")
    await call("browser_session_close", session="flagged")
    await call("browser_session_open", site="flagged", session="flagged")
    await call("browser_navigate", url=base + "/", session="flagged")
    out, _ = await call("browser_request_human", session="flagged")
    await handoff.complete(json.loads(out)["token"])
    out, bad = await call("browser_evaluate", function="() => 1", session="flagged")
    check("D8b script is refused once a person has had the page", bad and "typed" in out, out)
    await call("browser_session_close", session="flagged")
    await call("browser_session_open", site="flagged", session="flagged")

    # -- console
    out, bad = await call("browser_console_messages", session="plain")
    check("D9 the console is refused on a grant that does not allow it", bad and "allow_console" in out, out)
    out, bad = await call("browser_console_messages", session="web")
    check("D10 it lists messages where allowed", "[info] fixture ready" in out and "[error] fixture broke" in out, out)
    out, bad = await call("browser_console_messages", level="error", session="web")
    check("D11 a level leaves out the less severe", "broke" in out and "ready" not in out, out)

    # -- network
    out, bad = await call("browser_network_requests", session="plain")
    check("D12 requests are listed on any grant, with status and type",
          not bad and "[GET]" in out and "/api?q=x => 200 (fetch)" in out, out)
    check("D13 a secret-looking value is removed, others stay", "abc123" not in out and "page=2" in out, out)
    out, bad = await call("browser_network_requests", filter="API", session="plain")
    check("D14 filter keeps matching addresses", "/api" in out and "page=2" not in out, out)
    out, bad = await call("browser_network_request", index=1, session="plain")
    check("D15 headers and bodies are refused outside open_web", bad and "open_web" in out, out)
    out, _ = await call("browser_network_requests", filter="/api", session="web")
    out, bad = await call("browser_network_request", index=int(out.split(".")[0]), session="web")
    d = json.loads(out)
    check("D16 and shown on open_web", d["response-body"] == '{"roles": 2}' and d["response-headers"]["x-fixture"] == "yes", out)

    # -- shape
    out, bad = await call("browser_resize", width=390, height=800, session="web")
    out, _ = await call("browser_evaluate", function="() => innerWidth", session="web")
    check("D17 resize changes the page's width", out == "390", out)
    out, _ = await call("browser_evaluate", function="() => innerWidth", session="flagged")
    check("D18 and not another session's", out != "390", out)
    out, bad = await call("browser_resize", width=90000, height=800, session="web")
    check("D19 an absurd size is refused", bad, out)
    dark = "() => matchMedia('(prefers-color-scheme: dark)').matches"
    await call("browser_emulate_media", colorScheme="dark", session="web")
    out, _ = await call("browser_evaluate", function=dark, session="web")
    check("D20 dark mode is emulated", out == "true", out)
    await call("browser_emulate_media", colorScheme="null", session="web")
    out, _ = await call("browser_evaluate", function=dark, session="web")
    check("D21 and cleared", out == "false", out)

    # -- drag and drop
    out, bad = await call("browser_drag", startRef=await ref("plain", "Drag me"), endRef=await ref("plain", "Drop here"),
                          session="plain")
    snap, _ = await call("browser_snapshot", session="plain")
    check("D22 drag moves one element onto another", not bad and "dropped:card" in snap, out + snap)
    with open(os.path.join(UPLOADS, "cv.txt"), "w") as f:
        f.write("x")
    out, bad = await call("browser_drop", ref=await ref("plain", "dropped:card"),
                          paths=[os.path.join(UPLOADS, "cv.txt")], session="plain")
    snap, _ = await call("browser_snapshot", session="plain")
    check("D23 a file from the upload directory can be dropped", not bad and "file:cv.txt" in snap, out + snap)
    out, bad = await call("browser_drop", ref=await ref("plain", "file:cv.txt"), paths=["/etc/passwd"], session="plain")
    check("D24 any other file is refused", bad and "upload directory" in out, out)

    await reg.close_all()
    srv.shutdown()
    done()


asyncio.run(main())
