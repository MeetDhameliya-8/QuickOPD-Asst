"""Clinician-reviewed history jobs for a PDF selected from the local file source."""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel
from pypdf import PdfReader

from .clinical import parse_clinical_json
from .gpt_browser import BrowserProcessingError
from .sources import MAX_FILE_BYTES, MAX_FILE_MB


class SourceSummaryRequest(BaseModel):
    confirm_external_processing: bool


def register_source_history(app, connection, require_admin, check_origin, source, safe_pdf,
                            extractor, executor, processing_enabled):
    with connection() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS source_summary_jobs (
                id TEXT PRIMARY KEY,
                registration TEXT NOT NULL,
                file_id TEXT NOT NULL,
                filename TEXT NOT NULL,
                pdf_sha256 TEXT NOT NULL,
                page_count INTEGER NOT NULL,
                status TEXT NOT NULL,
                summary_json TEXT,
                error_message TEXT,
                created_by INTEGER NOT NULL REFERENCES admins(id),
                reviewed_by INTEGER REFERENCES admins(id),
                created_at INTEGER NOT NULL,
                reviewed_at INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_source_summary_file
                ON source_summary_jobs(registration, file_id, created_at);
        """)

    def selected_pdf(registration: str, file_id: str) -> tuple[Path, str]:
        if source.kind != "local":
            raise HTTPException(422, "Clinical history currently supports local PDFs only")
        match = next((file for file in source.find(registration) if file.id == file_id), None)
        if not match:
            raise HTTPException(404, "PDF not found for this registration number")
        path = safe_pdf(match.name)
        if not path:
            raise HTTPException(404, "Selected PDF is missing or invalid")
        if path.stat().st_size > MAX_FILE_BYTES:
            raise HTTPException(413, f"Selected PDF exceeds {MAX_FILE_MB} MB")
        return path, match.name

    def digest(path: Path) -> str:
        value = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                value.update(block)
        return value.hexdigest()

    def process(job_id: str, registration: str, path: Path, expected_hash: str, page_count: int):
        try:
            if digest(path) != expected_hash:
                raise ValueError("PDF changed before processing")
            raw = extractor(path, registration, page_count)
            summary = parse_clinical_json(raw, registration, page_count)
            citations = list(summary["alerts"])
            for encounter in summary["encounters"]:
                for key in ("reports", "clinical_findings", "prescriptions", "follow_up"):
                    citations.extend(encounter[key])
            if any(item["source_file"] not in (None, path.name) for item in citations):
                raise ValueError("Summary cites a different PDF")
            if digest(path) != expected_hash:
                raise ValueError("PDF changed during processing")
            with connection() as conn:
                conn.execute("UPDATE source_summary_jobs SET status='needs_review',summary_json=? WHERE id=?",
                             (json.dumps(summary, ensure_ascii=False), job_id))
        except Exception as exc:
            error = ("Structured output failed validation or source file changed" if isinstance(exc, ValueError)
                     else str(exc) if isinstance(exc, BrowserProcessingError)
                     else f"GPT processing failed ({type(exc).__name__}); inspect the local worker and retry")
            with connection() as conn:
                conn.execute("UPDATE source_summary_jobs SET status='failed',error_message=? WHERE id=?",
                             (error, job_id))

    @app.post("/api/source/files/{file_id}/summary-jobs", status_code=202)
    def create_job(file_id: str, registration: str, payload: SourceSummaryRequest, request: Request,
                   admin=Depends(require_admin)):
        check_origin(request)
        if not processing_enabled:
            raise HTTPException(503, "GPT processing disabled; set GPT_PROCESSING_ENABLED=true and connect Chrome")
        if payload.confirm_external_processing is not True:
            raise HTTPException(422, "Explicit confirmation of authorized external processing is required")
        path, filename = selected_pdf(registration, file_id)
        try:
            page_count = len(PdfReader(str(path), strict=False).pages)
        except Exception:
            raise HTTPException(422, "Unable to read PDF pages")
        if not 1 <= page_count <= 300:
            raise HTTPException(422, "PDF must contain 1 to 300 pages")
        expected_hash = digest(path)
        with connection() as conn:
            active = conn.execute("SELECT id FROM source_summary_jobs WHERE registration=? AND file_id=? "
                                  "AND status='processing'", (registration, file_id)).fetchone()
            if active:
                raise HTTPException(409, "A summary job is already processing for this PDF")
            job_id = secrets.token_hex(16)
            conn.execute("""INSERT INTO source_summary_jobs
                (id,registration,file_id,filename,pdf_sha256,page_count,status,created_by,created_at)
                VALUES (?,?,?,?,?,?,'processing',?,?)""",
                (job_id, registration, file_id, filename, expected_hash, page_count, admin["id"], int(time.time())))
        executor.submit(process, job_id, registration, path, expected_hash, page_count)
        return {"id": job_id, "status": "processing"}

    @app.get("/api/source/files/{file_id}/summary")
    def latest_summary(file_id: str, registration: str, admin=Depends(require_admin)):
        path, filename = selected_pdf(registration, file_id)
        with connection() as conn:
            row = conn.execute("SELECT * FROM source_summary_jobs WHERE registration=? AND file_id=? "
                               "ORDER BY created_at DESC,rowid DESC LIMIT 1", (registration, file_id)).fetchone()
        if not row:
            return {"status": "not_started", "summary": None, "filename": filename,
                    "processing_enabled": processing_enabled}
        stale = digest(path) != row["pdf_sha256"]
        return {"id": row["id"], "status": "stale" if stale else row["status"], "filename": filename,
                "processing_enabled": processing_enabled,
                "summary": json.loads(row["summary_json"]) if row["summary_json"] and not stale else None,
                "error": row["error_message"], "reviewed_at": row["reviewed_at"]}

    @app.post("/api/source/files/{file_id}/summary/{job_id}/approve")
    def approve(file_id: str, job_id: str, registration: str, request: Request, admin=Depends(require_admin)):
        check_origin(request)
        path, _ = selected_pdf(registration, file_id)
        with connection() as conn:
            row = conn.execute("SELECT status,pdf_sha256 FROM source_summary_jobs "
                               "WHERE id=? AND registration=? AND file_id=?",
                               (job_id, registration, file_id)).fetchone()
            if not row:
                raise HTTPException(404, "Summary job not found for this PDF")
            if row["status"] != "needs_review":
                raise HTTPException(409, "Only a pending-review summary may be approved")
            if digest(path) != row["pdf_sha256"]:
                raise HTTPException(409, "Source PDF changed; regenerate summary")
            conn.execute("UPDATE source_summary_jobs SET status='approved',reviewed_by=?,reviewed_at=? WHERE id=?",
                         (admin["id"], int(time.time()), job_id))
        return {"status": "approved"}
