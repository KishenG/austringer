"""Add a site from a link: learn which origins a page needs, then let the approver write the grant with one tap.

The learning load is the same deny-by-default policy as any session. It starts with only the link's own origin
and, for up to a few rounds, adds the origins that belong to the same site (same registrable domain) and loads
again, so a site's own script and frame hosts are found without a card for each. Third-party origins are never
loaded while learning: they are listed for the approver, unticked. The learning session has no site and no
identity, so it reads no stored login and stores none.

The approver's page shows the draft. Only origins from the draft can be ticked, so a forged form cannot add an
origin the learning load did not see. Allowing it writes `sites/<site>/site.yaml` and `sites/<site>/TERMS.md`.
"""
import asyncio
import datetime
import os
import re
import secrets
import time
import uuid
from typing import Optional
from urllib.parse import urlsplit

import yaml

from austringer import driver, policy

SITE_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
# Public suffixes of two labels that are common enough to matter. A heuristic, not the Public Suffix List:
# a miss only means a same-site origin is listed as third-party, for the approver to tick.
TWO_LABEL_SUFFIXES = {
    "co.uk", "org.uk", "ac.uk", "gov.uk", "me.uk", "ltd.uk", "plc.uk", "com.au", "net.au", "org.au", "co.nz",
    "co.jp", "co.za", "com.br", "com.cn", "co.in", "co.kr", "com.mx", "com.sg", "com.tr", "co.il", "com.hk",
}
# What a third-party origin was asked for, most needed first: a frame or script usually carries the page.
KINDS = {"script": "script", "fetch": "script", "xhr": "script", "eventsource": "script", "websocket": "script",
         "stylesheet": "style", "font": "style", "image": "image", "media": "image"}
RANK = {"frame": 0, "script": 1, "style": 2, "image": 3, "other": 4}
LEARN_ROUNDS = 4
SETTLE_SECONDS = 3.0
DRAFT_TTL = 1800.0


class SiteDraftError(ValueError):
    pass


def one_line(text: str) -> bool:
    """Printable text only: no line break of any kind, so it cannot end a line of a file it is written to."""
    return text.isprintable()


def origin_of(url: str) -> str:
    if not one_line(url):
        raise SiteDraftError("an address is one line of printable text")
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise SiteDraftError("give an http or https address")
    default = {"http": 80, "https": 443}[p.scheme]
    port = f":{p.port}" if p.port and p.port != default else ""
    return f"{p.scheme}://{p.hostname.lower()}{port}"


def registrable(host: str) -> str:
    labels = host.lower().rstrip(".").split(".")
    n = 3 if ".".join(labels[-2:]) in TWO_LABEL_SUFFIXES else 2
    return ".".join(labels[-n:])


def site_name_for(url: str) -> str:
    host = urlsplit(url).hostname or ""
    if host.startswith("www."):
        host = host[4:]
    name = re.sub(r"[^a-z0-9-]+", "-", host.lower()).strip("-")[:63]
    if not SITE_NAME.fullmatch(name):
        raise SiteDraftError("cannot make a site name from this address; pass one")
    return name


async def learn(registry, namespace: str, url: str, rounds: int = LEARN_ROUNDS, settle_s: float = SETTLE_SECONDS,
                policy_kwargs: Optional[dict] = None) -> dict:
    """Load the page with a growing same-site grant and return what it needed."""
    start = origin_of(url)
    home = registrable(urlsplit(start).hostname)
    origins, subresources = {start}, set()
    third = {}                                    # origin -> "frame" or "subresource"
    for _ in range(rounds):
        name = f"learn-{uuid.uuid4().hex[:8]}"
        s = await registry.open(namespace, name)
        try:
            await policy.install(s, policy.Policy(origins, subresources, **(policy_kwargs or {})))
            try:
                await driver.navigate(s, url)
            except Exception:
                pass                              # a page that fails part way still shows what it asked for
            await asyncio.sleep(settle_s)
            refused = list(s.refusals)
        finally:
            await registry.close(namespace, name)
        grew = False
        for r in refused:
            try:
                o = origin_of(r["url"])
            except SiteDraftError:
                continue
            if o in origins or o in subresources:
                continue                          # granted already: a refused POST, not a missing address
            frame = bool(r.get("navigation"))
            if registrable(urlsplit(o).hostname) == home:
                target = origins if frame else subresources
                if o not in target:
                    target.add(o)
                    grew = True
            else:
                # a bot check is seen here only as a script, because its frame never got to load
                kind = "frame" if frame or o in policy.CHECK_ORIGINS else KINDS.get(r.get("type"), "other")
                if RANK[kind] < RANK.get(third.get(o), 99):
                    third[o] = kind
        if not grew:
            break
    subresources -= origins
    listed = sorted(third.items(), key=lambda kv: (RANK[kv[1]], kv[0]))
    return {"start_url": url, "start_origin": start, "origins": sorted(origins), "subresource_origins": sorted(subresources),
            "third_party": [{"origin": o, "kind": k} for o, k in listed]}


