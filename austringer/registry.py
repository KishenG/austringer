"""Registry: one Crawl4AI crawler per agent session, caps, expiry and the profile lock.

Why one crawler per session: two session ids on one crawler share one browser context (cookies
included), so isolation is a crawler with its own isolated context. The driver
acts on the page that crawler owns; the reader reads the same page with js_only.
"""
import asyncio
import logging
import os
import time
import uuid
from typing import Callable, Optional

from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig

from austringer import policy, profiles
from austringer.policy import CHECK_ORIGINS
from austringer.window import WindowError, WindowSource

log = logging.getLogger("austringer.registry")


class CapExceeded(Exception):
    """A session cap (total, per agent, or memory) would be exceeded."""


class SessionInUse(Exception):
    """The session name is taken by a session on another site."""


class ProfileBusy(Exception):
    """The site profile is held by another session; one session per (site, identity)."""


class SessionNotFound(KeyError):
    pass


class BrowserAway(Exception):
    """Austringer has let go of this session's browser so that a person can use it with nothing attached."""


class PoolSource:
    """Attach to a shared Chromium over CDP; each session gets its own isolated context."""

    def __init__(self, cdp_url: str):
        self.cdp_url = cdp_url

    def browser_config(self, storage_state: Optional[str] = None, headful: bool = False,
                       own_identity: bool = False) -> BrowserConfig:
        # headful: the pool's own option (sockpuppetbrowser `?headful=true`, Chrome under xvfb-run). Nothing else about
        # the browser changes with it; Crawl4AI's own defaults (user agent, automation flag) stay, see docs/configuration.md.
        url = self.cdp_url
        if headful:
            url += ("&" if "?" in url else "/?" if not url.endswith("/") else "?") + "headful=true"
        # cdp_cleanup_on_close: Crawl4AI leaves an external CDP browser connected on close unless this is set. On a pool that
        # starts one Chrome per connection, an undisconnected session keeps its Chrome and fills the pool (tests/test_pool_release.py).
        kw = dict(headless=True, verbose=False, browser_mode="custom", cdp_url=url,
                  create_isolated_context=True, cdp_cleanup_on_close=True)
        if own_identity:
            kw["user_agent"] = ""       # Crawl4AI's own switch: keep the browser's user agent and client hints
        if storage_state:
            kw["storage_state"] = storage_state
        return BrowserConfig(**kw)


class LaunchSource:
    """Launch a Chromium of our own (library use, tests, and hosts with no pool)."""

    def browser_config(self, storage_state: Optional[str] = None, headful: bool = False,
                       own_identity: bool = False) -> BrowserConfig:
        kw = dict(headless=not headful, verbose=False, browser_mode="dedicated")
        if own_identity:
            kw["user_agent"] = ""       # Crawl4AI's own switch: keep the browser's user agent and client hints
        if storage_state:
            kw["storage_state"] = storage_state
        return BrowserConfig(**kw)


def container_memory_fraction() -> Optional[float]:
    """Fraction of the cgroup memory limit in use, or None when there is no limit to read."""
    try:
        cur = int(open("/sys/fs/cgroup/memory.current").read())
        raw = open("/sys/fs/cgroup/memory.max").read().strip()
        if raw == "max":
            return None
        return cur / int(raw)
    except (OSError, ValueError):
        return None


