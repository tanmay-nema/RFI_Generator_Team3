"""Input structure validation and business-consistency checks for Team 2 output.

Nothing here modifies the data it validates. Contradictory input is reported,
never silently "fixed".
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SUPPORTED_PACKAGE_STATUSES = ("MATCHED", "NO_MATCH")
SUPPORTED_COMPLETENESS_STATUSES = ("COMPLETE", "INCOMPLETE")
SUPPORTED_REQUIREMENT_STATUSES = ("PRESENT", "MISSING")
REQUIRED_CASE_FIELDS = (
    "case_id",
    "medication_number",
    "diagnosis",
    "procedure",
    "hospital_name",
)


class InputFileError(Exception):
    """Raised when an input file cannot be read or has an unusable root."""


def is_non_empty_string(value: Any) -> bool:
    """Return True for a string containing at least one non-space character."""
    return isinstance(value, str) and bool(value.strip())


def normalise_root(data: Any) -> list[Any]:
    """Accept a single case object or an array of cases; return a list."""
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        if not data:
            raise InputFileError("top-level array is empty (no cases found)")
        return data
    raise InputFileError(
        "root must be a JSON object (one case) or an array of objects (many cases)"
    )


def load_cases_from_file(path: Path) -> list[Any]:
    """Read and parse a JSON file and return its raw case items."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise InputFileError(f"cannot read file: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputFileError(
            f"invalid JSON ({exc.msg} at line {exc.lineno}, column {exc.colno})"
        ) from exc
    return normalise_root(data)


def case_label(case: Any, position: int) -> str:
    """Human-readable identifier for error messages (case_id when available)."""
    if isinstance(case, dict) and is_non_empty_string(case.get("case_id")):
        return str(case["case_id"])
    return f"case #{position}"


def _validate_metadata(case: dict) -> list[str]:
    errors = [
        f"'{field}' is missing or not a non-empty string"
        for field in REQUIRED_CASE_FIELDS
        if not is_non_empty_string(case.get(field))
    ]
    case_number = case.get("case_number")
    if case_number is not None and not is_non_empty_string(case_number):
        errors.append("'case_number', when supplied, must be a non-empty string")
    return errors


def _validate_package_match(case: dict) -> list[str]:
    package_match = case.get("package_match")
    if not isinstance(package_match, dict):
        return ["'package_match' is missing or not an object"]
    status = package_match.get("status")
    if status not in SUPPORTED_PACKAGE_STATUSES:
        return [
            "package_match.status must be one of "
            f"{list(SUPPORTED_PACKAGE_STATUSES)}, got {status!r}"
        ]
    code = package_match.get("selected_package_code")
    if status == "MATCHED" and not is_non_empty_string(code):
        return ["package_match.selected_package_code is required when status is MATCHED"]
    if status == "NO_MATCH" and code is not None and str(code).strip():
        return ["package_match.selected_package_code must be null when status is NO_MATCH"]
    return []


def _validate_requirement(entry: Any, index: int) -> list[str]:
    where = f"completeness.requirements[{index}]"
    if not isinstance(entry, dict):
        return [f"{where} must be an object"]
    errors = []
    if not is_non_empty_string(entry.get("requirement_id")):
        errors.append(f"{where}.requirement_id is missing or empty")
    if not is_non_empty_string(entry.get("document_name")):
        errors.append(f"{where}.document_name is missing or empty")
    if entry.get("status") not in SUPPORTED_REQUIREMENT_STATUSES:
        errors.append(
            f"{where}.status must be one of "
            f"{list(SUPPORTED_REQUIREMENT_STATUSES)}, got {entry.get('status')!r}"
        )
    for optional in ("reason", "source_reference"):
        if entry.get(optional) is not None and not isinstance(entry[optional], str):
            errors.append(f"{where}.{optional}, when supplied, must be a string")
    return errors


def _validate_requirements(requirements: list) -> list[str]:
    errors: list[str] = []
    first_seen: dict[str, int] = {}
    for index, entry in enumerate(requirements):
        errors.extend(_validate_requirement(entry, index))
        req_id = entry.get("requirement_id") if isinstance(entry, dict) else None
        if is_non_empty_string(req_id):
            if req_id in first_seen:
                errors.append(
                    f"duplicate requirement_id {req_id!r} "
                    f"(requirements[{first_seen[req_id]}] and requirements[{index}])"
                )
            else:
                first_seen[req_id] = index
    return errors


def _validate_recommended(completeness: dict) -> list[str]:
    if "recommended_not_mandatory" not in completeness:
        return []
    recommended = completeness["recommended_not_mandatory"]
    if not isinstance(recommended, list):
        return ["completeness.recommended_not_mandatory must be an array of strings"]
    return [
        f"completeness.recommended_not_mandatory[{i}] must be a non-empty string"
        for i, item in enumerate(recommended)
        if not is_non_empty_string(item)
    ]


def _validate_consistency(status: str, requirements: list) -> list[str]:
    missing_count = sum(1 for r in requirements if r.get("status") == "MISSING")
    if status == "COMPLETE" and missing_count:
        return [
            f"completeness.status is COMPLETE but {missing_count} requirement(s) are MISSING"
        ]
    if status == "INCOMPLETE" and missing_count == 0:
        return ["completeness.status is INCOMPLETE but no requirement has status MISSING"]
    return []


def _validate_completeness(completeness: Any) -> list[str]:
    if not isinstance(completeness, dict):
        return ["'completeness' is missing or not an object (required when package is MATCHED)"]
    errors: list[str] = []
    status = completeness.get("status")
    status_ok = status in SUPPORTED_COMPLETENESS_STATUSES
    if not status_ok:
        errors.append(
            "completeness.status must be one of "
            f"{list(SUPPORTED_COMPLETENESS_STATUSES)}, got {status!r}"
        )
    requirements = completeness.get("requirements")
    requirement_errors: list[str] = []
    if not isinstance(requirements, list):
        errors.append("completeness.requirements is missing or not an array")
    else:
        requirement_errors = _validate_requirements(requirements)
        errors.extend(requirement_errors)
    errors.extend(_validate_recommended(completeness))
    if status_ok and isinstance(requirements, list) and not requirement_errors:
        errors.extend(_validate_consistency(status, requirements))
    return errors


def validate_case(case: Any) -> list[str]:
    """Return a list of error messages for one case (empty list means valid).

    For NO_MATCH cases the completeness block is deliberately not inspected:
    NO_MATCH takes precedence and completeness is never processed.
    """
    if not isinstance(case, dict):
        return ["case must be a JSON object"]
    errors = _validate_metadata(case)
    errors.extend(_validate_package_match(case))
    package_match = case.get("package_match")
    if isinstance(package_match, dict) and package_match.get("status") == "MATCHED":
        errors.extend(_validate_completeness(case.get("completeness")))
    return errors
