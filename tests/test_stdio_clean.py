import json
import os
import subprocess
import sys

from tharness import check, done

env = dict(os.environ, AUSTRINGER_CHROME=os.environ.get("CHROME", ""), PYTHONUNBUFFERED="1")
p = subprocess.Popen([sys.executable, "-m", "austringer", "--stdio", "--sites", "/nonexistent"],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
req = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
       "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}
p.stdin.write(json.dumps(req) + "\n")
p.stdin.flush()
lines = [p.stdout.readline()]
p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}) + "\n")
p.stdin.flush()
lines.append(p.stdout.readline())
p.terminate()
try:
    ok = all(json.loads(x)["jsonrpc"] == "2.0" for x in lines)
except ValueError:
    ok = False
check("M1 every stdout line is a protocol message", ok, lines)
names = {t["name"] for t in json.loads(lines[1])["result"]["tools"]} if ok else set()
check("M2 the tool list has the session, drive, read and auth groups",
      {"browser_session_open", "browser_snapshot", "browser_click", "browser_read", "browser_login",
       "browser_request_human"} <= names, sorted(names))
ro = {t["name"]: t.get("annotations", {}) for t in json.loads(lines[1])["result"]["tools"]} if ok else {}
check("M3 read tools carry readOnlyHint",
      all(ro.get(n, {}).get("readOnlyHint") for n in ("browser_snapshot", "browser_find", "browser_read",
                                                      "browser_take_screenshot", "browser_session_status")), ro)
check("M4 the omitted tools are absent",
      not ({"browser_evaluate", "browser_run_code_unsafe", "browser_console_messages"} & names), sorted(names))
done()
