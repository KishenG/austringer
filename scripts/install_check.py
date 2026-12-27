"""Use a finished installation the way its owner would: connect as an agent, read a page, hand it to a person and back.

    install_check.py stdio HOME                    the command `austringer --stdio --home HOME`
    install_check.py http  TOKEN [SITE ...]        the compose setup on this machine

The approver password is read from the environment (APPROVER_PASSWORD). Standard library only, so it can run on a
machine that has nothing but the installation. It reads https://example.com/, so it needs the internet.
"""
import http.cookiejar
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

INIT = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "install-check", "version": "1"}}


def step(name, ok, detail=""):
    print(("ok    " if ok else "FAILED ") + name, "" if ok else detail, flush=True)
    if not ok:
        sys.exit(1)


class Http:
    url = "http://127.0.0.1:8931/mcp"

    def __init__(self, token):
        self.token = token

    def ask(self, method, params):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        with urllib.request.urlopen(urllib.request.Request(self.url, body, headers), timeout=120) as r:
            return json.load(r)


class Stdio:
    def __init__(self, home):
        self.n = 0
        self.p = subprocess.Popen(["austringer", "--stdio", "--home", home], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, encoding="utf-8")
        self.ask("initialize", INIT)
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, message):
        self.p.stdin.write(json.dumps(message) + "\n")
        self.p.stdin.flush()

    def ask(self, method, params):
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        for line in self.p.stdout:
            reply = json.loads(line)            # anything else on standard output breaks a client, so let it fail here
            if reply.get("id") == self.n:
                return reply
        sys.exit("the server ended")


def call(server, tool, **args):
    result = server.ask("tools/call", {"name": tool, "arguments": args}).get("result", {})
    return "".join(c.get("text", "") for c in result.get("content", []))


def status(opener, url, form=None):
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    try:
        with opener.open(url, data, timeout=60) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def main(kind, where, *more_sites):
    if kind == "http":
        try:
            Http(None).ask("tools/list", {})
            refused = False
        except urllib.error.HTTPError as e:
            refused = e.code == 401
        step("a caller with no token is refused", refused)
    server = Http(where) if kind == "http" else Stdio(where)
    for site in ("example", *more_sites):
        out = call(server, "browser_session_open", site=site)
        step(f"a session opens on {site}", '"error"' not in out and "rror" not in out[:40], out)
        out = call(server, "browser_navigate", url="https://example.com/")
        step("the page loads", "rror" not in out[:40], out)
        out = call(server, "browser_read")
        step("the page reads as markdown", "documentation examples" in out, out)
        if site == "example":
            hand_over(server)
        call(server, "browser_session_close")
    out = call(server, "browser_session_open", site="nowhere")
    step("a site with no grant is refused", "nowhere" in out and "session_id" not in out, out)


def hand_over(server):
    out = call(server, "browser_request_human", reason="install check")
    link = json.loads(out)["view"]
    person = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                         urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    step("the hand-over link is shut to a stranger", status(person, link)[0] == 401)
    base, _, path = link.partition("/v/")
    code, page = status(person, base + "/login", {"password": os.environ["APPROVER_PASSWORD"], "next": "/v/" + path})
    step("the approver password opens it", code == 200 and "Austringer live view" in page, code)
    code, said = status(person, link + "/done", {})
    step("the person hands the page back", code == 200, said)
    out = call(server, "browser_read")
    step("the agent carries on", "documentation examples" in out, out)


main(*sys.argv[1:])
