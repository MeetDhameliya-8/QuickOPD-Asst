"""WhatsApp conversation flow, background history summaries and the doctor inbox API."""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
from fastapi import Depends, HTTPException, Request
from fastapi import Response
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field
from pypdf import PdfReader

from .clinical import parse_clinical_json
from .sources import visit_date

REG_RE = re.compile(r"^[A-Za-z0-9_-]{3,30}$")
GREETING = ("Hello! Welcome to our clinic. Please reply with your *registration number* "
            "so the doctor can review your records.")
NOT_FOUND = ("We could not find any records for registration number {reg}. "
             "Please check the number and send it again.")
RECEIVED = ("Thank you. We have found your records for registration number {reg}. "
            "The doctor will review them and reply here shortly.")
BAD_FORMAT = "That does not look like a registration number. Please send only your registration number (letters/digits)."


class SimulatedMessenger:
    kind = "simulated"

    def send(self, to: str, text: str) -> str:
        return "sim-" + uuid.uuid4().hex[:12]


class MetaMessenger:
    kind = "meta"

    def __init__(self, token: str, phone_number_id: str):
        self.token, self.phone_number_id = token, phone_number_id

    def send(self, to: str, text: str) -> str:
        response = httpx.post(f"https://graph.facebook.com/v21.0/{self.phone_number_id}/messages",
                              headers={"Authorization": f"Bearer {self.token}"}, timeout=30,
                              json={"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text}})
        if response.status_code >= 400:
            raise RuntimeError(f"WhatsApp rejected the message ({response.status_code}): {response.text[:300]}")
        return response.json()["messages"][0]["id"]


class Reply(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class Simulated(BaseModel):
    phone: str = Field(min_length=8, max_length=20)
    text: str = Field(min_length=1, max_length=2000)


def register_inbox(app, connection, require_admin, check_origin, root, source, summarizer, messenger):
    verify_token = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
    app_secret = os.getenv("WHATSAPP_APP_SECRET", "")
    ai_enabled = summarizer is not None
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="case-summary")

    with connection() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                phone TEXT NOT NULL UNIQUE,
                state TEXT NOT NULL,
                registration TEXT,
                unread INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                direction TEXT NOT NULL,
                sender TEXT NOT NULL,
                body TEXT NOT NULL,
                external_id TEXT UNIQUE,
                status TEXT NOT NULL DEFAULT 'ok',
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS case_summaries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                registration TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                status TEXT NOT NULL,
                summary_json TEXT,
                files_json TEXT NOT NULL DEFAULT '[]',
                error_message TEXT,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_case_reg ON case_summaries(registration, id);
        """)

    # ---------- storage helpers ----------
    def log(conn, conv_id, direction, sender, body, external_id=None, status="ok"):
        conn.execute("INSERT INTO messages(conversation_id,direction,sender,body,external_id,status,created_at) "
                     "VALUES(?,?,?,?,?,?,?)", (conv_id, direction, sender, body, external_id, status, int(time.time())))

    def bot_say(conn, conv_id, phone, text):
        try:
            ext = messenger.send(phone, text)
            log(conn, conv_id, "out", "bot", text, ext)
        except Exception as exc:  # noqa: BLE001 - recorded for the doctor, never crashes the webhook
            log(conn, conv_id, "out", "bot", text, status=f"failed: {exc}"[:200])

    # ---------- summaries ----------
    def make_summary(registration: str) -> None:
        """Runs in a worker thread. PDFs live only in memory for the duration of this call."""
        try:
            files = source.find(registration)
            if not files:
                raise ValueError("No matching PDFs found")
            fingerprint = hashlib.sha256("|".join(f"{f.name}:{f.modified}" for f in files).encode()).hexdigest()
            with connection() as conn:
                cached = conn.execute("SELECT id FROM case_summaries WHERE registration=? AND fingerprint=? "
                                      "AND status IN ('ready','processing') ORDER BY id DESC LIMIT 1",
                                      (registration, fingerprint)).fetchone()
                if cached:
                    return
                cur = conn.execute("INSERT INTO case_summaries(registration,fingerprint,status,files_json,created_at) "
                                   "VALUES(?,?,?,?,?)", (registration, fingerprint, "processing",
                                                         json.dumps([f.name for f in files]), int(time.time())))
                row_id = cur.lastrowid
            try:
                if not ai_enabled:
                    raise RuntimeError("AI summaries are not enabled (set OPENAI_API_KEY and OPENAI_PROCESSING_ENABLED=true)")
                blobs, pages = [], 0
                for f in files:
                    data = source.read(f)
                    pages = max(pages, len(PdfReader(io.BytesIO(data)).pages))
                    blobs.append((f.name, data))
                raw = summarizer(blobs, registration, pages)
                del blobs
                summary = parse_clinical_json(raw, registration, pages)
                with connection() as conn:
                    conn.execute("UPDATE case_summaries SET status='ready',summary_json=? WHERE id=?",
                                 (json.dumps(summary), row_id))
            except Exception as exc:  # noqa: BLE001
                with connection() as conn:
                    conn.execute("UPDATE case_summaries SET status='failed',error_message=? WHERE id=?",
                                 (str(exc)[:500], row_id))
        except Exception:  # noqa: BLE001
            pass

    def latest_summary(registration):
        with connection() as conn:
            row = conn.execute("SELECT * FROM case_summaries WHERE registration=? ORDER BY id DESC LIMIT 1",
                               (registration,)).fetchone()
        if not row:
            return None
        return {"status": row["status"], "files": json.loads(row["files_json"]), "error": row["error_message"],
                "summary": json.loads(row["summary_json"]) if row["summary_json"] else None}

    # ---------- conversation state machine ----------
    def handle_incoming(phone: str, text: str, external_id: str | None = None) -> None:
        text = text.strip()[:2000]
        start_registration = None
        with connection() as conn:
            if external_id and conn.execute("SELECT 1 FROM messages WHERE external_id=?", (external_id,)).fetchone():
                return  # Meta retries webhooks; ignore duplicates
            conv = conn.execute("SELECT * FROM conversations WHERE phone=?", (phone,)).fetchone()
            if not conv:
                cur = conn.execute("INSERT INTO conversations(phone,state,updated_at) VALUES(?,?,?)",
                                   (phone, "new", int(time.time())))
                conv = conn.execute("SELECT * FROM conversations WHERE id=?", (cur.lastrowid,)).fetchone()
            cid, state = conv["id"], conv["state"]
            log(conn, cid, "in", "patient", text, external_id)
            if state == "new":
                bot_say(conn, cid, phone, GREETING)
                new_state, reg = "awaiting_registration", None
            elif state == "awaiting_registration":
                candidate = text.strip()
                if not REG_RE.fullmatch(candidate):
                    bot_say(conn, cid, phone, BAD_FORMAT)
                    new_state, reg = state, None
                elif not source.find(candidate):
                    bot_say(conn, cid, phone, NOT_FOUND.format(reg=candidate))
                    new_state, reg = state, None
                else:
                    bot_say(conn, cid, phone, RECEIVED.format(reg=candidate))
                    new_state, reg = "with_doctor", candidate
                    start_registration = candidate
            else:  # with_doctor: just pass the patient's message to the doctor
                new_state, reg = state, None
            conn.execute("UPDATE conversations SET state=?,registration=COALESCE(?,registration),"
                         "unread=unread+1,updated_at=? WHERE id=?", (new_state, reg, int(time.time()), cid))
        if start_registration:
            executor.submit(make_summary, start_registration)

    # ---------- WhatsApp webhook ----------
    @app.get("/webhooks/whatsapp")
    def webhook_verify(request: Request):
        q = request.query_params
        if verify_token and q.get("hub.mode") == "subscribe" and hmac.compare_digest(
                q.get("hub.verify_token", ""), verify_token):
            return PlainTextResponse(q.get("hub.challenge", ""))
        raise HTTPException(403, "Verification failed")

    @app.post("/webhooks/whatsapp")
    async def webhook_receive(request: Request):
        body = await request.body()
        if not app_secret:
            raise HTTPException(403, "WHATSAPP_APP_SECRET is not configured")
        sent = request.headers.get("x-hub-signature-256", "")
        expected = "sha256=" + hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sent, expected):
            raise HTTPException(403, "Bad signature")
        try:
            payload = json.loads(body)
            for entry in payload.get("entry", []):
                for change in entry.get("changes", []):
                    for msg in change.get("value", {}).get("messages", []):
                        phone = re.sub(r"\D", "", msg.get("from", ""))
                        if not phone:
                            continue
                        text = msg.get("text", {}).get("body") if msg.get("type") == "text" else "[unsupported message type]"
                        handle_incoming(phone, text or "", msg.get("id"))
        except (ValueError, AttributeError):
            raise HTTPException(400, "Malformed payload")
        return {"ok": True}

    # ---------- doctor inbox API ----------
    @app.get("/inbox", response_class=HTMLResponse)
    def inbox_page():
        return (root / "frontend" / "inbox.html").read_text(encoding="utf-8")

    # ---------- file finder (no AI): list + view the PDFs matching a registration number ----------
    @app.get("/files", response_class=HTMLResponse)
    def files_page():
        return (root / "frontend" / "files.html").read_text(encoding="utf-8")

    @app.get("/api/source/files")
    def source_files(registration: str, admin=Depends(require_admin)):
        if not REG_RE.fullmatch(registration.strip()):
            raise HTTPException(422, "Registration number must be 3-30 letters, digits, - or _")
        try:
            found = source.find(registration.strip())
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"Could not search the {source.kind} source: {exc}")
        return {"source": source.kind, "files": [
            {"id": f.id, "name": f.name, "date": visit_date(f.name) or None, "modified": f.modified} for f in found]}

    @app.get("/api/source/files/{file_id}/pdf")
    def source_pdf(file_id: str, registration: str, download: bool = False, admin=Depends(require_admin)):
        reg = registration.strip()
        if not REG_RE.fullmatch(reg):
            raise HTTPException(422, "Invalid registration number")
        match = next((f for f in source.find(reg) if f.id == file_id), None)  # only files that match this number
        if not match:
            raise HTTPException(404, "File not found for this registration number")
        try:
            data = source.read(match)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"Could not read the file: {exc}")
        if not data.startswith(b"%PDF-"):
            raise HTTPException(415, "File is not a valid PDF")
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", match.name)
        return Response(data, media_type="application/pdf", headers={
            "Content-Disposition": f'{"attachment" if download else "inline"}; filename="{safe}"',
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @app.get("/api/inbox/status")
    def inbox_status(admin=Depends(require_admin)):
        return {"whatsapp": messenger.kind, "source": source.kind, "ai_enabled": ai_enabled}

    @app.get("/api/inbox/conversations")
    def conversations(admin=Depends(require_admin)):
        with connection() as conn:
            rows = conn.execute("""SELECT c.*, (SELECT body FROM messages m WHERE m.conversation_id=c.id
                                   ORDER BY m.id DESC LIMIT 1) AS last_body
                                   FROM conversations c ORDER BY c.updated_at DESC LIMIT 200""").fetchall()
        return {"conversations": [{"id": r["id"], "phone": r["phone"], "state": r["state"],
                                   "registration": r["registration"], "unread": r["unread"],
                                   "last": r["last_body"], "updated_at": r["updated_at"]} for r in rows]}

    @app.get("/api/inbox/conversations/{conv_id}")
    def conversation(conv_id: int, admin=Depends(require_admin)):
        with connection() as conn:
            conv = conn.execute("SELECT * FROM conversations WHERE id=?", (conv_id,)).fetchone()
            if not conv:
                raise HTTPException(404, "Conversation not found")
            conn.execute("UPDATE conversations SET unread=0 WHERE id=?", (conv_id,))
            msgs = conn.execute("SELECT direction,sender,body,status,created_at FROM messages "
                                "WHERE conversation_id=? ORDER BY id", (conv_id,)).fetchall()
        return {"id": conv["id"], "phone": conv["phone"], "state": conv["state"], "registration": conv["registration"],
                "messages": [dict(m) for m in msgs],
                "history": latest_summary(conv["registration"]) if conv["registration"] else None}

    @app.post("/api/inbox/conversations/{conv_id}/reply")
    def reply(conv_id: int, payload: Reply, request: Request, admin=Depends(require_admin)):
        check_origin(request)
        with connection() as conn:
            conv = conn.execute("SELECT * FROM conversations WHERE id=?", (conv_id,)).fetchone()
            if not conv:
                raise HTTPException(404, "Conversation not found")
            try:
                ext = messenger.send(conv["phone"], payload.text)
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(502, f"Message not sent: {exc}")
            log(conn, conv_id, "out", f"doctor:{admin['name']}", payload.text, ext)
            conn.execute("UPDATE conversations SET updated_at=? WHERE id=?", (int(time.time()), conv_id))
        return {"status": "sent"}

    @app.post("/api/inbox/conversations/{conv_id}/refresh-summary", status_code=202)
    def refresh_summary(conv_id: int, request: Request, admin=Depends(require_admin)):
        check_origin(request)
        with connection() as conn:
            conv = conn.execute("SELECT registration FROM conversations WHERE id=?", (conv_id,)).fetchone()
            if not conv or not conv["registration"]:
                raise HTTPException(404, "No registration linked to this conversation yet")
            # a failed/old run must not block a fresh attempt
            conn.execute("DELETE FROM case_summaries WHERE registration=? AND status IN ('failed','processing')",
                         (conv["registration"],))
        executor.submit(make_summary, conv["registration"])
        return {"status": "started"}

    @app.post("/api/inbox/conversations/{conv_id}/close")
    def close_conversation(conv_id: int, request: Request, admin=Depends(require_admin)):
        check_origin(request)
        with connection() as conn:
            conn.execute("UPDATE conversations SET state='new',registration=NULL WHERE id=?", (conv_id,))
        return {"status": "closed"}

    @app.post("/api/inbox/simulate")
    def simulate(payload: Simulated, request: Request, admin=Depends(require_admin)):
        check_origin(request)
        if messenger.kind != "simulated":
            raise HTTPException(403, "Simulator is disabled when real WhatsApp is configured")
        phone = re.sub(r"\D", "", payload.phone)
        if not 8 <= len(phone) <= 15:
            raise HTTPException(422, "Enter a phone number with 8-15 digits")
        handle_incoming(phone, payload.text)
        return {"status": "ok"}
