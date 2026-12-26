"""Live view for a hand login: one page, from a phone, over the tailnet, behind a one-time token.

Built on the browser's own protocol: `Page.startScreencast` for frames, `Input.dispatchMouseEvent`,
`Input.dispatchKeyEvent` and `Input.insertText` for input, through a CDP session on the one page.

Why not Playwright's own dashboard (`browser.bind()` plus `dashboardApp.js`)? It was tried on
16 December 2026 (Playwright 1.66.0): it does attach to a browser Crawl4AI is connected to, and it
serves a web UI on a host and port. But it lists every tab of every context in the browser, so on a
shared pool it would show other agents' sessions and logins, and its only access control is a random
URL path that does not expire. A live view for one login must show one page behind a token that dies. The page body is served to one human; keystrokes are never logged.

While a view is open the driven page is emulated at the phone's own size (`Emulation.setDeviceMetricsOverride`
on the view's CDP session), so a site lays itself out for the screen it is shown on. Chromium drops the override
when that session detaches, and the view clears it first, so the agent gets its own viewport back. A view whose
link dies (Done, expiry, or the session closing) is told so and closed; each view leaves one audit row counting
taps, scrolls and keys, never their content.

A session in a plain window (`browser: window`) is shown another way, because nothing may be attached to its
browser: noVNC draws the window's screen, relayed from the window service behind the same one-time token.
"""
import asyncio
import base64
import html
import json
import logging
import time
from collections import deque
from typing import Optional

from aiohttp import ClientError, ClientSession, WSMsgType, web

from austringer.approval import Approvals, _authorised, add_routes as add_approval_routes
from austringer.handoff import Handoff, HandoffError

log = logging.getLogger("austringer.viewer")

MIN_W, MAX_W, MIN_H, MAX_H = 320, 1280, 400, 2000
WATCH_S = 1.0
IN_FLIGHT = 2
ENDED = "This session has ended. You can close this page."

KEYS = {  # key -> (code, windowsVirtualKeyCode, text)
    "Backspace": ("Backspace", 8, None), "Tab": ("Tab", 9, None), "Enter": ("Enter", 13, "\r"),
    "Escape": ("Escape", 27, None), "ArrowLeft": ("ArrowLeft", 37, None), "ArrowUp": ("ArrowUp", 38, None),
    "ArrowRight": ("ArrowRight", 39, None), "ArrowDown": ("ArrowDown", 40, None), "Delete": ("Delete", 46, None),
    "Home": ("Home", 36, None), "End": ("End", 35, None),
}

