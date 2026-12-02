"""Where patient PDFs come from. Files are read straight into memory, never saved to disk."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

MAX_FILE_MB = 100
MAX_FILE_BYTES = MAX_FILE_MB * 1024 * 1024
MAX_FILES = 15


@dataclass(frozen=True)
class SourceFile:
    id: str
    name: str
    modified: str


def filename_matches(name: str, registration: str) -> bool:
    """`REG_240700_2026-11-23_Name.pdf` (or `240700_...pdf`) matches 240700; `REG_2407001_...` does not."""
    if not name.lower().endswith(".pdf"):
        return False
    stem = name[:-4]
    return re.match(rf"(?:REG_)?{re.escape(registration)}(?![0-9A-Za-z])", stem, flags=re.I) is not None


class LocalSource:
    kind = "local"

    def __init__(self, directory: Path):
        self.directory = directory

    def find(self, registration: str) -> list[SourceFile]:
        files = []
        for path in sorted(self.directory.glob("*.pdf")):
            if path.is_file() and not path.is_symlink() and filename_matches(path.name, registration):
                files.append(SourceFile(path.name, path.name, str(int(path.stat().st_mtime))))
        return sorted(files, key=lambda f: (visit_date(f.name), f.name))[:MAX_FILES]

    def read(self, file: SourceFile) -> bytes:
        data = (self.directory / file.id).read_bytes()
        if len(data) > MAX_FILE_BYTES:
            raise ValueError(f"{file.name} is larger than {MAX_FILE_MB} MB")
        return data


class DriveSource:
    """Google Drive folder, read-only, via a service account the folder is shared with."""
    kind = "drive"
    API = "https://www.googleapis.com/drive/v3/files"

    def __init__(self, folder_id: str, credentials_file: str):
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account
        creds = service_account.Credentials.from_service_account_file(
            credentials_file, scopes=["https://www.googleapis.com/auth/drive.readonly"])
        self.folder_id = folder_id
        self.session = AuthorizedSession(creds)

    def find(self, registration: str) -> list[SourceFile]:
        query = (f"'{self.folder_id}' in parents and trashed=false and mimeType='application/pdf' "
                 f"and name contains '{registration}'")
        files, token = [], None
        while True:
            params = {"q": query, "fields": "nextPageToken,files(id,name,modifiedTime)", "pageSize": 100,
                      "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
            if token:
                params["pageToken"] = token
            response = self.session.get(self.API, params=params, timeout=30)
            response.raise_for_status()
            body = response.json()
            files += [SourceFile(f["id"], f["name"], f.get("modifiedTime", "")) for f in body.get("files", [])
                      if filename_matches(f["name"], registration)]
            token = body.get("nextPageToken")
            if not token:
                break
        return sorted(files, key=lambda f: (visit_date(f.name), f.name))[:MAX_FILES]

    def read(self, file: SourceFile) -> bytes:
        response = self.session.get(f"{self.API}/{file.id}", params={"alt": "media", "supportsAllDrives": "true"},
                                    timeout=120)
        response.raise_for_status()
        if len(response.content) > MAX_FILE_BYTES:
            raise ValueError(f"{file.name} is larger than {MAX_FILE_MB} MB")
        return response.content


def visit_date(name: str) -> str:
    """The YYYY-MM-DD in `REG_<no>_<date>_<name>.pdf`, or '' so undated files sort first."""
    found = re.search(r"_(\d{4}-\d{2}-\d{2})(?:_|\.pdf$)", name, flags=re.I)
    return found.group(1) if found else ""
