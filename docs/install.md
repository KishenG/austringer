# Install

Two ways. Both end with an agent reading a page.

| | Docker Compose | Python |
|---|---|---|
| Needs | Docker with Compose, 4 GB of free memory, a 64-bit Intel, AMD or Arm machine | [uv](https://docs.astral.sh/uv/getting-started/installation/), which fetches a suitable Python itself |
| Browser | Included, in its own container | Chromium, downloaded once |
| Agents | Several, over HTTP, each with a token | The one program that starts it |
| Sites with a [bot check](sites.md#sites-with-a-bot-check) | Yes, with the `window` profile | No |
| Choose it when | You want it always on, or on a server | You want to try it on your own computer |

## Docker Compose

Setup writes everything into a new folder called `austringer`:

```sh
mkdir austringer
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/austringer:/setup" ghcr.io/kisheng/austringer init /setup --docker
cd austringer
docker compose up -d --wait
```

In Windows PowerShell, leave out `--user "$(id -u):$(id -g)"` and write `${PWD}` for `$PWD`.

Setup prints an agent token and an approver password. Keep both: they are shown once and only their hashes are stored. Connect your agent with the command it prints, or point any MCP client at `http://127.0.0.1:8931/mcp` with the header `Authorization: Bearer <token>`.

## Python

```sh
uv tool install --python 3.13 austringer
austringer init austringer
austringer install-browser        # on Linux, add --with-deps if system libraries are missing
```

`pipx install austringer` works too when pipx runs Python 3.11 to 3.14. If the `austringer` command is not found, run `uv tool update-shell` and open a new terminal. Connect your agent with the command that setup prints, or add this to any client that starts MCP servers itself:

```json
{ "mcpServers": { "austringer": { "command": "austringer", "args": ["--stdio", "--home", "/full/path/to/austringer"] } } }
```

## Check it works

Ask the agent: *open a session on `example`, go to https://example.com/ and read it.* It should answer with the page as markdown. Any other site is refused until you allow it.

## Add a site

Ask the agent to add it, giving the address. It calls `browser_site_request` and passes you a link. Open the link, sign in with the approver password, tick what the page may load, confirm you have checked the site's terms, and press **Allow this site**.

To let agents read public pages in general, add one `open_web` grant instead ([sites.md](sites.md#reading-the-open-web)).

## Sign in to a site

**By hand.** Ask the agent to open the site's sign-in page and hand it over to you. It passes you a link to a live view: sign in there and press **Done**. If the grant says what shows that you are signed in (the *Signed-in text* box when you add the site), the login is kept for next time.

**From stored credentials.** The agent asks for a login by name, you approve it on a link, and Austringer fills the form. Austringer never gives the agent the password.

That holds only for an agent that cannot read or change Austringer's folder. A coding agent with a shell under your own account could open `config/credentials.yaml`, or set a new approver password. For such an agent, sign in by hand, run Austringer on another machine or account, or use a credential command that you have to unlock.

1. Put the login in `config/credentials.yaml`. The file explains its format. It is plain text, so keep it private; to read from your password manager instead, use a [credential command](configuration.md#credential-command-austringer_cred_command).
2. Add three keys to the site's `sites/<site>/site.yaml`, with the labels as the page shows them:

```yaml
credential: {ref: "my-site", bound_origin: "https://www.example.com"}
login: {username: "textbox:Email", password: "textbox:Password", submit: "button:Sign in"}
logged_in: {text: "Sign out"}
```

Neither change needs a restart. Every key is in [sites.md](sites.md).

## Approve from your phone

The links point at `http://127.0.0.1:9500`, which only the same computer can open. For a phone, put an https address in front of port 9500 with something you trust, for example Tailscale Serve, a tunnel or your own reverse proxy that passes websockets. Then set `AUSTRINGER_APPROVE_URL` to that address: in `.env` for Docker Compose, or in the environment for Python, where only one client can then run Austringer at a time. The approver password still guards every page. Do not publish port 9500 over plain http: the password and what you type would travel unencrypted.

## Look after it

| To | Docker Compose, in the folder | Python |
|---|---|---|
| Add an agent | `docker compose run --rm --no-deps -v ./config:/setup/config austringer add-agent NAME --home /setup`, then `docker compose restart austringer` | `austringer add-agent NAME --home FOLDER` |
| Change the approver password | `docker compose run --rm --no-deps -v ./config:/setup/config austringer password --home /setup`, then `docker compose restart austringer` | `austringer password --home FOLDER` |
| Pass a site's bot check | `docker compose --profile window up -d --wait`, then `browser: window` in the grant | |
| Update | Change `AUSTRINGER_VERSION` in `.env`, then `docker compose pull && docker compose up -d --wait`. If you use the window, add `--profile window` after each `docker compose`. The changelog says when `compose.yaml` itself changed: run setup into a second folder and take its copy | `uv tool upgrade austringer && austringer install-browser` |
| Back up | Copy the folder. `profiles/` and `config/` hold logins: treat the copy as a password | the same |
| Remove | `docker compose --profile window down --rmi all`, then delete the folder | `uv tool uninstall austringer`, then delete the folder |

Read [CHANGELOG.md](../CHANGELOG.md) before an update: until 1.0, a minor version may change how things work.

## Before you rely on it

- Austringer refuses private addresses itself. Keep a second line: run it where the containers have no route to your home or office network, or block that with a firewall rule.
- Ports 8931 and 9500 are open to this computer only. Keep it so, and put https in front for anything else.
- The browser container is a third-party project, [sockpuppetbrowser](https://github.com/dgtlmoon/sockpuppetbrowser), pinned in `compose.yaml`. It starts Chrome with `--no-sandbox`, so the container is the boundary.
- [SECURITY.md](../SECURITY.md) says what is protected and what is not.

## If something goes wrong

| You see | Do this |
|---|---|
| `port is already allocated` | Another program has 8931 or 9500. Change the left-hand number under `ports` in `compose.yaml`. For 8931 change it in your agent's address too, and for 9500 in `AUSTRINGER_APPROVE_URL` in `.env` |
| `docker compose up` waits, then fails | `docker compose logs austringer browser` names the reason |
| `401` in the agent | The token is wrong or missing. Add an agent to get a new one |
| `requires a different Python`, or a build error for `fastuuid` | The Python in use is too new or too old. Install with `uv tool install --python 3.13 austringer` |
| `Executable doesn't exist` | Run `austringer install-browser` |
| `error while loading shared libraries` on Linux | Run `austringer install-browser --with-deps` |
| The link does not open on your phone | See [Approve from your phone](#approve-from-your-phone) |
| `Too many wrong passwords` | Wait a minute |
| `this request came from another site` | Open the page at the address in `AUSTRINGER_APPROVE_URL`: that is the only one the buttons work from |
| A page is blank or half there | A script or frame it needs is not in the grant: add its address to `subresource_origins` |
| A site keeps showing a bot check | See [sites with a bot check](sites.md#sites-with-a-bot-check). Some sites will still refuse |

Still stuck: [open an issue](https://github.com/KishenG/austringer/issues) with `austringer --version` and the message. Leave out tokens, passwords and private addresses.

## From source

```sh
git clone https://github.com/KishenG/austringer && cd austringer
pip install -e .
```

To run your own images in the Compose setup, build them under the names it uses: `docker build -t ghcr.io/kisheng/austringer:<version> .` and `docker build -t ghcr.io/kisheng/austringer-window:<version> window`.
