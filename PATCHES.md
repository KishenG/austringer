# Patch ledger

Every use of a private or undocumented upstream attribute is listed here. `tests/test_patch_ledger.py` fails on one that is not.

| Id | Where | What | Why | Upstream request | Removal condition |
|---|---|---|---|---|---|
| P-1 | `austringer/registry.py` | `crawler.crawler_strategy.browser_manager.sessions[session_id]` yields `(context, page, last_used)`; `browser_manager.get_page(CrawlerRunConfig(session_id=...))` creates the page without navigating; for a plain window, `browser_manager.browser` gives its own context, and `sessions` is filled and emptied by hand so that disconnecting leaves the tab open (`arun` refuses `about:blank` and reports a tiny page as blocked) | Crawl4AI has no public accessor for the page a session holds. Driving and reading must act on the same page object | Not yet filed. Intended text: "Please expose a public accessor, for example `AsyncWebCrawler.get_session_page(session_id)`, returning the Playwright context and page a `session_id` holds, so that libraries can drive a page and then read it with `js_only=True`." | Crawl4AI ships a public accessor; replace the access and delete this row |

## Measured defaults (16 December 2026, Chromium 1243, one shared Chromium over CDP, fixture page)

| Sessions open | Chromium process tree RSS |
|---|---|
| 0 | 925 MiB |
| 1 | 1180 MiB |
| 2 | 1411 MiB |
| 3 | 1643 MiB |

About 240 MiB per extra session. Defaults: 4 sessions in total, 2 per agent, idle expiry 10 minutes, hard expiry 30 minutes, refuse a new session when container memory is above 80 percent of its limit. The Chromium baseline is the larger cost: on an 8 GB host that is already swapping, an existing pool Chromium (not a second one) is the right place to attach.
