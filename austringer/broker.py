"""Credential broker: the agent names a site, the tool fills the login, the agent never sees the value.

The value goes from the provider to the form field and nowhere else. It is registered with the
scrubber so it is removed from any result, error or log line that would carry it. It is filled only
on a page whose origin equals the credential's bound origin, and (when approvals are configured) only
after a human has approved this login.
"""
import asyncio
import base64
import hmac
import json
import logging
import struct
import subprocess
import time
from typing import Optional
from urllib.parse import urlsplit

import yaml
from playwright.async_api import Error as PlaywrightError

from austringer import driver, profiles
from austringer.audit import Audit
from austringer.reader import origin_of
from austringer.scrub import install_log_scrubbing, scrubber

log = logging.getLogger("austringer.broker")
install_log_scrubbing()

CAPTCHA_HINTS = ("recaptcha", "hcaptcha", "turnstile", "captcha")
FORM_TIMEOUT_MS = 10000
MARKER_TIMEOUT_MS = 10000
MARKER_WAIT_MAX_S = 120


def _marker_timeout_ms(marker) -> int:
    """`logged_in.wait_s` lets a slow portal take longer than the default; bounded so a typo cannot hang a call."""
    wait = (marker or {}).get("wait_s")
    if wait is None:
        return MARKER_TIMEOUT_MS
    return int(min(max(float(wait), 1.0), MARKER_WAIT_MAX_S) * 1000)


class OriginMismatch(Exception):
    """The page is not on the origin the credential is bound to."""


class ProviderError(Exception):
    """The provider could not supply the credential. The message never holds a value."""


def _norm_origin(o: str):
    p = urlsplit(o)
    port = p.port or (443 if p.scheme == "https" else 80)
    return (p.scheme, (p.hostname or "").lower(), port)


class EnvProvider:
    """Credentials from a dict, for tests and for local use. `on_read(ref)` is called per read."""

    def __init__(self, creds: dict, on_read=None):
        self.creds = creds
        self.on_read = on_read

    async def get(self, ref: str) -> dict:
        if self.on_read:
            self.on_read(ref)
        try:
            return dict(self.creds[ref])
        except KeyError:
            raise ProviderError(f"no credential for reference {ref!r}")


class FileProvider:
    """Credentials from a YAML file of the owner's: `<ref>: {username, password, totp_secret}`. Read at each login, so an
    edit needs no restart. It has no allow-list of its own: a login is approved each time, or for a site for 12 hours."""

    def __init__(self, path: str):
        self.path = path

    async def get(self, ref: str) -> dict:
        try:
            with open(self.path, encoding="utf-8") as f:
                entry = (yaml.safe_load(f) or {}).get(ref)
        except (OSError, ValueError, yaml.YAMLError, AttributeError) as e:     # its text could hold a value: tell only the type
            raise ProviderError(f"the credentials file could not be read ({type(e).__name__})") from None
        if not isinstance(entry, dict):
            raise ProviderError(f"the credentials file has no entry {ref!r}")
        if not all(isinstance(entry.get(k), str) and entry[k] for k in ("username", "password")):
            raise ProviderError(f"the entry {ref!r} needs a username and a password, each in quotes")
        out = {"username": entry["username"], "password": entry["password"]}
        if entry.get("totp_secret"):
            try:
                out["totp"] = totp(str(entry["totp_secret"]))
            except ValueError:
                raise ProviderError(f"the totp_secret of {ref!r} is not a base32 setup key") from None
        return out


