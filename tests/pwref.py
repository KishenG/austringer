"""The pinned Playwright MCP as a reference: spawned over stdio, spoken to in plain JSON-RPC.

Playwright MCP is the specification of tool behaviour here, never code that ships.
The pin lives in package.json; `npm install` puts it in node_modules. Without that, npx fetches the same pin.
"""
import json
import os
import shutil
import subprocess

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def pinned_version() -> str:
    with open(os.path.join(ROOT, "package.json")) as f:
        return json.load(f)["devDependencies"]["@playwright/mcp"]


def command(extra=()):
    local = os.path.join(ROOT, "node_modules", ".bin", "playwright-mcp")
    base = [local] if os.path.exists(local) else ["npx", "-y", f"@playwright/mcp@{pinned_version()}"]
    args = ["--headless", "--no-sandbox"]
    if os.environ.get("CHROME"):
        args += ["--executable-path", os.environ["CHROME"]]
    return base + args + list(extra)


class PwMcp:
    def __init__(self, extra=()):
        if not shutil.which("node"):
            raise RuntimeError("node is not installed; the reference needs it")
        self.p = subprocess.Popen(command(extra), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, cwd=ROOT)
        self.n = 0
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "austringer-test", "version": "0"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, o):
        self.p.stdin.write(json.dumps(o) + "\n")
        self.p.stdin.flush()

    def rpc(self, method, params=None):
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("the reference closed its output")
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("id") == self.n:
                if "error" in r:
                    raise RuntimeError(f"{method}: {r['error']}")
                return r["result"]

    def tools(self):
        return self.rpc("tools/list")["tools"]

    def call(self, name, args=None):
        r = self.rpc("tools/call", {"name": name, "arguments": args or {}})
        return "".join(c.get("text", "") for c in r.get("content", []))

    def close(self):
        try:
            self.p.terminate()
            self.p.wait(timeout=5)
        except Exception:
            self.p.kill()
