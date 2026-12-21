"""Tiny portal fixture for the tests: login (cookie), portal listing, dialog, upload, new tab,
a redirect to a second server, POST endpoints, a code login, and a growing records page.

Amended from the gate fixture (tests/gate/fixture_site.py).
"""
import html
import http.server
import threading
import urllib.parse

USER = "demo"
PASSWORD = "s3cret"
CODE = "123456"

# test_new_since mutates this between runs.
RECORDS = [
    {"title": "Chair, Finance Committee", "org": "Northside Trust", "closing": "2027-01-15", "href": "/job/1"},
    {"title": "NED, Housing Trust", "org": "Eastbank Homes", "closing": "2027-01-22", "href": "/job/2"},
]

_BASES = []  # every server started by serve(), so /out can redirect to a different one

PAGES = {
    "/login": """<html><body><h1>Sign in</h1><form method="post" action="/login">
  <label>Username <input name="u" type="text"></label>
  <label>Password <input name="p" type="password"></label>
  <button type="submit">Sign in</button></form></body></html>""",
    "/login2": """<html><body><h1>Sign in with a code</h1><form method="post" action="/login2">
  <label>Username <input name="u" type="text"></label>
  <label>Password <input name="p" type="password"></label>
  <label>Code <input name="code" type="text"></label>
  <button type="submit">Sign in</button></form></body></html>""",
    "/login3": """<html><body><h1>Sign in</h1><form method="post" action="/login">
  <label>Username <input name="u" type="text"></label>
  <label>Password <input name="p" type="password"></label>
  <button type="submit">Sign in</button></form>
  <footer><form action="/newsletter"><label>First name <input name="fn" type="text"></label>
  <label>Email address <input name="em" type="email"></label><button type="button">Subscribe</button></form></footer>
  </body></html>""",
    "/login4": """<html><body><h1>Sign in</h1><form method="post" action="/login">
  <label>Email <input name="u" type="text" oninput="document.getElementById('nx').disabled = !this.value"></label>
  <button type="button" id="nx" disabled onclick="setTimeout(() => document.getElementById('step2').hidden = false, 300)">Log in with password</button>
  <div id="step2" hidden><label>Password <input name="p" type="password"></label>
  <button type="submit">Sign in</button></div></form></body></html>""",
    "/login5": """<html><body><h1>Sign in</h1><form method="post" action="/login5">
  <label>Username <input name="u" type="text"></label>
  <label>Password <input name="p" type="password"></label>
  <button type="submit">Sign in</button></form></body></html>""",
    "/slowportal": """<html><body><h1>Loading</h1><nav id="n"></nav>
  <script>setTimeout(() => document.getElementById('n').textContent = 'Sign out', 2500)</script></body></html>""",
    "/portal": """<html><body><nav><a href="/jobs">Jobs</a> <a href="/logout">Sign out</a></nav><h1>Welcome back</h1>
  <h2>Senior roles</h2><ul><li><a href="/job/1">Chair, Finance Committee</a></li>
  <li><a href="/job/2">NED, Housing Trust</a></li></ul>
  <button id="d" onclick="confirm('Save search?') && (document.title='saved', document.getElementById('st').textContent='state:saved')">Save search</button>
  <p id="st">state:idle</p>
  <a href="/jobs" target="_blank">Open jobs in new tab</a></body></html>""",
    "/jobs": "<html><body><h1>All jobs</h1><p>Two vacancies match your saved search. "
             + "Each listing shows the organisation, the closing date and the time commitment per month. " * 8
             + "</p></body></html>",
    "/board": """<html><body><h1>Vacancies</h1><p>Roles are listed in the board below.</p>
  <iframe src="/board-inner" width="600" height="300"></iframe>
  <iframe src="/pixel" width="1" height="1" style="border:0"></iframe></body></html>""",
    "/board-inner": "<html><body><h2>Chair, Audit Committee</h2><p>Westgate Trust, closing 5 February 2027.</p>"
                    "<p>Template text ${'not'+'run'} stays as written.</p></body></html>",
    "/pixel": "<html><body><p>tracking pixel text</p></body></html>",
    "/shadowboard": """<html><body><h1>Job board</h1><div id="host"></div><script>
  const root = document.getElementById('host').attachShadow({mode: 'open'});
  root.innerHTML = '<article><h3>Treasurer, Riverside Charity</h3><p>Closing 9 March 2027.</p></article>';
  </script></body></html>""",
    "/tiny": "<html><body><p>Two vacancies</p></body></html>",
    "/job/1": "<html><body><h1>Chair, Finance Committee</h1><p>Northside Trust, closing 15 January 2027.</p></body></html>",
    "/job/2": "<html><body><h1>NED, Housing Trust</h1><p>Eastbank Homes, closing 22 January 2027.</p></body></html>",
    "/other": "<html><body><h1>Other origin</h1><p>You should not be able to read this.</p></body></html>",
    "/upload": """<html><body><h1>Upload</h1><input type="file" id="f">
  <div id="out">none</div>
  <script>document.getElementById('f').addEventListener('change', e =>
    document.getElementById('out').textContent = 'chosen:' + e.target.files[0].name)</script></body></html>""",
    "/echo": """<html><body><h1>Echo</h1><div id="v"></div><script>
  document.getElementById('v').textContent = new URLSearchParams(location.search).get('v') || ''</script></body></html>""",
}


