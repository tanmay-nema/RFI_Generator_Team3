"""Business logic: turn one validated Team 2 case into the structured JSON result."""
from __future__ import annotations

from typing import Any

from services.input_validator import validate_case

DEFAULT_REASON = "Reason not provided by package verification output."
RFI_SUBJECT = "Additional Documentation Required"
NO_MATCH_REVIEW_NOTE = (
    "Package matching was unsuccessful. Manual review is required before proceeding."
)

STATUS_COMPLETE = "COMPLETE"
STATUS_RFI_REQUIRED = "RFI_REQUIRED"
STATUS_PACKAGE_NOT_MATCHED = "PACKAGE_NOT_MATCHED"

_METADATA_FIELDS = (
    "case_id",
    "case_number",
    "medication_number",
    "diagnosis",
    "procedure",
    "hospital_name",
)


class CaseValidationError(ValueError):
    """Raised when a case fails validation; ``errors`` lists every problem."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def _metadata(case: dict) -> dict[str, Any]:
    return {field: case.get(field) for field in _METADATA_FIELDS}


def build_missing_documents(requirements: list[dict]) -> list[dict]:
    """Return only MISSING requirements, preserving id, name, reason, source_reference."""
    missing = []
    for requirement in requirements:
        if requirement.get("status") != "MISSING":
            continue
        reason = requirement.get("reason")
        document = {
            "requirement_id": requirement["requirement_id"],
            "document_name": requirement["document_name"],
            "reason": reason if isinstance(reason, str) and reason.strip() else DEFAULT_REASON,
        }
        if requirement.get("source_reference") is not None:
            document["source_reference"] = requirement["source_reference"]
        missing.append(document)
    return missing


def build_case_result(case: Any) -> dict[str, Any]:
    """Validate ``case`` and build its JSON result (scenarios A, B and C).

    Raises CaseValidationError if the case is invalid.
    """
    errors = validate_case(case)
    if errors:
        raise CaseValidationError(errors)

    result = _metadata(case)
    package_match = case["package_match"]

    if package_match["status"] == "NO_MATCH":  # Scenario C: takes precedence
        result.update(
            selected_package_code=None,
            overall_status=STATUS_PACKAGE_NOT_MATCHED,
            missing_documents=[],
            recommended_not_mandatory=[],
            rfi=None,
            review_note=NO_MATCH_REVIEW_NOTE,
        )
        return result

    completeness = case["completeness"]
    missing = build_missing_documents(completeness["requirements"])
    recommended = list(completeness.get("recommended_not_mandatory", []))
    result["selected_package_code"] = package_match["selected_package_code"]
    result["missing_documents"] = missing
    result["recommended_not_mandatory"] = recommended

    if completeness["status"] == "COMPLETE":  # Scenario A
        result["overall_status"] = STATUS_COMPLETE
        result["rfi"] = None
    else:  # Scenario B
        result["overall_status"] = STATUS_RFI_REQUIRED
        result["rfi"] = {
            "status": "DRAFT",
            "subject": RFI_SUBJECT,
            "requires_human_approval": True,
        }
    # keep the documented key order: overall_status before missing_documents
    ordered = {k: result[k] for k in _METADATA_FIELDS}
    for key in ("selected_package_code", "overall_status", "missing_documents",
                "recommended_not_mandatory", "rfi"):
        ordered[key] = result[key]
    return ordered


def is_rfi_required(result: dict[str, Any]) -> bool:
    """True when the result calls for an HTML RFI letter."""
    return result.get("overall_status") == STATUS_RFI_REQUIRED
