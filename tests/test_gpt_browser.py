"""Synthetic DOM checks for the ChatGPT reply adapter; no patient data or network."""
import unittest
import shutil

from playwright.sync_api import sync_playwright

from patient_memory.gpt_browser import LAST_REPLY_JS, MARK_OLD_JS, NEW_USER_MSG_JS


class BrowserReplyTests(unittest.TestCase):
    def test_long_prompt_and_json_reply_are_read_from_the_new_turn(self):
        with sync_playwright() as pw:
            executable = shutil.which("chromium") or shutil.which("google-chrome")
            browser = pw.chromium.launch(headless=True,
                                         **({"executable_path": executable} if executable else {}))
            try:
                page = browser.new_page()
                page.set_content('<div data-message-author-role="user">Older request</div>'
                                 '<div data-message-author-role="assistant"><div data-response-body>Old reply</div></div>')
                self.assertEqual(page.evaluate(MARK_OLD_JS), 1)
                page.evaluate("""() => {
                    document.body.insertAdjacentHTML('beforeend',
                      '<div data-message-author-role="user">Verified metadata:<br>Expected registration number: 900001</div>' +
                      '<div data-message-author-role="assistant"><div data-response-body>{"schema_version":"2.0"}</div></div>');
                }""")
                self.assertTrue(page.evaluate(NEW_USER_MSG_JS,
                    "Verified metadata: Expected registration number: 900001"))
                reply = page.evaluate(LAST_REPLY_JS)
                self.assertEqual(reply["text"], '{"schema_version":"2.0"}')
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
