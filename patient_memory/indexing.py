"""Identify patient registration numbers inside PDFs, without trusting filenames."""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import fitz


REG_LABEL = re.compile(
    r"\b(?:reg(?:istration)?\.?\s*(?:no\.?|number|#)?|patient\s*(?:id|no\.?))\s*[:.\-#]*\s*([0-9][0-9\s-]{2,14}[0-9])\b",
    re.IGNORECASE,
)
SCAN_DATE = re.compile(r"^Scan(\d{4}-\d{2}-\d{2})_.*\.pdf$", re.IGNORECASE)


@dataclass
class IdentityResult:
    registrations: dict[str, list[int]]
    page_count: int
    status: str
    scan_date: str | None
    unreadable_pages: list[int]


def registration_candidates(text: str) -> set[str]:
    # OCR often introduces whitespace within a printed registration number.
    cleaned = text.replace("\u00a0", " ")
    matches = set()
    for match in REG_LABEL.finditer(cleaned):
        number = re.sub(r"\D", "", match.group(1))
        if 4 <= len(number) <= 12:
            matches.add(number)
    return matches


def _ocr(page: fitz.Page) -> str:
    pix = page.get_pixmap(matrix=fitz.Matrix(2.5, 2.5), colorspace=fitz.csGRAY, alpha=False)
    result = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "11"],
        input=pix.tobytes("png"), capture_output=True, timeout=45, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("OCR engine unavailable or unable to process page")
    return result.stdout.decode("utf-8", errors="replace")


def inspect_pdf(path: Path, max_pages: int = 300) -> IdentityResult:
    matches: dict[str, list[int]] = {}
    unreadable: list[int] = []
    with fitz.open(path) as doc:
        if not 1 <= doc.page_count <= max_pages:
            raise ValueError("PDF page count outside allowed limits")
        for page_index, page in enumerate(doc):
            page_number = page_index + 1
            text = page.get_text("text", sort=True)
            candidates = registration_candidates(text)
            if not candidates:
                try:
                    candidates = registration_candidates(_ocr(page))
                except (RuntimeError, subprocess.TimeoutExpired, FileNotFoundError):
                    unreadable.append(page_number)
            for number in candidates:
                matches.setdefault(number, []).append(page_number)
        scan_match = SCAN_DATE.fullmatch(path.name)
        if len(matches) > 1:
            status = "conflict"
        elif unreadable or not matches:
            status = "needs_review"
        else:
            # OCR is only a candidate identity; verification remains separate.
            status = "candidate"
        return IdentityResult(matches, doc.page_count, status,
                              scan_match.group(1) if scan_match else None, unreadable)