class SiteDrafts:
    """One-time links to the approver's add-a-site page."""

    def __init__(self, base_url: str, sites_dir: Optional[str], ttl_seconds: float = DRAFT_TTL, audit=None,
                 clock=time.monotonic, window: bool = False):
        self.window = window            # a window service is configured: a site with a bot check uses it
        self.base_url = base_url.rstrip("/")
        self.sites_dir = sites_dir
        self.ttl = ttl_seconds
        self.audit = audit
        self.clock = clock
        self._tickets = {}

    def exists(self, site: str) -> bool:
        return os.path.exists(os.path.join(self.sites_dir, site))

    def request(self, site: str, draft: dict) -> dict:
        if not self.sites_dir:
            raise SiteDraftError("no sites directory is configured")
        origin_of(draft["start_url"])         # refused here too: the address reaches the grant file
        if not SITE_NAME.fullmatch(site):
            raise SiteDraftError("a site name is lower case letters, digits and hyphens")
        if self.exists(site):
            raise SiteDraftError(f"{site} already has a grant; change it by hand")
        token = secrets.token_urlsafe(24)
        self._tickets[token] = {"site": site, "draft": draft, "expires": self.clock() + self.ttl}
        self._record(event="site_requested", site=site, outcome="needs_human")
        return {"status": "needs_human", "reason": "new site", "site": site, "view": f"{self.base_url}/s/{token}",
                "expires_in_s": int(self.ttl), "origins": draft["origins"],
                "subresource_origins": draft["subresource_origins"],
                "third_party": [t["origin"] for t in draft["third_party"]]}

    def pending(self, token: str) -> Optional[dict]:
        t = self._tickets.get(token)
        if t is None:
            return None
        if t["expires"] < self.clock():
            self._tickets.pop(token, None)
            return None
        return t

    def accept(self, token: str, ticked: list, terms_url: str, accepted: bool, marker: str = "") -> str:
        t = self.pending(token)
        if t is None:
            raise SiteDraftError("this link is unknown, used or expired")
        if not accepted:
            raise SiteDraftError("tick the terms box to add the site")
        site, draft = t["site"], t["draft"]
        if self.exists(site):
            raise SiteDraftError(f"{site} already has a grant")
        offered = {o: "frame" for o in draft["origins"]}
        offered.update({o: "subresource" for o in draft["subresource_origins"]})
        offered.update({x["origin"]: "frame" if x["kind"] == "frame" else "subresource" for x in draft["third_party"]})
        ticked = set(ticked)
        if ticked - set(offered):
            raise SiteDraftError("an address was not in the draft")
        start = origin_of(draft["start_url"])
        origins = sorted({start} | {o for o in ticked if offered[o] == "frame"})
        subresources = sorted({o for o in ticked if offered[o] == "subresource"} - set(origins))
        marker = (marker or "").strip()
        if len(marker) > 100 or not one_line(marker):
            raise SiteDraftError("the signed-in text is one short line")
        terms_url = (terms_url or "").strip() or start
        if not one_line(terms_url) or len(terms_url) > 500:
            raise SiteDraftError("the terms address is one line")
        grant = {"site": site, "origins": origins}
        if subresources:
            grant["subresource_origins"] = subresources
        grant["mode"] = "read"
        if self.window and policy.CHECK_ORIGINS & set(origins):
            grant["browser"] = "window"
        if marker:
            grant["logged_in"] = {"text": marker}
        self._tickets.pop(token, None)
        folder = os.path.join(self.sites_dir, site)
        os.makedirs(folder, mode=0o755)
        today = datetime.date.today().isoformat()
        with open(os.path.join(folder, "site.yaml"), "w") as f:
            f.write(f"# Added on {today} with the add-a-site page.\n")
            yaml.safe_dump({**grant, "added_from": draft["start_url"]}, f, sort_keys=False)     # data, never a comment
        with open(os.path.join(folder, "TERMS.md"), "w") as f:
            f.write(f"# {site}\n\n- Terms URL: {terms_url}\n- Date read: {today}\n"
                    f"- Permitted use: reading pages for the owner, as the owner, at a human pace\n"
                    f"- Decision: allowed\n\nRecorded by the approver on the add-a-site page.\n")
        self._record(event="site_added", site=site, outcome="ok")
        return site

    def _record(self, **kw):
        if self.audit is not None:
            self.audit.record(**kw)
