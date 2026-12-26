"""Client of the window service (window/windowd.py): plain Chrome windows that stay open while nothing is attached.

A bot check can refuse a browser that an automation client is attached to, even when a person ticks the box. In a
session whose grant says `browser: window`, Austringer lets go of the browser for the hand-over and connects again
when the person is done.
"""
from typing import Optional
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout
from crawl4ai import BrowserConfig

from austringer.policy import CHECK_ORIGINS

START_S = 60


class WindowError(Exception):
    """The window service refused, or could not be reached."""


def grant_hosts(grant: dict) -> list:
    """The hosts a person's window may resolve: the grant's own, and the check's sub-names when it lists the check."""
    origins = [*(grant.get("origins") or []), *(grant.get("subresource_origins") or [])]
    hosts = {(urlsplit(o).hostname or "").lower() for o in origins}
    for o in CHECK_ORIGINS & {o.rstrip("/") for o in origins}:
        hosts.add("*." + urlsplit(o).hostname)
    return sorted(h for h in hosts if h)


class Window:
    def __init__(self, base: str, wid: str):
        self.url = f"{base}/sessions/{wid}"
        self.ws_url = "ws" + self.url[len("http"):]
        self.novnc = f"{base}/novnc"

    def browser_config(self) -> BrowserConfig:
        # The window's own profile and its own user agent: an isolated context would not hold what the person did.
        return BrowserConfig(headless=False, verbose=False, browser_mode="custom", cdp_url=self.ws_url + "/cdp",
                             create_isolated_context=False, cdp_cleanup_on_close=True, user_agent="")

    async def show(self, url: str):
        await _call("POST", self.url + "/show", {"url": url})

    async def end(self):
        try:
            await _call("DELETE", self.url)
        except WindowError:
            pass                    # already gone, or the service will end it as idle


class WindowSource:
    def __init__(self, base_url: str):
        if urlsplit(base_url).scheme != "http":
            raise ValueError("the window service address starts with http://")
        self.base = base_url.rstrip("/")

    async def create(self, grant: dict) -> Window:
        return Window(self.base, (await _call("POST", self.base + "/sessions", {"hosts": grant_hosts(grant)}))["id"])


async def _call(method: str, url: str, body: Optional[dict] = None) -> dict:
    try:
        async with ClientSession(timeout=ClientTimeout(total=START_S)) as http:
            async with http.request(method, url, json=body) as r:
                if r.status != 200:
                    raise WindowError(f"the window service answered {r.status}: {(await r.text())[:200]}")
                return await r.json()
    except (ClientError, TimeoutError, OSError) as e:
        raise WindowError(f"the window service could not be reached ({type(e).__name__})") from None
