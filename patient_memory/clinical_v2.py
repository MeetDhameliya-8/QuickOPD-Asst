"""Versioned, evidence-linked clinical extraction contract and legacy normalization."""
from __future__ import annotations

import json
import re
from copy import deepcopy
from datetime import date as Date
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, model_validator


class SourceRef(BaseModel):
    source_file: str = Field(min_length=1)
    source_page: int = Field(ge=1)
    source_excerpt: str = Field(min_length=1, max_length=1000)


class Finding(BaseModel):
    text: str = Field(min_length=2)
    source: SourceRef
    date: Date | None = None


class Identity(BaseModel):
    registration_number: str
    name: str | None = None
    age: str | None = None
    sex: str | None = None
    status: Literal["matched_in_document", "unverified", "conflict"] = "unverified"
    conflict_details: str | None = None
    source: SourceRef | None = None

    @model_validator(mode="after")
    def status_has_evidence(self):
        if self.status == "matched_in_document" and self.source is None:
            raise ValueError("Matched identity requires a source reference")
        if self.status == "conflict" and not self.conflict_details:
            raise ValueError("Identity conflict requires an explanation")
        return self


class RecordPeriod(BaseModel):
    start: Date | None = None
    end: Date | None = None

    @model_validator(mode="after")
    def chronological(self):
        if self.start and self.end and self.start > self.end:
            raise ValueError("Record period ends before it starts")
        return self


class ClinicalEvent(BaseModel):
    event_date: Date | None = None
    date_uncertain: bool = False
    event_type: str = "Other documented event"
    title: str | None = None
    presentation: list[Finding] = Field(default_factory=list)
    symptoms: list[Finding] = Field(default_factory=list)
    examination: list[Finding] = Field(default_factory=list)
    assessment: list[Finding] = Field(default_factory=list)
    investigations: list[Finding] = Field(default_factory=list)
    treatment: list[Finding] = Field(default_factory=list)
    changes: list[Finding] = Field(default_factory=list)
    follow_up: list[Finding] = Field(default_factory=list)


class Parameter(BaseModel):
    name: str = Field(min_length=1)
    value: str = Field(min_length=1)
    unit: str | None = None
    measured_at: Date | None = None
    source: SourceRef


class Investigation(Parameter):
    category: str = "Other investigations"
    reference_range: str | None = None
    interpretation: str | None = None
    # The chart derives its number from value; GPT cannot invent a chart coordinate.


class Imaging(BaseModel):
    modality: str
    date: Date | None = None
    findings: list[Finding] = Field(default_factory=list)
    impression: Finding | None = None
    source: SourceRef


class SpecialtyFinding(BaseModel):
    category: Literal["endoscopy", "histopathology", "procedure", "other"]
    date: Date | None = None
    title: str
    anatomical_location: str | None = None
    findings: list[Finding] = Field(default_factory=list)
    impression: Finding | None = None
    source: SourceRef


class Medication(BaseModel):
    name: str
    generic_name: str | None = None
    strength: str | None = None
    dose: str | None = None
    frequency: str | None = None
    route: str | None = None
    duration: str | None = None
    prescription_date: Date | None = None
    status: Literal["latest_documented", "historical", "discontinued", "uncertain"] = "uncertain"
    source: SourceRef


class TreatmentChange(BaseModel):
    date: Date | None = None
    change_type: str
    description: str
    source: SourceRef


class Alert(BaseModel):
    kind: Literal["source_reported", "ai_review_point"]
    text: str
    reason: str
    date: Date | None = None
    source: SourceRef


class ReviewNote(BaseModel):
    text: str
    source: SourceRef | None = None


class Completeness(BaseModel):
    status: Literal["complete", "partial", "unknown"] = "unknown"
    pages_reviewed: int | None = Field(default=None, ge=0)
    total_pages: int | None = Field(default=None, ge=1)
    unreadable_pages: list[int] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class ClinicalHistoryV2(BaseModel):
    schema_version: Literal["2.0"]
    identity: Identity
    record_period: RecordPeriod = Field(default_factory=RecordPeriod)
    snapshot: list[Finding] = Field(default_factory=list)
    diagnoses: list[Finding] = Field(default_factory=list)
    problems: list[Finding] = Field(default_factory=list)
    latest_status: Finding | None = None
    key_parameters: list[Parameter] = Field(default_factory=list)
    events: list[ClinicalEvent] = Field(default_factory=list)
    investigations: list[Investigation] = Field(default_factory=list)
    imaging: list[Imaging] = Field(default_factory=list)
    specialty_findings: list[SpecialtyFinding] = Field(default_factory=list)
    medications: list[Medication] = Field(default_factory=list)
    treatment_changes: list[TreatmentChange] = Field(default_factory=list)
    alerts: list[Alert] = Field(default_factory=list)
    follow_up: list[Finding] = Field(default_factory=list)
    uncertainties: list[ReviewNote] = Field(default_factory=list)
    completeness: Completeness = Field(default_factory=Completeness)