PAGE = """<!doctype html><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<meta name=referrer content=no-referrer><title>Austringer live view</title>
<style>
html,body{margin:0;height:100%;background:#111;color:#eee;font:16px system-ui;overflow:hidden}
#bar{display:flex;gap:.5rem;align-items:center;padding:.4rem .6rem;background:#222}
#bar span{flex:1;opacity:.8}button{font:inherit;padding:.5rem .9rem;border:0;border-radius:6px}
#done{background:#2e7d32;color:#fff}#kb{background:#444;color:#fff}
#wrap{position:absolute;top:3rem;left:0;right:0;bottom:0;display:flex;justify-content:center;align-items:flex-start}
#v{max-width:100%;max-height:100%;touch-action:none;background:#000;user-select:none}
i.tap{position:fixed;width:28px;height:28px;margin:-14px;border-radius:50%;background:#4a90e2;opacity:.5;pointer-events:none}
#k{position:fixed;left:-1000px;top:0;opacity:0}
#end{display:none;position:absolute;top:3rem;left:0;right:0;bottom:0;background:#111e;padding:2rem;text-align:center}
</style>
<div id=bar><span id=st>connecting</span><button id=kb>Keyboard</button><button id=done>Done</button></div>
<div id=wrap><img id=v alt=""></div><div id=end></div><input id=k autocomplete=off autocapitalize=off autocorrect=off spellcheck=false>
<script>
const path = location.pathname, ws = new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+path+'/ws');
const v = document.getElementById('v'), k = document.getElementById('k'), st = document.getElementById('st');
let dev = {w: 1, h: 1}, down = null, ended = false, doneSent = false;
const wrap = document.getElementById('wrap'), end = document.getElementById('end');
const finish = t => { ended = true; st.textContent = t; end.textContent = t; end.style.display = 'block'; };
const size = () => send({t: 'size', w: Math.round(wrap.clientWidth), h: Math.round(wrap.clientHeight)});
ws.onopen = () => { st.textContent = 'connected'; size(); };
ws.onclose = () => { if (!ended && !doneSent) finish('Disconnected. Reload to try again, or ask for a new link.'); };
ws.binaryType = 'blob';
let drawing = false, waiting = null;     // every picture is confirmed once, drawn or skipped, or the server would stall
const show = b => { if (drawing) { if (waiting) send({t: 'ack'}); waiting = b; return; }
  drawing = true; const u = URL.createObjectURL(b);
  v.onload = v.onerror = () => { URL.revokeObjectURL(u); drawing = false; send({t: 'ack'}); if (waiting) { const n = waiting; waiting = null; show(n); } };
  v.src = u; };
ws.onmessage = e => { if (typeof e.data !== 'string') return show(e.data);
  const m = JSON.parse(e.data);
  if (m.t === 'dims') dev = {w: m.w, h: m.h};
  else if (m.t === 'end' && !doneSent) finish(m.text); };
const send = o => ws.readyState === 1 && ws.send(JSON.stringify(o));
window.addEventListener('resize', () => { clearTimeout(window._rs); window._rs = setTimeout(size, 300); });
// Movement is sent once per drawn frame, and a tap shows a mark at once, before the page answers.
let moved = null, queued = false;
const flush = () => { queued = false; if (moved) { send(moved); moved = null; } };
const later = o => { if (moved && moved.t === 'wheel' && o.t === 'wheel') { o.dx += moved.dx; o.dy += moved.dy; }
  else if (moved && moved.t !== o.t) flush();
  moved = o; if (!queued) { queued = true; requestAnimationFrame(flush); } };
const mark = e => { const d = document.createElement('i'); d.className = 'tap'; d.style.left = e.clientX + 'px'; d.style.top = e.clientY + 'px';
  document.body.append(d); setTimeout(() => d.remove(), 350); };
const pos = e => { const r = v.getBoundingClientRect(); return {x: (e.clientX - r.left) * dev.w / r.width, y: (e.clientY - r.top) * dev.h / r.height}; };
v.addEventListener('pointerdown', e => { v.setPointerCapture(e.pointerId); down = {...pos(e), cx: e.clientX, cy: e.clientY, moved: false, type: e.pointerType};
  if (e.pointerType !== 'touch') send({t: 'mouse', type: 'mousePressed', ...pos(e)}); });
v.addEventListener('pointermove', e => { if (!down) { if (e.pointerType !== 'touch') later({t: 'mouse', type: 'mouseMoved', ...pos(e)}); return; }
  if (down.type === 'touch') { const dy = down.cy - e.clientY, dx = down.cx - e.clientX;
    if (Math.abs(dy) + Math.abs(dx) > 8) { down.moved = true; const p = pos(e); later({t: 'wheel', x: p.x, y: p.y, dx: dx * dev.w / v.clientWidth, dy: dy * dev.h / v.clientHeight}); down.cx = e.clientX; down.cy = e.clientY; } }
  else later({t: 'mouse', type: 'mouseMoved', ...pos(e)}); });
v.addEventListener('pointerup', e => { if (!down) return; flush();
  if (down.type === 'touch') { if (!down.moved) { mark(e); send({t: 'mouse', x: down.x, y: down.y, type: 'mousePressed'}); send({t: 'mouse', x: down.x, y: down.y, type: 'mouseReleased'}); k.focus(); } }
  else send({t: 'mouse', type: 'mouseReleased', ...pos(e)}); down = null; });
v.addEventListener('contextmenu', e => e.preventDefault());
v.addEventListener('wheel', e => { e.preventDefault(); const p = pos(e); later({t: 'wheel', x: p.x, y: p.y, dx: e.deltaX, dy: e.deltaY}); }, {passive: false});
k.addEventListener('input', e => { if (k.value) { send({t: 'text', text: k.value}); k.value = ''; } });
k.addEventListener('keydown', e => { if (['Backspace','Tab','Enter','Escape','ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Delete','Home','End'].includes(e.key)) { e.preventDefault(); send({t: 'key', key: e.key}); } });
document.addEventListener('keydown', e => { if (document.activeElement !== k) k.focus(); });
document.getElementById('kb').onclick = () => k.focus();
document.getElementById('done').onclick = async () => { doneSent = true; st.textContent = 'finishing'; const r = await fetch(path + '/done', {method: 'POST'}); finish(await r.text()); };
</script>"""

