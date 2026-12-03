"""Browser checks against synthetic patient data only."""
import copy
import json
import shutil
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parent.parent
CASES = json.loads((ROOT / "tests" / "fixtures" / "clinical_cases.json").read_text(encoding="utf-8"))


def launch_chromium(pw):
    executable = shutil.which("chromium") or shutil.which("google-chrome")
    return pw.chromium.launch(headless=True, **({"executable_path": executable} if executable else {}))


class ClinicalBrowserTests(unittest.TestCase):
    def test_rich_v1_review_layout_and_identity_hold(self):
        with sync_playwright() as pw:
            browser = launch_chromium(pw)
            try:
                page = browser.new_page(viewport={"width": 1100, "height": 900})
                page.set_content('<!doctype html><html><head><base href="http://127.0.0.1:8000/"></head><body><div id="root"></div></body></html>')
                page.add_style_tag(path=str(ROOT / "frontend" / "clinical.css"))
                page.add_script_tag(path=str(ROOT / "frontend" / "clinical.js"))
                summary = {"schema_version": "1.0", "patient": {"name": "Synthetic A", "age": 67,
                    "identity_verification": {"filename_identity": "Synthetic B, reg. 900005",
                        "internal_document_identity": "Synthetic A, reg. 900006",
                        "safe_to_assign_to_requested_patient": False, "source_pages": [1]}},
                    "identity": {"status": "conflict"},
                    "clinical_snapshot": "<img src=x onerror=window.pwned=1>",
                    "diagnoses": [{"name": "Test condition", "source_pages": [1, 2]}],
                    "latest_status": {"symptoms": ["Test symptom"],
                        "last_available_cbc": {"date": "2025-09-03", "hemoglobin_g_dl": 7, "source_pages": [2]}},
                    "doctor_attention": [{"priority": "high", "category": "CBC", "issue": "Check current count", "source_pages": [2]}],
                    "clinical_timeline": [{"date": "2026-11-25", "event": "Review", "findings": ["Test finding"], "source_pages": [2]}],
                    "medications": [{"name": "Test drug", "dose": "10 mg", "status": "Latest documented prescription", "source_pages": [2]}],
                    "clinical_sections": [], "investigation_trends": [], "follow_up": [], "uncertainties": [],
                    "extraction_status": {"pages_reviewed": 2, "total_pdf_pages": 2,
                        "ready_for_doctor_dashboard": False, "ready_for_database_merge": False}}
                page.evaluate("s => ClinicalUI.render(document.querySelector('#root'), s, {registration:'900005',status:'identity_conflict',filename:'REG_900005_Synthetic.pdf'})", summary)
                self.assertIn('Automatic linking blocked', page.locator('.clinical-v1-hold').inner_text())
                self.assertIn('UNASSIGNED DOCUMENT PREVIEW', page.locator('.clinical-v1-header').inner_text())
                self.assertEqual(page.locator('img').count(), 0)
                self.assertFalse(page.evaluate('Boolean(window.pwned)'))
                self.assertIn('Test condition', page.get_by_role('tabpanel', name='Overview').inner_text())
                self.assertIn('2025', page.get_by_role('tabpanel', name='Overview').inner_text())
                self.assertTrue(page.locator('.clinical-evidence').first.get_attribute('href').endswith('#page=1'))
                page.get_by_role('tab', name='Timeline').click()
                self.assertIn('Review', page.get_by_role('tabpanel', name='Timeline').inner_text())
                page.get_by_role('tab', name='Medications').click()
                self.assertIn('Test drug', page.get_by_role('tabpanel', name='Medications').inner_text())
                page.set_viewport_size({"width": 390, "height": 844})
                self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), 390)
            finally:
                browser.close()

    def test_v1_sections_and_page_link_render_safely(self):
        with sync_playwright() as pw:
            browser = launch_chromium(pw)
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
                page.get_by_role('tab', name='Timeline').click()
                self.assertIn('Clinical timeline', page.locator('#root').inner_text())
                self.assertTrue(page.locator('.clinical-evidence').first.get_attribute('href').endswith('#page=1'))
            finally:
                browser.close()

    def test_adaptive_rendering_evidence_navigation_and_safe_text(self):
        with sync_playwright() as pw:
            browser = launch_chromium(pw)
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
