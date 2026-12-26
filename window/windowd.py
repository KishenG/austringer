"""Plain Chrome windows that outlive the connection driving them.

A pool that starts one Chrome per connection ends that Chrome when the connection closes. A bot check can refuse a
browser while an automation client is attached, so a person needs the window with nothing attached. This service
starts Chrome on its own screen, passes the DevTools connection through while Austringer is driving, and passes the
screen (RFB, read by noVNC) through while a person is.

  POST   /sessions {"hosts": [...]}   start a window that can reach only these hosts -> {"id"}
  GET    /sessions/<id>/cdp           websocket: DevTools
  GET    /sessions/<id>/screen        websocket: the screen, as RFB
  POST   /sessions/<id>/show {"url"}  put this address in a fresh tab and close the others, without attaching
  DELETE /sessions/<id>               end it, with its profile
  GET    /novnc/<file>                noVNC's own files
  GET    /health

There is no password. Publish no port: only the Austringer container may reach this service.
"""
import asyncio
import logging
import os
import re
import secrets
import shutil
import signal
import socket
import tempfile
import time
from urllib.parse import quote, urlsplit

from aiohttp import ClientSession, ClientTimeout, WSMsgType, web

log = logging.getLogger("windowd")
CHROME = os.environ.get("CHROME_BIN", "google-chrome-stable")
CHROME_ARGS = os.environ.get("WINDOW_CHROME_ARGS", "").split()
NOVNC = os.environ.get("WINDOW_NOVNC", "/usr/share/novnc")
MAX_WINDOWS = int(os.environ.get("WINDOW_MAX", "2"))
IDLE_S = float(os.environ.get("WINDOW_IDLE_SECONDS", "900"))
START_S = 30.0
# Every window fills the screen, also after noVNC has changed the screen to the shape of the person's phone.
OPENBOX = """<?xml version="1.0"?><openbox_config xmlns="http://openbox.org/3.4/rc"><applications>
<application class="*" type="normal"><decor>no</decor><maximized>yes</maximized></application>
</applications></openbox_config>"""
HOST = re.compile(r"^(\*\.)?[a-z0-9]([a-z0-9.-]*[a-z0-9])?$")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def resolver_rules(hosts) -> str:
    """Every other name fails to resolve, so a person's window is held to the grant's hosts with nothing attached."""
    return ", ".join(["MAP * ~NOTFOUND"] + [f"EXCLUDE {h}" for h in hosts])


