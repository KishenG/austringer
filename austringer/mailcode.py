"""One-time codes from mail.

For a grant with `code_from: {mail_sender, within_seconds, pattern}` the provider finds the newest message
from that sender inside the window, takes the code out of its body, and returns it to the broker, which
fills the field. The code goes nowhere else: not into a result, not into the audit trail.

The mailbox is a `MailSource` with two calls, the shape of an MCP mail tool's search and read
calls: `search(sender, since)` lists candidate messages and `read(id)` returns one body.
The provider does not trust the source to have filtered: it checks the sender address and the window itself.
"""
import asyncio
import email.utils
import json
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from .audit import Audit
from .broker import ProviderError

DEFAULT_PATTERN = r"\b(\d{6})\b"
DEFAULT_WINDOW = 300


@dataclass
class MailRef:
    id: str
    sender: str
    received: float          # epoch seconds


def _epoch(value) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()


class ExecMailSource:
    """A mailbox behind a command, never a shell string. Its stderr is never returned.
        <cmd> search <sender> <since-epoch>  ->  JSON list of {"id", "from", "received"} on stdout
        <cmd> read <id>                      ->  JSON {"body": "..."} on stdout
    """

    def __init__(self, command, timeout: float = 30.0):
        if isinstance(command, str):
            raise ValueError("the command must be a list of arguments, not a shell string")
        self.command, self.timeout = list(command), timeout

    async def _run(self, *args):
        def run():
            return subprocess.run(self.command + list(args), capture_output=True, timeout=self.timeout, check=False)
        try:
            proc = await asyncio.get_running_loop().run_in_executor(None, run)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ProviderError(f"the mail command failed to run ({type(e).__name__})")
        if proc.returncode != 0:
            raise ProviderError(f"the mail command exited {proc.returncode}")
        try:
            return json.loads(proc.stdout.decode())
        except ValueError:
            raise ProviderError("the mail command did not print JSON")

    async def search(self, sender: str, since: float):
        rows = await self._run("search", sender, str(int(since)))
        return [MailRef(str(r["id"]), r["from"], _epoch(r["received"])) for r in rows]

    async def read(self, message_id: str) -> str:
        return str((await self._run("read", message_id)).get("body", ""))


class MailCodeProvider:
    def __init__(self, source, audit: Optional[Audit] = None, wait_seconds: float = 30.0,
                 poll_interval: float = 2.0, clock=time.time):
        self.source, self.audit = source, audit or Audit()
        self.wait_seconds, self.poll_interval, self.clock = wait_seconds, poll_interval, clock
        self._used: set = set()     # a code already tried is not offered twice

    async def get_code(self, grant: dict) -> Optional[str]:
        cf = (grant or {}).get("code_from")
        if not cf or not cf.get("mail_sender"):
            return None
        sender = email.utils.parseaddr(cf["mail_sender"])[1].lower()
        window = float(cf.get("within_seconds", DEFAULT_WINDOW))
        try:
            pattern = re.compile(cf.get("pattern") or DEFAULT_PATTERN)
        except re.error:
            self.audit.record(event="mail_code", outcome="bad_pattern", site=grant.get("site"))
            return None
        deadline = self.clock() + self.wait_seconds
        while True:
            now = self.clock()
            refs = await self.source.search(sender, now - window)
            fresh = sorted((r for r in refs
                            if email.utils.parseaddr(r.sender)[1].lower() == sender
                            and now - window <= r.received <= now + 60 and r.id not in self._used),
                           key=lambda r: r.received, reverse=True)
            for ref in fresh:
                m = pattern.search(await self.source.read(ref.id))
                if m:
                    self._used.add(ref.id)
                    self.audit.record(event="mail_code", outcome="found", site=grant.get("site"),
                                      age_seconds=int(now - ref.received))
                    return m.group(1) if m.groups() else m.group(0)
            if self.clock() >= deadline:
                self.audit.record(event="mail_code", outcome="none_in_window", site=grant.get("site"))
                return None
            await asyncio.sleep(self.poll_interval)
