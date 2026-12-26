"""Site grants: `sites/<site>/site.yaml`, one file per portal. A grant holds no secret."""
import os
import re
from dataclasses import dataclass, field
from typing import Optional

import yaml

from austringer.policy import Policy


class GrantError(ValueError):
    pass


@dataclass
class SiteGrant:
    site: str
    origins: list
    subresource_origins: list = field(default_factory=list)
    mode: str = "read"
    allow_post: list = field(default_factory=list)
    credential: Optional[dict] = None
    login: Optional[dict] = None
    logged_in: Optional[dict] = None
    code_from: Optional[dict] = None
    identity: str = "default"
    min_interval_seconds: float = 0.0
    browser: str = "headless"
    session_cookies: list = field(default_factory=list)
    open_web: bool = False
    raw: dict = field(default_factory=dict)

    def policy(self, **kw) -> Policy:
        return Policy(self.origins, self.subresource_origins, self.mode, self.allow_post,
                      any_public=self.open_web, **kw)


# An open_web grant reads any public address, so nothing that logs in, posts, stores or widens it may sit beside it.
OPEN_WEB_FORBIDDEN = ("origins", "subresource_origins", "allow_post", "credential", "login", "code_from",
                      "session_cookies", "logged_in", "browser")


def parse_grant(data: dict, expect_site: Optional[str] = None) -> SiteGrant:
    if not isinstance(data, dict):
        raise GrantError("a site grant is a mapping")
    open_web = data.get("open_web", False)
    if open_web not in (True, False):
        raise GrantError("open_web is true or absent")
    if open_web:
        bad = [k for k in OPEN_WEB_FORBIDDEN if k in data]
        if bad:
            raise GrantError(f"an open_web grant may not carry {', '.join(bad)}")
        data = dict(data, origins=[])
    for key in ("site", "origins"):
        if key not in data:
            raise GrantError(f"site grant is missing {key!r}")
    if expect_site and data["site"] != expect_site:
        raise GrantError(f"grant names site {data['site']!r} but lives in {expect_site!r}")
    if data.get("mode", "read") != "read":
        raise GrantError("only mode: read exists in version 0.1")
    cred = data.get("credential")
    if cred:
        if not cred.get("ref") or not cred.get("bound_origin"):
            raise GrantError("credential needs ref and bound_origin")
        if "password" in cred or "username" in cred:
            raise GrantError("a grant holds a credential reference, never the value")
    for flag in ("allow_evaluate", "allow_console"):
        if data.get(flag, False) not in (True, False):
            raise GrantError(f"{flag} is true or false")
    if data.get("allow_evaluate") and cred:
        raise GrantError("a grant with a credential cannot allow_evaluate: page script could read the password")
    browser = data.get("browser", "headless")
    if browser not in ("headless", "headful", "window"):
        raise GrantError("browser is headless, headful or window")
    cookies = data.get("session_cookies") or []
    if not isinstance(cookies, list):
        raise GrantError("session_cookies is a list of {name, domain}")
    from austringer.cookies import domain_covers
    for c in cookies:
        if not isinstance(c, dict) or not c.get("name") or not c.get("domain"):
            raise GrantError("each session cookie needs a name and a domain")
        if not any(domain_covers(c["domain"], o) for o in data["origins"]):
            raise GrantError(f"session cookie {c['name']!r}: domain {c['domain']!r} covers none of the grant's origins")
    marker = data.get("logged_in") or {}
    if "wait_s" in marker:
        try:
            ok = float(marker["wait_s"]) > 0
        except (TypeError, ValueError):
            ok = False
        if not ok:
            raise GrantError("logged_in.wait_s is a number of seconds above 0")
    return SiteGrant(
        site=data["site"], origins=list(data["origins"]),
        subresource_origins=list(data.get("subresource_origins", [])), mode=data.get("mode", "read"),
        allow_post=list(data.get("allow_post", [])), credential=cred, login=data.get("login"),
        logged_in=data.get("logged_in"), code_from=data.get("code_from"),
        identity=data.get("identity", "default"),
        min_interval_seconds=float(data.get("min_interval_seconds", 0)), browser=browser, session_cookies=cookies,
        open_web=bool(open_web), raw=data)


def load_grant(sites_dir: str, site: str) -> SiteGrant:
    path = os.path.join(sites_dir, site, "site.yaml")
    with open(path) as f:
        return parse_grant(yaml.safe_load(f), expect_site=site)


def require_terms(sites_dir: str, site: str) -> dict:
    """The portal terms gate: no site opens until `sites/<site>/TERMS.md` records the terms URL,
    the date read, the permitted use, and the owner's decision, and the decision is `allowed`."""
    path = os.path.join(sites_dir, site, "TERMS.md")
    if not os.path.isfile(path):
        raise GrantError(f"{site}: sites/{site}/TERMS.md is missing; read the portal's terms and record them first")
    fields = {}
    with open(path) as f:
        for line in f:
            m = re.match(r"^\s*[-*]?\s*\**(Terms URL|Date read|Permitted use|Decision)\**\s*:\s*(.+?)\s*$", line, re.I)
            if m:
                fields[m.group(1).lower()] = m.group(2).strip("* ")
    missing = [k for k in ("terms url", "date read", "permitted use", "decision") if not fields.get(k)]
    if missing:
        raise GrantError(f"{site}: TERMS.md is missing {', '.join(missing)}")
    if fields["decision"].lower() != "allowed":
        raise GrantError(f"{site}: the recorded decision is {fields['decision']!r}, not 'allowed'")
    return fields