def totp(secret: str, now: Optional[float] = None) -> str:
    """The six-digit code of RFC 6238 with the settings every authenticator app assumes: SHA-1, 30 seconds."""
    key = "".join(secret.split()).replace("-", "").upper()
    raw = base64.b32decode(key + "=" * (-len(key) % 8))
    mac = hmac.new(raw, struct.pack(">Q", int(time.time() if now is None else now) // 30), "sha1").digest()
    at = mac[-1] & 15
    return f"{(struct.unpack('>I', mac[at:at + 4])[0] & 0x7FFFFFFF) % 10 ** 6:06d}"


class ExecProvider:
    """Runs a configured command with the reference as its last argument and reads one JSON object
    from stdout: {"username": ..., "password": ..., "totp": ...}. The command is a list, never a
    shell string; its stderr is never returned."""

    def __init__(self, command, timeout: float = 30.0):
        if isinstance(command, str):
            raise ValueError("the command must be a list of arguments, not a shell string")
        self.command = list(command)
        self.timeout = timeout

    async def status(self, ref: str) -> dict:
        """{"listed", "fresh"} and, for an item not yet listed, {"name"}: what the host's allow-list says."""
        return await self._ask(["--status", ref], "listed")

    async def allow(self, ref: str) -> dict:
        """Ask the host to add the item to its allow-list; it does so only while a first-use request for it is live."""
        return await self._ask(["--allow", ref], "listed")

    async def get(self, ref: str) -> dict:
        return await self._ask([ref], "password")

    async def _ask(self, tail, need) -> dict:
        def run():
            return subprocess.run(self.command + tail, capture_output=True, timeout=self.timeout, check=False)

        try:
            proc = await asyncio.get_running_loop().run_in_executor(None, run)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ProviderError(f"the credential command failed to run ({type(e).__name__})")
        if proc.returncode != 0:
            raise ProviderError(f"the credential command exited {proc.returncode}")
        try:
            data = json.loads(proc.stdout.decode())
        except ValueError:
            raise ProviderError("the credential command did not print one JSON object")
        if not isinstance(data, dict) or need not in data:
            raise ProviderError(f"the credential command's JSON has no {need}")
        return data


def _as_grant(grant):
    if hasattr(grant, "raw") and grant.raw:
        return grant.raw
    if hasattr(grant, "credential"):
        return {"site": grant.site, "credential": grant.credential, "login": grant.login,
                "logged_in": grant.logged_in, "code_from": grant.code_from, "identity": grant.identity}
    return grant


def _control(page, spec: str):
    role, _, name = spec.partition(":")
    return page.get_by_role(role, name=name, exact=True)


async def _fill(page, spec, value, bound_origin, mark=False):
    """Type into one box, on the bound origin only. The vault read can take a minute and the page may have moved since
    the first check, so the check is on the box's own document: if the page moves after it, the box is gone too."""
    box = await _control(page, spec).element_handle(timeout=FORM_TIMEOUT_MS)
    here = await box.evaluate("e => e.ownerDocument.location.origin")
    if _norm_origin(here) != _norm_origin(bound_origin):
        raise OriginMismatch(f"the page moved to {here} during the login, but this credential is bound to {bound_origin}")
    if mark:
        await box.evaluate(f"e => e.setAttribute('{driver.FILLED}', '')")
    await box.fill(value, timeout=FORM_TIMEOUT_MS)
    return box


class Broker:
    def __init__(self, provider, approvals=None, audit: Optional[Audit] = None, code_provider=None):
        self.provider = provider
        self.approvals = approvals
        self.audit = audit or Audit()
        self.code_provider = code_provider      # one-time codes from mail
        if approvals is not None and getattr(approvals, "audit", None) is None:
            approvals.audit = self.audit
        if approvals is not None and getattr(provider, "allow", None) is not None:
            approvals.allower = provider.allow

    def scrub(self, text):
        return scrubber.scrub(text)

    async def _marker_present(self, page, marker, timeout):
        if not marker:
            return False
        try:
            if "text" in marker:
                await page.get_by_text(marker["text"]).first.wait_for(state="attached", timeout=timeout)
            elif "url_contains" in marker:
                await page.wait_for_url(lambda u: marker["url_contains"] in u, timeout=timeout)
            else:
                return False
            return True
        except PlaywrightError:
            return False

    async def logged_in(self, s, grant) -> bool:
        g = _as_grant(grant)
        return await self._marker_present(s.page, g.get("logged_in"), 500)

    async def _needs_human(self, s, login) -> Optional[str]:
        """A reason a human is needed before any credential is read, or None."""
        page = s.page
        for frame in page.frames[1:]:
            if any(h in (frame.url or "").lower() for h in CAPTCHA_HINTS):
                return "captcha"
        listed = sum(1 for k in ("username", "code") if login.get(k))
        # Count only the form that holds the password field, so a footer newsletter form is not read as a
        # second factor; a page with no such form (a username-first step, a formless app) is counted whole.
        scope = page
        form = page.locator("form:has(input[type=password]:visible)")
        if await form.count() == 1:
            scope = form
        inputs = scope.locator("input:visible:not([type=hidden]):not([type=password]):not([type=submit])"
                               ":not([type=button]):not([type=checkbox]):not([type=radio])")
        if await inputs.count() > listed:
            return "code"
        return None

    async def login(self, s, grant) -> dict:
        g = _as_grant(grant)
        cred = g["credential"]
        login = g["login"]
        site = g.get("site") or cred["ref"]
        identity = s.identity or g.get("identity", "default")
        base_fields = dict(session=s.name, namespace=s.namespace, site=site, identity=identity, tool="browser_login",
                           **{"class": "auth"})
        driver._guard(s)
        page_origin = origin_of(s.page.url)
        if _norm_origin(page_origin) != _norm_origin(cred["bound_origin"]):
            self.audit.record(outcome="origin_mismatch", **base_fields)
            raise OriginMismatch(f"the page is on {page_origin}, but this credential is bound to {cred['bound_origin']}")
        if await self.logged_in(s, g):
            self.audit.record(outcome="already_logged_in", **base_fields)
            return {"status": "logged_in", "already": True}
        why = await self._needs_human(s, login)
        if why:
            self.audit.record(outcome="needs_human", reason=why, **base_fields)
            return {"status": "needs_human", "reason": why}
        if self.approvals is not None:
            allow = None
            fresh = False
            if getattr(self.provider, "status", None) is not None:
                try:
                    st = await self.provider.status(cred["ref"])
                except ProviderError as e:
                    self.audit.record(outcome="provider_error", **base_fields)
                    return {"status": "failed", "reason": scrubber.scrub(str(e))}
                if not st.get("listed"):
                    allow = {"ref": cred["ref"], "name": str(st.get("name") or "")}
                else:
                    fresh = bool(st.get("fresh"))      # a listed login in regular use does not ask again
            if fresh:
                self.approvals.consume(s.namespace, site, identity)     # spend any grant left from the first-use approval
                self.audit.record(event="approval_skipped", outcome="allow_listed_recent_use", **base_fields)
            elif not self.approvals.consume(s.namespace, site, identity):
                req = self.approvals.request(s.namespace, site, identity, s.page.url, allow=allow)
                self.audit.record(event="approval_requested", outcome="needs_approval",
                                  first_use=bool(allow), **base_fields)
                reply = {"status": "needs_approval", "site": site, "identity": identity, **req}
                if allow:
                    reply["first_use"] = True
                return reply
        try:
            creds = await self.provider.get(cred["ref"])
        except ProviderError as e:
            self.audit.record(outcome="provider_error", **base_fields)
            return {"status": "failed", "reason": scrubber.scrub(str(e))}
        for k in ("password", "totp", "username"):
            scrubber.add(creds.get(k))
        self.audit.record(event="credential_used", outcome="read", **base_fields)
        log.debug("login attempt for %s on %s", site, page_origin)
        page = s.page
        secret, ok = None, False
        try:
            await _fill(page, login["username"], creds["username"], cred["bound_origin"])
            if login.get("next"):       # a two-step sign-in: the password box appears after this button
                await _control(page, login["next"]).click(timeout=FORM_TIMEOUT_MS)
                await _control(page, login["password"]).wait_for(state="visible", timeout=FORM_TIMEOUT_MS)
            secret = await _fill(page, login["password"], creds["password"], cred["bound_origin"], mark=True)
            if login.get("code"):
                code = creds.get("totp")
                if not code and self.code_provider is not None:
                    code = await self.code_provider.get_code(g)
                if not code:
                    self.audit.record(outcome="needs_human", reason="code", **base_fields)
                    return {"status": "needs_human", "reason": "code"}
                scrubber.add(code)
                await _fill(page, login["code"], code, cred["bound_origin"])
            window = s.policy.login_window() if getattr(s, "policy", None) else _null()
            with window:
                await _control(page, login["submit"]).click(timeout=FORM_TIMEOUT_MS)
                await driver._settle(page)
                ok = await self._marker_present(s.page, g.get("logged_in"), _marker_timeout_ms(g.get("logged_in")))
        except OriginMismatch:
            self.audit.record(outcome="origin_mismatch", **base_fields)
            raise
        except PlaywrightError as e:
            self.audit.record(outcome="form_error", **base_fields)
            return {"status": "failed", "reason": scrubber.scrub("the login form could not be filled: "
                                                                 + str(e).splitlines()[0][:160])}
        finally:
            if secret is not None and not ok:       # a login that stopped leaves no password in the form
                try:
                    await secret.fill("", timeout=1000)
                except PlaywrightError:
                    pass                            # the page has moved on, and the box with it
        if ok:
            if s.site and s.identity:       # store now: a URL marker is true only on the landing page, not at close
                await profiles.save_state(s, s.site, s.identity, getattr(s, "profiles_base", None))
            self.audit.record(outcome="logged_in", **base_fields)
            return {"status": "logged_in"}
        self.audit.record(outcome="not_logged_in", **base_fields)
        return {"status": "failed", "reason": "the logged-in marker did not appear after submit"}


class _null:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False
