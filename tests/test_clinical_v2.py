"""Synthetic contract, compatibility and patient-bound evidence tests."""
import copy
import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from patient_memory.clinical import parse_clinical_response
from patient_memory.clinical_v2 import ClinicalResponseError, normalize_stored_summary
from patient_memory.main import create_app


FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "clinical_cases.json").read_text(encoding="utf-8"))
KEY = "this-is-a-long-local-test-setup-key"


def pdf(path):
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    with path.open("wb") as stream:
        writer.write(stream)


class ContractTests(unittest.TestCase):
    def test_five_disease_profiles_and_empty_optional_sections(self):
        for name, obj in FIXTURES.items():
            with self.subTest(name=name):
                reg = obj["identity"]["registration_number"]
                file = obj["identity"]["source"]["source_file"]
                result = parse_clinical_response(json.dumps(obj), reg, 1, [file])
                self.assertEqual(result["schema_version"], "2.0")
                self.assertEqual(result["identity"]["registration_number"], reg)
                self.assertEqual(result["completeness"]["total_pages"], 1)

    def test_invalid_json_identity_source_and_page_are_rejected(self):
        original = FIXTURES["ibd"]
        reg = original["identity"]["registration_number"]
        file = original["identity"]["source"]["source_file"]
        with self.assertRaises(ValueError):
            parse_clinical_response("not JSON", reg, 1, [file])
        for mutate in (
            lambda obj: obj["identity"].update(registration_number="999999"),
            lambda obj: obj["snapshot"][0]["source"].update(source_file="REG_999999_Other.pdf"),
            lambda obj: obj["snapshot"][0]["source"].update(source_page=2),
        ):
            obj = copy.deepcopy(original)
            mutate(obj)
            with self.assertRaises(ValueError):
                parse_clinical_response(json.dumps(obj), reg, 1, [file])

    def test_safe_shape_repairs_and_specific_diagnostics(self):
        obj = copy.deepcopy(FIXTURES["general"])
        reg = obj["identity"]["registration_number"]
        file = obj["identity"]["source"]["source_file"]
        obj.pop("schema_version")
        obj["identity"]["status"] = "matched_in_document"
        obj["identity"]["source"] = None
        obj["identity"]["age"] = 42
        obj["snapshot"][0]["source"].pop("source_file")
        obj["completeness"]["total_pages"] = 2
        parsed = parse_clinical_response("Here is the JSON:\n```json\n" + json.dumps(obj) + "\n```",
                                         reg, 1, [file])
        self.assertEqual(parsed["schema_version"], "2.0")
        self.assertEqual(parsed["identity"]["status"], "unverified")
        self.assertEqual(parsed["identity"]["age"], "42")
        self.assertEqual(parsed["snapshot"][0]["source"]["source_file"], file)
        self.assertEqual(parsed["completeness"]["status"], "partial")
        self.assertEqual(parsed["completeness"]["total_pages"], 1)
        with self.assertRaises(ClinicalResponseError) as caught:
            parse_clinical_response('{"schema_version":"2.0","identity":{"registration_number":"900005"},"snapshot":[{"text":"Private patient text"}]}',
                                    reg, 1, [file])
        self.assertIn("source", str(caught.exception))
        self.assertNotIn("Private patient text", str(caught.exception))
        with self.assertRaises(ClinicalResponseError) as caught:
            parse_clinical_response('{"schema_version":"2.0"', reg, 1, [file])
        self.assertIn("incomplete or invalid JSON", str(caught.exception))

    def test_partial_conflict_and_legacy_compatibility(self):
        obj = copy.deepcopy(FIXTURES["general"])
        reg = obj["identity"]["registration_number"]
        file = obj["identity"]["source"]["source_file"]
        obj["events"] = []
        obj["completeness"]["status"] = "partial"
        self.assertEqual(parse_clinical_response(json.dumps(obj), reg, 1, [file])["completeness"]["status"], "partial")
        obj["identity"]["status"] = "conflict"
        obj["identity"]["conflict_details"] = "Another registration appeared in the source"
        self.assertEqual(parse_clinical_response(json.dumps(obj), reg, 1, [file])["identity"]["status"], "conflict")
        legacy_text = {"format": "markdown", "registration_number": reg, "markdown": "# Legacy clinical history"}
        result = normalize_stored_summary(legacy_text, reg, file, 1)
        self.assertEqual(result["schema_version"], "legacy-markdown")
        self.assertIn("Legacy", result["legacy_text"])
        self.assertEqual(normalize_stored_summary(legacy_text, "wrong", file, 1)["schema_version"], "invalid")

    def test_malicious_text_stays_data(self):
        obj = copy.deepcopy(FIXTURES["general"])
        obj["snapshot"][0]["text"] = '<img src=x onerror=alert(1)>'
        reg = obj["identity"]["registration_number"]
        file = obj["identity"]["source"]["source_file"]
        result = parse_clinical_response(json.dumps(obj), reg, 1, [file])
        self.assertEqual(result["snapshot"][0]["text"], '<img src=x onerror=alert(1)>')

    def test_duplicate_events_are_removed_without_merging_distinct_visits(self):
        obj = copy.deepcopy(FIXTURES["ibd"])
        obj["events"].append(copy.deepcopy(obj["events"][0]))
        reg = obj["identity"]["registration_number"]
        file = obj["identity"]["source"]["source_file"]
        result = parse_clinical_response(json.dumps(obj), reg, 1, [file])
        self.assertEqual(len(result["events"]), 2)
        self.assertEqual([event["event_date"] for event in result["events"]],
                         ["2026-01-15", "2026-03-15"])


