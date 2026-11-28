"""Translate the persisted Team 2 output contract into Tanmay's RFI input contract.

This is an integration adapter only. It does not change package matching, document
verification, RFI decision rules, or HTML rendering. Unsupported/uncertain document
states are skipped rather than being relabelled as COMPLETE or MISSING.
"""
from __future__ import annotations

from typing import Any


class UnsupportedTeam2Result(ValueError):
    """Raised when the Team 2 state cannot safely be represented by the RFI engine."""


def _display_value(value: Any, fallback: str) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return fallback


def adapt_team2_output(
    output: dict[str, Any],
    *,
    database_case_id: str,
    database_case_number: str | None = None,
) -> dict[str, Any]:
    """Convert ``case_audit_summary.sprint2_team2.output`` to RFI's input schema.

    The database row's UUID is authoritative for ``case_id``. Team 2's sample IDs
    (for example ``SP-02-001``) must never replace the real database UUID.
    """
    if not isinstance(output, dict):
        raise UnsupportedTeam2Result("Team 2 output must be a JSON object")

    package = output.get("package_match")
    if not isinstance(package, dict):
        raise UnsupportedTeam2Result("Team 2 output is missing package_match")

    raw_match_status = str(package.get("status") or "").upper()
    if raw_match_status not in {"MATCHED", "NO_MATCH", "AMBIGUOUS", "NEEDS_REVIEW"}:
        raise UnsupportedTeam2Result(
            f"Unsupported Team 2 package_match.status: {raw_match_status or '(empty)'}"
        )

    case_number = _display_value(
        output.get("case_number") or database_case_number, str(database_case_id)
    )
    adapted: dict[str, Any] = {
        "case_id": str(database_case_id),
        "case_number": case_number,
        # A display placeholder is not a patient identifier or invented MRN.
        "medication_number": _display_value(
            output.get("medication_number"), "Not provided in source data"
        ),
        "diagnosis": _display_value(
            output.get("diagnosis"), "Not available in extracted clinical facts"
        ),
        "procedure": _display_value(
            output.get("procedure"), "Not available in extracted clinical facts"
        ),
        "hospital_name": _display_value(
            output.get("hospital_name"), "Not available in source records"
        ),
    }

    if raw_match_status != "MATCHED":
        # Tanmay's existing NO_MATCH branch already produces a manual-review result.
        # AMBIGUOUS and NEEDS_REVIEW are deliberately routed to that safe branch.
        adapted["package_match"] = {
            "status": "NO_MATCH",
            "selected_package_code": None,
        }
        return adapted

    package_code = package.get("selected_package_code")
    if not isinstance(package_code, str) or not package_code.strip():
        raise UnsupportedTeam2Result(
            "Team 2 marked the package MATCHED but supplied no selected_package_code"
        )

    completeness = output.get("completeness")
    if not isinstance(completeness, dict):
        raise UnsupportedTeam2Result("Matched Team 2 result is missing completeness")
    raw_completeness = str(completeness.get("status") or "").upper()

    # Do not turn Team 2's provisional state into COMPLETE. Its engine explicitly
    # emits KNOWN_REQUIREMENTS_MET because package-specific treatment guidelines
    # are not yet loaded. NEEDS_REVIEW is also not equivalent to INCOMPLETE.
    if raw_completeness == "KNOWN_REQUIREMENTS_MET":
        raise UnsupportedTeam2Result(
            "Team 2 status KNOWN_REQUIREMENTS_MET is not full COMPLETE; "
            "await authoritative package guidelines/reviewer decision"
        )
    if raw_completeness == "NEEDS_REVIEW":
        raise UnsupportedTeam2Result(
            "Team 2 completeness is NEEDS_REVIEW; manual review is required"
        )
    if raw_completeness == "NOT_CHECKED":
        raise UnsupportedTeam2Result(
            "Team 2 document checks are NOT_CHECKED; no RFI decision can be generated"
        )
    if raw_completeness not in {"COMPLETE", "INCOMPLETE"}:
        raise UnsupportedTeam2Result(
            f"Unsupported Team 2 completeness.status: {raw_completeness or '(empty)'}"
        )

    requirements = completeness.get("requirements")
    if not isinstance(requirements, list):
        raise UnsupportedTeam2Result("Team 2 completeness.requirements must be an array")

    adapted_requirements: list[dict[str, Any]] = []
    for index, requirement in enumerate(requirements, start=1):
        if not isinstance(requirement, dict):
            raise UnsupportedTeam2Result(
                f"Team 2 requirement #{index} must be a JSON object"
            )
        status = str(requirement.get("status") or "").upper()
        reason = requirement.get("reason")
        if status == "EXPIRED":
            # An expired document does not satisfy a current evidence requirement.
            status = "MISSING"
            reason = ("Document is expired. " + reason.strip()) if isinstance(reason, str) and reason.strip() else "Document is expired and a current copy is required."
        elif status == "NEEDS_REVIEW":
            raise UnsupportedTeam2Result(
                f"Requirement {requirement.get('requirement_id', index)} needs manual review"
            )
        elif status not in {"PRESENT", "MISSING"}:
            raise UnsupportedTeam2Result(
                f"Unsupported status {status or '(empty)'} in requirement #{index}"
            )

        adapted_item = {
            "requirement_id": requirement.get("requirement_id"),
            "document_name": requirement.get("document_name"),
            "status": status,
        }
        if reason is not None:
            adapted_item["reason"] = reason
        if requirement.get("source_reference") is not None:
            adapted_item["source_reference"] = requirement["source_reference"]
        adapted_requirements.append(adapted_item)

    adapted["package_match"] = {
        "status": "MATCHED",
        "selected_package_code": package_code.strip(),
    }
    adapted["completeness"] = {
        "status": raw_completeness,
        "requirements": adapted_requirements,
    }
    recommended = completeness.get("recommended_not_mandatory")
    if recommended is not None:
        adapted["completeness"]["recommended_not_mandatory"] = recommended
    return adapted
