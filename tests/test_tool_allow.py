"""An agents.yaml entry may list the only tools its namespace may call (a hard limit in the server,
not a display choice in a gateway)."""
import asyncio
import hashlib
import json
import os
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"

import httpx
import uvicorn

from tharness import check, done
from austringer.audit import Audit
from austringer.registry import Registry, PoolSource
from austringer.server import BearerNamespaceMiddleware, Runtime, build_server, load_agents, load_tool_allow

HDR = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def write(text):
    fd, path = tempfile.mkstemp(suffix=".yaml")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    return path


def sha(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


async def call(client, token, tool, args=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args or {}}}
    r = await client.post("/mcp", headers={**HDR, "Authorization": f"Bearer {token}"}, content=json.dumps(body))
    res = r.json().get("result", {})
    return "".join(c.get("text", "") for c in res.get("content", [])), res.get("isError")


async def main():
    audit_path = tempfile.mktemp()
    rt = Runtime(registry=Registry(source=PoolSource("http://127.0.0.1:1")), audit=Audit(audit_path))
    mcp = build_server(rt)
    known = {t.name for t in mcp._tool_manager.list_tools()}

    agents_path = write(f"""agents:
  - token_sha256: {sha('tok-full')}
    namespace: full
  - token_sha256: {sha('tok-reader')}
    namespace: reader
    tools: [browser_session_status, browser_read]
""")
    allow = load_tool_allow(agents_path, known)
    check("T1 an entry without tools has no limit", "full" not in allow, allow)
    check("T2 an entry with tools is limited to them",
          allow.get("reader") == frozenset({"browser_session_status", "browser_read"}), allow)
    check("T3 load_agents still maps tokens to namespaces", load_agents(agents_path).get(sha("tok-reader")) == "reader")

    try:
        load_tool_allow(write(f"agents:\n  - token_sha256: {sha('x')}\n    namespace: x\n    tools: [browser_raed]\n"), known)
        check("T4 an unknown tool name is refused", False)
    except ValueError as e:
        check("T4 an unknown tool name is refused", "browser_raed" in str(e), e)

    try:
        load_tool_allow(write(f"""agents:
  - token_sha256: {sha('a')}
    namespace: same
    tools: [browser_read]
  - token_sha256: {sha('b')}
    namespace: same
"""), known)
        check("T5 two entries for one namespace that disagree are refused", False)
    except ValueError as e:
        check("T5 two entries for one namespace that disagree are refused", "same" in str(e), e)

    rt.tool_allow = allow
    app = BearerNamespaceMiddleware(mcp.streamable_http_app(stateless_http=True, json_response=True),
                                    load_agents(agents_path))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=9613, log_level="error"))
    task = asyncio.create_task(server.serve())
    for _ in range(50):
        if server.started:
            break
        await asyncio.sleep(0.1)
    async with httpx.AsyncClient(base_url="http://127.0.0.1:9613", timeout=30) as c:
        text, err = await call(c, "tok-reader", "browser_session_status")
        check("T6 a listed tool runs", not err and "sessions" in text, text)
        text, err = await call(c, "tok-reader", "browser_click", {"ref": "e1"})
        check("T7 an unlisted tool is refused by the server", err and "ToolNotAllowed" in text, text)
        text, err = await call(c, "tok-reader", "browser_login")
        check("T8 the vault login is refused too", err and "ToolNotAllowed" in text, text)
        text, err = await call(c, "tok-full", "browser_session_status")
        check("T9 an agent with no list keeps every tool", not err and "sessions" in text, text)
    server.should_exit = True
    await task

    with open(audit_path) as f:
        rows = [json.loads(line) for line in f if line.strip()]
    refused = [r for r in rows if r.get("outcome") == "ToolNotAllowed"]
    check("T10 a refusal is in the audit with its namespace and tool",
          any(r.get("namespace") == "reader" and r.get("tool") == "browser_click" for r in refused), refused)
    done()


asyncio.run(main())
