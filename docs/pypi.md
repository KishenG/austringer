# Austringer

Drive a logged-in browser and read the page as markdown, in one session, for AI agents.

An austringer is a person who keeps and flies goshawks. Here, each browser is a goshawk: your agent tells the austringer what it needs, and the austringer sends a hawk out to fetch it.

![An illustration of the flow: the agent opens a session, the broker signs in, a two-factor page is handed to a person on their phone, then the agent clicks through and reads the results as markdown](https://raw.githubusercontent.com/KishenG/austringer/main/docs/img/austringer-flow.gif)

It is an MCP server. An agent gets the verbs of Playwright MCP (navigate, snapshot, click, fill) and the page-to-markdown output of Crawl4AI in one browser session, with a grant for each site, a credential broker whose secrets the agent never sees, and a hand-over to a person for two-factor and captcha pages.

```sh
uv tool install --python 3.13 austringer
austringer init austringer
austringer install-browser
```

Setup prints the command that connects your agent. A Docker Compose setup with ready-made images is also available.

- [Install guide](https://github.com/KishenG/austringer/blob/main/docs/install.md)
- [What it does and will not do](https://github.com/KishenG/austringer#readme)
- [Security](https://github.com/KishenG/austringer/blob/main/SECURITY.md)
- [Changes](https://github.com/KishenG/austringer/blob/main/CHANGELOG.md)

Apache-2.0. This product includes software developed by UncleCode (https://x.com/unclecode) as part of the Crawl4AI project (https://github.com/unclecode/crawl4ai).
