import json
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from patient_memory.clinical import parse_clinical_json
from patient_memory.main import create_app


def example_summary(reg="213862", page=1):
    return json.dumps({"registration_number": reg, "encounters": [
        {"visit_date": "2026-11-18", "reports": [{"statement": "CBC documented", "source_page": page,
         "source_excerpt": "Complete blood count", "uncertain": False}], "prescriptions": [], "clinical_findings": [], "follow_up": []}],
        "alerts": [], "unresolved_questions": ["Confirm handwritten medicines"]})


class ClinicalProcessingTests(unittest.TestCase):
    def test_validation_rejects_wrong_patient_and_page(self):
        with self.assertRaises(ValueError):
            parse_clinical_json(example_summary("999999"), "213862", 2)
        with self.assertRaises(ValueError):
            parse_clinical_json(example_summary(page=3), "213862", 2)

    def test_async_job_requires_consent_then_review(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            pdf_dir = folder / "pdfs"
            pdf_dir.mkdir()
            writer = PdfWriter()
            writer.add_blank_page(width=612, height=792)
            with (pdf_dir / "213862.pdf").open("wb") as file:
                writer.write(file)
            app = create_app(db_path=folder / "test.db", pdf_directory=pdf_dir,
                setup_key="this-is-a-long-local-test-setup-key", extractor=lambda *_: example_summary())
            with TestClient(app) as client:
                headers = {"Origin": "http://testserver"}
                client.post("/api/auth/signup", headers=headers, json={"name": "Doctor", "email": "doctor@example.org",
                    "password": "correct horse battery staple", "setup_key": "this-is-a-long-local-test-setup-key"})
                client.post("/api/auth/login", headers=headers, json={"email": "doctor@example.org", "password": "correct horse battery staple"})
                client.post("/api/patients", headers=headers, json={"registration": "213862"})
                url = "/api/patients/213862/summary-jobs"
                self.assertEqual(client.post(url, headers=headers, json={"confirm_external_processing": False}).status_code, 422)
                started = client.post(url, headers=headers, json={"confirm_external_processing": True})
                self.assertEqual(started.status_code, 202, started.text)
                for _ in range(60):
                    current = client.get("/api/patients/213862/summary").json()
                    if current["status"] != "processing":
                        break
                    time.sleep(.05)
                self.assertEqual(current["status"], "needs_review", current)
                self.assertEqual(current["summary"]["encounters"][0]["reports"][0]["source_page"], 1)
                approved = client.post(f"/api/patients/213862/summary/{started.json()['id']}/approve", headers=headers)
                self.assertEqual(approved.status_code, 200)
                self.assertEqual(client.get("/api/patients/213862/summary").json()["status"], "approved")
                writer = PdfWriter()
                writer.add_blank_page(width=612, height=792)
                writer.add_blank_page(width=612, height=792)
                with (pdf_dir / "213862.pdf").open("wb") as file:
                    writer.write(file)
                self.assertEqual(client.get("/api/patients/213862/summary").json()["status"], "stale")


if __name__ == "__main__":
    unittest.main()
