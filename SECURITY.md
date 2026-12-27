# Security policy

## Reporting a vulnerability

Please report it privately through GitHub: the repository's **Security** tab, then **Report a vulnerability**. Do not open a public issue. Include the version or commit, what you did, and what happened. You can expect an acknowledgement within a week. This is a one-person project, so a fix timetable depends on severity; I will say so in the reply.

## What Austringer protects, and what it does not

It is a second line of defence, not a sandbox.

| Protected | How |
|---|---|
| An agent opening a site you did not grant | Default-deny: a site opens only with its own `site.yaml` and a `TERMS.md` decision of `allowed` |
| An agent reaching private networks through the browser | Loopback, private, link-local and `100.64.0.0/10` addresses are refused, including every redirect hop. Not while a person holds a [window](docs/configuration.md#window-service---window): only the grant's host names resolve then |
| An agent seeing a credential | The site's grant names a stored login; the broker fills the form; output and saved routines are scrubbed of known secrets |
| One agent reading another's session | One browser context and crawler per session, caps per agent |
| Page script reading a password | `browser_evaluate` never runs on a grant with a credential, and script and a hand login are never allowed in the same session |
| Writing to a site | Read mode passes GET only, plus the endpoints a grant names |

| Not protected | Why |
|---|---|
| A page that attacks the agent through its text (prompt injection) | Page content is returned to the agent as markdown. Treat it as untrusted input |
| A hostile host or Chromium vulnerability | Run the browser where it has no route to private networks, and keep Chromium patched |
| An agent with a shell under your own account | It can read or change Austringer's own folder: the credentials file, the approver password. Run Austringer where the agent has no account |
| A leaked bearer token | Tokens are stored as hashes, but anyone holding one acts as that agent. Use the per-agent `tools` allow-list to narrow it |
| A site whose terms forbid automation | `TERMS.md` records your decision; it does not make the use permitted. Read the terms yourself. This includes pasting a session cookie (`browser_request_session`): use it only on accounts and sites where you are allowed to |

The approval, live-view, cookie-paste and add-a-site pages answer to the approver password, stored as a scrypt hash, with ten wrong guesses a minute allowed. Serve them over https on anything but your own computer. If you set `AUSTRINGER_APPROVER_LOGIN` they also trust the `Tailscale-User-Login` header on connections from `AUSTRINGER_APPROVER_PROXY` (this machine unless you say otherwise): any proxy in front of them must set it only after authenticating and must strip a client-supplied copy. The built-in credentials file is plain text, readable by anyone who can read your files; a credential command that reads a password manager avoids that. See [docs/configuration.md](docs/configuration.md).

## Supported versions

The latest release, and the latest commit on `main`.
