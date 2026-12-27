# Site grants

A site is enabled by a folder `sites/<site>/` holding two files: `site.yaml` (what the browser may reach and how to sign in) and `TERMS.md` (a record that the owner read the site's terms and allowed use). A grant holds no secret. The shipped `sites/` directory is empty. Runtime options are in [configuration.md](configuration.md).

## site.yaml keys

The file must be a mapping. Unknown keys are ignored by `parse_grant`. The folder name must equal `site`.

| Key | Type | Default | Meaning and validation |
|---|---|---|---|
| `site` | string | required | Must equal the folder name, else `grant names site 'x' but lives in 'y'`. Missing: `site grant is missing 'site'`. |
| `origins` | list of origin strings | required | Origins (scheme, host, port) the session may navigate to and load pages from. Missing: `site grant is missing 'origins'`. Not otherwise checked at parse time. |
| `subresource_origins` | list | `[]` | Extra origins allowed for scripts, images, styles and similar loads, but never as a top-level navigation and never for non-GET requests. |
| `mode` | string | `read` | Only `read` is accepted, else `only mode: read exists in version 0.1`. |
| `allow_post` | list of regex strings | `[]` | A POST is allowed to a listed page origin (not a sub-resource origin) when any pattern is found in the URL by `re.search`. Compiled when a session opens; a bad regex fails there, not at parse. |
| `credential` | mapping | none | `ref` and `bound_origin`, both required: `credential needs ref and bound_origin`. `ref` names an entry of the credentials file, or is passed to the credential command. `bound_origin` is the only origin the login is filled on. `username` or `password` keys are refused: `a grant holds a credential reference, never the value`. |
| `login` | mapping | none | Form controls, each written `role:accessible name` (for example `textbox:Username`), matched with Playwright `get_by_role(role, name=..., exact=True)`. Keys read by the broker: `username`, `password`, `submit` (used), `next` (button clicked after the username in a two-step form), `code` (field for a one-time code). Not validated at parse time; a missing key fails when a login runs. |
| `logged_in` | mapping | none | Marker that shows the session is signed in: `text` (page text present) or `url_contains` (substring of the page URL); `text` is tried first. Optional `wait_s`, seconds to wait for the marker after submit: a number above 0, else `logged_in.wait_s is a number of seconds above 0`. The wait is 10 s when absent and capped at 120 s. A session that closes with the marker present saves its state. |
| `code_from` | mapping | none | One-time code from mail: `mail_sender` (required for use), `within_seconds` (default 300), `pattern` (regex, default `\b(\d{6})\b`). Needs `AUSTRINGER_MAIL_COMMAND`. Not validated at parse time. |
| `identity` | string | `default` | Names the stored login: state lives at `<profiles>/<site>/<identity>/state.json`, and one session may hold a (site, identity) at a time. Letters, digits, `.`, `-`, `_` only (checked when state is read or written). |
| `open_web` | `true` or absent | absent | Reads any public address with no `origins` list, read only (GET, HEAD, OPTIONS), with no login, no stored profile and no cookie paste. The address denylist applies as for any grant. It may not carry `origins`, `subresource_origins`, `allow_post`, `credential`, `login`, `code_from`, `session_cookies`, `logged_in` or `browser`: `an open_web grant may not carry ...`. Any other value: `open_web is true or absent`. See [Reading the open web](#reading-the-open-web). |
| `min_interval_seconds` | number | `0` | Minimum seconds between navigations in a session; the driver sleeps for the rest. Converted with `float()`; a non-number raises a plain `ValueError`. Negative values are not rejected and act as no delay. |
| `browser` | string | `headless` | `headless`, `headful` or `window`, else `browser is headless, headful or window`. `headful` asks a pool for a visible browser. `window` uses the window service, for sites with a bot check (both in configuration.md). |
| `allow_evaluate` | `true` or `false` | `false` | Lets agents run JavaScript on the site's pages with `browser_evaluate`. Refused beside `credential`: `a grant with a credential cannot allow_evaluate: page script could read the password`. |
| `allow_console` | `true` or `false` | `false` | Lets agents read the site's console with `browser_console_messages`. Pages sometimes log tokens. |
| `session_cookies` | list of `{name, domain}` | `[]` | Cookies a human may paste with `browser_request_session`. Not a list: `session_cookies is a list of {name, domain}`. Each needs `name` and `domain`: `each session cookie needs a name and a domain`. The domain (leading dot ignored) must equal, or be a parent of, the host of at least one entry in `origins`, else `session cookie 'x': domain 'd' covers none of the grant's origins`. |

`load_grant` reads `sites/<site>/site.yaml` with `yaml.safe_load`; a missing file raises `FileNotFoundError`.

Sources: `austringer/sites.py` (`parse_grant`, `load_grant`), `austringer/broker.py`, `austringer/mailcode.py`, `austringer/cookies.py`, `austringer/driver.py`, `austringer/policy.py`.

## The TERMS.md gate

`browser_session_open` and `browser_request_session` call `require_terms` after loading the grant and before opening a session or issuing a link, so a valid grant with no allowed record does not open. `sites/<site>/TERMS.md` must exist, or: `sites/<site>/TERMS.md is missing; read the portal's terms and record them first`.

The loader reads these four fields, one per line, name case-insensitive, each followed by a colon and a non-empty value:

| Field | Required value |
|---|---|
| `Terms URL` | any non-empty text (the loader does not check that it is a URL) |
| `Date read` | any non-empty text (the date format is not checked) |
| `Permitted use` | any non-empty text |
| `Decision` | `allowed`, compared case-insensitively. Anything else: `the recorded decision is 'x', not 'allowed'` |

A line may start with `-` or `*` and the field name may be wrapped in `**bold**` before the colon (`- **Decision**: Allowed`). Surrounding `*` and spaces are stripped from the value. Other lines are ignored. If a field appears twice, the last line wins. A missing or empty field: `TERMS.md is missing date read` (the names listed are `terms url`, `date read`, `permitted use`, `decision`).

The gate checks that a record exists. It does not check that the terms were read or that the URL is real; that is the owner's responsibility.

Sources: `austringer/sites.py` (`require_terms`), `tests/test_sites_gate.py`, `austringer/server.py`.

## Reading the open web

A grant with `open_web: true` lets an agent read public pages that no other grant lists, with the same tools as any site:

```yaml
site: web
open_web: true
min_interval_seconds: 2
```

It still needs a `TERMS.md` with your decision, but that decision covers the mode, not any one site's terms. Every session starts with a fresh browser context: nothing is loaded from or saved to a profile, so several agents can read the open web at once within the session caps. `browser_login`, `browser_request_human` and `browser_request_session` refuse on it. Only GET, HEAD and OPTIONS pass, so forms that post do not submit. Loopback, private, link-local and tailnet addresses stay refused on every request and redirect hop, so it cannot reach your own network's pages.

## Script, console and request detail

| Tool | Runs on |
|---|---|
| `browser_evaluate` | a grant with `allow_evaluate: true`, or an `open_web` grant |
| `browser_console_messages` | a grant with `allow_console: true`, or an `open_web` grant |
| `browser_network_requests` | every grant: method, address, status and type. Outside `open_web`, values of parameters whose names look secret (`token`, `code`, `session` and similar) are replaced. A secret in the path of an address is not recognised |
| `browser_network_request` | an `open_web` grant only, because it shows headers and bodies |

`allow_evaluate` lets an agent read anything the page can read, including tokens in page storage and cookies not marked HttpOnly. Allow it only on a site where that is acceptable. Script's own requests still pass the grant. Once script has run in a session, `browser_request_human` refuses there, and once a person has had the page, script refuses, so that script can never read what a person types. Close the session and open a new one to change over; a completed sign-in is kept.

Sources: `austringer/devtools.py`, `tests/test_devtools.py`.

## Sites with a bot check

![An illustration of a site that checks for a person: Austringer disconnects from the browser, a person ticks the box from their phone and presses Done, then Austringer connects again and the agent reads the page as markdown](img/austringer-window.gif)

*An illustration on a made-up site, with `browser: window`.*

Some sites show a Cloudflare check before the page. Austringer does not solve it. A person passes it, and the agent carries on in the same browser:

```yaml
site: jobs
origins:
  - https://jobs.example
  - https://challenges.cloudflare.com   # under origins, not subresource_origins
mode: read
browser: window                         # needs the window service, see configuration.md
```

1. The agent meets the check and calls `browser_request_human`.
2. Austringer disconnects from the browser, clears the cookies the check has set so far and opens the page in a new tab. The person gets a link to that window.
3. They pass the check, wait for the page and press Done.
4. Austringer connects again. If the check has gone, the hand-over ends as `check_passed` and the pass is stored for the next session. How long it lasts is the site's choice.

The add-a-site page writes this grant when you tick the check and a window service is configured.

**If a first tap does nothing**, tap again once the page fills the screen. Just after the service starts, Chrome can take a few seconds to change to the shape of the phone, and it ignores taps until then.

**What was tried.** On 25 and 26 December 2026 a person tried one real Cloudflare check three times with Austringer connected to the browser, and it refused each time. With `browser: window` the first try passed on the same site: the agent read the page after the person pressed Done, and a new session a few seconds later got in without a person. Four hours later the check was back, so expect to pass it again for each run: the site decides how long a pass lasts, and [the default is 30 minutes](https://developers.cloudflare.com/cloudflare-challenges/challenge-types/challenge-pages/challenge-passage/). Other sites, and which difference mattered, are not established. Cloudflare says it does [not support automated browsers](https://developers.cloudflare.com/cloudflare-challenges/reference/supported-browsers/) for its checks, so it may refuse at any time. Check that the site's terms allow your use: passing the check does not change them.

Without `browser: window` the check is loaded again when a person takes over, the browser sends its own requests instead of Austringer fetching for it, and names under `challenges.cloudflare.com` are allowed with it. Redirects are still checked at every hop (`tests/test_browser_fetch.py`).

Sources: `austringer/handoff.py`, `austringer/window.py`, `austringer/addsite.py`, `tests/test_window.py`, `tests/test_bot_check.py`.

## Address denylist and redirects

A request is refused before it is sent when its host, or any address a host name resolves to, is loopback, in the tailnet range 100.64.0.0/10, private, link-local, multicast, reserved or unspecified (IPv4-mapped IPv6 is unwrapped first), when the URL carries credentials, or when the scheme is not http or https. Redirects are not left to the browser: document, frame, fetch and XHR requests are fetched with redirects off, every `Location` is checked against the same rules and the grant (at most 10 hops), and a redirect to an origin outside the grant is refused. On a grant that lists a bot check, the browser sends these requests itself and DevTools' Fetch domain pauses each hop for the same rules.

Sources: `austringer/policy.py` (`blocked_address`, `Policy.decide`, `install`). The code notes that DNS can change between check and use, so also keep the container's network from routing to internal ranges.

## Worked example: a neutral test site

`sites/example/site.yaml`, a public page read with no login:

```yaml
site: example
origins:
  - https://example.com
mode: read
min_interval_seconds: 2
```

`sites/example/TERMS.md`:

```markdown
# example

- Terms URL: https://example.com
- Date read: 2026-12-21
- Permitted use: reading public pages for the owner, at a human pace
- Decision: allowed
```

With a signing-in site, add keys like these (the fixture in `tests/fixture_site.py` serves a login page of this shape; the `credential.ref` is an entry of your credentials file, or the item name your credential command understands):

```yaml
origins: ["http://127.0.0.1:8000"]
credential: {ref: "example-login", bound_origin: "http://127.0.0.1:8000"}
login: {username: "textbox:Username", password: "textbox:Password", submit: "button:Sign in"}
logged_in: {text: "Sign out"}
```

Then an agent calls `browser_session_open` with `site: example`, reads with `browser_navigate` and `browser_read`, and closes with `browser_session_close`. A grant for a login needs a credentials file or a credential command (see configuration.md).

Sources: `austringer/sites.py`, `tests/sitefix.py`, `tests/fixture_site.py`, `austringer/server.py`.