class SourceFlowTests(unittest.TestCase):
    def test_v1_identity_mismatch_stays_unassigned_and_unapprovable(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdfs = root / "pdfs"
            pdfs.mkdir()
            filename, reg = "REG_900005_Synthetic.pdf", "900005"
            pdf(pdfs / filename)
            obj = {"schema_version": "1.0", "patient": {"name": "Synthetic A",
                   "registration_number": "900006", "identity_verification": {
                       "status": "filename_identity_mismatch",
                       "safe_to_assign_to_requested_patient": False, "source_pages": [1]}},
                   "clinical_snapshot": "Synthetic history", "diagnoses": [], "latest_status": {},
                   "clinical_timeline": [], "clinical_sections": [], "doctor_attention": [],
                   "follow_up": [], "uncertainties": [], "extraction_status": {
                       "identity_verified_for_requested_patient": False,
                       "ready_for_doctor_dashboard": False, "ready_for_database_merge": False}}
            app = create_app(db_path=root / "test.db", pdf_directory=pdfs, setup_key=KEY,
                             extractor=lambda *_: json.dumps(obj))
            with TestClient(app) as client:
                headers = {"Origin": "http://testserver"}
                client.post("/api/auth/signup", headers=headers, json={"name": "Doctor",
                    "email": "doctor@example.org", "password": "correct horse battery staple", "setup_key": KEY})
                client.post("/api/auth/login", headers=headers, json={"email": "doctor@example.org",
                    "password": "correct horse battery staple"})
                base = f"/api/source/files/{filename}"
                params = {"registration": reg}
                started = client.post(base + "/summary-jobs", params=params, headers=headers,
                    json={"confirm_external_processing": True})
                self.assertEqual(started.status_code, 202, started.text)
                for _ in range(100):
                    current = client.get(base + "/summary", params=params).json()
                    if current["status"] not in ("queued", "processing", "validating"):
                        break
                    time.sleep(.02)
                self.assertEqual(current["status"], "identity_conflict")
                self.assertEqual(current["summary"]["identity"]["status"], "conflict")
                self.assertEqual(client.post(base + f"/summary/{started.json()['id']}/approve",
                    params=params, headers=headers).status_code, 409)

    def test_v1_job_is_renderable_and_approvable_after_review(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdfs = root / "pdfs"
            pdfs.mkdir()
            filename, reg = "REG_900005_Synthetic.pdf", "900005"
            pdf(pdfs / filename)
            obj = {"schema_version": "1.0", "patient": {"registration_number": reg},
                   "clinical_snapshot": "Synthetic clinical overview", "diagnoses": [],
                   "latest_status": {}, "clinical_timeline": [
                       {"finding": "Synthetic finding", "source": {"source_page": 1}}],
                   "clinical_sections": [], "doctor_attention": [], "follow_up": [],
                   "uncertainties": [], "extraction_status": "complete"}
            app = create_app(db_path=root / "test.db", pdf_directory=pdfs, setup_key=KEY,
                             extractor=lambda *_: json.dumps(obj))
            with TestClient(app) as client:
                headers = {"Origin": "http://testserver"}
                client.post("/api/auth/signup", headers=headers, json={"name": "Doctor",
                    "email": "doctor@example.org", "password": "correct horse battery staple", "setup_key": KEY})
                client.post("/api/auth/login", headers=headers, json={"email": "doctor@example.org",
                    "password": "correct horse battery staple"})
                base = f"/api/source/files/{filename}"
                params = {"registration": reg}
                started = client.post(base + "/summary-jobs", params=params, headers=headers,
                    json={"confirm_external_processing": True})
                self.assertEqual(started.status_code, 202, started.text)
                for _ in range(100):
                    current = client.get(base + "/summary", params=params).json()
                    if current["status"] not in ("queued", "processing", "validating"):
                        break
                    time.sleep(.02)
                self.assertEqual(current["status"], "needs_review", current)
                self.assertEqual(current["summary"]["schema_version"], "1.0")
                self.assertEqual(current["summary"]["clinical_timeline"][0]["source"]["source_file"], filename)
                approved = client.post(base + f"/summary/{started.json()['id']}/approve",
                                       params=params, headers=headers)
                self.assertEqual(approved.status_code, 200, approved.text)

    def test_worker_exposes_field_name_without_patient_text(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdfs = root / "pdfs"
            pdfs.mkdir()
            file, reg = "REG_900005_Synthetic.pdf", "900005"
            pdf(pdfs / file)
            bad = '{"schema_version":"2.0","identity":{"registration_number":"900005"},"snapshot":[{"text":"Private patient text"}]}'
            app = create_app(db_path=root / "test.db", pdf_directory=pdfs, setup_key=KEY,
                             extractor=lambda *_: bad)
            with TestClient(app) as client:
                headers = {"Origin": "http://testserver"}
                client.post("/api/auth/signup", headers=headers, json={"name": "Doctor",
                    "email": "doctor@example.org", "password": "correct horse battery staple", "setup_key": KEY})
                client.post("/api/auth/login", headers=headers, json={"email": "doctor@example.org",
                    "password": "correct horse battery staple"})
                base = f"/api/source/files/{file}"
                params = {"registration": reg}
                client.post(base + "/summary-jobs", params=params, headers=headers,
                            json={"confirm_external_processing": True})
                for _ in range(100):
                    current = client.get(base + "/summary", params=params).json()
                    if current["status"] not in ("queued", "processing", "validating"):
                        break
                    time.sleep(.02)
                self.assertEqual(current["status"], "failed")
                self.assertIn("source", current["error"])
                self.assertNotIn("Private patient text", current["error"])

    def test_identity_conflict_is_isolated_and_cannot_be_approved(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdfs = root / "pdfs"
            pdfs.mkdir()
            obj = copy.deepcopy(FIXTURES["general"])
            obj["identity"]["status"] = "conflict"
            obj["identity"]["conflict_details"] = "Different identifier in the source"
            file = obj["identity"]["source"]["source_file"]
            reg = obj["identity"]["registration_number"]
            pdf(pdfs / file)
            app = create_app(db_path=root / "test.db", pdf_directory=pdfs, setup_key=KEY,
                             extractor=lambda *_: json.dumps(obj))
            with TestClient(app) as client:
                headers = {"Origin": "http://testserver"}
                client.post("/api/auth/signup", headers=headers, json={"name": "Doctor",
                    "email": "doctor@example.org", "password": "correct horse battery staple", "setup_key": KEY})
                client.post("/api/auth/login", headers=headers, json={"email": "doctor@example.org",
                    "password": "correct horse battery staple"})
                base = f"/api/source/files/{file}"
                params = {"registration": reg}
                started = client.post(base + "/summary-jobs", params=params, headers=headers,
                    json={"confirm_external_processing": True})
                for _ in range(100):
                    current = client.get(base + "/summary", params=params).json()
                    if current["status"] not in ("queued", "processing", "validating"):
                        break
                    time.sleep(.02)
                self.assertEqual(current["status"], "identity_conflict")
                self.assertEqual(client.post(base + f"/summary/{started.json()['id']}/approve",
                                             params=params, headers=headers).status_code, 409)

    def test_dashboard_assets_are_served_and_api_is_not_cached(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            app = create_app(db_path=root / "test.db", pdf_directory=root / "pdfs", setup_key=KEY)
            with TestClient(app) as client:
                home = client.get("/")
                self.assertEqual(home.status_code, 200)
                self.assertIn('/assets/clinical.js', home.text)
                self.assertIn('/assets/clinical.css', home.text)
                self.assertEqual(client.get('/assets/clinical.js').status_code, 200)
                self.assertEqual(client.get('/assets/clinical.css').status_code, 200)
                self.assertEqual(client.get('/api/auth/me').headers['cache-control'], 'no-store')

    def test_existing_markdown_row_is_preserved_and_requires_regeneration(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdfs = root / "pdfs"
            pdfs.mkdir()
            file = "REG_900005_Synthetic.pdf"
            reg = "900005"
            pdf(pdfs / file)
            app = create_app(db_path=root / "test.db", pdf_directory=pdfs, setup_key=KEY,
                             extractor=lambda *_: json.dumps(FIXTURES["general"]))
            with TestClient(app) as client:
                headers = {"Origin": "http://testserver"}
                client.post("/api/auth/signup", headers=headers, json={"name": "Doctor",
                    "email": "doctor@example.org", "password": "correct horse battery staple", "setup_key": KEY})
                client.post("/api/auth/login", headers=headers, json={"email": "doctor@example.org",
                    "password": "correct horse battery staple"})
                import hashlib
                digest = hashlib.sha256((pdfs / file).read_bytes()).hexdigest()
                legacy = json.dumps({"format": "markdown", "registration_number": reg,
                                     "markdown": "# Older clinical note\nNeeds source review"})
                with closing(sqlite3.connect(root / "test.db")) as conn:
                    conn.execute("""INSERT INTO source_summary_jobs
                        (id,registration,file_id,filename,pdf_sha256,page_count,status,summary_json,created_by,created_at)
                        VALUES (?,?,?,?,?,?,'needs_review',?,?,?)""",
                        ("legacy-job", reg, file, file, digest, 1, legacy, 1, int(time.time())))
                    conn.commit()
                base = f"/api/source/files/{file}"
                params = {"registration": reg}
                latest = client.get(base + "/summary", params=params).json()
                self.assertEqual(latest["summary"]["schema_version"], "legacy-markdown")
                self.assertEqual(client.post(base + "/summary/legacy-job/approve",
                                             params=params, headers=headers).status_code, 409)
                with closing(sqlite3.connect(root / "test.db")) as conn:
                    stored = conn.execute("SELECT summary_json FROM source_summary_jobs WHERE id='legacy-job'").fetchone()[0]
                self.assertEqual(stored, legacy)
                with closing(sqlite3.connect(root / "test.db")) as conn:
                    conn.execute("UPDATE source_summary_jobs SET summary_json=? WHERE id='legacy-job'", ("{broken",))
                    conn.commit()
                broken = client.get(base + "/summary", params=params).json()
                self.assertEqual(broken["summary"]["schema_version"], "invalid")
                self.assertEqual(client.post(base + "/summary/legacy-job/approve",
                                             params=params, headers=headers).status_code, 409)

    def test_version_history_approval_and_cross_patient_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdfs = root / "pdfs"
            pdfs.mkdir()
            obj = copy.deepcopy(FIXTURES["ibd"])
            file = obj["identity"]["source"]["source_file"]
            reg = obj["identity"]["registration_number"]
            other = "REG_900002_Synthetic.pdf"
            pdf(pdfs / file)
            pdf(pdfs / other)
            app = create_app(db_path=root / "test.db", pdf_directory=pdfs, setup_key=KEY,
                             extractor=lambda *_: json.dumps(obj))
            with TestClient(app) as client:
                headers = {"Origin": "http://testserver"}
                client.post("/api/auth/signup", headers=headers, json={"name": "Doctor",
                    "email": "doctor@example.org", "password": "correct horse battery staple", "setup_key": KEY})
                client.post("/api/auth/login", headers=headers, json={"email": "doctor@example.org",
                    "password": "correct horse battery staple"})
                base = f"/api/source/files/{file}"
                params = {"registration": reg}
                self.assertEqual(client.get(f"/api/source/files/{other}/pdf", params=params).status_code, 404)
                self.assertEqual(client.get(base + "/pdf", params=params).status_code, 200)
                first = client.post(base + "/summary-jobs", params=params, headers=headers,
                    json={"confirm_external_processing": True})
                self.assertEqual(first.status_code, 202, first.text)
                for _ in range(100):
                    current = client.get(base + "/summary", params=params).json()
                    if current["status"] not in ("queued", "processing", "validating"):
                        break
                    time.sleep(.02)
                self.assertEqual(current["status"], "needs_review", current)
                self.assertEqual(current["summary"]["schema_version"], "2.0")
                approved = client.post(base + f"/summary/{first.json()['id']}/approve",
                                       params=params, headers=headers)
                self.assertEqual(approved.status_code, 200, approved.text)
                second = client.post(base + "/summary-jobs", params=params, headers=headers,
                    json={"confirm_external_processing": True})
                self.assertEqual(second.status_code, 202, second.text)
                versions = client.get(base + "/summary-versions", params=params).json()["versions"]
                self.assertEqual(len(versions), 2)
                previous = client.get(base + "/summary-versions/" + first.json()["id"], params=params).json()
                self.assertEqual(previous["status"], "approved")
                self.assertEqual(previous["summary"]["schema_version"], "2.0")


if __name__ == "__main__":
    unittest.main()
