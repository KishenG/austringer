"""No site opens without a recorded, allowed reading of its terms. The shipped sites/ is empty."""
import os
import tempfile

from tharness import check, done
from austringer.sites import GrantError, require_terms

HERE = os.path.dirname(os.path.abspath(__file__))
d = tempfile.mkdtemp()


def put(site, text):
    os.makedirs(os.path.join(d, site), exist_ok=True)
    open(os.path.join(d, site, "TERMS.md"), "w").write(text)


def refused(site):
    try:
        require_terms(d, site)
    except GrantError as e:
        return str(e)
    return None


GOOD = "Terms URL: https://p.example/terms\nDate read: 2026-12-16\nPermitted use: read only\nDecision: allowed\n"
check("T1 a missing TERMS.md is refused", "missing" in (refused("none") or ""))
put("good", GOOD)
check("T2 a complete allowed record passes", refused("good") is None)
put("nodate", GOOD.replace("Date read: 2026-12-16\n", ""))
check("T3 a record without a date is refused", "date read" in (refused("nodate") or ""))
put("nourl", GOOD.replace("Terms URL: https://p.example/terms\n", ""))
check("T4 a record without a terms URL is refused", "terms url" in (refused("nourl") or ""))
put("no", GOOD.replace("allowed", "refused"))
check("T5 a decision other than allowed is refused", "not 'allowed'" in (refused("no") or ""))
put("bold", "- **Terms URL**: https://p.example/t\n- **Date read**: 2026-12-16\n- **Permitted use**: read\n- **Decision**: Allowed\n")
check("T6 markdown list and bold forms are read", refused("bold") is None)
shipped = os.path.join(HERE, "..", "sites")
check("T7 the shipped sites folder holds no site", not [x for x in os.listdir(shipped) if x != ".gitkeep"] if os.path.isdir(shipped) else True)
done()
