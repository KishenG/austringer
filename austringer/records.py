"""New since the last run: job records from a per-site extraction schema, minus those seen before.

`sites/<site>/schema.json` is a Crawl4AI `JsonCssExtractionStrategy` schema whose fields are `title`,
`organisation`, `closing_date` and `link`. Each record is identified by a hash of its absolute link (its
title, organisation and closing date when it has no link). The set of hashes lives in the profile volume
next to the site's login state, mode 0600: it holds hashes, not links or titles.
"""
import hashlib
import json
import os
import time
from typing import List, Optional
from urllib.parse import urljoin

from . import profiles, reader
from .sites import GrantError

FIELDS = ("title", "organisation", "closing_date", "link")


def load_schema(sites_dir: Optional[str], site: Optional[str]) -> dict:
    if not sites_dir or not site:
        raise GrantError("new_only needs a session opened on a named site")
    path = os.path.join(sites_dir, site, "schema.json")
    if not os.path.isfile(path):
        raise GrantError(f"{site}: sites/{site}/schema.json is missing; write the extraction schema first")
    schema = json.load(open(path))
    if not isinstance(schema, dict) or not schema.get("baseSelector") or not schema.get("fields"):
        raise GrantError(f"{site}: schema.json needs a baseSelector and fields (a JsonCssExtractionStrategy schema)")
    return schema


def key_of(record: dict) -> str:
    link = (record.get("link") or "").strip()
    basis = link or "|".join((record.get(k) or "").strip() for k in ("title", "organisation", "closing_date"))
    return hashlib.sha256(basis.encode()).hexdigest()[:32]


class Seen:
    def __init__(self, site: str, identity: str, base: Optional[str] = None):
        self.path = os.path.join(os.path.dirname(profiles.state_path(site, identity, base)), "seen.json")
        try:
            self.keys = set(json.load(open(self.path)).get("keys", []))
        except (OSError, ValueError):
            self.keys = set()

    def save(self):
        d = os.path.dirname(self.path)
        os.makedirs(d, mode=0o700, exist_ok=True)
        os.chmod(d, 0o700)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"keys": sorted(self.keys), "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)


def _clean(rec: dict, page_url: str) -> dict:
    out = {k: (str(rec[k]).strip() if rec.get(k) is not None else "") for k in rec}
    if out.get("link"):
        out["link"] = urljoin(page_url, out["link"])
    return out


async def read_new(s, sites_dir: Optional[str], profiles_base: Optional[str] = None) -> dict:
    """Read the current page with the site's schema and return only the records not seen before.
    The records returned are marked seen: the next run reports only what has been added since."""
    schema = load_schema(sites_dir, getattr(s, "site", None))
    res = await reader.read(s, extraction_schema=schema)
    page_url = res.url
    records: List[dict] = [_clean(r, page_url) for r in (res.records or []) if isinstance(r, dict)]
    records = [r for r in records if any(r.get(k) for k in FIELDS)]
    seen = Seen(s.site, s.identity or "default", profiles_base)
    new, repeats = [], 0
    for r in records:
        k = key_of(r)
        if k in seen.keys:
            repeats += 1
        else:
            seen.keys.add(k)
            new.append(r)
    if new:
        seen.save()
    out = {"source": reader.header(page_url).strip(), "total_on_page": len(records), "already_seen": repeats, "new": new}
    if not records:
        out["warnings"] = ["the schema matched no records; the page may have changed, or this is not the list page"]
    return out
