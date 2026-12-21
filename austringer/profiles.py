"""Profiles: the logged-in state of one site and identity, kept so a login is reused until the site
expires it. Cookies equal credentials, so the file is mode 0600 in a 0700 directory, on a volume
that is not in git or an off-host backup.
"""
import json
import os
import re
from typing import Optional

SAFE = re.compile(r"^[A-Za-z0-9._-]+$")


def profiles_dir() -> str:
    return os.environ.get("AUSTRINGER_PROFILES", os.path.join(os.getcwd(), "profiles"))


def state_path(site: str, identity: str, base: Optional[str] = None) -> str:
    if not SAFE.match(site) or not SAFE.match(identity):
        raise ValueError("site and identity may hold only letters, digits, dot, dash and underscore")
    return os.path.join(base or profiles_dir(), site, identity, "state.json")


def load_state(site: str, identity: str, base: Optional[str] = None) -> Optional[str]:
    p = state_path(site, identity, base)
    return p if os.path.isfile(p) else None


async def save_state(s, site: str, identity: str, base: Optional[str] = None) -> str:
    path = state_path(site, identity, base)
    write_state(path, await s.context.storage_state())
    return path


def write_state(path: str, state: dict):
    """Write a state file private to the tool's user: directory 0700, file 0600, replaced atomically."""
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o700, exist_ok=True)
    os.chmod(d, 0o700)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(state, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


_LS_SCRIPT = """(items => { try { for (const [k, v] of Object.entries(items)) localStorage.setItem(k, v); } catch (e) {} })"""


async def apply_state(context, path: str):
    """Put a stored state into a fresh context: cookies now, local storage when a page of that
    origin loads. Public API only (Crawl4AI's own storage_state option does not reach an isolated
    context on a shared browser)."""
    with open(path) as f:
        state = json.load(f)
    if state.get("cookies"):
        await context.add_cookies(state["cookies"])
    for o in state.get("origins", []):
        items = {i["name"]: i["value"] for i in o.get("localStorage", [])}
        if items:
            origin = json.dumps(o["origin"])
            await context.add_init_script(
                f"if (location.origin === {origin}) {_LS_SCRIPT}({json.dumps(items)});")


async def is_logged_in(s, marker: Optional[dict]) -> bool:
    if not marker:
        return False
    page = s.page
    if "text" in marker:
        return await page.get_by_text(marker["text"]).count() > 0
    if "url_contains" in marker:
        return marker["url_contains"] in page.url
    return False


async def save_on_close(s, base: Optional[str] = None):
    """Registry close hook: store the state only when the logged-in marker is present."""
    if not (s.site and s.identity and s.grant):
        return
    marker = s.grant.get("logged_in") if isinstance(s.grant, dict) else getattr(s.grant, "logged_in", None)
    if await is_logged_in(s, marker):
        await save_state(s, s.site, s.identity, base)
