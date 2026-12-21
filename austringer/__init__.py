"""Austringer: drive a logged-in browser and read the page as markdown, in one session."""
import os

# Crawl4AI prints a notice and progress lines on stdout at default verbosity, which would corrupt a
# stdio MCP transport. Set before anything imports it.
os.environ.setdefault("CRAWL4AI_NO_CLOUD_NOTICE", "1")

__version__ = "0.1.0.dev0"

ATTRIBUTION = (
    "This product includes software developed by UncleCode (https://x.com/unclecode) "
    "as part of the Crawl4AI project (https://github.com/unclecode/crawl4ai)."
)