# The phone lays this page out 520 wide, because Chrome's window is no narrower than 500; noVNC then sizes the screen to it.
WINDOW_PAGE = """<!doctype html><meta charset=utf-8>
<meta name=viewport content="width=520,maximum-scale=1,user-scalable=no">
<meta name=referrer content=no-referrer><title>Austringer live view</title>
<style>
html,body{margin:0;height:100%;background:#111;color:#eee;font:20px system-ui;overflow:hidden}
#bar{display:flex;gap:.5rem;align-items:center;padding:.4rem .6rem;height:3rem;box-sizing:border-box;background:#222}
#bar span{flex:1;opacity:.8;white-space:nowrap;overflow:hidden}button{font:inherit;padding:.4rem .9rem;border:0;border-radius:6px}
#done{background:#2e7d32;color:#fff}#kb{background:#444;color:#fff}
#screen{position:absolute;top:3rem;left:0;right:0;bottom:0}
#k{position:fixed;left:-1000px;top:0;opacity:0}
#end{display:none;position:absolute;top:3rem;left:0;right:0;bottom:0;background:#111e;padding:2rem;text-align:center}
</style>
<div id=bar><span id=st>connecting</span><button id=kb>Keyboard</button><button id=done>Done</button></div>
<div id=screen></div><div id=end></div><input id=k autocomplete=off autocapitalize=off autocorrect=off spellcheck=false>
<script type=module>
const path = location.pathname, $ = id => document.getElementById(id), st = $('st'), k = $('k'), end = $('end');
let ended = false, doneSent = false;
const finish = t => { ended = true; st.textContent = t; end.textContent = t; end.style.display = 'block'; };
const {default: RFB} = await import(path + '/novnc/core/rfb.js');
const rfb = new RFB($('screen'), (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + path + '/screen');
rfb.resizeSession = true; rfb.scaleViewport = true; rfb.showDotCursor = true;
rfb.addEventListener('connect', () => { st.textContent = 'two fingers scroll'; });
rfb.addEventListener('disconnect', () => { if (!ended && !doneSent) finish('Disconnected. Reload to try again, or ask for a new link.'); });
const KEYS = {Backspace: 0xff08, Tab: 0xff09, Enter: 0xff0d, Escape: 0xff1b, ArrowLeft: 0xff51, ArrowUp: 0xff52,
  ArrowRight: 0xff53, ArrowDown: 0xff54, Delete: 0xffff, Home: 0xff50, End: 0xff57};
k.addEventListener('input', () => { for (const c of k.value) { const p = c.codePointAt(0); rfb.sendKey(p < 256 ? p : 0x01000000 | p); } k.value = ''; });
k.addEventListener('keydown', e => { if (KEYS[e.key]) { e.preventDefault(); rfb.sendKey(KEYS[e.key]); } });
$('kb').onclick = () => k.focus();
$('done').onclick = async () => { doneSent = true; st.textContent = 'finishing'; const r = await fetch(path + '/done', {method: 'POST'}); finish(await r.text()); };
</script>"""


