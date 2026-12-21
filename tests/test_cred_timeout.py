"""The credential command's time limit comes from AUSTRINGER_CRED_TIMEOUT (20 December 2026: a vault read took
about 50 s on a loaded host and the fixed 30 s limit failed the first real login)."""
import os
import sys

os.environ["AUSTRINGER_TEST"] = "1"
from tharness import check, done
from austringer import cli

os.environ.pop("AUSTRINGER_CRED_TIMEOUT", None)
check("T1 the default stays 30 s", cli.cred_timeout() == 30.0, cli.cred_timeout())
os.environ["AUSTRINGER_CRED_TIMEOUT"] = "120"
check("T2 the setting is read", cli.cred_timeout() == 120.0, cli.cred_timeout())
for bad in ("0", "-5", "abc", ""):
    os.environ["AUSTRINGER_CRED_TIMEOUT"] = bad
    try:
        cli.cred_timeout()
        ok = False
    except ValueError:
        ok = True
    check(f"T3 a bad value {bad!r} is refused at start, not used", ok)
sys.exit(done())
