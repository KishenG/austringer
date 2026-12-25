"""Tool parity: Austringer's tool surface against the pinned Playwright MCP.

Every difference must be in tools-parity.yaml with a reason, and every entry there must describe a real
difference. The comparison is a pure function, and the last cases feed it a damaged file to show it fails.
"""
import asyncio
import copy
import os

import yaml

from pwref import PwMcp, pinned_version
from tharness import check, done
from austringer.registry import PoolSource, Registry
from austringer.server import Runtime, build_server

HERE = os.path.dirname(os.path.abspath(__file__))
PARITY = os.path.join(HERE, "..", "tools-parity.yaml")


def props(t):
    schema = t.get("inputSchema") or t.get("input_schema") or {}
    return set(schema.get("properties", {}))


def compare(ref: dict, ours: dict, parity: dict) -> list:
    """ref and ours map tool name to a set of parameter names. Returns the problems found."""
    out = []
    omitted, renamed, added = parity.get("omitted", {}), parity.get("renamed", {}), parity.get("added", {})
    params = parity.get("params", {})
    every = params.get("_every_tool", {})
    for name in sorted(set(ref) - set(ours)):
        if name not in omitted and name not in renamed:
            out.append(f"tool {name}: in the reference, not in Austringer, and not in omitted or renamed")
    for name in sorted(set(ours) - set(ref)):
        if name not in added:
            out.append(f"tool {name}: in Austringer, not in the reference, and not in added")
    for name, why in {**omitted, **{k: v.get("reason") for k, v in renamed.items()}}.items():
        if not why:
            out.append(f"tool {name}: no reason given")
    for name in omitted:
        if name not in ref:
            out.append(f"tool {name}: listed as omitted but the reference does not have it")
        if name in ours:
            out.append(f"tool {name}: listed as omitted but Austringer offers it")
    for name, v in renamed.items():
        if name not in ref or v.get("to") not in ours:
            out.append(f"tool {name}: renamed entry does not match the two lists")
    for name in added:
        if name not in ours:
            out.append(f"tool {name}: listed as added but Austringer does not offer it")
        if not added[name]:
            out.append(f"tool {name}: no reason given")
    renames = {k: v["to"] for k, v in renamed.items()}
    for name in sorted(set(ref) & set(ours)) + sorted(k for k in renames if k in ref and renames[k] in ours):
        theirs, mine = ref[name], ours[renames.get(name, name)]
        spec = params.get(name, {})
        p_ren, p_omit, p_add = spec.get("renamed", {}), spec.get("omitted", {}), dict(spec.get("added", {}))
        p_add.update(every.get("added", {}))
        for p in sorted(theirs - mine):
            if p not in p_ren and p not in p_omit:
                out.append(f"{name}.{p}: in the reference, not in Austringer, and not in renamed or omitted")
        for p in sorted(mine - theirs):
            if p not in p_add and p not in p_ren.values():
                out.append(f"{name}.{p}: in Austringer, not in the reference, and not in added")
        for p, why in p_omit.items():
            if p not in theirs or p in mine:
                out.append(f"{name}.{p}: listed as omitted but that is not the difference")
            if not why:
                out.append(f"{name}.{p}: no reason given")
        for p, q in p_ren.items():
            if p not in theirs or q not in mine:
                out.append(f"{name}.{p}: renamed entry does not match the two lists")
        for p in spec.get("added", {}):
            if p not in mine or p in theirs:
                out.append(f"{name}.{p}: listed as added but that is not the difference")
    for name in params:
        if name != "_every_tool" and name not in ref:
            out.append(f"params for {name}: the reference has no such tool")
    return out


async def ours_list():
    mcp = build_server(Runtime(registry=Registry(source=PoolSource("http://127.0.0.1:1"))))
    tools = await mcp.list_tools()
    return {t.name: set((getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {}).get("properties", {}))
            for t in tools}


parity = yaml.safe_load(open(PARITY))
check("P0 the parity file names the pinned version", parity["reference"] == f"@playwright/mcp@{pinned_version()}", parity["reference"])
pw = PwMcp()
try:
    ref = {t["name"]: props(t) for t in pw.tools()}
finally:
    pw.close()
ours = asyncio.run(ours_list())
check("P1 the reference answered with its tool list", len(ref) >= 20, len(ref))
problems = compare(ref, ours, parity)
check("P2 every difference is recorded with a reason, and no entry is stale", not problems, "; ".join(problems))


def broken(edit):
    p = copy.deepcopy(parity)
    edit(p)
    return compare(ref, ours, p)


check("P3 removing an omitted tool's entry fails", bool(broken(lambda p: p["omitted"].pop("browser_run_code_unsafe"))))
check("P4 removing an added tool's entry fails", bool(broken(lambda p: p["added"].pop("browser_read"))))
check("P5 removing a parameter rename fails", bool(broken(lambda p: p["params"]["browser_click"]["renamed"].pop("target"))))
check("P6 removing the every-tool addition fails", bool(broken(lambda p: p["params"].pop("_every_tool"))))
check("P7 a stale entry for a tool the reference lacks fails", bool(broken(lambda p: p["omitted"].update({"browser_nonexistent": "x"}))))
check("P8 an entry with no reason fails", bool(broken(lambda p: p["omitted"].update({"browser_run_code_unsafe": ""}))))
check("P9 a tool removed from Austringer is caught", bool(compare(ref, {k: v for k, v in ours.items() if k != "browser_click"}, parity)))
done()