class ClinicalResponseError(ValueError):
    """Safe-to-display extraction or schema error without patient text."""


_FIELD_NAMES = {
    'schema_version', 'identity', 'registration_number', 'name', 'age', 'sex', 'status',
    'conflict_details', 'source', 'source_file', 'source_page', 'source_excerpt',
    'record_period', 'start', 'end', 'snapshot', 'diagnoses', 'problems', 'latest_status',
    'key_parameters', 'events', 'event_date', 'date_uncertain', 'event_type', 'title',
    'presentation', 'symptoms', 'examination', 'assessment', 'investigations', 'treatment',
    'changes', 'follow_up', 'text', 'date', 'value', 'unit', 'measured_at', 'category',
    'reference_range', 'interpretation', 'imaging', 'modality', 'findings', 'impression',
    'specialty_findings', 'anatomical_location', 'medications', 'generic_name', 'strength',
    'dose', 'frequency', 'route', 'duration', 'prescription_date', 'treatment_changes',
    'change_type', 'description', 'alerts', 'kind', 'reason', 'uncertainties',
    'completeness', 'pages_reviewed', 'total_pages', 'unreadable_pages', 'notes',
}


def _validation_message(exc: ValidationError) -> str:
    problems = []
    for error in exc.errors()[:3]:
        parts = [str(part) if isinstance(part, int) else part if part in _FIELD_NAMES else 'field'
                 for part in error['loc']]
        code = re.sub(r'[^a-z0-9_]', '', error['type'])[:32]
        problems.append(f"{'.'.join(parts)} ({code})")
    count = len(exc.errors())
    return 'Clinical JSON field error: ' + ', '.join(problems) + (f' +{count - 3} more' if count > 3 else '')


_ARRAY_FIELDS = {
    'snapshot', 'diagnoses', 'problems', 'key_parameters', 'events', 'investigations',
    'imaging', 'specialty_findings', 'medications', 'treatment_changes', 'alerts',
    'follow_up', 'uncertainties', 'presentation', 'symptoms', 'examination',
    'assessment', 'treatment', 'changes', 'findings', 'unreadable_pages', 'notes',
}
_DATE_FIELDS = {'date', 'event_date', 'measured_at', 'prescription_date', 'start', 'end'}


def _normalize_candidate(obj: dict, page_count: int, allowed_files: list[str] | None) -> dict:
    """Repair only unambiguous output-shape variations; do not invent clinical facts."""
    result = deepcopy(obj)
    if result.get('schema_version') in (2, '2', 'v2') or (
            'schema_version' not in result and isinstance(result.get('identity'), dict) and
            any(key in result for key in ('events', 'investigations', 'medications', 'snapshot', 'diagnoses'))):
        result['schema_version'] = '2.0'
    identity = result.get('identity')
    if isinstance(identity, dict):
        if isinstance(identity.get('age'), (int, float)) and not isinstance(identity['age'], bool):
            identity['age'] = str(identity['age'])
        if identity.get('status') == 'matched' and identity.get('source'):
            identity['status'] = 'matched_in_document'
        elif identity.get('status') in (None, 'verified', 'matched') or (
                identity.get('status') == 'matched_in_document' and not identity.get('source')):
            identity['status'] = 'unverified'
            if not isinstance(result.get('uncertainties'), list):
                result['uncertainties'] = []
            result['uncertainties'].append({'text': 'Identity source was not cited or status was ambiguous; verify it manually'})
    completeness = result.get('completeness')
    if isinstance(completeness, dict):
        if not isinstance(completeness.get('notes'), list):
            completeness['notes'] = []
        if completeness.get('total_pages') not in (None, page_count):
            completeness['total_pages'] = page_count
            completeness['status'] = 'partial'
            completeness['notes'].append('Reported page count differed from the uploaded PDF')
        if isinstance(completeness.get('pages_reviewed'), int) and completeness['pages_reviewed'] > page_count:
            completeness['pages_reviewed'] = None
            completeness['status'] = 'partial'
            completeness['notes'].append('Reported pages reviewed exceeded the uploaded PDF')

    only_file = allowed_files[0] if allowed_files and len(allowed_files) == 1 else None

    def walk(value):
        if isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            for key, item in list(value.items()):
                if key in _ARRAY_FIELDS and item is None:
                    value[key] = []
                elif key in _DATE_FIELDS and isinstance(item, str) and item.strip().lower() in ('', 'unknown', 'not documented', 'n/a'):
                    value[key] = None
            if ('source' not in value and 'source_page' in value and 'source_excerpt' in value
                    and any(key in value for key in ('text', 'name', 'value', 'modality', 'title', 'description'))):
                value['source'] = {key: value.pop(key) for key in ('source_file', 'source_page', 'source_excerpt') if key in value}
            if 'source_page' in value and 'source_excerpt' in value:
                if not value.get('source_file') and only_file:
                    value['source_file'] = only_file
                if isinstance(value['source_page'], str) and value['source_page'].isdigit():
                    value['source_page'] = int(value['source_page'])
            for item in value.values():
                walk(item)
    walk(result)
    return result


