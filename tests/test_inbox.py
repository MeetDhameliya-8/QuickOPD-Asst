import hashlib
import hmac
import json
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from patient_memory.inbox import SimulatedMessenger
from patient_memory.main import create_app
from patient_memory.sources import LocalSource, filename_matches

KEY = "this-is-a-long-local-test-setup-key"


def make_pdf() -> bytes:
    import fitz
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), "Reg 213862 visit 2026-01-05")
    return doc.tobytes()


class Recorder(SimulatedMessenger):
    def __init__(self):
        self.sent = []

    def send(self, to, text):
        self.sent.append((to, text))
        return super().send(to, text)


def fake_summary(blobs, reg, pages):
    return json.dumps({"registration_number": reg, "encounters": [{
        "visit_date": "2026-01-05", "reports": [{"statement": "Hb 9.1", "source_file": blobs[0][0],
                                                 "source_page": 1, "source_excerpt": "Hb 9.1"}]}],
        "doctor_considerations": ["Repeat CBC"]})


class InboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.pdfs = root / "pdfs"
        self.pdfs.mkdir()
        (self.pdfs / "REG_213862_2026-01-05_Test_Patient.pdf").write_bytes(make_pdf())
        (self.pdfs / "REG_213862_2026-03-01_Test_Patient.pdf").write_bytes(make_pdf())
        (self.pdfs / "REG_2138621_2026-03-01_Other_Person.pdf").write_bytes(make_pdf())
        self.msgr = Recorder()
        self.app = create_app(db_path=root / "t.db", pdf_directory=self.pdfs, setup_key=KEY,
                              document_source=LocalSource(self.pdfs.resolve()), summarizer=fake_summary,
                              messenger=self.msgr)
        self.client = TestClient(self.app, base_url="http://testserver")
        self.h = {"Origin": "http://testserver"}
        self.client.post("/api/auth/signup", json={"name": "Dr", "email": "d@example.org",
                         "password": "correct horse battery staple", "setup_key": KEY}, headers=self.h)
        self.client.post("/api/auth/login", json={"email": "d@example.org",
                         "password": "correct horse battery staple"}, headers=self.h)

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def say(self, text, phone="919876543210"):
        r = self.client.post("/api/inbox/simulate", json={"phone": phone, "text": text}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)

    def test_filename_matching(self):
        self.assertTrue(filename_matches("REG_213862_2026-01-05_Test_Patient.pdf", "213862"))
        self.assertTrue(filename_matches("213862.PDF", "213862"))
        self.assertTrue(filename_matches("REG_4869_2024-11-09_Hetalben_Samirbhai_Patel.pdf", "4869"))
        self.assertFalse(filename_matches("REG_60900712707_2026-09-09_Rita.pdf", "609007"))
        from patient_memory.sources import visit_date
        self.assertEqual(visit_date("REG_4869_2024-11-09_Hetalben.pdf"), "2024-11-09")
        self.assertFalse(filename_matches("2138621.pdf", "213862"))
        self.assertFalse(filename_matches("x213862.pdf", "213862"))

    def test_full_flow(self):
        self.say("hi")
        self.assertIn("registration number", self.msgr.sent[-1][1])
        self.say("999999")
        self.assertIn("could not find", self.msgr.sent[-1][1])
        self.say("213862")
        self.assertIn("will review", self.msgr.sent[-1][1])
        conv = self.client.get("/api/inbox/conversations").json()["conversations"][0]
        self.assertEqual((conv["state"], conv["registration"]), ("with_doctor", "213862"))
        for _ in range(50):
            detail = self.client.get(f"/api/inbox/conversations/{conv['id']}").json()
            if detail["history"] and detail["history"]["status"] != "processing":
                break
            time.sleep(0.1)
        self.assertEqual(detail["history"]["status"], "ready", detail["history"])
        self.assertEqual(len(detail["history"]["files"]), 2)  # 2138621 must not be included
        r = self.client.post(f"/api/inbox/conversations/{conv['id']}/reply", json={"text": "Please repeat CBC"}, headers=self.h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.msgr.sent[-1], ("919876543210", "Please repeat CBC"))

    def test_requires_login_and_origin(self):
        anon = TestClient(self.app, base_url="http://testserver")
        self.assertEqual(anon.get("/api/inbox/conversations").status_code, 401)
        self.assertEqual(self.client.post("/api/inbox/simulate", json={"phone": "919876543210", "text": "x"}).status_code, 403)

    def test_webhook_signature(self):
        import patient_memory.inbox as inbox_mod  # secret is read at app creation, so build a fresh app
        import os
        os.environ["WHATSAPP_APP_SECRET"] = "s3cret"
        os.environ["WHATSAPP_VERIFY_TOKEN"] = "vt"
        try:
            root = Path(self.tmp.name)
            app = create_app(db_path=root / "w.db", pdf_directory=self.pdfs, setup_key=KEY,
                             document_source=LocalSource(self.pdfs.resolve()), messenger=self.msgr)
            c = TestClient(app, base_url="http://testserver")
            body = json.dumps({"entry": [{"changes": [{"value": {"messages": [
                {"from": "919800000001", "id": "wamid.1", "type": "text", "text": {"body": "hello"}}]}}]}]}).encode()
            self.assertEqual(c.post("/webhooks/whatsapp", content=body, headers={"x-hub-signature-256": "sha256=bad"}).status_code, 403)
            sig = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
            for _ in range(2):  # second delivery is a Meta retry and must not duplicate
                self.assertEqual(c.post("/webhooks/whatsapp", content=body, headers={"x-hub-signature-256": sig}).status_code, 200)
            self.assertEqual(len([m for m in self.msgr.sent if m[0] == "919800000001"]), 1)
            ok = c.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "vt", "hub.challenge": "42"})
            self.assertEqual(ok.text, "42")
        finally:
            os.environ.pop("WHATSAPP_APP_SECRET"); os.environ.pop("WHATSAPP_VERIFY_TOKEN")


if __name__ == "__main__":
    unittest.main()


class FinderTests(InboxTests):
    def test_finder_lists_and_serves_only_matching_files(self):
        r = self.client.get("/api/source/files", params={"registration": "213862"})
        self.assertEqual([f["date"] for f in r.json()["files"]], ["2026-01-05", "2026-03-01"])
        fid = r.json()["files"][0]["id"]
        pdf = self.client.get(f"/api/source/files/{fid}/pdf", params={"registration": "213862"})
        self.assertEqual(pdf.headers["content-type"], "application/pdf")
        self.assertTrue(pdf.content.startswith(b"%PDF-"))
        # a file belonging to a different number cannot be fetched under this number
        other = self.client.get("/api/source/files/REG_2138621_2026-03-01_Other_Person.pdf/pdf", params={"registration": "213862"})
        self.assertEqual(other.status_code, 404)
        self.assertEqual(TestClient(self.app).get("/api/source/files", params={"registration": "213862"}).status_code, 401)
