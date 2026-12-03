"""Browser checks against synthetic patient data only."""
import copy
import json
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parent.parent
CASES = json.loads((ROOT / "tests" / "fixtures" / "clinical_cases.json").read_text(encoding="utf-8"))


class ClinicalBrowserTests(unittest.TestCase):
    def test_v1_sections_and_page_link_render_safely(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.set_content('<!doctype html><html><body><div id="root"></div></body></html>')
                page.add_script_tag(path=str(ROOT / "frontend" / "clinical.js"))
                summary = {"schema_version": "1.0", "patient": {"name": "Synthetic Patient"},
                           "clinical_snapshot": "<img src=x onerror=window.pwned=1>",
                           "clinical_timeline": [{"finding": "Synthetic result", "source_page": 1,
                                                  "source_file": "REG_900001_Synthetic.pdf"}]}
                page.evaluate("summary => ClinicalUI.render(document.querySelector('#root'), summary, {registration:'900001',status:'needs_review'})", summary)
                self.assertEqual(page.locator('img').count(), 0)
                self.assertFalse(page.evaluate('Boolean(window.pwned)'))
                self.assertIn('Clinical timeline', page.locator('#root').inner_text())
                self.assertTrue(page.locator('.clinical-evidence').first.get_attribute('href').endswith('#page=1'))
            finally:
                browser.close()

    def test_adaptive_rendering_evidence_navigation_and_safe_text(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 900})
                page.set_content('<!doctype html><html><head><base href="http://127.0.0.1:8000/"></head><body><div id="root"></div></body></html>')
                app_html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
                page.add_style_tag(content=app_html.split('<style>', 1)[1].split('</style>', 1)[0])
                page.add_style_tag(path=str(ROOT / "frontend" / "clinical.css"))
                page.add_script_tag(path=str(ROOT / "frontend" / "clinical.js"))
                patient = copy.deepcopy(CASES["ibd"])
                patient["snapshot"][0]["text"] = '<img src=x onerror=window.pwned=1>'
                page.evaluate("patient => ClinicalUI.render(document.querySelector('#root'), patient, {registration:'900001',status:'needs_review'})", patient)
                self.assertEqual(page.locator('img').count(), 0)
                self.assertFalse(page.evaluate('Boolean(window.pwned)'))
                self.assertIn('<img src=x', page.locator('.clinical-finding').first.inner_text())
                self.assertEqual(page.locator('.clinical-event').count(), 2)
                self.assertEqual(page.locator('.clinical-dot').count(), 2)
                self.assertIn('REG_900001_Synthetic.pdf', page.locator('.clinical-evidence').first.get_attribute('href'))
                self.assertTrue(page.locator('.clinical-evidence').first.get_attribute('href').endswith('#page=1'))
                page.get_by_role('button', name='Change timeline order').click()
                self.assertIn('15 Jan 2026', page.locator('.clinical-event-date').first.inner_text())
                self.assertEqual(page.locator('.clinical-table').count(), 2)
                page.set_viewport_size({"width": 390, "height": 844})
                self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), 390)
            finally:
                browser.close()


if __name__ == '__main__':
    unittest.main()