def _references(value):
    if isinstance(value, dict):
        if {"source_file", "source_page", "source_excerpt"} <= value.keys():
            yield value
        for item in value.values():
            yield from _references(item)
    elif isinstance(value, list):
        for item in value:
            yield from _references(item)


def validate_v2(obj: dict, registration: str, page_count: int,
                allowed_files: list[str] | None = None) -> dict:
    try:
        summary = ClinicalHistoryV2.model_validate(obj)
    except ValidationError as exc:
        raise ClinicalResponseError(_validation_message(exc)) from exc
    if summary.identity.registration_number != registration:
        raise ValueError("GPT registration number does not match requested patient")
    result = summary.model_dump(mode="json")
    refs = list(_references(result))
    if not refs and summary.identity.status != "conflict":
        raise ValueError("Clinical history contains no source references")
    allowed = set(allowed_files or [])
    for ref in refs:
        if ref["source_page"] > page_count:
            raise ValueError("GPT cited a page beyond the uploaded PDF")
        if allowed and ref["source_file"] not in allowed:
            raise ValueError("GPT cited a document outside the selected source")
    if summary.completeness.total_pages and summary.completeness.total_pages != page_count:
        raise ValueError("GPT page count does not match the uploaded PDF")
    if any(page > page_count or page < 1 for page in summary.completeness.unreadable_pages):
        raise ValueError("Unusable page reference in completeness report")
    if summary.completeness.pages_reviewed is not None and summary.completeness.pages_reviewed > page_count:
        raise ValueError("Pages reviewed exceeds the uploaded PDF")
    seen = set()
    unique_events = []
    for event in result["events"]:
        key = json.dumps(event, sort_keys=True, ensure_ascii=False)
        if key not in seen:
            seen.add(key)
            unique_events.append(event)
    result["events"] = sorted(unique_events,
                              key=lambda event: (event["event_date"] is None, event["event_date"] or ""))
    return result


def _legacy_ref(item: dict, filename: str | None) -> dict | None:
    page = item.get("source_page")
    excerpt = item.get("source_excerpt")
    if not isinstance(page, int) or not excerpt:
        return None
    return {"source_file": item.get("source_file") or filename or "Unknown source",
            "source_page": page, "source_excerpt": excerpt}


def _stored_refs_valid(obj: dict, filename: str | None, page_count: int | None) -> bool:
    return all((not filename or ref["source_file"] == filename) and
               (not page_count or 1 <= ref["source_page"] <= page_count)
               for ref in _references(obj))


