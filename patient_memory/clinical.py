"""Clinical JSON contract and cautious validation before human review."""
from __future__ import annotations

import json
import re
from datetime import date

from pydantic import BaseModel, Field, field_validator


class Evidence(BaseModel):
    statement: str = Field(min_length=3, max_length=2000)
    source_page: int = Field(ge=1)
    source_excerpt: str = Field(min_length=1, max_length=1000)
    uncertain: bool = False


class Encounter(BaseModel):
    visit_date: str | None = None
    date_uncertain: bool = False
    reports: list[Evidence] = Field(default_factory=list)
    clinical_findings: list[Evidence] = Field(default_factory=list)
    prescriptions: list[Evidence] = Field(default_factory=list)
    follow_up: list[Evidence] = Field(default_factory=list)

    @field_validator("visit_date")
    @classmethod
    def valid_date(cls, value):
        if value is not None:
            date.fromisoformat(value)
        return value


class ClinicalSummary(BaseModel):
    registration_number: str
    encounters: list[Encounter] = Field(min_length=1)
    alerts: list[Evidence] = Field(default_factory=list)
    unresolved_questions: list[str] = Field(default_factory=list)


def parse_clinical_json(raw: str, registration: str, page_count: int) -> dict:
    """Validate structure, patient identity and cited source-page bounds.

    This does not prove statements are clinically correct. Always require doctor review.
    """
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw, count=1, flags=re.I)
        raw = re.sub(r"\s*```$", "", raw, count=1)
    obj = json.loads(raw)
    summary = ClinicalSummary.model_validate(obj)
    if summary.registration_number != registration:
        raise ValueError("GPT registration number does not match requested patient")
    citations = []
    for encounter in summary.encounters:
        for category in (encounter.reports, encounter.clinical_findings, encounter.prescriptions, encounter.follow_up):
            citations.extend(category)
    citations.extend(summary.alerts)
    if not citations:
        raise ValueError("Summary contains no source-backed clinical statements")
    if any(e.source_page > page_count for e in citations):
        raise ValueError("GPT cited a page beyond the uploaded PDF")
    result = summary.model_dump()
    result["encounters"].sort(key=lambda item: (item["visit_date"] is None, item["visit_date"] or ""))
    return result


def build_prompt(registration: str, page_count: int) -> str:
    return f"""You are extracting an evidence-linked history from ONE patient PDF for clinician review.
Patient registration number: {registration}. Source PDF pages: {page_count}.

Return ONLY one JSON object matching this schema:
{{"registration_number":"{registration}","encounters":[{{"visit_date":"YYYY-MM-DD or null","date_uncertain":false,"reports":[{{"statement":"...","source_page":1,"source_excerpt":"exact short phrase","uncertain":false}}],"clinical_findings":[],"prescriptions":[],"follow_up":[]}}],"alerts":[],"unresolved_questions":[]}}

Instructions:
- Read the entire PDF and group encounters by clinical/visit date, not scan or upload date.
- Link CBC/pathology/imaging results and prescribed medicines to the most supported visit; use null date if unverified.
- Record investigations, findings, treatment, and follow-up separately, each with a real PDF page number and short source excerpt.
- Never invent medicines, doses, laboratory values, diagnoses, dates, or causal relationships.
- Mark illegible prescriptions, missing dates, and contradictions as uncertain and list questions for the doctor.
- Distinguish documented historical prescriptions from current medications.
- No new diagnosis, treatment recommendation, or patient advice.
- If there is insufficient source evidence, state that clearly; do not fill missing fields.
- Output valid JSON only, no Markdown or explanatory text.
"""