class Session:
    def __init__(self, namespace, name, crawler, session_id, site=None, identity=None):
        self.namespace = namespace
        self.name = name
        self.crawler = crawler
        self.session_id = session_id
        self.site = site
        self.identity = identity
        self.created = time.monotonic()
        self.last_used = self.created
        self.human_in_control = False
        self.min_interval = 0.0   # seconds between navigations, from the site grant
        self.last_nav = 0.0
        self.human_until = None  # monotonic deadline for the live view; control returns after it
        self.dialogs = None      # set by the driver (a dialog queue)
        self.refusals = []       # set by the policy: requests it refused, bounded
        self.grant = None        # the site grant, when a site is named
        self.policy = None       # set by policy.install
        self.profiles_base = None  # set by the registry that opened it
        self.window = None       # a plain window that outlives our connection (grant `browser: window`)
        self.on_attach = []      # callables(session) run after each connection to the window
        self.closed = False
        self._attaching = asyncio.Lock()

    # Playwright objects, always read from Crawl4AI's own table so a tab switch is seen.
    # This is the one private access (PATCHES.md P-1).
    def _entry(self):
        if self.crawler is None:
            raise BrowserAway("the browser is with a person, or on its way back; try again in a few seconds")
        return self.crawler.crawler_strategy.browser_manager.sessions[self.session_id]

    @property
    def context(self):
        return self._entry()[0]

    @property
    def page(self):
        return self._entry()[1]

    def set_page(self, page):
        """Switch the active tab: Crawl4AI's table holds the page the reader will read."""
        bm = self.crawler.crawler_strategy.browser_manager
        ctx, _, _ = bm.sessions[self.session_id]
        bm.sessions[self.session_id] = (ctx, page, time.time())

    # A window session can let go of its browser and take it back. The window and its tabs stay.
    async def attach(self):
        """Connect to the window and take its newest tab. Does nothing while connected or once closed."""
        async with self._attaching:
            if self.crawler is not None or self.closed:
                return
            crawler = AsyncWebCrawler(config=self.window.browser_config())
            await crawler.start()
            try:
                bm = crawler.crawler_strategy.browser_manager
                ctx = bm.browser.contexts[0]            # the window's own profile, not an isolated context
                page = ctx.pages[-1] if ctx.pages else await ctx.new_page()
                await self._drop_workers(ctx, page)
                bm.sessions[self.session_id] = (ctx, page, time.time())
                self.crawler, self.dialogs = crawler, None
                if self.policy is not None:
                    await policy.install(self, self.policy)
                for cb in self.on_attach:
                    cb(self)
            except BaseException:
                self.crawler = None
                await self._disconnect(crawler)
                raise

    async def detach(self):
        async with self._attaching:
            crawler, self.crawler = self.crawler, None
            if crawler is not None:
                await self._disconnect(crawler)

    @staticmethod
    async def _disconnect(crawler):
        crawler.crawler_strategy.browser_manager.sessions.clear()      # or Crawl4AI closes the tab as it leaves
        try:
            await crawler.close()
        except Exception:
            log.debug("the window's connection did not close cleanly")

    async def _drop_workers(self, ctx, page):
        """A service worker registered while nothing was attached could answer requests past the policy."""
        cdp = await ctx.new_cdp_session(page)
        for o in (self.grant or {}).get("origins") or []:
            await cdp.send("Storage.clearDataForOrigin", {"origin": o, "storageTypes": "service_workers"})
        await cdp.detach()

    def touch(self):
        self.last_used = time.monotonic()

    @property
    def key(self):
        return (self.namespace, self.name)


