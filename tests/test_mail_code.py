"""A one-time code from a fixture mailbox is filled without the agent, the log or the audit seeing it."""
import asyncio
import json
import logging
import os
import sys
import tempfile
import time

os.environ["AUSTRINGER_TEST"] = "1"

from chrome import start_chrome
from fixture_site import serve, USER, PASSWORD
from tharness import check, done
from austringer import driver, policy
from austringer.audit import Audit, read_events
from austringer.broker import Broker, EnvProvider
from austringer.mailcode import ExecMailSource, MailCodeProvider, MailRef
from austringer.policy import Policy
from austringer.registry import PoolSource, Registry

SENDER = "no-reply@portal-a.example"
NEW_CODE, OLD_CODE, OTHER_CODE = "482913", "771204", "960552"
LOGFILE = tempfile.mktemp(prefix="austringer-log-")
logging.basicConfig(filename=LOGFILE, level=logging.DEBUG)


class Mailbox:
    """A fixture mailbox with the two calls of the estate's mail tools."""
    def __init__(self, messages):
        self.messages = messages     # id -> (sender, received, body)
        self.reads = 0
    async def search(self, sender, since):
        return [MailRef(i, m[0], m[1]) for i, m in self.messages.items()]      # deliberately unfiltered
    async def read(self, message_id):
        self.reads += 1
        return self.messages[message_id][2]


def grant(base):
    return {"site": "portal-a", "credential": {"ref": "r", "bound_origin": base},
            "login": {"username": "textbox:Username", "password": "textbox:Password", "code": "textbox:Code",
                      "submit": "button:Sign in"},
            "logged_in": {"text": "Sign out"},
            "code_from": {"mail_sender": SENDER, "within_seconds": 300}}


async def main():
    srv, base = serve()
    chrome = start_chrome(9441)
    reg = Registry(source=PoolSource("http://127.0.0.1:9441"))
    s = await reg.open("agent-a", "main")
    await policy.install(s, Policy(origins=[base], allow_loopback_for_tests=True))
    now = time.time()
    audit_path = tempfile.mktemp(prefix="austringer-audit-")
    audit = Audit(audit_path)
    box = Mailbox({
        "old": (SENDER, now - 3600, f"Your code is {OLD_CODE}"),
        "other": ("attacker@evil.example", now - 5, f"Your code is {OTHER_CODE}"),
        "lookalike": ("x" + SENDER, now - 4, f"Your code is {OTHER_CODE}"),
        "new": (f"Portal A <{SENDER}>", now - 20, f"Hello,\nYour sign-in code is {NEW_CODE}. It expires soon."),
    })
    provider = MailCodeProvider(box, audit=audit, wait_seconds=1, poll_interval=0.2)
    broker = Broker(EnvProvider({"r": {"username": USER, "password": PASSWORD}}), audit=audit, code_provider=provider)

    await driver.navigate(s, base + "/login2")
    import fixture_site
    fixture_site.CODE = NEW_CODE
    res = await broker.login(s, grant(base))
    check("M1 the newest in-window code from the right sender logs in", res["status"] == "logged_in", res)

    code = await MailCodeProvider(box, audit=audit, wait_seconds=0, poll_interval=0.1).get_code(grant(base))
    check("M2 the fresh sender's code is chosen over old and foreign mail", code == NEW_CODE, code)
    box2 = Mailbox({"old": (SENDER, now - 3600, f"code {OLD_CODE}")})
    check("M3 a message older than the window is ignored",
          await MailCodeProvider(box2, audit=audit, wait_seconds=0).get_code(grant(base)) is None)
    box3 = Mailbox({"other": ("attacker@evil.example", now - 5, f"code {OTHER_CODE}"),
                    "lookalike": ("x" + SENDER, now - 4, f"code {OTHER_CODE}")})
    check("M4 messages from another sender, including a lookalike, are ignored",
          await MailCodeProvider(box3, audit=audit, wait_seconds=0).get_code(grant(base)) is None and box3.reads == 0)

    p = MailCodeProvider(box, audit=audit, wait_seconds=0)
    first = await p.get_code(grant(base))
    second = await p.get_code(grant(base))
    check("M5 a code already used is not offered twice", first == NEW_CODE and second is None, (first, second))

    arrive = Mailbox({})
    async def deliver():
        await asyncio.sleep(0.5)
        arrive.messages["late"] = (SENDER, time.time(), f"code {NEW_CODE}")
    late = MailCodeProvider(arrive, audit=audit, wait_seconds=5, poll_interval=0.2)
    task = asyncio.create_task(deliver())
    check("M6 a code that arrives while the provider waits is found", await late.get_code(grant(base)) == NEW_CODE)
    await task

    check("M7 a grant without code_from returns nothing", await p.get_code({"site": "x"}) is None)
    custom = Mailbox({"m": (SENDER, now - 10, "Use token AB-77-ZZ to continue")})
    check("M8 the grant's own pattern is used",
          await MailCodeProvider(custom, wait_seconds=0).get_code(
              {"site": "x", "code_from": {"mail_sender": SENDER, "pattern": r"token ([A-Z0-9-]+)"}}) == "AB-77-ZZ")

    logging.getLogger("t").warning("debug leak of code %s", NEW_CODE)
    logging.shutdown()
    events = open(audit_path).read()
    streams = [repr(res), await driver.snapshot(s), events, open(audit_path).read()]
    check("M9 the code is in no result, snapshot or audit line", not any(NEW_CODE in x for x in streams),
          [i for i, x in enumerate(streams) if NEW_CODE in x])
    check("M9b the log scrubber replaced a deliberate leak of the code", NEW_CODE not in open(LOGFILE).read())
    check("M9c the audit trail records that a code was found, with its age",
          '"outcome": "found"' in events and "age_seconds" in events)

    # the exec adapter: a command that speaks the two-call protocol
    script = tempfile.mktemp(suffix=".py")
    open(script, "w").write(f'''import json, sys, time
if sys.argv[1] == "search":
    print(json.dumps([{{"id": "m1", "from": "{SENDER}", "received": time.time() - 5}}]))
else:
    print(json.dumps({{"body": "Your code is {NEW_CODE}"}}))
''')
    ex = MailCodeProvider(ExecMailSource([sys.executable, script]), wait_seconds=0)
    check("M10 a mailbox behind a command works through the same provider", await ex.get_code(grant(base)) == NEW_CODE)
    try:
        ExecMailSource("python3 x.py")
        shell = False
    except ValueError:
        shell = True
    check("M10b a shell string command is refused", shell)

    await reg.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
