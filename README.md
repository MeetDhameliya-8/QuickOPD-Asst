# Patient Memory Admin — Local MVP

A local-only FastAPI + SQLite application with the original four working modules:

1. Administrator signup, login, logout, and expiring HTTP-only session cookies.
2. Patient registry keyed by hospital registration number.
3. Exact filename retrieval from a local PDF directory (`213862.pdf`).
4. Authenticated in-dashboard PDF preview and new-tab viewing.

An additional **clinical history module** now provides:

5. A controlled GPT summarization job for the registered PDF, using an existing Chrome session through Playwright/CDP (no OpenAI API key).
6. Structured, date-wise encounters with reports, clinical findings, past prescriptions, follow-up, alerts, uncertainties, PDF page references and excerpts.
7. SQLite job state, checksums, validation, status polling, stale-document detection, and explicit clinician approval.

The **OCR identity indexing layer** additionally:

8. Scans every local PDF and looks for the registration number *inside* its pages, never treating scanner filename suffixes as patient numbers.
9. Handles both selectable PDF text and image-only PDFs using Tesseract OCR, recording page-level registration candidates.
10. Indexes scan filenames, dates, content hashes, page counts and registration candidates in SQLite.
11. Detects conflicting patient numbers, missing identities and identical file content; staff verify a clean candidate by opening the original PDF.

**Not yet connected:** Google Drive OAuth and WhatsApp. The GS007-inspired browser automation adapter is implemented but **not verified against a live ChatGPT session**; current ChatGPT UI selectors may need adjustment. Do not use identifiable patient PDFs until the hospital has approved that external processing, the ChatGPT workspace/data policies, and the local system's security controls.

## Windows quick start

Install Python 3.11+ and open PowerShell in this folder.

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Open `.env` and replace `ADMIN_SETUP_KEY` with your own long random value (at least 20 characters). Keep the `.env` private. Do not reuse a password. `PDF_DIRECTORY` defaults to `patient_pdfs` and `DATABASE_PATH` defaults to `data/patient_memory.db`.

```powershell
python -m uvicorn patient_memory.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000**. Select **Sign up**, enter the setup key once to create your administrator account, then sign in.

Place a **non-sensitive test PDF** in `patient_pdfs`, named either `213862.pdf` or `REG_213862_2026-01-05_Test.pdf`. Search for `213862`, select the matching file, and click **View PDF**. Viewing and selected-file history do not require a patient registry entry.

## Optional GPT clinical history processing

This is an experimental browser-automation integration. It is OFF by default. Only enable it with synthetic/test PDFs until the institution explicitly authorizes the handling of identifiable clinical data.

1. Install dependencies with `pip install -r requirements.txt`.
2. To use the Chrome profile you already signed in with, enable remote debugging at `chrome://inspect/#remote-debugging` and set `CHROME_CDP_ENDPOINT=auto` in `.env`. QuickOPD reads Chrome's current local debugging port when each job starts. Chrome may ask you to allow the connection.

   Alternatively, start a **separate** Chrome user-data directory dedicated to this workflow and set `CHROME_CDP_ENDPOINT=http://127.0.0.1:9222`. For example, close any other browser instance using the dedicated directory, then run this from PowerShell (adjust the Chrome executable location as needed):

   ```powershell
   & "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-address=127.0.0.1 --remote-debugging-port=9222 --user-data-dir="D:\patient-memory-chrome" https://chatgpt.com
   ```

3. Sign in to ChatGPT *manually* in the selected Chrome profile. Do not enter passwords into the Python app. If Chrome asks whether to allow remote debugging when a job starts, approve it in Chrome; the connection waits up to four minutes.
4. Confirm the ChatGPT workspace/account is approved to process the files and edit `.env` to set `GPT_PROCESSING_ENABLED=true`.
5. Restart FastAPI and open the dashboard. Search for a registration number and select the local PDF to process. `REG_...` filenames are supported; a patient registry entry is not required.
6. Tick the explicit external-processing authorization checkbox, then click **Generate history with GPT**.
7. Wait for status **Needs review**. Examine the PDF page citations, dates, medication entries and uncertainties. Only then select **Mark clinically reviewed and approve**.

The app uses one background Playwright worker and a new tab in the Chrome context. It attaches the selected PDF, waits for the filename to appear in the composer, fills the clinical JSON prompt, waits for the Send button, clicks Send, confirms the message appeared, and waits until the assistant has stopped generating and its reply is stable. It then validates the JSON and page citations. This browser flow follows GS007's upload-and-message pattern, while using QuickOPD's own clinical prompt and review rules. ChatGPT's web UI can change, so selectors may require maintenance. Failures stay in the job record; they do not silently become approved summaries.

The summary is stored as JSON inside the local SQLite database, which is **not encrypted**. This is suitable only for synthetic data during development. Production clinical records require encryption, access logs, retention rules, backup procedures, and institutional approval.

## OCR indexing of Brother scanner PDFs

The scanner creates filenames such as `Scan2026-08-20_112810.pdf`. The numeric filename suffix **is not the registration number**. The indexer searches for printed labels such as `Reg.No.: 92427` on each page.

1. Install [Tesseract OCR for Windows](https://github.com/UB-Mannheim/tesseract/wiki) with English language support, and ensure `tesseract.exe` is on PATH.
2. Put a few **synthetic test PDFs** into `patient_pdfs`. Keep their original scanner-style filenames.
3. Run the app, sign in and select **Index local PDF folder**.
4. Search in **Scanned PDF identity index** using the *actual registration number* from inside the PDF.
5. Open each candidate PDF, verify the printed registration number, then click **Verify registration**.
6. Documents showing several registration numbers or unreadable pages remain in the review queue; do not approve mixed-patient files as one record.

Re-running the indexer skips unchanged files by checksum. Replacing a PDF invalidates the earlier verification until review. Duplicate file bytes are marked as duplicates. This initial implementation indexes **local PDFs only**; Drive sync is deferred until OAuth access is configured.

**Current limitation:** the scanned-PDF identity index and selected-file clinical history are separate. The history workflow uses the file selected by its name in the local source; it does not yet use the index's verified identity or support Drive PDFs. Staff must confirm the PDF belongs to the intended patient before authorizing external processing.

## Important rules

- The dashboard file search accepts an exact `213862.pdf` or a `REG_213862_...pdf` filename. It does not match `REG_2138621_...pdf` when searching for `213862`.
- The registry only indexes explicitly registered patients; it never lists arbitrary files from the folder.
- Files must be real PDFs (beginning with `%PDF-`). Symlinked files are rejected.
- The admin setup key permits new account creation. **Remove or rotate it after creating authorized accounts**; signup is disabled when the key is absent or shorter than 20 characters.
- Sessions last eight hours; a fresh login invalidates the previous session for that admin.
- Run on loopback (`127.0.0.1`) only. Configure HTTPS, an authorization policy, CSRF defense suitable for your deployment, audit logging, rate limits, and backup/encryption before hospital use.
- GPT can extract a draft history after explicit authorization; the app itself does not independently verify clinical correctness.
- The system never autonomously sends clinical advice or labels GPT output as verified. A clinician must approve it.

## Run tests

```powershell
python -m unittest discover -s tests -v
```

## Later Google Drive integration

The folder ID is `1YcCp1Kj_QQPtIO_an7pdcopzmRLxt9Xc`, with filenames `REGISTRATION.pdf`. Google OAuth is on hold. Replace the PDF lookup adapter only after the Google OAuth backend and admin authorization are ready; never expose Google refresh tokens in frontend code.
