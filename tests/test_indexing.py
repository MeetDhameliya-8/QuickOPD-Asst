import tempfile
import time
import unittest
import shutil
from pathlib import Path

import fitz
from fastapi.testclient import TestClient

from patient_memory.indexing import inspect_pdf, registration_candidates
from patient_memory.main import create_app


def make_pdf(path: Path, regs: list[str], raster: bool = False):
    source = fitz.open()
    for reg in regs:
        page = source.new_page()
        page.insert_text((70, 100), f"Hospital Patient Record   Reg.No.: {reg}", fontsize=16)
    if raster:
        image_pdf = fitz.open()
        for page in source:
            pix = page.get_pixmap(matrix=fitz.Matrix(2, 2))
            target = image_pdf.new_page()
            target.insert_image(target.rect, stream=pix.tobytes("png"))
        image_pdf.save(path)
        image_pdf.close()
    else:
        source.save(path)
    source.close()


class IndexTests(unittest.TestCase):
    def test_extracts_labels_not_scanner_numbers(self):
        self.assertEqual(registration_candidates("Reg.No.: 92427\nScan ID:112810"), {"92427"})
        self.assertEqual(registration_candidates("Random 112810"), set())

    def test_native_and_scanned_ocr(self):
        if not shutil.which("tesseract"):
            self.skipTest("Tesseract is not installed on PATH")
        with tempfile.TemporaryDirectory() as directory:
            native = Path(directory) / "Scan2026-08-20_112810.pdf"
            image = Path(directory) / "Scan2026-08-21_999999.pdf"
            make_pdf(native, ["92427"])
            make_pdf(image, ["92427"], raster=True)
            self.assertEqual(inspect_pdf(native).registrations, {"92427": [1]})
            self.assertEqual(inspect_pdf(image).registrations, {"92427": [1]})
            self.assertEqual(inspect_pdf(image).status, "candidate")

    def test_conflict_detection_and_review_flow(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pdfs = root / "pdfs"
            pdfs.mkdir()
            make_pdf(pdfs / "Scan2026-08-20_112810.pdf", ["92427"])
            make_pdf(pdfs / "Scan2026-08-20_123148.pdf", ["92427", "92428"])
            app = create_app(db_path=root / "test.db", pdf_directory=pdfs,
                setup_key="this-is-a-long-local-test-setup-key")
            with TestClient(app) as client:
                headers = {"Origin": "http://testserver"}
                self.assertEqual(client.get("/api/index/documents").status_code, 401)
                client.post("/api/auth/signup", headers=headers, json={"name": "Doctor", "email": "doctor@example.org",
                    "password": "correct horse battery staple", "setup_key": "this-is-a-long-local-test-setup-key"})
                client.post("/api/auth/login", headers=headers, json={"email": "doctor@example.org", "password": "correct horse battery staple"})
                started = client.post("/api/index/start", headers=headers)
                self.assertEqual(started.status_code, 202)
                for _ in range(100):
                    status = client.get("/api/index/status/" + started.json()["id"]).json()
                    if status["status"] != "running":
                        break
                    time.sleep(.025)
                self.assertEqual(status["status"], "completed", status)
                self.assertEqual(status["indexed"], 2)
                results = client.get("/api/index/documents?registration=92427").json()["documents"]
                self.assertEqual(len(results), 2)
                valid = next(item for item in results if item["status"] == "candidate")
                conflict = next(item for item in results if item["status"] == "conflict")
                self.assertEqual(client.post(f"/api/index/documents/{conflict['id']}/verify", headers=headers,
                    json={"registration": "92427"}).status_code, 409)
                self.assertEqual(client.post(f"/api/index/documents/{valid['id']}/verify", headers=headers,
                    json={"registration": "112810"}).status_code, 422)
                self.assertEqual(client.get(f"/api/index/documents/{valid['id']}/pdf").status_code, 200)
                verified = client.post(f"/api/index/documents/{valid['id']}/verify", headers=headers,
                    json={"registration": "92427"})
                self.assertEqual(verified.status_code, 200)
                again = client.post("/api/index/start", headers=headers)
                for _ in range(100):
                    status = client.get("/api/index/status/" + again.json()["id"]).json()
                    if status["status"] != "running":
                        break
                    time.sleep(.025)
                self.assertEqual(status["indexed"], 0)
                self.assertIn("verified", [d["status"] for d in client.get("/api/index/documents?registration=92427").json()["documents"]])
