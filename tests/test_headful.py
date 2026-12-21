"""A grant may ask for a visible browser; nothing else changes and nothing is disguised."""
from tharness import check, done
from austringer.sites import GrantError, parse_grant
from austringer.registry import LaunchSource, PoolSource

BASE = {"site": "r", "origins": ["https://r.example"]}
check("H1 browser: headful is read", parse_grant({**BASE, "browser": "headful"}).browser == "headful")
check("H2 the default is headless", parse_grant(dict(BASE)).browser == "headless")
try:
    parse_grant({**BASE, "browser": "stealth"})
    refused = False
except GrantError:
    refused = True
check("H3 any other value is refused", refused)
pool = PoolSource("ws://browser-pool:3000")
check("H4 headful asks the pool by its own option",
      pool.browser_config(headful=True).cdp_url == "ws://browser-pool:3000/?headful=true",
      pool.browser_config(headful=True).cdp_url)
check("H5 headless leaves the pool address alone", pool.browser_config().cdp_url == "ws://browser-pool:3000")
check("H6 an existing query string is kept",
      PoolSource("ws://p:3000/?a=1").browser_config(headful=True).cdp_url == "ws://p:3000/?a=1&headful=true")
check("H7 a launched browser is visible when asked", LaunchSource().browser_config(headful=True).headless is False)
check("H8 a launched browser stays headless by default", LaunchSource().browser_config().headless is True)
cfg = PoolSource("ws://p:3000").browser_config(headful=True)
check("H9 no user agent or extra flags are set by the tool",
      not (getattr(cfg, "extra_args", None) or []) and getattr(cfg, "user_agent_mode", "") in ("", None))
done()
