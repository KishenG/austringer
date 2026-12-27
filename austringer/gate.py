"""A password for the approval pages, for people with no identity-setting proxy (Tailscale Serve or similar) in front.

The file holds a scrypt hash, never the password. Signing in sets a random cookie that this process remembers for
twelve hours; a restart signs everyone out. Wrong passwords are limited for everyone together, not by address,
because a proxy or a container network shows one address for all callers.
"""
import asyncio
import base64
import hashlib
import hmac
import html
import re
import secrets
import time

SESSION_S = 12 * 3600.0
MAX_FAILURES, FAILURE_WINDOW_S = 10, 60.0
MIN_PASSWORD, MAX_PASSWORD = 10, 1024
_N, _R, _P = 2 ** 15, 8, 1
_MAXMEM = 64 * 1024 * 1024
LINK = re.compile(r"/[avcs]/[A-Za-z0-9_-]+")


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=_MAXMEM)


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"the password needs at least {MIN_PASSWORD} characters")
    if len(password) > MAX_PASSWORD:
        raise ValueError(f"the password may have {MAX_PASSWORD} characters at most")
    salt = secrets.token_bytes(16)
    return "scrypt:" + base64.b64encode(salt).decode() + ":" + base64.b64encode(_scrypt(password, salt)).decode()


PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Austringer: sign in</title>
<style>body{{font:18px system-ui;margin:1.2rem;max-width:30rem}}input,button{{font:inherit;padding:.8rem;width:100%;
box-sizing:border-box;margin:.4rem 0}}</style><h1>Sign in to Austringer</h1><p>{note}</p>
<form method=post action=../login><input type=hidden name=next value="{next}">
<input type=password name=password autocomplete=current-password aria-label="Approver password" required autofocus>
<button>Sign in</button></form>"""


class PasswordGate:
    def __init__(self, stored: str, secure: bool = False, clock=time.monotonic):
        try:
            kind, salt, digest = stored.strip().split(":")
            self._salt, self._digest = base64.b64decode(salt, validate=True), base64.b64decode(digest, validate=True)
        except ValueError:
            kind = ""
        if kind != "scrypt" or len(self._digest) != 64:
            raise ValueError("the approver password file is not one written by `austringer password`")
        self.secure = secure            # the pages are served over https: the cookie never travels without it
        self.port = 0                   # the server's own, set when it starts
        self.live = lambda path: False  # whether a one-time link is waiting; the server supplies it
        self.clock = clock
        self._sessions = {}             # cookie value -> expiry
        self._failures = []

    @classmethod
    def from_file(cls, path: str, **kw):
        with open(path) as f:
            return cls(f.read(), **kw)

    @property
    def cookie(self) -> str:
        """Cookies are shared by every port of a host, so the name carries the port. The __Host- prefix makes the browser
        refuse one that another name under the same domain has set."""
        return ("__Host-" if self.secure else "") + f"austringer_{self.port}"

    def signed_in(self, request) -> bool:
        value = request.cookies.get(self.cookie, "")
        expires = self._sessions.get(value)
        if expires is not None and expires < self.clock():
            del self._sessions[value]
            return False
        return expires is not None

    def page(self, next_path: str, note="Enter the approver password that `austringer init` printed.", status=401):
        from aiohttp import web
        return web.Response(status=status, content_type="text/html",
                            text=PAGE.format(next=html.escape(next_path), note=html.escape(note)))

    async def login(self, request):
        from aiohttp import web
        try:
            form = await request.post()
        except (LookupError, ValueError):
            return web.Response(status=400, text="The form could not be read.")
        target = str(form.get("next", ""))
        # Only for a link that is waiting: a stranger without one can neither guess nor use up everyone's guesses.
        if not LINK.fullmatch(target) or not self.live(target):
            return web.Response(status=404, text="This link is unknown, used or expired.")
        now = self.clock()
        self._failures = [t for t in self._failures if t > now - FAILURE_WINDOW_S]
        if len(self._failures) >= MAX_FAILURES:
            return self.page(target, "Too many wrong passwords. Wait a minute and try again.", 429)
        self._failures.append(now)              # counted before the slow check, so guesses sent together count too
        given = await asyncio.to_thread(_scrypt, str(form.get("password", ""))[:MAX_PASSWORD], self._salt)
        if not hmac.compare_digest(given, self._digest):
            return self.page(target, "That password is not right.")
        self._failures.remove(now)
        value = secrets.token_urlsafe(32)
        self._sessions = {k: e for k, e in self._sessions.items() if e > now}
        self._sessions[value] = now + SESSION_S
        res = web.Response(status=303, headers={"Location": target[1:]})     # relative, so a path prefix in front works
        # Lax, not Strict: the link arrives from a chat app. approval.protect refuses a post from any other origin.
        res.set_cookie(self.cookie, value, max_age=int(SESSION_S), httponly=True, samesite="Lax", secure=self.secure, path="/")
        return res
