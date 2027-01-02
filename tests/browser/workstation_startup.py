"""Read-only Edge timings for an authorized workstation with populated Chat and plugins.

Run with uv run --locked python -m tests.browser.workstation_startup. The browser
uses its normal HTTPS trust store. Only timings, counts and byte sizes are emitted.
"""

import json
from collections import Counter
from getpass import getpass
from time import monotonic
from urllib.parse import urlsplit

from playwright.sync_api import BrowserContext, Page, sync_playwright

STREAMS = ("agent/chat/events", "control/events", "agent/private-call/events")


def chat_ready(page: Page, start: float) -> dict:
    page.locator("#operator-chat-input").wait_for()
    input_ms = round(1000 * (monotonic() - start))
    page.locator(".operator-chat-turn[data-request-id]").first.wait_for(state="attached")
    content_ms = round(1000 * (monotonic() - start))
    return page.evaluate("""() => {
        const nav = performance.getEntriesByType("navigation")[0];
        const assets = performance.getEntriesByType("resource")
          .filter(r => ["script", "link", "css"].includes(r.initiatorType));
        return {first_byte_ms: Math.round(nav.responseStart),
                scripts_styles_bytes: assets.reduce((n, r) => n + r.transferSize, 0)};
    }""") | {"input_ms": input_ms, "history_ms": content_ms}


def measure(context: BrowserContext, base: str, token: str) -> dict:
    origin = urlsplit(base)
    if origin.scheme != "https" or not origin.hostname or origin.username or origin.password or origin.query or origin.fragment:
        raise ValueError("Use a trusted workstation HTTPS base URL without credentials or query parameters")
    url = base.rstrip("/") + "/#chat"
    page = context.new_page()
    requests = Counter()
    prefix = origin.path.rstrip("/") + "/api/v1/"

    def count(request):
        path = urlsplit(request.url).path.removeprefix(prefix)
        if path in STREAMS or path == "system/plugins":
            requests[path] += 1

    page.on("request", count)
    start = monotonic()
    page.goto(url, wait_until="domcontentloaded")
    if urlsplit(page.url)[:3] != urlsplit(url)[:3]:
        raise ValueError("Unexpected redirect")
    page.locator("#token").fill(token)
    result = {"login_ms": round(1000 * (monotonic() - start))}
    page.locator("#login-form button").click()
    result["cold"] = chat_ready(page, start)
    assert requests["system/plugins"] == 0
    start = monotonic()
    page.evaluate("location.hash = 'plugins'")
    page.locator("[data-section=plugins] [role=switch]:visible").first.wait_for()
    result["switches_ms"] = round(1000 * (monotonic() - start))
    result["catalog"] = page.evaluate("""() => {
        const entries = performance.getEntriesByType("resource");
        const catalog = entries.find(e => new URL(e.name).pathname.endsWith("/system/plugins"));
        const code = entries.find(e => e.initiatorType === "script" && e.name.includes("/PluginsPage-"));
        return {transfer_bytes: catalog.transferSize, decoded_bytes: catalog.decodedBodySize,
                first_byte_ms: Math.round(catalog.responseStart - catalog.startTime),
                start_gap_ms: code ? Math.round(catalog.startTime - code.startTime) : null};
    }""")
    page.evaluate("location.hash = 'chat'")
    page.locator(".operator-chat-turn[data-request-id]").first.wait_for(state="attached")
    result["requests"] = dict(requests)
    assert all(requests[path] == 1 for path in STREAMS[:2]), requests
    assert requests["system/plugins"] == 1, requests
    page.close()
    page = context.new_page()
    start = monotonic()
    page.goto(url, wait_until="domcontentloaded")
    result["reopened"] = chat_ready(page, start)
    page.close()
    return result


if __name__ == "__main__":
    base = input("工作站 HTTPS 入口 ").strip()
    token = getpass("管理令牌 ")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        try:
            context = browser.new_context(viewport={"width": 1366, "height": 800}, service_workers="block")
            print(json.dumps(measure(context, base, token)))
        finally:
            browser.close()
