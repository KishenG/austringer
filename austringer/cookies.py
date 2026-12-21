"""A session from the owner's own browser: for a site that will not take a sign-in from a driven browser, the owner
pastes the session cookie from a browser where they are signed in. A one-time link opens a page with one box; the
value goes from that page into the site's stored state and never through the agent, the log or the audit.

The site grant names the cookies kept and the domain each is set on (`session_cookies: [{name, domain}]`), and that
domain must cover one of the grant's origins, so a cookie is never handed to another site the grant lists (a captcha
provider, say). The next session on the site starts with it, and a session that ends signed in saves it back.
"""
import json
import re
import secrets
import time
from typing import Optional

from austringer import profiles

MAX_PASTE = 8192
TOKEN = re.compile(r"^[\x21\x23-\x2B\x2D-\x3A\x3C-\x5B\x5D-\x7E]+$")    # RFC 6265 cookie-octet


class CookieError(Exception):
    pass


def parse_pasted(text: str, spec: list) -> dict:
    """The named cookies from a paste: a bare value (when one cookie is named) or a whole Cookie header."""
    text = (text or "").strip()
    if not text:
        raise CookieError("nothing was pasted")
    if len(text) > MAX_PASTE:
        raise CookieError("the paste is too long for a cookie")
    names = [c["name"] for c in spec]
    if text.lower().startswith("cookie:"):
        text = text[7:].strip()
    found = {}
    if "=" in text and (";" in text or text.split("=", 1)[0].strip() in names):
        for part in text.split(";"):
            if "=" not in part:
                continue
            k, v = part.split("=", 1)
            k, v = k.strip(), v.strip().strip('"')
            if k in names:
                found[k] = v
    elif len(names) == 1:
        found[names[0]] = text.strip('"')
    if not found:
        raise CookieError("none of the cookies this site needs (" + ", ".join(names) + ") is in the paste")
    for v in found.values():
        if not TOKEN.match(v):
            raise CookieError("a cookie value cannot hold spaces, commas, semicolons or quotes")
    return found


class CookieDrop:
    def __init__(self, base_url: str, ttl_seconds: float = 600.0, audit=None, profiles_base: Optional[str] = None,
                 clock=time.monotonic):
        self.base_url = base_url.rstrip("/")
        self.ttl = ttl_seconds
        self.audit = audit
        self.profiles_base = profiles_base
        self.clock = clock
        self._tickets = {}      # token -> {"grant", "expires"}

    def request(self, grant) -> dict:
        if not getattr(grant, "session_cookies", None):
            raise CookieError(f"{grant.site}: the site grant names no session_cookies")
        token = secrets.token_urlsafe(24)
        self._tickets[token] = {"grant": grant, "expires": self.clock() + self.ttl}
        self._record(event="session_cookie_requested", site=grant.site, outcome="needs_human")
        return {"status": "needs_human", "reason": "session cookie", "view": f"{self.base_url}/c/{token}",
                "expires_in_s": int(self.ttl)}

    def pending(self, token):
        t = self._tickets.get(token)
        if t is None:
            return None
        if t["expires"] < self.clock():
            self._tickets.pop(token, None)
            return None
        return t["grant"]

    def accept(self, token, text: str) -> int:
        grant = self.pending(token)
        if grant is None:
            raise CookieError("this link is unknown, used or expired")
        found = parse_pasted(text, grant.session_cookies)      # a bad paste keeps the link alive for a retry
        self._tickets.pop(token, None)
        path = profiles.state_path(grant.site, grant.identity, self.profiles_base)
        try:
            with open(path) as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {"cookies": [], "origins": []}
        domains = {c["name"]: c["domain"] for c in grant.session_cookies}
        keep = [c for c in state.get("cookies", []) if c.get("name") not in found]
        # expires -1 stores a session cookie. The stored state is applied on every
        # open, and a signed-in close saves the site's refreshed cookie with its real expiry.
        for name, value in found.items():
            keep.append({"name": name, "value": value, "domain": domains[name], "path": "/", "expires": -1,
                         "httpOnly": True, "secure": True, "sameSite": "Lax"})
        state["cookies"] = keep
        state.setdefault("origins", [])
        profiles.write_state(path, state)
        self._record(event="session_cookie_saved", site=grant.site, identity=grant.identity, count=len(found),
                     outcome="saved")
        return len(found)

    def _record(self, **fields):
        if self.audit is not None:
            self.audit.record(**fields)


def domain_covers(domain: str, origin: str) -> bool:
    from urllib.parse import urlsplit
    host = (urlsplit(origin).hostname or "").lower()
    d = domain.lower().lstrip(".")
    return host == d or host.endswith("." + d)
