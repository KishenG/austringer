# Austringer and Chromium with Docker Compose

Two containers: Austringer, and a Chromium that only Austringer can reach. From a checkout:

```sh
cd examples/compose
TOKEN=$(openssl rand -hex 32)
printf 'agents:\n  - token_sha256: "%s"\n    namespace: me\n' "$(printf '%s' "$TOKEN" | sha256sum | cut -d' ' -f1)" > agents.yaml
docker compose up -d --build
echo "$TOKEN"    # keep it: only its hash is stored
```

Point your MCP client at `http://127.0.0.1:8931/mcp` with the header `Authorization: Bearer <token>`. For Claude Code:

```sh
claude mcp add --transport http austringer http://127.0.0.1:8931/mcp --header "Authorization: Bearer $TOKEN"
```

Ask the agent to open a session on `example`, go to `https://example.com/` and read it.

## Before you add your own sites

- Mount your own `sites` directory in place of `../sites`. Each site needs a grant ([docs/sites.md](../../docs/sites.md)).
- Austringer refuses private addresses itself, but keep a second line: run this where the containers have no route to your home network, or block it with a firewall rule.
- Signing in needs a credential command and an approver, which this example leaves out ([docs/configuration.md](../../docs/configuration.md)). Reading public pages needs neither.
- A site with a bot check needs a person, so it also needs the approver, and the window service: `docker compose --profile window up -d`.
- The browser image is a third-party project, [sockpuppetbrowser](https://github.com/dgtlmoon/sockpuppetbrowser), pinned here. It starts Chrome with `--no-sandbox`, so the container is the boundary. Update the tag when a new release carries a newer Chrome.
