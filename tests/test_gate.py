"""The approver password: without it every approval page is shut, with it the page answers, and guesses are limited.
Also the built-in credentials file, and the approval port under stdio. No browser is needed."""
import asyncio
import os
import socket
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"

import aiohttp

from tharness import check, done
from austringer import cli
from austringer.broker import ExecProvider, FileProvider, ProviderError, totp
from austringer.gate import COOKIE, PasswordGate, hash_password

PASSWORD = "correct horse battery"


class FakeSession:
    name, namespace, site, identity = "main", "agent-a", "portal-a", "main"
    grant = policy = window = human_until = None
    human_in_control = False


def refused(fn):
    try:
        fn()
    except ValueError:
        return True


async def failure(provider, ref):
    try:
        await provider.get(ref)
    except ProviderError as e:
        return str(e)


async def main():
    stored = hash_password(PASSWORD)
    check("G1 the hash is salted and holds no password", stored != hash_password(PASSWORD) and PASSWORD not in stored)
    check("G2 a damaged or empty password file stops the server", all(refused(lambda s=s: PasswordGate(s)) for s in ("", "x", "scrypt::", "scrypt:AA==:AA==", stored[:-8])))

    d = tempfile.mkdtemp(prefix="austringer-gate-")
    pw = os.path.join(d, "approver")
    with open(pw, "w") as f:
        f.write(stored + "\n")
    os.environ["AUSTRINGER_APPROVER_PASSWORD_FILE"] = pw
    args = cli.build_parser().parse_args(["--stdio", "--sites", d])
    rt = cli.make_runtime(args)
    check("G3 a password alone turns on the approval pages, with no credential command", rt.approvals is not None
          and rt.handoff is not None and rt.site_drafts is not None and rt.broker is None)

    with socket.socket() as taken:          # another client's Austringer already has the usual port
        try:
            taken.bind(("127.0.0.1", 9500))
            taken.listen()
        except OSError:
            pass
        await cli._serve(lambda: pages(rt), rt, own_port=True)
        try:
            await cli._serve(lambda: pages(rt), rt)
            moved = True
        except OSError:
            moved = False
        check("G4 over HTTP a taken port is an error, not a silent move", not moved)

    creds = os.path.join(d, "credentials.yaml")
    with open(creds, "w") as f:
        f.write('good: {username: "me", password: "0123", totp_secret: "GEZD GNBV GY3T QOJQ GEZD GNBV GY3T QOJQ"}\n'
                'number: {username: "me", password: 0123}\nbadcode: {username: "me", password: "p", totp_secret: "1!"}\n')
    p = FileProvider(creds)
    got = await p.get("good")
    check("G20 the credentials file gives a login and a code", (got["username"], got["password"]) == ("me", "0123")
          and len(got["totp"]) == 6, sorted(got))
    check("G21 codes match RFC 6238", [totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", t) for t in (59, 1111111109, 20000000000)]
          == ["287082", "081804", "353130"])
    check("G22 a missing entry, an unquoted number and a bad setup key are refused by name",
          all([await failure(p, r) for r in ("nobody", "number", "badcode")]))
    with open(creds, "w") as f:
        f.write('good: {password: "s3cret-value\n')
    said = await failure(p, "good")
    check("G23 a broken file's error does not quote it", said and "s3cret" not in said, said)
    os.environ["AUSTRINGER_CREDENTIALS"] = creds
    check("G24 the file is used when it is set", isinstance(cli.make_runtime(args).broker.provider, FileProvider))
    os.environ["AUSTRINGER_CRED_COMMAND"] = "true"
    check("G25 a credential command wins over the file", isinstance(cli.make_runtime(args).broker.provider, ExecProvider))


async def pages(rt):
    ticket = await rt.handoff.request(FakeSession(), site="portal-a")
    base, path = ticket["view"].rsplit("/v/", 1)[0], "/v/" + ticket["token"]
    check("G5 with the usual port taken, the link names a port that answers", not base.endswith(":9500"), base)
    login = base + "/login"
    good = {"password": PASSWORD, "next": path}
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as cs:
        async with cs.get(base + path) as r:
            body = await r.text()
            check("G6 without signing in the link shows only the sign-in page", r.status == 401 and "Approver password" in body
                  and "live view" not in body, r.status)
        shut = []
        req = rt.approvals.request("agent-a", "portal-a", "main", "https://portal-a.example/login")
        a = "/a/" + req["token"]
        for method, p in (("GET", a), ("POST", a), ("POST", path + "/done"), ("GET", path + "/ws"), ("GET", path + "/screen"),
                          ("GET", path + "/novnc/core/rfb.js"), ("GET", "/s/x"), ("POST", "/s/x"), ("GET", "/c/x"), ("POST", "/c/x")):
            async with cs.request(method, base + p, data={"decision": "once"} if method == "POST" else None) as r:
                shut.append((method, p, r.status))
        check("G7 every page and action is shut before signing in", all(s in (401, 403) for *_, s in shut), shut)
        async with cs.get(base + path, headers={"Tailscale-User-Login": "anyone", "Cookie": f"{COOKIE}="}) as r:
            check("G8 an identity header or an empty cookie does not pass when only a password is set", r.status == 401, r.status)
        async with cs.post(login, data={"password": "wrong", "next": path}) as r:
            check("G9 a wrong password is refused and sets nothing", r.status == 401 and COOKIE not in r.cookies, r.status)
        for bad in ("https://evil.example/", "//evil.example/v/x", "/v/x\nSet-Cookie: a=b", "/v/../login"):
            async with cs.post(login, data={"password": PASSWORD, "next": bad}, allow_redirects=False) as r:
                check(f"G10 no redirect to {bad!r}", r.status == 200 and "Location" not in r.headers, r.status)
        cs.cookie_jar.clear()
        async with cs.post(login, data=good, allow_redirects=False) as r:
            c = r.cookies.get(COOKIE)
            check("G11 the right password returns to the link", (r.status, r.headers.get("Location")) == (303, path), r.status)
            check("G12 the cookie is unreadable to script and not sent with another site's post", c is not None
                  and c["httponly"] and c["samesite"] == "Lax" and not c["secure"], c)
        async with cs.get(base + path) as r:
            check("G13 the link opens once signed in", r.status == 200 and "live view" in await r.text(), r.status)
        async with cs.post(base + a, data={"decision": "once"}) as r:
            check("G14 a decision is taken once signed in", r.status == 200 and rt.approvals.consume("agent-a", "portal-a", "main"), r.status)
        clock, rt.approvals.gate.clock = rt.approvals.gate.clock, lambda: 1e12
        async with cs.get(base + path) as r:
            check("G15 the sign-in ends", r.status == 401, r.status)
        rt.approvals.gate.clock = clock
        rt.approvals.gate._failures.clear()
        codes = await asyncio.gather(*(guess(cs, login) for _ in range(14)))
        check("G16 at most ten wrong guesses a minute, sent together or not", codes.count(401) == 10 and codes.count(429) == 4, codes)
        async with cs.post(login, data=good, allow_redirects=False) as r:
            check("G17 while guesses are limited, the right password waits too", r.status == 429, r.status)
    gate = PasswordGate(hash_password(PASSWORD), secure=True)
    check("G18 behind https the cookie is marked secure", gate.secure)


async def guess(cs, login):
    async with cs.post(login, data={"password": "wrong guess", "next": ""}) as r:
        return r.status


asyncio.run(main())
done()