def normalize_stored_summary(obj: dict, registration: str, filename: str | None = None,
                             page_count: int | None = None) -> dict:
    """Read old rows without rewriting or inventing missing clinical fields."""
    if not isinstance(obj, dict) or obj.get("registration_number", registration) != registration:
        return {"schema_version": "invalid", "warning": "Stored history identity does not match this patient"}
    if obj.get("schema_version") == "1.0":
        from .clinical_v1 import validate_v1
        try:
            return validate_v1(obj, registration, page_count or 10**9,
                               [filename] if filename else None)
        except (ClinicalResponseError, ValueError):
            return {"schema_version": "invalid", "warning": "Stored v1 history failed validation; regenerate it"}
    if obj.get("schema_version") == "2.0":
        try:
            return validate_v2(obj, registration, page_count or 10**9,
                               [filename] if filename else None)
        except Exception:
            return {"schema_version": "invalid", "warning": "Stored structured history failed validation; regenerate it"}
    if obj.get("schema_version") == "legacy-json":
        if obj.get("identity", {}).get("registration_number") != registration:
            return {"schema_version": "invalid", "warning": "Stored history identity does not match this patient"}
        if not _stored_refs_valid(obj, filename, page_count):
            return {"schema_version": "invalid", "warning": "Stored history cites an unexpected source"}
        return obj
    if obj.get("format") == "markdown":
        return {"schema_version": "legacy-markdown", "registration_number": registration,
                "legacy_text": str(obj.get("markdown") or ""),
                "warning": "Older text history has no validated field-level evidence. Review the source PDF or regenerate."}
    if not isinstance(obj.get("encounters"), list):
        return {"schema_version": "invalid", "warning": "Stored history could not be normalized; regenerate it"}

    events = []
    for encounter in obj["encounters"]:
        if not isinstance(encounter, dict):
            continue
        event = {"event_date": encounter.get("visit_date"), "date_uncertain": encounter.get("date_uncertain", False),
                 "event_type": "Documented encounter", "title": None}
        for old, new in (("reports", "investigations"), ("clinical_findings", "assessment"),
                         ("prescriptions", "treatment"), ("follow_up", "follow_up")):
            event[new] = [{"text": item["statement"], "source": ref}
                          for item in encounter.get(old, []) if isinstance(item, dict)
                          if (ref := _legacy_ref(item, filename)) and item.get("statement")]
        events.append(event)
    alerts = []
    for item in obj.get("alerts", []):
        if isinstance(item, dict) and item.get("statement") and (ref := _legacy_ref(item, filename)):
            alerts.append({"kind": "ai_review_point", "text": item["statement"],
                           "reason": "Legacy alert requires source review", "source": ref})
    result = {"schema_version": "legacy-json", "identity": {"registration_number": registration,
            "status": "unverified"}, "record_period": {}, "snapshot": [], "diagnoses": [],
            "events": events, "investigations": [], "medications": [], "alerts": alerts,
            "uncertainties": [{"text": text} for text in obj.get("unresolved_questions", []) if isinstance(text, str)],
            "completeness": {"status": "unknown"},
            "warning": "Older structured history contains limited fields. Review the source PDF."}
    if not _stored_refs_valid(result, filename, page_count):
        return {"schema_version": "invalid", "warning": "Stored history cites an unexpected source"}
    return result


def load_stored_summary(raw: str, registration: str, filename: str | None = None,
                        page_count: int | None = None) -> dict:
    """A corrupt historical row becomes a review warning, never a dashboard error."""
    try:
        return normalize_stored_summary(json.loads(raw), registration, filename, page_count)
    except Exception:
        return {"schema_version": "invalid", "warning":
                "Stored clinical history could not be read safely; regenerate it"}


def parse_new_response(raw: str, registration: str, page_count: int,
                       allowed_files: list[str] | None = None) -> dict:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, count=1, flags=re.I)
        text = re.sub(r"\s*```$", "", text, count=1)
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        offset = text.find('{')
        if offset < 0:
            raise ClinicalResponseError('GPT returned prose instead of the required JSON object') from exc
        try:
            obj, _ = json.JSONDecoder().raw_decode(text, offset)
        except json.JSONDecodeError:
            raise ClinicalResponseError('GPT returned incomplete or invalid JSON; retry generation') from exc
    if not isinstance(obj, dict):
        raise ClinicalResponseError("Clinical response must be a JSON object")
    obj = _normalize_candidate(obj, page_count, allowed_files)
    if obj.get("schema_version") == "1.0":
        from .clinical_v1 import validate_v1
        return validate_v1(obj, registration, page_count, allowed_files)
    if obj.get("schema_version") == "2.0":
        return validate_v2(obj, registration, page_count, allowed_files)
    if "encounters" in obj:
        from .clinical import parse_clinical_json
        legacy = parse_clinical_json(text, registration, page_count)
        result = normalize_stored_summary(legacy, registration,
                                          allowed_files[0] if allowed_files and len(allowed_files) == 1 else None,
                                          page_count)
        if result["schema_version"] == "invalid":
            raise ValueError(result["warning"])
        if allowed_files:
            for ref in _references(result):
                if ref["source_file"] not in allowed_files:
                    raise ValueError("GPT cited a document outside the selected source")
        return result
    raise ValueError("Unsupported clinical schema version")


