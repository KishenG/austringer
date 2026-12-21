import os
import tempfile

from tharness import check, done
from austringer.sites import GrantError, load_grant, parse_grant

d = tempfile.mkdtemp()
os.makedirs(os.path.join(d, "portal-a"))
open(os.path.join(d, "portal-a", "site.yaml"), "w").write("""
site: portal-a
origins: ["https://portal-a.example"]
subresource_origins: ["https://cdn.portal-a.example"]
mode: read
allow_post: ["^https://portal-a.example/api/search$"]
credential: {ref: "vault:portal-a", bound_origin: "https://portal-a.example"}
login: {username: "textbox:Email", password: "textbox:Password", submit: "button:Sign in"}
logged_in: {text: "Sign out"}
""")
g = load_grant(d, "portal-a")
check("S1 a grant loads", g.site == "portal-a" and g.credential["ref"] == "vault:portal-a")
check("S2 the grant builds its policy", g.policy().decide("GET", "https://portal-a.example/x").allow)


def raises(fn):
    try:
        fn()
        return False
    except GrantError:
        return True


check("S3 act mode is refused in 0.1", raises(lambda: parse_grant({"site": "x", "origins": [], "mode": "act"})))
check("S4 a grant may not hold a secret",
      raises(lambda: parse_grant({"site": "x", "origins": [], "credential": {"ref": "r", "bound_origin": "o", "password": "p"}})))
check("S5 a grant must be in its own folder", raises(lambda: parse_grant({"site": "y", "origins": []}, expect_site="x")))
done()
