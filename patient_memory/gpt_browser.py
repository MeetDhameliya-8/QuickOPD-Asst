"""Human-initiated ChatGPT UI adapter for an authorized local PDF.

Chrome must be launched by the operator with local remote debugging enabled,
and a permitted, signed-in ChatGPT profile. Never read or export cookies/tokens.
"""
from __future__ import annotations

import time
from pathlib import Path

from .clinical import build_prompt


COMPOSER_SELECTOR = ('form[data-chatgpt-composer] [contenteditable="true"], '
                     '[contenteditable="true"][aria-label="Ask ChatGPT"], #prompt-textarea')
SEND_SELECTOR = ('form button[aria-label^="Send"], button[data-testid="send-button"], '
                 'button#composer-submit-button')
STOP_SELECTOR = 'form button[aria-label^="Stop"], button[data-testid="stop-button"]'
USER_SELECTOR = '[data-chatgpt-search-unit-key$=":user"], [data-message-author-role="user"]'
ASSISTANT_SELECTOR = ('[data-chatgpt-search-unit-key$=":assistant"], '
                      '[data-message-author-role="assistant"], [data-chatgpt-assistant-response]')


class BrowserProcessingError(RuntimeError):
    pass


def _resolve_endpoint(endpoint: str) -> str:
    """Find the DevTools socket Chrome exposes for its normal user profile."""
    if endpoint != "auto":
        return endpoint
    port_file = Path.home() / "AppData/Local/Google/Chrome/User Data/DevToolsActivePort"
    try:
        port, socket_path = port_file.read_text(encoding="utf-8").splitlines()[:2]
        if not port.isdecimal() or not socket_path.startswith("/devtools/browser/"):
            raise ValueError("Invalid Chrome debugging endpoint")
    except (OSError, ValueError) as exc:
        raise BrowserProcessingError(
            "Chrome remote debugging is unavailable; enable it at chrome://inspect/#remote-debugging"
        ) from exc
    return f"ws://127.0.0.1:{port}{socket_path}"


def _file_input(page):
    """Pick a document input rather than an image-only attachment input."""
    inputs = page.locator('input[type="file"]')
    for index in range(inputs.count()):
        candidate = inputs.nth(index)
        accept = (candidate.get_attribute("accept") or "").strip().lower()
        if not accept or accept == "*" or "pdf" in accept:
            return candidate
    raise BrowserProcessingError("ChatGPT PDF attachment input was not found")


def _wait_send_enabled(page, timeout: float = 180) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        button = page.locator(SEND_SELECTOR)
        if button.count() and button.first.is_visible() and button.first.is_enabled():
            return
        page.wait_for_timeout(500)
    raise BrowserProcessingError("ChatGPT Send button did not become available after PDF upload")


def _wait_attachment(page, filename: str, timeout: float = 180) -> None:
    """Do not send a prompt until the PDF is visibly attached to the composer."""
    attachment = page.get_by_text(filename, exact=True)
    deadline = time.monotonic() + timeout
    stable_since = None
    while time.monotonic() < deadline:
        ready = (attachment.count() > 0 and attachment.first.is_visible()
                 and page.locator('[role="progressbar"]').count() == 0)
        if ready:
            stable_since = stable_since or time.monotonic()
            if time.monotonic() - stable_since >= 2:
                return
        else:
            stable_since = None
        page.wait_for_timeout(500)
    raise BrowserProcessingError(
        "PDF did not attach in ChatGPT; check upload limits and retry")


def _reply_text(message) -> str:
    for selector in ('[data-response-body]', '[class*="MarkdownRoot"]', '.markdown'):
        bodies = message.locator(selector)
        if bodies.count():
            return "\n\n".join(bodies.nth(index).inner_text().strip()
                               for index in range(bodies.count())).strip()
    return message.inner_text().removeprefix("ChatGPT said:").strip()


def _wait_for_reply(page, previous_users: int, previous_assistants: int) -> str:
    """Confirm the sent turn, then wait for generation and rendering to finish."""
    users = page.locator(USER_SELECTOR)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if users.count() > previous_users:
            break
        page.wait_for_timeout(500)
    else:
        raise BrowserProcessingError("The PDF message did not appear in ChatGPT")

    assistants = page.locator(ASSISTANT_SELECTOR)
    deadline = time.monotonic() + 600
    last, stable_since = "", None
    while time.monotonic() < deadline:
        page.wait_for_timeout(1000)
        if assistants.count() <= previous_assistants:
            continue
        current = _reply_text(assistants.last)
        generating = page.locator(STOP_SELECTOR).count() > 0
        if current and current == last and not generating:
            stable_since = stable_since or time.monotonic()
        else:
            stable_since = None
        last = current
        if stable_since and time.monotonic() - stable_since >= 4:
            return current
    raise BrowserProcessingError("Timed out waiting for a complete ChatGPT response")


def extract_with_browser(pdf: Path, registration: str, page_count: int, endpoint: str = "http://127.0.0.1:9222") -> str:
    """Attach the selected PDF and prompt in one message, then read its reply.

    UI selectors are best-effort and may require maintenance when ChatGPT changes.
    This function intentionally does not call internal ChatGPT conversation endpoints.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise BrowserProcessingError("Install Playwright and its browser support first") from exc

    with sync_playwright() as playwright:
        try:
            # Chrome may wait for the operator to approve remote debugging.
            browser = playwright.chromium.connect_over_cdp(_resolve_endpoint(endpoint), timeout=240000)
        except Exception as exc:
            raise BrowserProcessingError(
                "Could not connect to Chrome; allow remote debugging in Chrome and retry") from exc
        try:
            if not browser.contexts:
                raise BrowserProcessingError("No Chrome browser context is available")
            page = browser.contexts[0].new_page()
            try:
                page.goto("https://chatgpt.com/", wait_until="domcontentloaded", timeout=45000)
                editor = page.locator(COMPOSER_SELECTOR).first
                try:
                    editor.wait_for(state="visible", timeout=60000)
                except Exception as exc:
                    raise BrowserProcessingError(
                        "ChatGPT composer is unavailable; sign in or complete the browser check") from exc
                if page.locator("input[type='password']").count() or "login" in page.url.lower():
                    raise BrowserProcessingError("ChatGPT is not signed in to this Chrome profile")
                _file_input(page).set_input_files(str(pdf))
                _wait_attachment(page, pdf.name)
                editor.fill(build_prompt(registration, page_count, [pdf.name]))
                previous_users = page.locator(USER_SELECTOR).count()
                previous_assistants = page.locator(ASSISTANT_SELECTOR).count()
                _wait_send_enabled(page)
                page.locator(SEND_SELECTOR).first.click()
                return _wait_for_reply(page, previous_users, previous_assistants)
            finally:
                page.close()
        finally:
            # Disconnect and close only this job's tab, never the user's browser.
            browser.close()