class Window:
    def __init__(self, hosts):
        self.id = secrets.token_urlsafe(18)
        self.hosts = hosts
        self.dir = tempfile.mkdtemp(prefix="window-")
        self.procs = []
        self.links = 0                      # open DevTools and screen connections
        self.last_used = time.monotonic()

    async def _run(self, *cmd, env=None):
        p = await asyncio.create_subprocess_exec(*cmd, env=env, start_new_session=True,
                                                 stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        self.procs.append(p)
        return p

    async def start(self, http):
        self.cdp, self.rfb = free_port(), free_port()
        display = next(n for n in range(20, 1000)
                       if not os.path.exists(f"/tmp/.X11-unix/X{n}") and not os.path.exists(f"/tmp/.X{n}-lock"))
        env = {**os.environ, "DISPLAY": f":{display}", "HOME": self.dir}
        await self._run("Xvnc", f":{display}", "-geometry", "1280x800", "-depth", "24", "-rfbport", str(self.rfb),
                        "-localhost", "-SecurityTypes", "None", "-AlwaysShared", "-nolisten", "tcp",
                        "-desktop", "austringer", env=env)
        await self._until(lambda: os.path.exists(f"/tmp/.X11-unix/X{display}"))
        with open(f"{self.dir}/openbox.xml", "w") as f:
            f.write(OPENBOX)
        await self._run("openbox", "--config-file", f"{self.dir}/openbox.xml", env=env)
        # No automation switch. The DevTools port listens on this container's loopback only.
        await self._run(CHROME, f"--user-data-dir={self.dir}/profile", f"--remote-debugging-port={self.cdp}",
                        "--no-first-run", "--no-default-browser-check", "--password-store=basic",
                        f"--host-resolver-rules={resolver_rules(self.hosts)}", "--start-maximized",
                        *CHROME_ARGS, "about:blank", env=env)
        deadline = time.monotonic() + START_S
        while True:
            try:
                self.tabs = await self._tabs(http)
                if self.tabs:
                    return
            except Exception:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError("Chrome did not start")
            await asyncio.sleep(0.2)

    async def _until(self, ready):
        deadline = time.monotonic() + START_S
        while not ready():
            if time.monotonic() > deadline:
                raise RuntimeError("the screen did not start")
            await asyncio.sleep(0.1)

    async def _tabs(self, http):
        async with http.get(f"http://127.0.0.1:{self.cdp}/json/list") as r:
            return [t["id"] for t in await r.json(content_type=None) if t["type"] == "page"]

    async def show(self, http, url):
        """Chrome's own HTTP endpoints open and close tabs; no DevTools session is attached."""
        old = await self._tabs(http)
        async with http.put(f"http://127.0.0.1:{self.cdp}/json/new?{quote(url, safe='')}") as r:
            r.raise_for_status()
        for t in old:
            async with http.get(f"http://127.0.0.1:{self.cdp}/json/close/{t}"):
                pass

    async def devtools_url(self, http):
        async with http.get(f"http://127.0.0.1:{self.cdp}/json/version") as r:
            return (await r.json(content_type=None))["webSocketDebuggerUrl"]

    async def stop(self):
        for sig in (signal.SIGTERM, signal.SIGKILL):
            for p in reversed(self.procs):
                if p.returncode is None:
                    try:
                        os.killpg(p.pid, sig)
                    except ProcessLookupError:
                        pass
            try:
                await asyncio.wait_for(asyncio.gather(*(p.wait() for p in self.procs)), 5)
                break
            except asyncio.TimeoutError:
                pass
        shutil.rmtree(self.dir, ignore_errors=True)


class Service:
    def __init__(self):
        self.windows = {}
        self.lock = asyncio.Lock()
        self.app = web.Application()
        r = self.app.router
        r.add_get("/health", self.health)
        r.add_post("/sessions", self.create)
        r.add_delete("/sessions/{id}", self.delete)
        r.add_post("/sessions/{id}/show", self.show)
        r.add_get("/sessions/{id}/cdp", self.cdp)
        r.add_get("/sessions/{id}/screen", self.screen)
        if os.path.isdir(NOVNC):
            r.add_static("/novnc", NOVNC)
        self.app.cleanup_ctx.append(self._life)

    async def _life(self, app):
        self.http = ClientSession(timeout=ClientTimeout(total=10))
        reaper = asyncio.ensure_future(self._reap())
        yield
        reaper.cancel()
        for w in list(self.windows.values()):
            await w.stop()
        await self.http.close()

    async def _reap(self):
        while True:
            await asyncio.sleep(5)
            for w in list(self.windows.values()):
                if not w.links and time.monotonic() - w.last_used > IDLE_S:
                    log.info("window ended: idle")
                    self.windows.pop(w.id, None)
                    await w.stop()

    def _get(self, request) -> Window:
        w = self.windows.get(request.match_info["id"])
        if w is None:
            raise web.HTTPNotFound(text="no such window")
        w.last_used = time.monotonic()
        return w

    async def health(self, request):
        return web.json_response({"ok": True, "windows": len(self.windows), "max": MAX_WINDOWS})

    async def create(self, request):
        try:
            hosts = [str(h) for h in (await request.json())["hosts"]]
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(text="hosts is a list of host names")
        if not hosts or not all(HOST.match(h) for h in hosts):
            raise web.HTTPBadRequest(text="hosts is a list of host names")
        async with self.lock:
            if len(self.windows) >= MAX_WINDOWS:
                raise web.HTTPTooManyRequests(text=f"{MAX_WINDOWS} windows are already open")
            w = Window(hosts)
            try:
                await w.start(self.http)
            except BaseException:
                await w.stop()
                raise
            self.windows[w.id] = w
        return web.json_response({"id": w.id})

    async def delete(self, request):
        w = self._get(request)
        self.windows.pop(w.id, None)
        await w.stop()
        return web.json_response({"ended": True})

    async def show(self, request):
        w = self._get(request)
        url = str((await request.json()).get("url", ""))
        if urlsplit(url).scheme not in ("http", "https"):
            raise web.HTTPBadRequest(text="url is an http or https address")
        await w.show(self.http, url)
        return web.json_response({"shown": True})

    async def cdp(self, request):
        w = self._get(request)
        ws = web.WebSocketResponse(max_msg_size=0, compress=False)
        await ws.prepare(request)
        w.links += 1
        try:
            async with ClientSession() as http, http.ws_connect(await w.devtools_url(self.http), max_msg_size=0) as up:
                await both(relay(ws, up), relay(up, ws))
        finally:
            w.links -= 1
            w.last_used = time.monotonic()
            await ws.close()
        return ws

    async def screen(self, request):
        w = self._get(request)
        ws = web.WebSocketResponse(max_msg_size=0, compress=False, heartbeat=20)
        await ws.prepare(request)
        w.links += 1
        writer = None
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", w.rfb)

            async def out():
                while data := await reader.read(65536):
                    await ws.send_bytes(data)

            async def back():
                async for m in ws:
                    if m.type == WSMsgType.BINARY:
                        writer.write(m.data)
                        await writer.drain()

            await both(out(), back())
        finally:
            w.links -= 1
            w.last_used = time.monotonic()
            if writer is not None:
                writer.close()
            await ws.close()
        return ws


async def relay(src, dst):
    async for m in src:
        if m.type == WSMsgType.TEXT:
            await dst.send_str(m.data)
        elif m.type == WSMsgType.BINARY:
            await dst.send_bytes(m.data)


async def both(*coros):
    """Run until the first of them ends: either side closing closes the other."""
    tasks = [asyncio.ensure_future(c) for c in coros]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    web.run_app(Service().app, host=os.environ.get("WINDOW_BIND", "0.0.0.0"),
                port=int(os.environ.get("WINDOW_PORT", "3000")), access_log=None)
