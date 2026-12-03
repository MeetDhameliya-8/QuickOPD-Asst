import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from patient_memory.main import create_app


class PatientMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.pdf_folder = root / "pdfs"
        self.app = create_app(db_path=root / "test.db", pdf_directory=self.pdf_folder,
                              setup_key="this-is-a-long-local-test-setup-key")
        self.client = TestClient(self.app, base_url="http://testserver")
        self.headers = {"Origin": "http://testserver"}

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def post(self, path, payload=None, headers=None):
        return self.client.post(path, json=payload or {}, headers=headers if headers is not None else self.headers)

    def create_admin(self):
        signup = self.post("/api/auth/signup", {"name": "Test Admin", "email": "admin@example.org",
            "password": "correct horse battery staple", "setup_key": "this-is-a-long-local-test-setup-key"})
        self.assertEqual(signup.status_code, 201, signup.text)

    def login(self):
        response = self.post("/api/auth/login", {"email": "admin@example.org", "password": "correct horse battery staple"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("httponly", response.headers["set-cookie"].lower())
        self.assertIn("samesite=strict", response.headers["set-cookie"].lower())

    def test_authentication_and_sessions(self):
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.assertEqual(self.post("/api/auth/signup", {"name": "Admin", "email": "admin@example.org",
            "password": "correct horse battery staple", "setup_key": "wrong"}).status_code, 403)
        self.create_admin()
        self.assertEqual(self.post("/api/auth/login", {"email": "admin@example.org", "password": "incorrect password"}).status_code, 401)
        self.login()
        self.assertEqual(self.client.get("/api/auth/me").json()["name"], "Test Admin")
        self.assertEqual(self.post("/api/auth/logout").status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)

    def test_registry_pdf_retrieval_and_access_control(self):
        self.create_admin()
        self.assertEqual(self.client.get("/api/patients/213862").status_code, 401)
        self.login()
        self.assertEqual(self.client.get("/api/patients/213862").status_code, 404)
        self.assertEqual(self.post("/api/patients", {"registration": "213862"}).status_code, 201)
        self.assertEqual(self.post("/api/patients", {"registration": "213862"}).status_code, 409)
        self.assertFalse(self.client.get("/api/patients/213862").json()["pdf_available"])
        self.assertEqual(self.client.get("/api/patients/213862/pdf").status_code, 404)
        (self.pdf_folder / "213862.pdf").write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF")
        found = self.client.get("/api/patients/213862").json()
        self.assertTrue(found["pdf_available"])
        self.assertEqual(found["pdf_url"], "/api/patients/213862/pdf")
        pdf = self.client.get(found["pdf_url"])
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf.headers["content-type"], "application/pdf")
        self.assertEqual(pdf.headers["cache-control"], "no-store")
        self.assertTrue(pdf.content.startswith(b"%PDF-"))
        self.post("/api/auth/logout")
        self.assertEqual(self.client.get(found["pdf_url"]).status_code, 401)

    def test_rejects_cross_site_mutations_and_unsafe_names(self):
        self.create_admin()
        self.login()
        self.assertEqual(self.post("/api/patients", {"registration": "213862"}, headers={"Origin": "https://evil.test"}).status_code, 403)
        self.assertEqual(self.post("/api/patients", {"registration": "../etc/passwd"}).status_code, 422)
        self.assertEqual(self.client.get("/api/patients/%2E%2E%2Fetc%2Fpasswd").status_code, 404)
        self.assertEqual(self.post("/api/patients", {"registration": "213862"}).status_code, 201)
        (self.pdf_folder / "213862.pdf").write_text("not a PDF")
        self.assertFalse(self.client.get("/api/patients/213862").json()["pdf_available"])

    def test_rejects_symlinked_pdf(self):
        self.create_admin()
        self.login()
        self.post("/api/patients", {"registration": "213862"})
        external = Path(self.tmp.name) / "outside.pdf"
        external.write_bytes(b"%PDF-1.4\n")
        try:
            (self.pdf_folder / "213862.pdf").symlink_to(external)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows symlink privilege is unavailable")
            raise
        self.assertEqual(self.client.get("/api/patients/213862/pdf").status_code, 404)


if __name__ == "__main__":
    unittest.main()
