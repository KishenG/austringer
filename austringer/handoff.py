"""Hand login: when a login needs a human (a code the broker cannot fill, a captcha), the agent's
control pauses, a one-time live-view link is returned, and control resumes when the human is done.

The tool does not solve captchas and does not try to (non-goal). While a human holds the page the
driver raises HumanInControl; the viewer relays the human's keystrokes and never logs them.
"""
import asyncio
import logging
import re
import secrets
import time
from typing import Optional

from austringer import profiles

log = logging.getLogger("austringer.handoff")


# A Cloudflare interstitial: the whole page is the check, and nothing the person typed can be lost by reloading it.
ON_CHECK = "() => typeof window._cf_chl_opt !== 'undefined' || document.title === 'Just a moment...'"


CHECK_COOKIES = re.compile(r"^(__cf|_cf|cf_)")


class HandoffError(Exception):
    pass


async def on_check(s) -> bool:
    try:
        return bool(await s.page.evaluate(ON_CHECK))
    except Exception:
        return False        # mid-navigation, or closed


class Handoff:
    def __init__(self, base_url: str, ttl_seconds: float = 600.0, audit=None, clock=time.monotonic,
                 profiles_base: Optional[str] = None):
        self.base_url = base_url.rstrip("/")
        self.ttl = ttl_seconds
        self.audit = audit
        self.clock = clock
        self.profiles_base = profiles_base
        self._tasks = set()
        self._tickets = {}      # token -> {"session", "site", "expires"}
        self._ended = {}        # token -> asyncio.Event, set when the link dies, so an open view hears at once

    def _record(self, **fields):
        if self.audit is not None:
            self.audit.record(**fields)

    async def request(self, s, site: Optional[str] = None, reason: str = "login") -> dict:
        """Pause the agent's control of this session and return the live-view link."""
        token = secrets.token_urlsafe(24)
        expires = self.clock() + self.ttl
        self._tickets[token] = {"session": s, "site": site or s.site, "expires": expires}
        s.human_in_control = True
        s.human_typed = True            # page script is refused in this session from now on (devtools.evaluate)
        s.human_until = time.monotonic() + self.ttl
        pol = getattr(s, "policy", None)
        if pol is not None:
            pol.open_login_window()     # the human's own form submits (the login) are allowed
        # A bot check posts as it loads, and those posts were refused before the window opened: start it again.
        check = await on_check(s)
        self._tickets[token]["check"] = check
        if s.window is not None:
            try:
                await self._let_go(s, check)
            except BaseException:
                self._release(token)
                raise
            t = self._tickets[token]
            t["timer"] = asyncio.get_running_loop().call_later(self.ttl + 1, self.valid, token)    # nobody pressed Done
        elif check:
            try:
                await s.page.goto(s.page.url, wait_until="domcontentloaded")
            except Exception:
                pass                    # the person sees the page as it is and can still try
        self._record(event="handoff_requested", session=s.name, namespace=s.namespace, site=site or s.site,
                     reason=reason, outcome="needs_human")
        return {"status": "needs_human", "reason": reason, "view": f"{self.base_url}/v/{token}",
                "token": token, "expires_in_s": int(self.ttl)}

    @staticmethod
    async def _let_go(s, check: bool):
        """Leave the person a plain window. A bot check starts from nothing: a new tab, and none of the cookies the
        check set while we were attached. Any other page stays as it is, with what the agent filled in."""
        url = s.page.url
        if check:
            await s.context.clear_cookies(name=CHECK_COOKIES)
        await s.detach()
        if check:
            await s.window.show(url)

    @staticmethod
    async def _take_back(s):
        try:
            await s.attach()
        except Exception as e:
            log.warning("could not reconnect to the window: %s", type(e).__name__)

    def valid(self, token) -> bool:
        t = self._tickets.get(token)
        if t is None:
            return False
        if t["expires"] < self.clock():
            self._release(token)
            return False
        return True

    def session_for(self, token):
        return self._tickets[token]["session"] if self.valid(token) else None

    def ended(self, token) -> asyncio.Event:
        if token not in self._tickets:
            ev = asyncio.Event()
            ev.set()
            return ev
        return self._ended.setdefault(token, asyncio.Event())

    def _release(self, token):
        ev = self._ended.pop(token, None)
        if ev is not None:
            ev.set()
        t = self._tickets.pop(token, None)
        if t is not None:
            sess = t["session"]
            if t.get("timer") is not None:
                t["timer"].cancel()
            if sess.window is not None and sess.crawler is None and not sess.closed:
                task = asyncio.ensure_future(self._take_back(sess))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
            sess.human_in_control = False
            sess.human_until = None
            pol = getattr(sess, "policy", None)
            if pol is not None:
                pol.close_login_window()
        return t

    def drop_session(self, s):
        """A session is closing: its live-view links die with it (registry on_close hook)."""
        for token in [k for k, t in self._tickets.items() if t["session"] is s]:
            self._release(token)
            self._record(event="handoff_dropped", session=s.name, namespace=s.namespace, site=s.site,
                         outcome="session_closed")

    def view_closed(self, s, counts: dict, reason: str):
        """One row per live view: how many taps, scrolls and keys reached the page, never what they were."""
        self._record(event="handoff_view_closed", session=s.name, namespace=s.namespace, site=s.site,
                     reason=reason, **counts)

    async def complete(self, token) -> dict:
        """The human is done: check the marker, store the state, give control back."""
        if not self.valid(token):
            raise HandoffError("this link is unknown, used or expired")
        t = self._tickets[token]
        s = t["session"]
        if s.window is not None:
            await s.attach()
        marker = None
        if s.grant:
            marker = s.grant.get("logged_in") if isinstance(s.grant, dict) else getattr(s.grant, "logged_in", None)
        if marker or not t.get("check"):
            ok = await profiles.is_logged_in(s, marker) if marker else False
            status = "logged_in" if ok else "not_logged_in"
        else:                           # a public page behind a bot check has no signed-in marker to look for
            ok = not await on_check(s)
            status = "check_passed" if ok else "check_not_passed"
        if ok and s.site and s.identity:
            await profiles.save_state(s, s.site, s.identity, self.profiles_base)
        self._release(token)
        self._record(event="handoff_completed", session=s.name, namespace=s.namespace, site=s.site, outcome=status)
        return {"status": status}
