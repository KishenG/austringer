import asyncio
import os

os.environ["AUSTRINGER_TEST"] = "1"

from chrome import start_chrome
from fixture_site import serve
from tharness import check, done
from austringer import driver, policy
from austringer.policy import Policy
from austringer.registry import Registry, PoolSource

p = Policy(origins=["https://portal-a.example"], subresource_origins=["https://cdn.portal-a.example"],
           mode="read", allow_post=[r"^https://portal-a\.example/api/search$"])
cases = [
    ("P1 allowed origin", p.decide("GET", "https://portal-a.example/jobs").allow, True),
    ("P2 other origin refused", p.decide("GET", "https://evil.example/").allow, False),
    ("P3 loopback refused", p.decide("GET", "http://127.0.0.1:4000/").allow, False),
    ("P4 tailnet refused", p.decide("GET", "http://100.100.100.100:4000/").allow, False),
    ("P5 private refused", p.decide("GET", "http://192.168.1.10/").allow, False),
    ("P6 ipv6 loopback refused", p.decide("GET", "http://[::1]/").allow, False),
    ("P7 POST refused in read mode", p.decide("POST", "https://portal-a.example/apply").allow, False),
    ("P8 POST allowed on allow_post", p.decide("POST", "https://portal-a.example/api/search").allow, True),
    ("P9 subresource origin allowed for GET", p.decide("GET", "https://cdn.portal-a.example/a.js").allow, True),
    ("P10 look-alike host refused", p.decide("GET", "https://portal-a.example.evil.example/").allow, False),
    ("P10b subresource origin refused for navigation",
     p.decide("GET", "https://cdn.portal-a.example/", navigation=True).allow, False),
    ("P10c credentials in the URL refused", p.decide("GET", "https://u:pw@portal-a.example/").allow, False),
    ("P10d non-http scheme refused", p.decide("GET", "file:///etc/passwd").allow, False),
    ("P10e link-local metadata address refused", p.decide("GET", "http://169.254.169.254/").allow, False),
    ("P10f ipv4-mapped ipv6 loopback refused", p.decide("GET", "http://[::ffff:127.0.0.1]/").allow, False),
]
for name, got, want in cases:
    check(name, got is want, got)
c = Policy(origins=["https://portal-a.example", "https://challenges.cloudflare.com"])
check("P10i a listed bot check brings the names under its host",
      c.decide("GET", "https://x1.challenges.cloudflare.com/i").allow
      and not c.decide("GET", "http://x1.challenges.cloudflare.com/i").allow
      and not c.decide("GET", "https://challenges.cloudflare.com.evil.example/").allow
      and not c.decide("POST", "https://x1.challenges.cloudflare.com/i").allow)
check("P10j and no grant without the check has them",
      not p.decide("GET", "https://x1.challenges.cloudflare.com/i").allow)
check("P10g a listed origin that is a private address is still refused",
      Policy(origins=["http://10.0.0.5"]).decide("GET", "http://10.0.0.5/").allow is False)
try:
    Policy(origins=["http://127.0.0.1:1"], allow_loopback_for_tests=True)
    os.environ.pop("AUSTRINGER_TEST")
    Policy(origins=["http://127.0.0.1:1"], allow_loopback_for_tests=True)
    guarded = False
except ValueError:
    guarded = True
finally:
    os.environ["AUSTRINGER_TEST"] = "1"
check("P10h the test loopback switch needs AUSTRINGER_TEST=1", guarded)


async def main():
    srvA, A = serve()
    srvB, B = serve()
    chrome = start_chrome(9406)
    reg = Registry(source=PoolSource("http://127.0.0.1:9406"))
    s = await reg.open("agent-a", "main")
    pol = Policy(origins=[A], allow_loopback_for_tests=True)
    await policy.install(s, pol)
    await driver.navigate(s, A + "/jobs")
    check("P11a a page on the allowed origin loads", "All jobs" in await s.page.inner_text("body"))
    try:
        await driver.navigate(s, A + "/out")
    except Exception:
        pass
    body = ""
    try:
        body = await s.page.inner_text("body")
    except Exception:
        pass
    check("P11 a redirect to another origin is aborted", "Other origin" not in body and "You should not" not in body, body)
    check("P11b the refusal is recorded", any(r["url"].startswith(B) for r in s.refusals), s.refusals)
    try:
        await driver.navigate(s, B + "/other")
        direct = False
    except policy.Refused:
        direct = True
    check("P11c navigating to another origin is refused up front", direct)
    await driver.navigate(s, A + "/logout")
    check("P11d an allowed same-origin redirect is followed", s.page.url == A + "/login", s.page.url)
    await driver.navigate(s, A + "/jobs")
    r = await s.page.evaluate("fetch('/api/save', {method: 'POST'}).then(r => r.status).catch(() => 'blocked')")
    check("P12 POST is aborted in read mode", r == "blocked", r)
    r = await s.page.evaluate("fetch('/api/save').then(r => r.status).catch(() => 'blocked')")
    check("P12b a GET to the allowed origin works", r == 404 or r == 200, r)
    r = await s.page.evaluate("fetch('/out').then(r => r.status).catch(() => 'blocked')")
    check("P12e a fetch redirected to another origin is aborted", r == "blocked", r)
    r = await s.page.evaluate("fetch('/logout').then(r => r.status).catch(() => 'blocked')")
    check("P12f a fetch redirected within the origin returns the final page", r == 200, r)
    r = await s.page.evaluate(f"fetch('{B}/other').then(r => r.status).catch(() => 'blocked')")
    check("P12c a sub-request to another origin is aborted", r == "blocked", r)
    r = await s.page.evaluate("typeof navigator.serviceWorker")
    check("P12d service workers are unavailable to the page", r == "undefined", r)
    s2 = await reg.open("agent-a", "second")
    pol2 = Policy(origins=[A], allow_post=[r"/api/save$"], allow_loopback_for_tests=True)
    await policy.install(s2, pol2)
    await driver.navigate(s2, A + "/jobs")
    r = await s2.page.evaluate("fetch('/api/save', {method: 'POST'}).then(r => r.status).catch(() => 'blocked')")
    check("P13 POST succeeds when allow_post lists it", r == 200, r)
    await reg.close_all()
    chrome.terminate()
    srvA.shutdown()
    srvB.shutdown()
    done()


asyncio.run(main())
