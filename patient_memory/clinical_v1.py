"""The clinician's v1 prompt and its patient-bound JSON contract."""
from __future__ import annotations

from copy import deepcopy

from .clinical_v2 import ClinicalResponseError


CLINICAL_V1_PROMPT = """Act as a clinical documentation assistant for a practicing doctor.

Read the entire attached patient PDF and create a concise, clinically meaningful longitudinal patient history that helps the doctor understand the patient's condition, previous management, disease progression and latest documented clinical status within 30 seconds.

Intelligently identify and organize:
- Patient identity and documented diagnoses.
- Date-wise clinical encounters, symptoms, findings and management.
- Relevant investigations, imaging, endoscopy and pathology findings.
- Medication history, treatment changes and documented response.
- Clinically important trends, abnormalities and unresolved concerns.
- Latest documented status and follow-up plan.

Adapt the summary to the patient's disease profile and available records. Prioritize clinically important information, avoid repetition and omit irrelevant details.

Preserve exact dates, values, units, medication details and source page references. Distinguish historical prescriptions from confirmed current medications. Flag conflicting identities, missing information and uncertain findings. Never invent information or recommend undocumented treatment.

Return only valid JSON with the following core structure:

{
  "schema_version": "1.0",
  "patient": {},
  "clinical_snapshot": "",
  "diagnoses": [],
  "latest_status": {},
  "clinical_timeline": [],
  "clinical_sections": [],
  "doctor_attention": [],
  "follow_up": [],
  "uncertainties": [],
  "extraction_status": ""
}

Keep the top-level structure consistent, but dynamically populate clinical sections according to the available information. Use structured objects and arrays rather than lengthy text. Use null or empty arrays for unavailable information.

Include source PDF page references for clinically significant findings. Clearly distinguish documented facts from AI interpretation.

Return JSON only, without Markdown or additional commentary.
"""


def build_v1_prompt(registration: str, page_count: int, file_names: list[str] | None = None) -> str:
    files = ", ".join(file_names or [])
    return (f"Verified application metadata:\nExpected registration number: {registration}\n"
            f"Supplied PDF page count: {page_count}\nSupplied PDF file(s): {files}\n\n"
            + CLINICAL_V1_PROMPT)


_REQUIRED = {
    "patient": dict, "clinical_snapshot": str, "diagnoses": list,
    "latest_status": dict, "clinical_timeline": list, "clinical_sections": list,
    "doctor_attention": list, "follow_up": list, "uncertainties": list,
    "extraction_status": str,
}
_REG_KEYS = ("registration_number", "registration", "registration_id", "hospital_registration_number")


def validate_v1(obj: dict, registration: str, page_count: int,
                allowed_files: list[str] | None = None) -> dict:
    """Validate the flexible v1 sections without inventing clinical content."""
    if obj.get("schema_version") != "1.0":
        raise ClinicalResponseError("Unsupported clinical schema version")
    for key, kind in _REQUIRED.items():
        if not isinstance(obj.get(key), kind):
            raise ClinicalResponseError(f"Clinical JSON field error: {key}")
    result = deepcopy(obj)
    patient = result["patient"]
    printed_reg = next((str(patient[key]).strip() for key in _REG_KEYS if patient.get(key)), None)
    explicit_conflict = patient.get("identity_conflict") is True or patient.get("identity_status") == "conflict"
    conflict = explicit_conflict or bool(printed_reg and printed_reg != registration)
    status = "conflict" if conflict else "unverified"
    result["identity"] = {"registration_number": registration, "status": status,
                          "conflict_details": "Patient identity in the response conflicts with the requested registration" if conflict else None}

    only_file = allowed_files[0] if allowed_files and len(allowed_files) == 1 else None
    citation_count = 0

    def walk(value, in_source=False):
        nonlocal citation_count
        if isinstance(value, list):
            for item in value:
                walk(item, in_source)
        elif isinstance(value, dict):
            if "source_page" not in value:
                for alias in ("pdf_page", "page_number"):
                    if alias in value:
                        value["source_page"] = value[alias]
                        break
                if "source_page" not in value and "page" in value and in_source:
                    value["source_page"] = value["page"]
            if "source_page" in value and "source_file" not in value:
                value["source_file"] = value.get("filename") or value.get("file") or only_file
            if "source_page" in value and "source_excerpt" not in value and "excerpt" in value:
                value["source_excerpt"] = value["excerpt"]
            if "source_page" in value:
                page = value["source_page"]
                if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= page_count:
                    raise ClinicalResponseError("Clinical JSON source_page is outside the uploaded PDF")
                source_file = value.get("source_file") or only_file
                if allowed_files and source_file not in allowed_files:
                    raise ClinicalResponseError("Clinical JSON cites a document outside the selected source")
                if source_file:
                    value["source_file"] = source_file
                citation_count += 1
            for key, item in value.items():
                walk(item, key == "source")

    walk(result)
    if not citation_count and not conflict:
        raise ClinicalResponseError("Clinical JSON contains no source_page references")
    return result
