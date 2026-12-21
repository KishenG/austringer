"""Patch ledger: every private upstream access in austringer/ is listed in PATCHES.md.

A hit is a use of `browser_manager`, `crawler_strategy` or `._impl`. It is listed when a ledger row names
its file in the Where column and the pattern in the What column. A row that matches no hit is stale.
"""
import os
import re
import tempfile

from tharness import check, done

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
PATTERNS = ("browser_manager", "crawler_strategy", "._impl")


def hits(src_dir):
    found = set()
    for dirpath, _, files in os.walk(src_dir):
        for fn in files:
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, os.path.dirname(src_dir)).replace(os.sep, "/")
            text = open(path).read()
            for pat in PATTERNS:
                if pat in text:
                    found.add((rel, pat))
    return found


def rows(ledger_text):
    out = []
    for line in ledger_text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 6 and re.match(r"^P-\d+$", cells[0]):
            out.append({"id": cells[0], "where": cells[1], "what": cells[2], "why": cells[3],
                        "upstream": cells[4], "removal": cells[5]})
    return out


def audit(src_dir, ledger_text):
    problems = []
    table = rows(ledger_text)
    found = hits(src_dir)
    for rel, pat in sorted(found):
        if not any(rel in r["where"] and pat in r["what"] for r in table):
            problems.append(f"{rel} uses {pat} and no ledger row names both")
    for r in table:
        if not r["removal"] or not r["why"]:
            problems.append(f"{r['id']}: a why and a removal condition are required")
        if not any(rel in r["where"] and pat in r["what"] for rel, pat in found):
            problems.append(f"{r['id']}: matches no use in the source (stale)")
    return problems


src = os.path.join(ROOT, "austringer")
ledger = open(os.path.join(ROOT, "PATCHES.md")).read()
check("L1 the source uses at least one private access (the scan sees something)", len(hits(src)) >= 1, hits(src))
check("L2 every private access is in the ledger and no row is stale", not audit(src, ledger), "; ".join(audit(src, ledger)))

# Planted faults, on a copy of the source.
import shutil
tmp = tempfile.mkdtemp()
copy_src = os.path.join(tmp, "austringer")
shutil.copytree(src, copy_src, ignore=shutil.ignore_patterns("__pycache__"))
with open(os.path.join(copy_src, "driver.py"), "a") as f:
    f.write("\n_x = crawler._impl\n")
check("L3 a new private access in a new place fails", bool(audit(copy_src, ledger)))
shutil.rmtree(tmp)
tmp = tempfile.mkdtemp()
copy_src = os.path.join(tmp, "austringer")
shutil.copytree(src, copy_src, ignore=shutil.ignore_patterns("__pycache__"))
with open(os.path.join(copy_src, "reader.py"), "a") as f:
    f.write("\n_y = s.crawler.crawler_strategy\n")
check("L4 a private access in another file fails even for a listed pattern", bool(audit(copy_src, ledger)))
check("L5 a ledger without the row fails", bool(audit(src, "\n".join(l for l in ledger.splitlines() if "P-1" not in l))))
check("L6 a stale row fails", bool(audit(src, ledger + "\n| P-2 | `austringer/gone.py` | `browser_manager.nothing` | why | none | remove when gone |\n")))
shutil.rmtree(tmp)
done()
