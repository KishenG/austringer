"""Tiny portal fixture: login (cookie), portal listing, dialog, upload, new tab."""
import http.server, threading, urllib.parse

PAGES = {
 "/login": """<html><body><h1>Sign in</h1><form method="post" action="/login">
  <label>Username <input name="u" type="text"></label>
  <label>Password <input name="p" type="password"></label>
  <button type="submit">Sign in</button></form></body></html>""",
 "/portal": """<html><body><nav><a href="/jobs">Jobs</a></nav><h1>Welcome back</h1>
  <h2>Senior roles</h2><ul><li><a href="/job/1">Chair, Finance Committee</a></li>
  <li><a href="/job/2">NED, Housing Trust</a></li></ul>
  <button id="d" onclick="confirm('Save search?') && (document.title='saved')">Save search</button>
  <a href="/jobs" target="_blank">Open jobs in new tab</a></body></html>""",
 "/jobs": "<html><body><h1>All jobs</h1><p>Two vacancies match your saved search. " + "Each listing shows the organisation, the closing date and the time commitment per month. " * 8 + "</p></body></html>",
}

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, body, code=200, extra=()):
        b = body.encode(); self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        for k, v in extra: self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        authed = "sid=ok" in (self.headers.get("Cookie") or "")
        if path == "/portal" and not authed: return self._send("", 302, [("Location", "/login")])
        if path in PAGES: return self._send(PAGES[path])
        self._send("not found", 404)
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); form = urllib.parse.parse_qs(self.rfile.read(n).decode())
        if form.get("u") == ["demo"] and form.get("p") == ["s3cret"]:
            return self._send("", 302, [("Location", "/portal"), ("Set-Cookie", "sid=ok; Path=/")])
        self._send("bad login", 401)

def serve():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"