class Registry:
    def __init__(self, source=None, max_total=4, max_per_agent=2, idle_seconds=600.0,
                 hard_seconds=1800.0, reap_interval=1.0, memory_limit_fraction=0.8,
                 memory_fraction: Callable[[], Optional[float]] = container_memory_fraction,
                 profiles_base: Optional[str] = None, window: Optional[WindowSource] = None):
        self.window = window                    # starts plain windows for grants with `browser: window`
        self.source = source or LaunchSource()
        self.max_total = max_total
        self.max_per_agent = max_per_agent
        self.idle_seconds = idle_seconds
        self.hard_seconds = hard_seconds
        self.reap_interval = reap_interval
        self.memory_limit_fraction = memory_limit_fraction
        self._memory_fraction = memory_fraction
        self.profiles_base = profiles_base      # None: AUSTRINGER_PROFILES or ./profiles
        self._sessions = {}                     # (namespace, name) -> Session
        self._profile_holders = {}              # (site, identity) -> (namespace, name)
        self._lock = asyncio.Lock()
        self._reaper = None
        # callables(session) run before a session closes; the first stores a logged-in state
        self.on_close = [lambda sess: profiles.save_on_close(sess, self.profiles_base)]

    # -- queries ---------------------------------------------------------------------------
    def get(self, namespace, name="main") -> Session:
        try:
            return self._sessions[(namespace, name)]
        except KeyError:
            raise SessionNotFound(f"no session {name!r} for {namespace!r}")

    def list(self, namespace=None):
        return [s for s in self._sessions.values() if namespace is None or s.namespace == namespace]

    # -- lifecycle -------------------------------------------------------------------------
    async def open(self, namespace, name="main", site=None, identity=None, grant=None) -> Session:
        async with self._lock:
            held = self._sessions.get((namespace, name))
            if held is not None:
                if (held.site, held.identity) != (site, identity):     # never another site's page under this site's rules
                    raise SessionInUse(f"session {name!r} is open on {held.site or 'no site'}: close it, or open this one "
                                       "under another session name")
                return held
            if len(self._sessions) >= self.max_total:
                raise CapExceeded(f"{self.max_total} sessions are already open")
            if len(self.list(namespace)) >= self.max_per_agent:
                raise CapExceeded(f"{namespace!r} already holds {self.max_per_agent} sessions")
            frac = self._memory_fraction()
            if frac is not None and frac > self.memory_limit_fraction:
                raise CapExceeded(f"container memory is {frac:.0%} of its limit")
            pkey = (site, identity) if site and identity else None
            if pkey and pkey in self._profile_holders:
                raise ProfileBusy(f"{site}/{identity} is held by another session")
            if (grant or {}).get("browser") == "window":
                sess = await self._open_window(namespace, name, site, identity, grant)
                return await self._keep(sess, pkey)
            headful = (grant or {}).get("browser") == "headful"
            # Crawl4AI's fixed user agent names another version than the page can read, and a bot check compares the two.
            own = bool(CHECK_ORIGINS & {o.rstrip("/") for o in (grant or {}).get("origins") or []})
            crawler = AsyncWebCrawler(config=self.source.browser_config(headful=headful, own_identity=own))
            await crawler.start()
            sid = f"austringer-{uuid.uuid4().hex[:12]}"
            try:
                # Creates the session's page in Crawl4AI's own table without navigating anywhere
                # (arun refuses about:blank, and treats a tiny page as blocked). Part of PATCHES.md P-1.
                await crawler.crawler_strategy.browser_manager.get_page(
                    CrawlerRunConfig(session_id=sid, verbose=False))
            except Exception:
                await crawler.close()
                raise
            sess = Session(namespace, name, crawler, sid, site=site, identity=identity)
            sess.grant = grant
            return await self._keep(sess, pkey)

    async def _open_window(self, namespace, name, site, identity, grant) -> Session:
        if self.window is None:
            raise WindowError("this grant asks for `browser: window`, and no window service is configured "
                              "(--window, see docs/configuration.md)")
        sess = Session(namespace, name, None, f"austringer-{uuid.uuid4().hex[:12]}", site=site, identity=identity)
        sess.grant = grant
        sess.window = await self.window.create(grant)
        try:
            await sess.attach()
        except BaseException:
            await sess.window.end()
            raise
        return sess

    async def _keep(self, sess, pkey) -> Session:
        sess.profiles_base = self.profiles_base     # the broker stores a login where this registry loads it
        if pkey:
            stored = profiles.load_state(*pkey, self.profiles_base)
            if stored:
                await profiles.apply_state(sess.context, stored)
        self._sessions[sess.key] = sess
        if pkey:
            self._profile_holders[pkey] = sess.key
        self._ensure_reaper()
        return sess

    async def close(self, namespace, name="main"):
        async with self._lock:
            await self._close_locked(namespace, name)

    async def _close_locked(self, namespace, name):
        sess = self._sessions.pop((namespace, name), None)
        if sess is None:
            return
        sess.closed = True
        for cb in list(self.on_close):
            try:
                res = cb(sess)
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass
        if sess.site and sess.identity:
            self._profile_holders.pop((sess.site, sess.identity), None)
        if sess.window is not None:
            await sess.detach()
            await sess.window.end()
            return
        try:
            await sess.crawler.close()
        except Exception:
            pass

    async def close_all(self):
        if self._reaper:
            self._reaper.cancel()
            self._reaper = None
        async with self._lock:
            for ns, name in list(self._sessions):
                await self._close_locked(ns, name)

    # -- expiry ----------------------------------------------------------------------------
    def _ensure_reaper(self):
        if self._reaper is None or self._reaper.done():
            self._reaper = asyncio.get_running_loop().create_task(self._reap_loop())

    async def _reap_loop(self):
        try:
            while True:
                await asyncio.sleep(self.reap_interval)
                now = time.monotonic()
                for s in list(self._sessions.values()):
                    if now - s.created > self.hard_seconds or now - s.last_used > self.idle_seconds:
                        await self.close(s.namespace, s.name)
        except asyncio.CancelledError:
            pass

    def status(self, namespace=None):
        now = time.monotonic()
        return [{"session": s.name, "namespace": s.namespace, "site": s.site, "identity": s.identity,
                 "age_s": round(now - s.created), "idle_s": round(now - s.last_used),
                 "human_in_control": s.human_in_control} for s in self.list(namespace)]
