import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from patient_memory.main import create_app


KEY = "this-is-a-long-local-test-setup-key"


def write_pdf(path: Path, pages: int = 1) -> None:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=612, height=792)
    with path.open("wb") as stream:
        writer.write(stream)


def fake_extract(path: Path, registration: str, page_count: int) -> str:
    return json.dumps({
        "registration_number": registration,
        "encounters": [{"visit_date": "2026-01-05", "reports": [{
            "statement": "Synthetic test result", "source_file": path.name,
            "source_page": page_count, "source_excerpt": "Synthetic test result"
        }]}],
    })


class SelectedFileHistoryTests(unittest.TestCase):
    def test_restart_releases_interrupted_job_for_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdfs = root / "pdfs"
            pdfs.mkdir()
            selected = pdfs / "REG_8058337_2026-01-05_Test.pdf"
            write_pdf(selected)
            db_path = root / "test.db"
            first_app = create_app(db_path=db_path, pdf_directory=pdfs,
                                   setup_key=KEY, extractor=fake_extract)
            with TestClient(first_app) as client:
                headers = {"Origin": "http://testserver"}
                self.assertEqual(client.post("/api/auth/signup", headers=headers, json={
                    "name": "Doctor", "email": "doctor@example.org",
                    "password": "correct horse battery staple", "setup_key": KEY,
                }).status_code, 201)
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute("""INSERT INTO source_summary_jobs
                    (id,registration,file_id,filename,pdf_sha256,page_count,status,created_by,created_at)
                    VALUES (?,?,?,?,?,?,'processing',1,?)""",
                    ("interrupted", "8058337", selected.name, selected.name, "old-hash", 1, int(time.time())))
                conn.commit()

            restarted = create_app(db_path=db_path, pdf_directory=pdfs,
                                   setup_key=KEY, extractor=fake_extract)
            with TestClient(restarted) as client:
                with closing(sqlite3.connect(db_path)) as conn:
                    status, error = conn.execute(
                        "SELECT status,error_message FROM source_summary_jobs WHERE id='interrupted'"
                    ).fetchone()
                self.assertEqual(status, "failed")
                self.assertIn("interrupted", error)
                headers = {"Origin": "http://testserver"}
                self.assertEqual(client.post("/api/auth/login", headers=headers, json={
                    "email": "doctor@example.org", "password": "correct horse battery staple",
                }).status_code, 200)
                response = client.post(f"/api/source/files/{selected.name}/summary-jobs",
                    params={"registration": "8058337"}, headers=headers,
                    json={"confirm_external_processing": True})
                self.assertEqual(response.status_code, 202, response.text)
                for _ in range(100):
                    with closing(sqlite3.connect(db_path)) as conn:
                        retried_status = conn.execute(
                            "SELECT status FROM source_summary_jobs WHERE id=?",
                            (response.json()["id"],),
                        ).fetchone()[0]
                    if retried_status not in ("queued", "processing", "validating"):
                        break
                    time.sleep(.02)
                self.assertEqual(retried_status, "needs_review")

    def test_selected_prefixed_pdf_has_independent_review_and_stale_detection(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdfs = root / "pdfs"
            pdfs.mkdir()
            first = pdfs / "REG_8058337_2026-01-05_Test.pdf"
            second = pdfs / "REG_8058337_2026-02-05_Test.pdf"
            other = pdfs / "REG_8058338_2026-02-05_Other.pdf"
            for path in (first, second, other):
                write_pdf(path)
            attached = []
            def extract_selected(path, registration, page_count):
                attached.append(path.name)
                return fake_extract(path, registration, page_count)
            app = create_app(db_path=root / "test.db", pdf_directory=pdfs,
                             setup_key=KEY, extractor=extract_selected)
            with TestClient(app) as client:
                headers = {"Origin": "http://testserver"}
                client.post("/api/auth/signup", headers=headers, json={"name": "Doctor",
                            "email": "doctor@example.org", "password": "correct horse battery staple",
                            "setup_key": KEY})
                client.post("/api/auth/login", headers=headers, json={"email": "doctor@example.org",
                            "password": "correct horse battery staple"})
                files = client.get("/api/source/files", params={"registration": "8058337"}).json()["files"]
                self.assertEqual(len(files), 2)
                first_id, second_id = files[0]["id"], files[1]["id"]
                base = f"/api/source/files/{first_id}"
                params = {"registration": "8058337"}
                self.assertEqual(client.post(base + "/summary-jobs", params=params,
                                             headers=headers, json={"confirm_external_processing": False}).status_code, 422)
                self.assertEqual(client.post(base + "/summary-jobs", params=params,
                                             json={"confirm_external_processing": True}).status_code, 403)
                self.assertEqual(client.post(f"/api/source/files/{other.name}/summary-jobs", params=params,
                                             headers=headers, json={"confirm_external_processing": True}).status_code, 404)
                started = client.post(base + "/summary-jobs", params=params, headers=headers,
                                      json={"confirm_external_processing": True})
                self.assertEqual(started.status_code, 202, started.text)
                for _ in range(60):
                    current = client.get(base + "/summary", params=params).json()
                    if current["status"] not in ("queued", "processing", "validating"):
                        break
                    time.sleep(.05)
                self.assertEqual(current["status"], "needs_review", current)
                self.assertEqual(attached, [first.name])
                self.assertEqual(current["filename"], first.name)
                self.assertEqual(client.get(f"/api/source/files/{second_id}/summary", params=params).json()["status"],
                                 "not_started")
                job_id = started.json()["id"]
                self.assertEqual(client.post(f"/api/source/files/{second_id}/summary/{job_id}/approve",
                                             params=params, headers=headers).status_code, 404)
                self.assertEqual(client.post(base + f"/summary/{job_id}/approve", params=params,
                                             headers=headers).status_code, 200)
                self.assertEqual(client.get(base + "/summary", params=params).json()["status"], "approved")
                write_pdf(first, pages=2)
                stale = client.get(base + "/summary", params=params).json()
                self.assertEqual(stale["status"], "stale")
                self.assertIsNone(stale["summary"])


if __name__ == "__main__":
    unittest.main()
