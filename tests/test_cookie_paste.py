"""Give a site a session from your own browser: a one-time link opens a page with one box; paste the cookie value or
the whole Cookie header, and the site's next session starts signed in. No vault, no terminal, and the agent never sees
the value. The grant names which cookies are kept and the domain each is set on."""
import asyncio
import json
import os
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"
PROFILES = tempfile.mkdtemp(prefix="austringer-prof-")
os.environ["AUSTRINGER_PROFILES"] = PROFILES

import aiohttp

from tharness import check, done
from austringer import profiles
from austringer.approval import Approvals
from austringer.cookies import CookieDrop, CookieError, parse_pasted
from austringer.sites import GrantError, parse_grant
from austringer.viewer import Viewer

PORT = 9514
GRANT = {"site": "forum", "origins": ["https://www.forum.example", "https://old.forum.example", "https://www.captcha.example"],
         "session_cookies": [{"name": "forum_session", "domain": ".forum.example"}]}
VALUE = "eyJhbGciOi.secret-value-123"


class Audit:
    def __init__(self):
        self.rows = []

    def record(self, **f):
        self.rows.append(f)


async def main():
    g = parse_grant(GRANT)
    check("C1 a grant may name its session cookies", g.session_cookies == GRANT["session_cookies"], g.session_cookies)
    for bad, why in ((".captcha.example", "a domain no other origin shares is fine only if an origin is in it"),
                     (".elsewhere.example", "a domain matching no origin is refused")):
        if bad == ".elsewhere.example":
            try:
                parse_grant({**GRANT, "session_cookies": [{"name": "x", "domain": bad}]})
                ok = False
            except GrantError:
                ok = True
            check("C2 a cookie domain that matches no grant origin is refused", ok)
    try:
        parse_grant({**GRANT, "session_cookies": [{"name": "", "domain": ".forum.example"}]})
        ok = False
    except GrantError:
        ok = True
    check("C3 a cookie needs a name", ok)

    spec = GRANT["session_cookies"]
    check("C4 a bare value is taken for the one named cookie", parse_pasted(VALUE, spec) == {"forum_session": VALUE})
    hdr = f"Cookie: theme=dark; forum_session={VALUE}; tracker=abc"
    check("C5 a whole Cookie header keeps only the named cookies", parse_pasted(hdr, spec) == {"forum_session": VALUE})
    for bad in ("", "theme=dark; tracker=abc", "has space inside", "x" * 9000):
        try:
            parse_pasted(bad, spec)
            ok = False
        except CookieError:
            ok = True
        check(f"C6 refused: {bad[:24]!r}", ok)

    audit = Audit()
    appr = Approvals(base_url=f"http://127.0.0.1:{PORT}", approver_login="approver@example.com", require_identity=True)
    drop = CookieDrop(base_url=f"http://127.0.0.1:{PORT}", audit=audit, profiles_base=PROFILES)
    viewer = Viewer(handoff=None, approvals=appr, cookies=drop, host="127.0.0.1", port=PORT)
    await viewer.start()
    t = drop.request(g)
    check("C7 the request returns a one-time link and never a value", t["view"].startswith(f"http://127.0.0.1:{PORT}/c/")
          and t["status"] == "needs_human", t)
    good = {"Tailscale-User-Login": "approver@example.com"}
    async with aiohttp.ClientSession() as http:
        async with http.get(t["view"]) as r:
            check("C8 the page refuses anyone but the approver", r.status == 403, r.status)
        async with http.get(t["view"], headers=good) as r:
            page = await r.text()
            check("C9 the approver sees one paste box naming the site and cookie",
                  r.status == 200 and "<textarea" in page and "forum" in page and "forum_session" in page, page[:200])
        async with http.post(t["view"], data={"cookie": hdr}) as r:
            check("C10 a paste from anyone else is refused", r.status == 403, r.status)
        async with http.post(t["view"], data={"cookie": hdr}, headers=good) as r:
            said = await r.text()
            check("C11 the approver's paste is saved", r.status == 200 and "Saved 1" in said, said)
        async with http.post(t["view"], data={"cookie": hdr}, headers=good) as r:
            check("C12 the link works once", r.status == 404, r.status)
    path = profiles.load_state("forum", "default", PROFILES)
    state = json.load(open(path)) if path else {}
    c = (state.get("cookies") or [{}])[0]
    check("C13 the state file holds the cookie on the grant's domain",
          c.get("name") == "forum_session" and c.get("value") == VALUE and c.get("domain") == ".forum.example"
          and c.get("secure") is True and c.get("path") == "/", c)
    check("C14 the state file is private (0600)", path and oct(os.stat(path).st_mode & 0o777) == "0o600")
    check("C15 the audit row counts cookies and holds no value",
          any(r.get("event") == "session_cookie_saved" and r.get("count") == 1 for r in audit.rows)
          and VALUE not in json.dumps(audit.rows), audit.rows)
    # a second paste replaces the cookie and keeps anything else the state held
    state["cookies"].append({"name": "other", "value": "keep", "domain": "www.forum.example", "path": "/", "expires": -1,
                             "httpOnly": False, "secure": True, "sameSite": "Lax"})
    json.dump(state, open(path, "w"))
    t2 = drop.request(g)
    async with aiohttp.ClientSession() as http:
        async with http.post(t2["view"], data={"cookie": "fresh-value"}, headers=good) as r:
            await r.text()
    state = json.load(open(path))
    names = sorted((c["name"], c["value"]) for c in state["cookies"])
    check("C16 a new paste replaces the old cookie and keeps the rest",
          names == [("forum_session", "fresh-value"), ("other", "keep")], names)
    try:
        drop.request(parse_grant({k: v for k, v in GRANT.items() if k != "session_cookies"}))
        ok = False
    except CookieError:
        ok = True
    check("C17 a site whose grant names no session cookies has no paste link", ok)
    await viewer.stop()
    done()


asyncio.run(main())