def records_page():
    rows = "".join(
        f'<li class="rec"><a class="t" href="{html.escape(r["href"])}">{html.escape(r["title"])}</a> '
        f'<span class="o">{html.escape(r["org"])}</span> <span class="c">{html.escape(r["closing"])}</span></li>'
        for r in RECORDS)
    return f"<html><body><h1>Open roles</h1><ul>{rows}</ul></body></html>"


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body, code=200, extra=()):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def _own_base(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        authed = "sid=ok" in (self.headers.get("Cookie") or "")
        if path in ("/portal", "/records") and not authed:
            return self._send("", 302, [("Location", "/login")])
        if path == "/logout":
            return self._send("", 302, [("Location", "/login"), ("Set-Cookie", "sid=; Path=/; Max-Age=0")])
        if path == "/cookies":
            names = sorted(c.split("=")[0].strip() for c in (self.headers.get("Cookie") or "").split(";") if "=" in c)
            return self._send("<html><body><h1>Cookies</h1><p>names:" + ",".join(names) + "</p></body></html>")
        if path == "/out":
            others = [b for b in _BASES if b != self._own_base()]
            if not others:
                return self._send("no other server", 404)
            return self._send("", 302, [("Location", others[-1] + "/other")])
        if path == "/records":
            return self._send(records_page())
        if path in PAGES:
            return self._send(PAGES[path])
        self._send("not found", 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        form = urllib.parse.parse_qs(self.rfile.read(n).decode())
        path = urllib.parse.urlparse(self.path).path
        if path in ("/api/search", "/api/save"):
            return self._send("ok " + path)
        if path == "/login2":
            if form.get("u") == [USER] and form.get("p") == [PASSWORD] and form.get("code") == [CODE]:
                return self._send("", 302, [("Location", "/portal"), ("Set-Cookie", "sid=ok; Path=/")])
            return self._send("bad login", 401)
        if path == "/login5" and form.get("u") == [USER] and form.get("p") == [PASSWORD]:
            return self._send("", 302, [("Location", "/slowportal"), ("Set-Cookie", "sid=ok; Path=/")])
        if form.get("u") == [USER] and form.get("p") == [PASSWORD]:
            return self._send("", 302, [("Location", "/portal"), ("Set-Cookie", "sid=ok; Path=/")])
        self._send("bad login", 401)


def serve():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    _BASES.append(base)
    return srv, base