COOKIE_PAGE = """<!doctype html><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><meta name=referrer content=no-referrer>
<title>Austringer: session for {site}</title>
<style>body{{margin:0;padding:1rem;background:#111;color:#eee;font:16px system-ui}}textarea{{width:100%;height:8rem;
font:14px monospace}}button{{font:inherit;padding:.6rem 1rem;border:0;border-radius:6px;background:#2e7d32;color:#fff}}
</style><h1>Session for {site}</h1>
<p>In a browser where you are signed in to {site}, copy the value of <b>{names}</b> (developer tools, Application,
Cookies), or the whole Cookie header of a request, and paste it here. Only the cookies named here are kept.</p>
<form method=post><textarea name=cookie autocomplete=off autocapitalize=off spellcheck=false required></textarea>
<p><button>Save</button></p></form>"""


SITE_PAGE = """<!doctype html><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><meta name=referrer content=no-referrer>
<title>Austringer: add {site}</title>
<style>body{{margin:0;padding:1rem;background:#111;color:#eee;font:16px system-ui}}input[type=text]{{width:100%;
font:inherit;padding:.4rem}}label{{display:block;margin:.3rem 0}}code{{word-break:break-all}}
button{{font:inherit;padding:.6rem 1rem;border:0;border-radius:6px;background:#2e7d32;color:#fff}}</style>
<h1>Add {site}</h1><p>From <code>{start}</code>. Ticked addresses become the site's grant: pages may load from them,
and nothing is posted except a login form.</p>
<form method=post>
<h2>This site</h2>{own}
<h2>Other companies</h2><p>Allow only what the page needs: a sign-in or content provider, not adverts or tracking.
If the page is blank or broken once added, an unticked script or frame here is the usual cause.</p>{third}
<h2>Signed-in text</h2><p>Text that shows only when you are signed in, such as Log out. Austringer keeps your login when
it sees it. Leave it empty if you will not sign in.</p><input type=text name=marker maxlength=100>
<h2>Terms</h2><p>Address of the site's terms of use:</p><input type=text name=terms_url value="{terms}">
<label><input type=checkbox name=accept value=yes required> I have checked the terms allow this use, or I accept
the risk.</label>
<p><button>Allow this site</button></p></form>"""