CLINICAL_V2_PROMPT = """# QuickOPD — evidence-linked clinical extraction v2.0
Return ONLY one valid JSON object. No Markdown, HTML, code fence, chart instructions or prose outside JSON.
Read every supplied PDF page. Use physical PDF page numbers (starting at 1) and exact supplied filenames.
Create a longitudinal history a practicing doctor can review within 30 seconds. Adapt the populated sections to the documented disease profile. Prioritize diagnoses, dated encounters, investigations, medication and treatment changes, clinical trends, latest documented status, unresolved concerns and follow-up.
Keep text fields concise, avoid repeating the same fact across sections, and return a complete compact JSON object. If extraction is incomplete, mark completeness as partial and list the limitation; never leave the JSON unfinished.
Extract only documented facts. Never invent a diagnosis, date, numerical value, unit, medication, dose or causal relationship.
Do not treat a historical prescription as confirmed current use. Do not merge conflicting patient identities.
The application will decide layout. You must supply data, not visual presentation instructions.

Required top-level fields (use [] or null when the record provides no evidence):
{
 "schema_version":"2.0",
 "identity":{"registration_number":"EXPECTED_REGISTRATION","name":null,"age":null,"sex":null,"status":"unverified","conflict_details":null,"source":null},
 "record_period":{"start":null,"end":null},
 "snapshot":[],"diagnoses":[],"problems":[],"latest_status":null,"key_parameters":[],
 "events":[],"investigations":[],"imaging":[],"specialty_findings":[],"medications":[],
 "treatment_changes":[],"alerts":[],"follow_up":[],"uncertainties":[],
 "completeness":{"status":"unknown","pages_reviewed":null,"total_pages":null,"unreadable_pages":[],"notes":[]}
}

Each clinical Finding has {"text":"documented statement","date":null,"source":{"source_file":"exact.pdf","source_page":1,"source_excerpt":"short exact excerpt"}}. Use YYYY-MM-DD for a known date, otherwise null.
Use that Finding shape for snapshot, diagnoses, problems, latest_status, event facts and follow_up. Every clinical fact needs a source.
Each event has event_date, date_uncertain, event_type, title, and arrays presentation, symptoms, examination, assessment, investigations, treatment, changes, follow_up. Keep standalone reports separate from consultations. Event types may include OPD consultation, follow-up, laboratory, radiology, endoscopy, histopathology, admission, discharge, procedure or external consultation.
Each key_parameter has name, value, unit, measured_at and source. Each investigation adds category, reference_range and interpretation. Preserve value exactly as documented; do not calculate abnormality from an undocumented range.
Each imaging item has modality, date, findings (Finding array), impression (Finding or null), source.
Each specialty_finding has category (endoscopy, histopathology, procedure, other), date, title, anatomical_location, findings, impression, source. Never infer histology from endoscopy.
Each medication has name, generic_name, strength, dose, frequency, route, duration, prescription_date, status (latest_documented, historical, discontinued, uncertain), source. Latest documented means latest prescription in the file, not verified current use.
Each treatment_change has date, change_type, description, source.
Each alert has kind (source_reported or ai_review_point), text, reason, date, source. AI review points are for clinician attention only, never treatment advice.
Each uncertainty has text and optional source. Mark unreadable or incomplete pages in completeness.
Preserve exact numerical values, units, dates and page excerpts. Deduplicate identical events. Use null for unknown dates. Keep the snapshot concise enough for a 30-second review.
If the document identity conflicts with the expected registration, set identity.status to conflict, explain in conflict_details and do not consolidate unrelated records.
Identity status must be matched_in_document, unverified or conflict. Use matched_in_document only when identity.source cites the printed registration in the PDF. Completeness status must be complete, partial or unknown.
"""


def build_v2_prompt(registration: str, page_count: int, file_names: list[str] | None = None) -> str:
    files = ", ".join(file_names or [])
    return (f"Verified application metadata:\nExpected registration number: {registration}\n"
            f"Supplied PDF page count: {page_count}\nSupplied PDF file(s): {files}\n\n"
            + CLINICAL_V2_PROMPT)
