"""Test helper: write a site grant and terms file for the fixture portal."""
import os


def write_site(d, base, site="portal-a"):
    os.makedirs(os.path.join(d, site))
    open(os.path.join(d, site, "site.yaml"), "w").write(f"""
site: {site}
origins: ["{base}"]
credential: {{ref: "r", bound_origin: "{base}"}}
login: {{username: "textbox:Username", password: "textbox:Password", submit: "button:Sign in"}}
logged_in: {{text: "Sign out"}}
""")
    open(os.path.join(d, site, "TERMS.md"), "w").write(
        "Terms URL: https://portal-a.example/terms\nDate read: 2026-12-16\nPermitted use: read only\nDecision: allowed\n")
