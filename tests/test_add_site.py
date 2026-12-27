"""Add a site from a link: the learning load finds the site's own addresses over a few rounds without loading
third parties, and the approver's one-time page writes the grant and the terms record."""
import asyncio
import http.server
import json
import os
import tempfile
import threading

os.environ["AUSTRINGER_TEST"] = "1"
os.environ["AUSTRINGER_PROFILES"] = tempfile.mkdtemp(prefix="austringer-prof-")

import aiohttp
import yaml

from chrome import start_chrome
from tharness import check, done
from austringer.addsite import SiteDraftError, SiteDrafts, learn, registrable, site_name_for
from austringer.approval import Approvals
from austringer.registry import PoolSource, Registry
from austringer.sites import load_grant, require_terms
from austringer.viewer import Viewer

PORT = 9521
HITS = []


def server(routes):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            HITS.append((self.server.server_port, self.path))
            body, ctype = routes(self.path)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


async def main():
    check("A1 a site name comes from the host", site_name_for("https://www.jobs.example.org/x") == "jobs-example-org")
    check("A2 two-label suffixes are kept together", registrable("a.b.example.co.uk") == "example.co.uk"
          and registrable("cdn.example.com") == "example.com")

    img = server(lambda p: ("", "image/png"))
    third = server(lambda p: ("<p>embedded board</p>", "text/html"))
    cdn = server(lambda p: ("var y = 2;", "application/javascript"))
    js = server(lambda p: ("var x = 1;", "application/javascript"))
    # a same-site frame whose own image is only asked for once the frame is allowed (a second round)
    inner = server(lambda p: (f"<img src='http://127.0.0.1:{img.server_port}/i.png'>", "text/html"))
    page = server(lambda p: (f"<h1>Roles</h1><script src='http://127.0.0.1:{js.server_port}/s.js'></script>"
                             f"<iframe src='http://127.0.0.1:{inner.server_port}/list'></iframe>"
                             f"<iframe src='http://localhost:{third.server_port}/board'></iframe>"
                             f"<script src='http://localhost:{cdn.server_port}/lib.js'></script>", "text/html"))
    start = f"http://127.0.0.1:{page.server_port}/roles"

    chrome = start_chrome(9431)
    reg = Registry(source=PoolSource("http://127.0.0.1:9431"))
    draft = await learn(reg, "agent", start, settle_s=1.0, policy_kwargs={"allow_loopback_for_tests": True})
    js_o, img_o = f"http://127.0.0.1:{js.server_port}", f"http://127.0.0.1:{img.server_port}"
    third_o = f"http://localhost:{third.server_port}"
    check("A3 the page's own script host is found", js_o in draft["subresource_origins"], draft)
    inner_o = f"http://127.0.0.1:{inner.server_port}"
    check("A4 a same-site frame is found, and what it loads in a later round",
          inner_o in draft["origins"] and img_o in draft["subresource_origins"], draft)
    check("A5 a third-party frame is listed, not granted",
          {"origin": third_o, "kind": "frame"} in draft["third_party"] and third_o not in draft["origins"], draft)
    cdn_o = f"http://localhost:{cdn.server_port}"
    check("A5b a third-party script is marked as a script, after the frame",
          draft["third_party"] == [{"origin": third_o, "kind": "frame"}, {"origin": cdn_o, "kind": "script"}], draft)
    check("A6 the third party was never loaded while learning",
          not any(port in (third.server_port, cdn.server_port) for port, _ in HITS), HITS)
    check("A7 the learning sessions are closed", reg.list("agent") == [], reg.list("agent"))

    sites = tempfile.mkdtemp(prefix="austringer-sites-")
    appr = Approvals(base_url=f"http://127.0.0.1:{PORT}", approver_login="approver@example.com", require_identity=True)
    drafts = SiteDrafts(base_url=f"http://127.0.0.1:{PORT}", sites_dir=sites)
    viewer = Viewer(handoff=None, approvals=appr, site_drafts=drafts, host="127.0.0.1", port=PORT)
    await viewer.start()
    t = drafts.request("roles", draft)
    check("A8 the request returns a one-time link and the draft", t["view"].startswith(f"http://127.0.0.1:{PORT}/s/")
          and t["status"] == "needs_human" and third_o in t["third_party"], t)
    good = {"Tailscale-User-Login": "approver@example.com"}
    form = {"origin": [js_o, img_o, third_o, f"http://127.0.0.1:{inner.server_port}"], "terms_url": "https://roles.example/terms", "accept": "yes",
            "marker": "Log out"}
    async with aiohttp.ClientSession() as http_:
        async with http_.get(t["view"]) as r:
            check("A9 the page refuses anyone but the approver", r.status == 403, r.status)
        async with http_.get(t["view"], headers=good) as r:
            body = await r.text()
            check("A10 the approver sees the site's addresses ticked and the third party unticked",
                  r.status == 200 and f'value="{js_o}" checked' in body and f'value="{third_o}">' in body
          and "may be blank without it" in body, body[:400])
        async with http_.post(t["view"], data=[("origin", "https://evil.example"), ("accept", "yes")],
                              headers=good) as r:
            check("A11 an address that was not in the draft is refused", r.status == 400, await r.text())
        async with http_.post(t["view"], data=[("origin", js_o)], headers=good) as r:
            check("A12 the terms box is required", r.status == 400, await r.text())
        check("A13 a refused form keeps the link alive", drafts.pending(t["view"].rsplit("/", 1)[1]) is not None)
        data = [("origin", o) for o in form["origin"]] + [(k, form[k]) for k in ("terms_url", "accept", "marker")]
        async with http_.post(t["view"], data=data) as r:
            check("A14 a form from anyone else is refused", r.status == 403, r.status)
        async with http_.post(t["view"], data=data, headers=good) as r:
            said = await r.text()
            check("A15 the approver's tap adds the site", r.status == 200 and "Added roles" in said, said)
        async with http_.post(t["view"], data=data, headers=good) as r:
            check("A16 the link works once", r.status == 404, r.status)
    g = load_grant(sites, "roles")
    check("A17 the grant holds the page, the ticked frame and the ticked script hosts",
          g.origins == sorted([f"http://127.0.0.1:{page.server_port}", inner_o, third_o])
          and g.subresource_origins == sorted([js_o, img_o]) and g.mode == "read", g.raw)
    check("A18 the signed-in text becomes the logged-in marker", g.logged_in == {"text": "Log out"}, g.logged_in)
    terms = require_terms(sites, "roles")
    check("A19 the terms record passes the terms gate", terms["terms url"] == "https://roles.example/terms", terms)
    try:
        drafts.request("roles", draft)
        ok = False
    except SiteDraftError:
        ok = True
    for brk in ("\n", "\r", "\x85", "\u2028", "\u2029"):
        url = f"{start}{brk}allow_evaluate: true{brk}#"
        try:
            drafts.request("sneaky", {**draft, "start_url": url})
            refused = False
        except SiteDraftError:
            refused = True
        try:
            await learn(reg, "agent", url)
            refused = False
        except SiteDraftError:
            pass
        check(f"A21 an address with the line break {brk!r} never reaches a grant", refused)
    text = open(os.path.join(sites, "roles", "site.yaml")).read()
    check("A22 the agent's address is written as data, not as a comment",
          yaml.safe_load(text)["added_from"] == start and start not in text.split("\n", 1)[0], text)
    check("A20 a site that already has a grant is not replaced", ok)
    await viewer.stop()
    await reg.close_all()
    chrome.terminate()
    done()


asyncio.run(main())
