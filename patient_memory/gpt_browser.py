"""Experimental GS007-inspired, human-initiated ChatGPT UI adapter.

Chrome must be launched by the operator with local remote debugging enabled,
and a permitted, signed-in ChatGPT profile. Never read or export cookies/tokens.
"""
from __future__ import annotations

import time
from pathlib import Path

from .clinical import build_prompt


class BrowserProcessingError(RuntimeError):
    pass


def extract_with_browser(pdf: Path, registration: str, page_count: int, endpoint: str = "http://127.0.0.1:9222") -> str:
    """Attach to existing Chrome, upload PDF in a new tab, and read generated JSON.

    UI selectors are best-effort and may require maintenance when ChatGPT changes.
    This function intentionally does not call internal ChatGPT conversation endpoints.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise BrowserProcessingError("Install Playwright and its browser support first") from exc

    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.connect_over_cdp(endpoint, timeout=15000)
        except Exception as exc:
            raise BrowserProcessingError("Could not connect to local Chrome debugging endpoint") from exc
        if not browser.contexts:
            raise BrowserProcessingError("No Chrome browser context is available")
        context = browser.contexts[0]
        page = context.new_page()
        try:
            page.goto("https://chatgpt.com/", wait_until="domcontentloaded", timeout=45000)
            if page.locator("input[type='password']").count() or "login" in page.url.lower():
                raise BrowserProcessingError("ChatGPT is not signed in to this Chrome profile")
            file_input = page.locator("input[type='file']").first
            try:
                file_input.wait_for(state="attached", timeout=20000)
            except Exception as exc:
                raise BrowserProcessingError("ChatGPT PDF attachment input was not found; inspect current UI") from exc
            file_input.set_input_files(str(pdf))
            editor = page.locator("[contenteditable='true']").last
            editor.wait_for(state="visible", timeout=30000)
            editor.fill(build_prompt(registration, page_count))
            editor.press("Enter")
            # Wait for a *new* assistant turn, then for its rendered content to settle.
            answers = page.locator("[data-message-author-role='assistant']")
            initial = answers.count()
            deadline = time.monotonic() + 240
            last, stable_since = "", None
            while time.monotonic() < deadline:
                page.wait_for_timeout(1500)
                if answers.count() <= initial:
                    continue
                current = answers.last.inner_text(timeout=5000).strip()
                if current and current == last:
                    stable_since = stable_since or time.monotonic()
                else:
                    stable_since = None
                last = current
                if current and stable_since and time.monotonic() - stable_since > 7:
                    return current
            raise BrowserProcessingError("Timed out waiting for a stable ChatGPT response")
        finally:
            # Close only this job's tab; never close the user's Chrome browser.
            page.close()
            browser.close()