class Viewer:
    def __init__(self, handoff: Optional[Handoff], approvals: Optional[Approvals] = None, host: str = "127.0.0.1",
                 port: int = 9500, cookies=None, site_drafts=None):
        self.handoff = handoff
        self.approvals = approvals
        self.cookies = cookies
        self.site_drafts = site_drafts
        self.host = host
        self.port = port
        self._runner = None
        self.app = web.Application()
        self.app.router.add_get("/v/{token}", self._page)
        self.app.router.add_get("/v/{token}/ws", self._ws)
        self.app.router.add_get("/v/{token}/novnc/{file:[A-Za-z0-9_/.-]+}", self._novnc)
        self.app.router.add_get("/v/{token}/screen", self._screen)
        self.app.router.add_post("/v/{token}/done", self._done)
        if cookies is not None:
            self.app.router.add_get("/c/{token}", self._cookie_page)
            self.app.router.add_post("/c/{token}", self._cookie_save)
        if site_drafts is not None:
            self.app.router.add_get("/s/{token}", self._site_page)
            self.app.router.add_post("/s/{token}", self._site_save)
        if approvals is not None:
            add_approval_routes(self.app, approvals)

    async def start(self):
        self._runner = web.AppRunner(self.app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, self.host, self.port).start()

    async def stop(self):
        if self._runner:
            await self._runner.cleanup()

    @staticmethod
    def _headers():
        return {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}

    def _refused(self, request):
        """The live view answers only to the approver's own tailnet identity, as the approve page does."""
        if self.approvals is None:
            return None
        why = _authorised(self.approvals, request)
        return web.Response(status=403, text=why, headers=self._headers()) if why else None

    async def _page(self, request):
        if (r := self._refused(request)) is not None:
            return r
        if not self.handoff.valid(request.match_info["token"]):
            return web.Response(status=404, text="This link is unknown, used or expired.", headers=self._headers())
        s = self.handoff.session_for(request.match_info["token"])
        return web.Response(text=PAGE if s.window is None else WINDOW_PAGE, content_type="text/html",
                            headers=self._headers())

    def _window(self, request):
        """The plain window behind this link, or None."""
        s = self.handoff.session_for(request.match_info["token"])
        return (s, s.window) if s is not None and s.window is not None else (None, None)

    async def _novnc(self, request):
        """noVNC's own files, from the window service that carries them."""
        if (r := self._refused(request)) is not None:
            return r
        _, window = self._window(request)
        name = request.match_info["file"]
        if window is None or not name.endswith(".js") or ".." in name:
            return web.Response(status=404, headers=self._headers())
        try:
            async with ClientSession() as http, http.get(f"{window.novnc}/{name}") as up:
                if up.status != 200:
                    return web.Response(status=404, headers=self._headers())
                return web.Response(body=await up.read(), content_type="text/javascript", headers=self._headers())
        except ClientError:
            return web.Response(status=502, text="the window service did not answer", headers=self._headers())

    async def _screen(self, request):
        """The window's screen, passed through while the link lives. What the person does is not read or counted."""
        if (r := self._refused(request)) is not None:
            return r
        token = request.match_info["token"]
        s, window = self._window(request)
        if window is None:
            return web.Response(status=404, text=ENDED, headers=self._headers())
        ws = web.WebSocketResponse(heartbeat=20, compress=False, max_msg_size=0)
        await ws.prepare(request)
        started = time.monotonic()

        async def relay(src, dst):
            async for m in src:
                if m.type == WSMsgType.BINARY:
                    await dst.send_bytes(m.data)

        async def watch():
            ev = self.handoff.ended(token)
            while self.handoff.valid(token):        # also notices expiry, which no event marks
                try:
                    await asyncio.wait_for(ev.wait(), WATCH_S)
                except asyncio.TimeoutError:
                    pass

        try:
            async with ClientSession() as http, http.ws_connect(window.ws_url + "/screen", max_msg_size=0) as up:
                tasks = [asyncio.ensure_future(c) for c in (relay(ws, up), relay(up, ws), watch())]
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        except ClientError:
            log.info("the window service did not answer")
        finally:
            self.handoff.view_closed(s, {"seconds": round(time.monotonic() - started)},
                                     "closed_by_viewer" if self.handoff.valid(token) else "link_ended")
            await ws.close()
        return ws

    async def _cookie_page(self, request):
        if self.approvals is None or (r := self._refused(request)) is not None:
            return r if self.approvals is not None else web.Response(status=403, text="no approver is configured")
        grant = self.cookies.pending(request.match_info["token"])
        if grant is None:
            return web.Response(status=404, text="This link is unknown, used or expired.", headers=self._headers())
        names = ", ".join(html.escape(c["name"]) for c in grant.session_cookies)
        body = COOKIE_PAGE.format(site=html.escape(grant.site), names=names)
        return web.Response(text=body, content_type="text/html", headers=self._headers())

    async def _cookie_save(self, request):
        if self.approvals is None or (r := self._refused(request)) is not None:
            return r if self.approvals is not None else web.Response(status=403, text="no approver is configured")
        from austringer.cookies import CookieError
        token = request.match_info["token"]
        if self.cookies.pending(token) is None:
            return web.Response(status=404, text="This link is unknown, used or expired.", headers=self._headers())
        form = await request.post()
        try:
            n = self.cookies.accept(token, str(form.get("cookie", "")))
        except CookieError as e:
            return web.Response(status=400, text=f"Not saved: {e}. Go back and paste again.", headers=self._headers())
        return web.Response(text=f"Saved {n} cookie{'s' if n != 1 else ''}. You can close this page.",
                            headers=self._headers())

    def _gate(self, request):
        if self.approvals is None:
            return web.Response(status=403, text="no approver is configured", headers=self._headers())
        return self._refused(request)

    async def _site_page(self, request):
        if (r := self._gate(request)) is not None:
            return r
        t = self.site_drafts.pending(request.match_info["token"])
        if t is None:
            return web.Response(status=404, text="This link is unknown, used or expired.", headers=self._headers())
        d = t["draft"]

        def box(origin, note, ticked):
            o = html.escape(origin)
            return (f"<label><input type=checkbox name=origin value=\"{o}\"{' checked' if ticked else ''}> "
                    f"<code>{o}</code> {note}</label>")
        start = html.escape(d["start_origin"])
        own = [f"<label><input type=checkbox checked disabled> <code>{start}</code> (the page itself)</label>"]
        own += [box(o, "(page)", True) for o in d["origins"] if o != d["start_origin"]]
        own += [box(o, "(scripts, images)", True) for o in d["subresource_origins"]]
        notes = {"frame": "(part of the page)", "script": "(scripts: the page may be blank without it)",
                 "style": "(styles, fonts)", "image": "(images)", "other": "(other)"}
        third = [box(x["origin"], notes.get(x["kind"], "(other)"), False)
                 for x in d["third_party"]] or ["<p>None seen.</p>"]
        body = SITE_PAGE.format(site=html.escape(t["site"]), start=html.escape(d["start_url"]), own="".join(own),
                                third="".join(third), terms=start)
        return web.Response(text=body, content_type="text/html", headers=self._headers())

    async def _site_save(self, request):
        if (r := self._gate(request)) is not None:
            return r
        from austringer.addsite import SiteDraftError
        token = request.match_info["token"]
        if self.site_drafts.pending(token) is None:
            return web.Response(status=404, text="This link is unknown, used or expired.", headers=self._headers())
        form = await request.post()
        try:
            site = self.site_drafts.accept(token, [str(v) for v in form.getall("origin", [])],
                                           str(form.get("terms_url", "")), form.get("accept") == "yes",
                                           str(form.get("marker", "")))
        except SiteDraftError as e:
            return web.Response(status=400, text=f"Not added: {e}. Go back and try again.", headers=self._headers())
        return web.Response(text=f"Added {site}. The agent can open it now. You can close this page.",
                            headers=self._headers())

    async def _done(self, request):
        if (r := self._refused(request)) is not None:
            return r
        try:
            res = await self.handoff.complete(request.match_info["token"])
        except HandoffError as e:
            return web.Response(status=400, text=str(e), headers=self._headers())
        return web.Response(text="Done: " + res["status"].replace("_", " "), headers=self._headers())

    async def _ws(self, request):
        if (r := self._refused(request)) is not None:
            return r
        token = request.match_info["token"]
        ws = web.WebSocketResponse(heartbeat=20, compress=False)     # JPEG does not compress
        await ws.prepare(request)
        s = self.handoff.session_for(token)
        try:
            cdp = await s.context.new_cdp_session(s.page) if s is not None else None
        except Exception:
            cdp = None      # the session closed between the link check and here
        if cdp is None:
            await self._end(ws, ENDED)
            return ws
        counts = {"taps": 0, "scrolls": 0, "keys": 0, "text": 0, "dropped": 0}
        reason = "closed_by_viewer"

        # The phone confirms each picture it has drawn. At most IN_FLIGHT are on the way; while it is behind, a newer
        # picture replaces the one waiting, so a slow link shows fewer pictures, never old ones.
        latest, dims, unseen, ready = None, None, 0, asyncio.Event()

        async def frame(params):
            nonlocal latest
            latest = params
            ready.set()
            try:
                await cdp.send("Page.screencastFrameAck", {"sessionId": params["sessionId"]})
            except Exception:
                pass

        async def push():
            nonlocal latest, dims, unseen
            while not ws.closed:
                await ready.wait()
                if latest is None or unseen >= IN_FLIGHT:
                    ready.clear()
                    continue
                params, latest = latest, None
                m = params["metadata"]
                try:
                    if dims != (m["deviceWidth"], m["deviceHeight"]):
                        dims = (m["deviceWidth"], m["deviceHeight"])
                        await ws.send_str(json.dumps({"t": "dims", "w": dims[0], "h": dims[1]}))
                    unseen += 1
                    await ws.send_bytes(base64.b64decode(params["data"]))
                except Exception:
                    return

        inputs, arrived = deque(), asyncio.Event()

        async def act():
            while True:
                await arrived.wait()
                if not inputs:
                    arrived.clear()
                    continue
                m = inputs.popleft()
                if not self.handoff.valid(token):
                    return                      # Done or expired: the page is the agent's again
                try:
                    await self._input(cdp, m)
                    self._count(counts, m)
                except Exception:
                    counts["dropped"] += 1
                    log.debug("input message dropped")      # never log what was typed

        async def watch():
            # Done, expiry and a closed session all kill the link; the view says so rather than going blank.
            ev = self.handoff.ended(token)
            while not ws.closed:
                try:
                    await asyncio.wait_for(ev.wait(), WATCH_S)
                except asyncio.TimeoutError:
                    pass
                if not self.handoff.valid(token):     # also notices expiry, which no event marks
                    await self._end(ws, ENDED)
                    return

        cdp.on("Page.screencastFrame", lambda p: asyncio.ensure_future(frame(p)))
        await cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 60, "everyNthFrame": 1})
        tasks = [asyncio.ensure_future(c) for c in (watch(), push(), act())]
        started = time.monotonic()
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                if not self.handoff.valid(token):
                    reason = "link_ended"
                    break
                try:
                    m = json.loads(msg.data)
                    kind = m.get("t")
                except (ValueError, AttributeError):
                    counts["dropped"] += 1
                    continue
                if kind == "ack":
                    unseen = max(0, unseen - 1)
                    ready.set()
                    continue
                if kind == "wheel" and inputs and inputs[-1].get("t") == "wheel":
                    try:                        # the page is behind: one longer scroll
                        m["dx"], m["dy"] = (float(m.get(k, 0)) + float(inputs[-1].get(k, 0)) for k in ("dx", "dy"))
                    except (TypeError, ValueError):
                        counts["dropped"] += 1
                        continue
                    inputs.pop()
                inputs.append(m)
                arrived.set()
            if not self.handoff.valid(token):
                reason = "link_ended"
        finally:
            for task in tasks:
                task.cancel()
            try:
                await cdp.send("Page.stopScreencast")
                await cdp.send("Emulation.clearDeviceMetricsOverride")
                await cdp.detach()
            except Exception:
                pass
            counts["seconds"] = round(time.monotonic() - started)
            log.info("live view closed: %s", " ".join(f"{k}={v}" for k, v in counts.items()))
            self.handoff.view_closed(s, counts, reason)
        return ws

    @staticmethod
    async def _end(ws, text):
        try:
            await ws.send_str(json.dumps({"t": "end", "text": text}))
            await ws.close()
        except Exception:
            pass

    @staticmethod
    def _count(counts, m):
        t = m.get("t")
        if t == "mouse" and m.get("type") == "mousePressed":
            counts["taps"] += 1
        elif t == "wheel":
            counts["scrolls"] += 1
        elif t == "key":
            counts["keys"] += 1
        elif t == "text":
            counts["text"] += 1

    @staticmethod
    async def _input(cdp, m):
        t = m.get("t")
        if t == "size":
            w, h = int(m["w"]), int(m["h"])
            await cdp.send("Emulation.setDeviceMetricsOverride", {
                "width": min(max(w, MIN_W), MAX_W), "height": min(max(h, MIN_H), MAX_H),
                "deviceScaleFactor": 0, "mobile": False})
        elif t == "mouse":
            await cdp.send("Input.dispatchMouseEvent", {
                "type": m["type"], "x": m["x"], "y": m["y"], "button": "left" if m["type"] != "mouseMoved" else "none",
                "buttons": 1 if m["type"] == "mousePressed" else 0, "clickCount": 1})
        elif t == "wheel":
            await cdp.send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": m["x"], "y": m["y"],
                                                        "deltaX": m.get("dx", 0), "deltaY": m.get("dy", 0)})
        elif t == "text":
            await cdp.send("Input.insertText", {"text": str(m["text"])[:200]})
        elif t == "key" and m.get("key") in KEYS:
            code, vk, text = KEYS[m["key"]]
            base = {"key": m["key"], "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
            await cdp.send("Input.dispatchKeyEvent", {**base, "type": "keyDown", **({"text": text} if text else {})})
            await cdp.send("Input.dispatchKeyEvent", {**base, "type": "keyUp"})
