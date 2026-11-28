"""Regression tests for the Team 2 → RFI Supabase pipeline (Stage 1 + integration fix).

Coverage:
- Adapter: UUID validation, case-number matching, confidence extraction,
  EXPIRED→MISSING, unsupported statuses, duplicate IDs, field validation.
- Repository: confidence passed as explicit parameter, case_number persistence,
  team2_input_payload stores ORIGINAL Team 2 JSON (not the adapted RFI dict).
- Pipeline: dry-run does not persist, case-number carried through, upsert reuses row,
  original Team 2 JSON in payload, confidence correctly propagated.

Integration-fix regression (2026-11-28):
  save_rfi_record now accepts confidence_score as an explicit separate parameter.
  team2_input is the original Team 2 JSON output, NOT the adapted RFI dict.
  The persisted team2_input_payload therefore contains the authentic Team 2
  fields (case_id, medication_number, diagnosis, hospital_name, etc.) rather
  than the RFI-schema fields produced by the adapter.
"""
import copy
import json
import math
from pathlib import Path

import pytest

from services.database_pipeline import process_supabase_cases
from services.supabase_repository import save_rfi_record
from services.team2_adapter import UnsupportedTeam2Result, adapt_team2_output

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEAM2_SAMPLE = PROJECT_ROOT / "input" / "sprint2_package_matching_output.json"

# ---------------------------------------------------------------------------
# Shared fake Supabase client
# ---------------------------------------------------------------------------

class _Response:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, client, table):
        self.client, self.table_name = client, table
        self.filters = []
        self.records = None

    def select(self, _columns):
        return self

    def eq(self, column, value):
        self.filters.append((column, value))
        return self

    def in_(self, column, values):
        self.filters.append((column, set(values)))
        return self

    def upsert(self, record, on_conflict=None):
        self.records = record
        return self

    def execute(self):
        if self.table_name == "claims_cases":
            rows = self.client.cases
            for column, value in self.filters:
                if isinstance(value, set):
                    rows = [r for r in rows if str(r.get(column)) in value]
                else:
                    rows = [r for r in rows if r.get(column) == value]
            return _Response(rows)
        if self.table_name == "rfi_records":
            # Upsert: store by case_id (simulates ON CONFLICT DO UPDATE)
            case_id = self.records["case_id"]
            self.client.saved[case_id] = self.records
            return _Response([self.records])
        raise AssertionError(f"Unexpected table: {self.table_name}")


class _FakeSupabase:
    def __init__(self, cases):
        self.cases = cases
        self.saved = {}

    def table(self, table_name):
        return _Query(self, table_name)


# ---------------------------------------------------------------------------
# Shared fixtures — use real database UUIDs, real Team 2 field structure
# ---------------------------------------------------------------------------

# Five deterministic fake UUIDs (one per sample case).
_UUIDS = [
    "11111111-1111-1111-1111-111111111111",
    "22222222-2222-2222-2222-222222222222",
    "33333333-3333-3333-3333-333333333333",
    "44444444-4444-4444-4444-444444444444",
    "55555555-5555-5555-5555-555555555555",
]


def _load_samples():
    return json.loads(TEAM2_SAMPLE.read_text(encoding="utf-8"))


def _case_rows():
    """Build fake claims_cases rows.

    - case_id: proper database UUID (not the Team 2 source case_id).
    - case_number: matches Team 2 output.case_number exactly.
    - confidence_score stored in the real Team 2 location: package_match.confidence_score.
    - No artificial selected_package.confidence injection.
    """
    samples = _load_samples()
    rows = []
    for uuid_val, item in zip(_UUIDS, samples):
        # Inject a realistic confidence_score into the Team 2 output structure.
        output_with_confidence = copy.deepcopy(item)
        output_with_confidence["package_match"]["confidence_score"] = 0.91
        rows.append({
            "case_id": uuid_val,                       # real database UUID
            "case_number": item["case_number"],         # e.g. "SP-02-001"
            "pipeline_stage": "COMPLETED",
            "case_audit_summary": {
                "sprint2_team2": {
                    "output": output_with_confidence,
                    # No selected_package.confidence — that was the artificial test field.
                }
            },
        })
    return rows


def _minimal_matched_output(case_number="CASE-001"):
    """Return a minimal valid MATCHED/INCOMPLETE Team 2 output."""
    return {
        "case_number": case_number,
        "package_match": {
            "status": "MATCHED",
            "selected_package_code": "SE020",
            "confidence_score": 0.95,
        },
        "completeness": {
            "status": "INCOMPLETE",
            "requirements": [
                {
                    "requirement_id": "REQ-001",
                    "document_name": "Patient photograph",
                    "status": "MISSING",
                    "reason": "not found",
                }
            ],
        },
    }


# ---------------------------------------------------------------------------
# Minimal fake Supabase for direct repository tests
# ---------------------------------------------------------------------------

def _make_fake_supabase_for_repo():
    class _DirectFake:
        def __init__(self):
            self.saved = {}
        def table(self, table_name):
            return _DirectQuery(self, table_name)

    class _DirectQuery:
        def __init__(self, client, table_name):
            self.client, self.table_name = client, table_name
            self.records = None
        def upsert(self, record, on_conflict=None):
            self.records = record
            return self
        def execute(self):
            self.client.saved[self.records["case_id"]] = self.records
            return _Response([self.records])

    return _DirectFake()


# ---------------------------------------------------------------------------
# Adapter: UUID validation
# ---------------------------------------------------------------------------

def test_adapter_rejects_non_uuid_case_id():
    output = _minimal_matched_output("CASE-001")
    with pytest.raises(UnsupportedTeam2Result, match="not a valid UUID"):
        adapt_team2_output(output, database_case_id="SP-02-001", database_case_number="CASE-001")


def test_adapter_rejects_empty_case_id():
    output = _minimal_matched_output("CASE-001")
    with pytest.raises(UnsupportedTeam2Result, match="non-empty string"):
        adapt_team2_output(output, database_case_id="", database_case_number="CASE-001")


def test_adapter_accepts_valid_uuid():
    output = _minimal_matched_output("CASE-001")
    adapted = adapt_team2_output(
        output,
        database_case_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        database_case_number="CASE-001",
    )
    assert adapted["case_id"] == "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


# ---------------------------------------------------------------------------
# Adapter: case-number matching (P0)
# ---------------------------------------------------------------------------

def test_adapter_accepts_matching_case_numbers():
    output = _minimal_matched_output("SP-02-001")
    adapted = adapt_team2_output(
        output,
        database_case_id=_UUIDS[0],
        database_case_number="SP-02-001",
    )
    assert adapted["case_number"] == "SP-02-001"


def test_adapter_rejects_mismatched_case_numbers():
    output = _minimal_matched_output("SP-02-001")
    with pytest.raises(UnsupportedTeam2Result, match="mismatch"):
        adapt_team2_output(
            output,
            database_case_id=_UUIDS[0],
            database_case_number="SP-02-002",
        )


def test_adapter_rejects_missing_database_case_number():
    output = _minimal_matched_output("SP-02-001")
    with pytest.raises(UnsupportedTeam2Result, match="database_case_number is missing"):
        adapt_team2_output(output, database_case_id=_UUIDS[0], database_case_number=None)


def test_adapter_rejects_empty_database_case_number():
    output = _minimal_matched_output("SP-02-001")
    with pytest.raises(UnsupportedTeam2Result, match="database_case_number is missing"):
        adapt_team2_output(output, database_case_id=_UUIDS[0], database_case_number="   ")


def test_adapter_rejects_missing_team2_case_number():
    output = {
        "package_match": {"status": "MATCHED", "selected_package_code": "SE020", "confidence_score": 0.9},
        "completeness": {
            "status": "INCOMPLETE",
            "requirements": [{"requirement_id": "REQ-001", "document_name": "X", "status": "MISSING"}],
        },
    }
    with pytest.raises(UnsupportedTeam2Result, match="output.case_number is missing"):
        adapt_team2_output(output, database_case_id=_UUIDS[0], database_case_number="SP-02-001")


def test_adapter_trims_whitespace_before_case_number_comparison():
    output = _minimal_matched_output("  SP-02-001  ")
    # Should succeed: trimmed values are equal.
    adapted = adapt_team2_output(
        output,
        database_case_id=_UUIDS[0],
        database_case_number="  SP-02-001  ",
    )
    assert adapted["case_number"] == "SP-02-001"


def test_adapter_uses_database_uuid_not_team2_source_id():
    """The adapted case_id must always be the database UUID, never Team 2's own case_id."""
    output = _minimal_matched_output("SP-02-001")
    adapted = adapt_team2_output(
        output,
        database_case_id=_UUIDS[0],
        database_case_number="SP-02-001",
    )
    assert adapted["case_id"] == _UUIDS[0]
    assert adapted["case_id"] != "SP-02-001"


# ---------------------------------------------------------------------------
# Adapter: confidence score (P0)
# ---------------------------------------------------------------------------

def test_adapter_reads_confidence_from_package_match():
    output = _minimal_matched_output("CASE-X")
    output["package_match"]["confidence_score"] = 0.75
    adapted = adapt_team2_output(
        output, database_case_id=_UUIDS[0], database_case_number="CASE-X"
    )
    assert adapted["_confidence_score"] == 0.75


def test_adapter_accepts_confidence_zero_and_one():
    for conf in (0.0, 1.0):
        output = _minimal_matched_output("CASE-X")
        output["package_match"]["confidence_score"] = conf
        adapted = adapt_team2_output(
            output, database_case_id=_UUIDS[0], database_case_number="CASE-X"
        )
        assert adapted["_confidence_score"] == conf


def test_adapter_rejects_confidence_as_bool():
    output = _minimal_matched_output("CASE-X")
    output["package_match"]["confidence_score"] = True
    with pytest.raises(UnsupportedTeam2Result, match="numeric"):
        adapt_team2_output(output, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_rejects_confidence_as_string():
    output = _minimal_matched_output("CASE-X")
    output["package_match"]["confidence_score"] = "high"
    with pytest.raises(UnsupportedTeam2Result, match="numeric"):
        adapt_team2_output(output, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_rejects_confidence_nan():
    output = _minimal_matched_output("CASE-X")
    output["package_match"]["confidence_score"] = float("nan")
    with pytest.raises(UnsupportedTeam2Result, match="finite"):
        adapt_team2_output(output, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_rejects_confidence_infinity():
    output = _minimal_matched_output("CASE-X")
    output["package_match"]["confidence_score"] = float("inf")
    with pytest.raises(UnsupportedTeam2Result, match="finite"):
        adapt_team2_output(output, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_rejects_confidence_above_one():
    output = _minimal_matched_output("CASE-X")
    output["package_match"]["confidence_score"] = 1.001
    with pytest.raises(UnsupportedTeam2Result, match="between 0 and 1"):
        adapt_team2_output(output, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_rejects_confidence_below_zero():
    output = _minimal_matched_output("CASE-X")
    output["package_match"]["confidence_score"] = -0.1
    with pytest.raises(UnsupportedTeam2Result, match="between 0 and 1"):
        adapt_team2_output(output, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_allows_absent_confidence():
    """confidence_score is optional in the Team 2 contract; absence gives None."""
    output = _minimal_matched_output("CASE-X")
    del output["package_match"]["confidence_score"]
    adapted = adapt_team2_output(
        output, database_case_id=_UUIDS[0], database_case_number="CASE-X"
    )
    assert adapted["_confidence_score"] is None


# ---------------------------------------------------------------------------
# Adapter: EXPIRED → MISSING conversion (preserved regression)
# ---------------------------------------------------------------------------

def test_adapter_converts_expired_to_missing_with_reason():
    output = {
        "case_number": "CASE-EXP",
        "package_match": {"status": "MATCHED", "selected_package_code": "SE020", "confidence_score": 0.9},
        "completeness": {
            "status": "INCOMPLETE",
            "requirements": [
                {
                    "requirement_id": "REQ-001",
                    "document_name": "Lab report",
                    "status": "EXPIRED",
                    "reason": "report is 45 days old",
                }
            ],
        },
    }
    adapted = adapt_team2_output(
        output, database_case_id=_UUIDS[0], database_case_number="CASE-EXP"
    )
    req = adapted["completeness"]["requirements"][0]
    assert req["status"] == "MISSING"
    assert "expired" in req["reason"].lower()
    assert "45 days old" in req["reason"]


def test_adapter_converts_expired_no_original_reason():
    """EXPIRED with no prior reason gets a generic expired explanation."""
    output = {
        "case_number": "CASE-EXP2",
        "package_match": {"status": "MATCHED", "selected_package_code": "SE020", "confidence_score": 0.9},
        "completeness": {
            "status": "INCOMPLETE",
            "requirements": [
                {"requirement_id": "REQ-001", "document_name": "Lab report", "status": "EXPIRED"}
            ],
        },
    }
    adapted = adapt_team2_output(
        output, database_case_id=_UUIDS[0], database_case_number="CASE-EXP2"
    )
    req = adapted["completeness"]["requirements"][0]
    assert req["status"] == "MISSING"
    assert "expired" in req["reason"].lower()


# ---------------------------------------------------------------------------
# Adapter: unsupported statuses
# ---------------------------------------------------------------------------

def test_adapter_rejects_known_requirements_met():
    raw = {
        "case_number": "CASE-X",
        "package_match": {"status": "MATCHED", "selected_package_code": "PKG1"},
        "completeness": {"status": "KNOWN_REQUIREMENTS_MET", "requirements": []},
    }
    with pytest.raises(UnsupportedTeam2Result, match="not full COMPLETE"):
        adapt_team2_output(raw, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_rejects_completeness_needs_review():
    raw = {
        "case_number": "CASE-X",
        "package_match": {"status": "MATCHED", "selected_package_code": "PKG1"},
        "completeness": {"status": "NEEDS_REVIEW", "requirements": []},
    }
    with pytest.raises(UnsupportedTeam2Result, match="NEEDS_REVIEW"):
        adapt_team2_output(raw, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_rejects_completeness_not_checked():
    raw = {
        "case_number": "CASE-X",
        "package_match": {"status": "MATCHED", "selected_package_code": "PKG1"},
        "completeness": {"status": "NOT_CHECKED", "requirements": []},
    }
    with pytest.raises(UnsupportedTeam2Result, match="NOT_CHECKED"):
        adapt_team2_output(raw, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_rejects_complete_status():
    """COMPLETE is not a valid Team 2 output (engine uses KNOWN_REQUIREMENTS_MET)."""
    raw = {
        "case_number": "CASE-X",
        "package_match": {"status": "MATCHED", "selected_package_code": "PKG1"},
        "completeness": {"status": "COMPLETE", "requirements": []},
    }
    with pytest.raises(UnsupportedTeam2Result, match="not a documented Team 2 output"):
        adapt_team2_output(raw, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_rejects_requirement_needs_review():
    raw = {
        "case_number": "CASE-X",
        "package_match": {"status": "MATCHED", "selected_package_code": "PKG1"},
        "completeness": {
            "status": "INCOMPLETE",
            "requirements": [
                {"requirement_id": "REQ-001", "document_name": "X", "status": "NEEDS_REVIEW"}
            ],
        },
    }
    with pytest.raises(UnsupportedTeam2Result, match="manual review"):
        adapt_team2_output(raw, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_rejects_unsupported_match_status():
    raw = {
        "case_number": "CASE-X",
        "package_match": {"status": "PENDING"},
        "completeness": {"status": "INCOMPLETE", "requirements": []},
    }
    with pytest.raises(UnsupportedTeam2Result, match="Unsupported Team 2 package_match.status"):
        adapt_team2_output(raw, database_case_id=_UUIDS[0], database_case_number="CASE-X")


# ---------------------------------------------------------------------------
# Adapter: ambiguous/no-match routing
# ---------------------------------------------------------------------------

def test_adapter_routes_ambiguous_to_no_match():
    raw = {"case_number": "CASE-X", "package_match": {"status": "AMBIGUOUS"}}
    adapted = adapt_team2_output(raw, database_case_id=_UUIDS[0], database_case_number="CASE-X")
    assert adapted["package_match"]["status"] == "NO_MATCH"


def test_adapter_routes_needs_review_match_to_no_match():
    raw = {"case_number": "CASE-X", "package_match": {"status": "NEEDS_REVIEW"}}
    adapted = adapt_team2_output(raw, database_case_id=_UUIDS[0], database_case_number="CASE-X")
    assert adapted["package_match"]["status"] == "NO_MATCH"


# ---------------------------------------------------------------------------
# Adapter: field validation
# ---------------------------------------------------------------------------

def test_adapter_rejects_duplicate_requirement_ids():
    raw = {
        "case_number": "CASE-X",
        "package_match": {"status": "MATCHED", "selected_package_code": "SE020", "confidence_score": 0.9},
        "completeness": {
            "status": "INCOMPLETE",
            "requirements": [
                {"requirement_id": "REQ-001", "document_name": "Doc A", "status": "MISSING"},
                {"requirement_id": "REQ-001", "document_name": "Doc B", "status": "MISSING"},
            ],
        },
    }
    with pytest.raises(UnsupportedTeam2Result, match="Duplicate requirement_id"):
        adapt_team2_output(raw, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_rejects_empty_requirement_id():
    raw = {
        "case_number": "CASE-X",
        "package_match": {"status": "MATCHED", "selected_package_code": "SE020", "confidence_score": 0.9},
        "completeness": {
            "status": "INCOMPLETE",
            "requirements": [
                {"requirement_id": "  ", "document_name": "Doc A", "status": "MISSING"},
            ],
        },
    }
    with pytest.raises(UnsupportedTeam2Result, match="missing or empty requirement_id"):
        adapt_team2_output(raw, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_rejects_empty_document_name():
    raw = {
        "case_number": "CASE-X",
        "package_match": {"status": "MATCHED", "selected_package_code": "SE020", "confidence_score": 0.9},
        "completeness": {
            "status": "INCOMPLETE",
            "requirements": [
                {"requirement_id": "REQ-001", "document_name": "", "status": "MISSING"},
            ],
        },
    }
    with pytest.raises(UnsupportedTeam2Result, match="missing or empty document_name"):
        adapt_team2_output(raw, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_rejects_non_string_reason():
    raw = {
        "case_number": "CASE-X",
        "package_match": {"status": "MATCHED", "selected_package_code": "SE020", "confidence_score": 0.9},
        "completeness": {
            "status": "INCOMPLETE",
            "requirements": [
                {"requirement_id": "REQ-001", "document_name": "Doc", "status": "MISSING", "reason": 123},
            ],
        },
    }
    with pytest.raises(UnsupportedTeam2Result, match="'reason' must be a string"):
        adapt_team2_output(raw, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_adapter_rejects_invalid_recommended_not_mandatory():
    raw = {
        "case_number": "CASE-X",
        "package_match": {"status": "MATCHED", "selected_package_code": "SE020", "confidence_score": 0.9},
        "completeness": {
            "status": "INCOMPLETE",
            "requirements": [
                {"requirement_id": "REQ-001", "document_name": "Doc", "status": "MISSING"},
            ],
            "recommended_not_mandatory": ["Good doc", ""],  # empty string is invalid
        },
    }
    with pytest.raises(UnsupportedTeam2Result, match="non-empty string"):
        adapt_team2_output(raw, database_case_id=_UUIDS[0], database_case_number="CASE-X")


# ---------------------------------------------------------------------------
# Adapter: original input not mutated
# ---------------------------------------------------------------------------

def test_original_team2_input_not_mutated():
    """adapt_team2_output must not mutate the original output dict."""
    output = _minimal_matched_output("CASE-X")
    output["package_match"]["confidence_score"] = 0.75
    original_copy = copy.deepcopy(output)
    adapt_team2_output(output, database_case_id=_UUIDS[0], database_case_number="CASE-X")
    assert output == original_copy, "adapt_team2_output must not mutate the original input"


# ---------------------------------------------------------------------------
# Repository: explicit confidence_score param, case_number, original JSON snapshot
# ---------------------------------------------------------------------------

def test_repository_reads_confidence_from_explicit_parameter():
    """confidence_score is an explicit param; it must not be fished from team2_input."""
    client = _make_fake_supabase_for_repo()
    # team2_input is the original Team 2 JSON (no _confidence_score key).
    original_team2_json = {
        "case_id": "SP-02-001",
        "case_number": "SP-02-001",
        "package_match": {"status": "MATCHED", "selected_package_code": "SE020", "confidence_score": 0.91},
        "completeness": {"status": "INCOMPLETE", "requirements": []},
    }
    rfi_result = {
        "overall_status": "RFI_REQUIRED",
        "rfi": {"subject": "Missing docs"},
        "missing_documents": [],
    }
    save_rfi_record(
        client, case_id=_UUIDS[0], team2_input=original_team2_json,
        rfi_result=rfi_result, rfi_html=None,
        case_number="SP-02-001", confidence_score=0.87,
    )
    saved = client.saved[_UUIDS[0]]
    assert saved["confidence_score"] == 0.87


def test_repository_confidence_none_when_not_supplied():
    """confidence_score defaults to None when not supplied."""
    client = _make_fake_supabase_for_repo()
    original_team2_json = {
        "case_number": "SP-02-001",
        "package_match": {"status": "MATCHED"},
    }
    rfi_result = {"overall_status": "RFI_REQUIRED", "rfi": {"subject": "Missing docs"}, "missing_documents": []}
    save_rfi_record(
        client, case_id=_UUIDS[0], team2_input=original_team2_json,
        rfi_result=rfi_result, rfi_html=None, case_number="SP-02-001",
        # confidence_score omitted — defaults to None
    )
    assert client.saved[_UUIDS[0]]["confidence_score"] is None


def test_repository_persists_case_number():
    client = _make_fake_supabase_for_repo()
    original_team2_json = {
        "case_number": "SP-02-001",
        "package_match": {"status": "MATCHED"},
    }
    rfi_result = {"overall_status": "RFI_REQUIRED", "rfi": {"subject": "Missing docs"}, "missing_documents": []}
    save_rfi_record(
        client, case_id=_UUIDS[0], team2_input=original_team2_json,
        rfi_result=rfi_result, rfi_html=None,
        case_number="SP-02-001", confidence_score=0.9,
    )
    assert client.saved[_UUIDS[0]]["case_number"] == "SP-02-001"


def test_repository_snapshot_is_original_team2_json_not_adapted_rfi_dict():
    """team2_input_payload must contain original Team 2 fields, not the RFI-schema
    fields produced by the adapter (e.g. 'medication_number' placeholder text,
    adapted 'case_id' UUID, or the internal '_confidence_score' key).

    This is the core audit-preservation regression test.
    """
    client = _make_fake_supabase_for_repo()
    sample = _load_samples()[0]  # SP-02-001
    original_team2_json = copy.deepcopy(sample)
    original_team2_json["package_match"]["confidence_score"] = 0.91

    adapted = adapt_team2_output(
        original_team2_json,
        database_case_id=_UUIDS[0],
        database_case_number=sample["case_number"],
    )
    rfi_result = {
        "overall_status": "RFI_REQUIRED",
        "rfi": {"subject": "Missing docs"},
        "missing_documents": [{"document_name": "Patient photograph"}],
    }
    # Pass the ORIGINAL Team 2 JSON as team2_input, confidence via explicit param.
    save_rfi_record(
        client, case_id=_UUIDS[0],
        team2_input=original_team2_json,          # original — NOT adapted
        rfi_result=rfi_result, rfi_html="<html/>",
        case_number=sample["case_number"],
        confidence_score=adapted["_confidence_score"],
    )
    snapshot = client.saved[_UUIDS[0]]["team2_input_payload"]

    # Must contain original Team 2 fields.
    assert snapshot["case_id"] == "SP-02-001", (
        "snapshot must have Team 2's own case_id, not the database UUID"
    )
    assert snapshot["case_number"] == "SP-02-001"
    assert snapshot["medication_number"] == "MRN-7842", (
        "snapshot must have the real MRN from Team 2, not a placeholder"
    )
    assert snapshot["diagnosis"] == "RIGHT EYE Mature Senile Cataract"
    assert snapshot["package_match"]["confidence_score"] == 0.91

    # Must NOT contain adapter-only internal keys.
    assert "_confidence_score" not in snapshot, (
        "internal adapter key must never appear in the persisted snapshot"
    )

    # Must NOT look like the adapted RFI dict (which uses DB UUID as case_id
    # and replaces missing fields with placeholder strings).
    assert snapshot["case_id"] != _UUIDS[0], (
        "snapshot must NOT be the adapted dict — that would use the database UUID"
    )


def test_repository_confidence_persisted_correctly_via_explicit_param():
    """Explicit confidence_score param reaches the saved record."""
    client = _make_fake_supabase_for_repo()
    sample = _load_samples()[0]
    original_team2_json = copy.deepcopy(sample)
    original_team2_json["package_match"]["confidence_score"] = 0.75

    adapted = adapt_team2_output(
        original_team2_json,
        database_case_id=_UUIDS[0],
        database_case_number=sample["case_number"],
    )
    rfi_result = {
        "overall_status": "RFI_REQUIRED",
        "rfi": {"subject": "Missing docs"},
        "missing_documents": [],
    }
    save_rfi_record(
        client, case_id=_UUIDS[0],
        team2_input=original_team2_json,
        rfi_result=rfi_result, rfi_html=None,
        case_number=sample["case_number"],
        confidence_score=adapted["_confidence_score"],
    )
    assert client.saved[_UUIDS[0]]["confidence_score"] == 0.75


# ---------------------------------------------------------------------------
# Pipeline: full end-to-end (database UUID, confidence, case_number, original JSON)
# ---------------------------------------------------------------------------

def test_adapter_uses_database_uuid_and_keeps_team2_input_shape():
    """Existing regression: adapted case_id is the database UUID."""
    rows = _case_rows()
    item = rows[0]
    raw = item["case_audit_summary"]["sprint2_team2"]["output"]
    adapted = adapt_team2_output(
        raw, database_case_id=item["case_id"], database_case_number=item["case_number"]
    )
    assert adapted["case_id"] == _UUIDS[0]
    assert adapted["package_match"]["status"] == "MATCHED"
    assert adapted["completeness"]["status"] == "INCOMPLETE"


def test_known_requirements_met_is_not_silently_called_complete():
    """Existing regression: KNOWN_REQUIREMENTS_MET is rejected."""
    raw = {
        "case_number": "CASE-X",
        "package_match": {"status": "MATCHED", "selected_package_code": "PKG1"},
        "completeness": {"status": "KNOWN_REQUIREMENTS_MET", "requirements": []},
    }
    with pytest.raises(UnsupportedTeam2Result, match="not full COMPLETE"):
        adapt_team2_output(raw, database_case_id=_UUIDS[0], database_case_number="CASE-X")


def test_database_pipeline_persists_json_and_html_for_incomplete_cases():
    """Existing regression: five cases are processed, persisted with correct structure."""
    client = _FakeSupabase(_case_rows())
    summary = process_supabase_cases(supabase=client, dry_run=False)
    assert summary.cases_found == 5
    assert summary.successful_cases == 5
    assert summary.persisted_cases == 5
    assert summary.failed_cases == 0
    assert summary.skipped_cases == 0
    assert len(client.saved) == 5

    sample = next(iter(client.saved.values()))
    # Snapshot must NOT contain internal adapter keys.
    assert "_confidence_score" not in sample["team2_input_payload"]
    # Snapshot must have original Team 2 package_match.status.
    assert sample["team2_input_payload"]["package_match"]["status"] == "MATCHED"
    assert sample["rfi_payload"]["overall_status"] == "RFI_REQUIRED"
    assert sample["rfi_html"] and "Patient Information" in sample["rfi_html"]
    assert "patient photograph" in sample["rfi_html"].lower()
    assert sample["rfi_status"] == "missing_documents"
    # case_number is persisted.
    assert sample["case_number"] in {"SP-02-001", "SP-02-002", "SP-02-003", "SP-02-004", "SP-02-005"}
    # confidence_score from real Team 2 field (0.91 injected in _case_rows).
    assert sample["confidence_score"] == 0.91


def test_pipeline_snapshot_contains_original_team2_json_not_adapted_dict():
    """The persisted team2_input_payload must be the original Team 2 output,
    not the adapted RFI input dict.

    Key distinction: the original Team 2 JSON has case_id = 'SP-02-001' (the
    Team 2 source identifier), while the adapted dict has case_id = database UUID.
    """
    client = _FakeSupabase(_case_rows())
    process_supabase_cases(supabase=client, dry_run=False)

    # Find the record for SP-02-001 (database UUID[0]).
    saved = client.saved[_UUIDS[0]]
    snapshot = saved["team2_input_payload"]

    # Original Team 2 case_id is the Team 2 business key, NOT the database UUID.
    assert snapshot["case_id"] == "SP-02-001", (
        "team2_input_payload must store the original Team 2 JSON (case_id='SP-02-001'), "
        f"not the adapted dict (case_id='{_UUIDS[0]}')"
    )
    # Original Team 2 MRN is real, not a placeholder.
    assert snapshot["medication_number"] == "MRN-7842", (
        "team2_input_payload must store the real MRN from Team 2, not an adapter placeholder"
    )
    # No internal adapter key in snapshot.
    assert "_confidence_score" not in snapshot


def test_dry_run_does_not_persist():
    """Existing regression: dry-run does not write any records."""
    client = _FakeSupabase(_case_rows())
    summary = process_supabase_cases(supabase=client, dry_run=True, limit=2)
    assert summary.successful_cases == 2
    assert summary.persisted_cases == 0
    assert client.saved == {}


def test_pipeline_upsert_on_case_id_does_not_duplicate():
    """Running the pipeline twice upserts (same key), does not create new rows."""
    client = _FakeSupabase(_case_rows())
    process_supabase_cases(supabase=client, dry_run=False)
    first_run_count = len(client.saved)
    process_supabase_cases(supabase=client, dry_run=False)
    assert len(client.saved) == first_run_count, (
        "Second run must upsert existing rows, not create duplicates"
    )


def test_pipeline_case_number_persisted_for_each_case():
    """Verified case_number is written to rfi_records.case_number for all cases."""
    client = _FakeSupabase(_case_rows())
    process_supabase_cases(supabase=client, dry_run=False)
    expected = {"SP-02-001", "SP-02-002", "SP-02-003", "SP-02-004", "SP-02-005"}
    persisted_numbers = {r.get("case_number") for r in client.saved.values()}
    assert persisted_numbers == expected


def test_pipeline_continues_after_one_case_fails():
    """A bad row must not stop other rows from being processed."""
    rows = _case_rows()
    # Corrupt the second row's case_number to trigger a mismatch.
    rows[1]["case_number"] = "WRONG-NUMBER"
    client = _FakeSupabase(rows)
    summary = process_supabase_cases(supabase=client, dry_run=False)
    assert summary.cases_found == 5
    # 4 succeed, 1 is skipped (UnsupportedTeam2Result)
    assert summary.skipped_cases == 1
    assert summary.successful_cases == 4
    assert summary.persisted_cases == 4
    assert summary.failed_cases == 0


def test_pipeline_confidence_from_real_team2_field():
    """Confidence in saved record comes from package_match.confidence_score, not a fake field."""
    rows = _case_rows()
    # Override confidence_score in the first sample's output.
    rows[0]["case_audit_summary"]["sprint2_team2"]["output"]["package_match"]["confidence_score"] = 0.555
    client = _FakeSupabase(rows)
    process_supabase_cases(supabase=client, dry_run=False)
    saved_uuid0 = client.saved[_UUIDS[0]]
    assert saved_uuid0["confidence_score"] == 0.555


# ===========================================================================
# Stage 2 regression tests — database_pipeline.py counter semantics and
# dry-run default
# ===========================================================================

def test_process_supabase_cases_defaults_to_dry_run():
    """Calling process_supabase_cases() with no dry_run kwarg must not persist."""
    client = _FakeSupabase(_case_rows())
    # No dry_run= kwarg → should default to True (dry-run)
    summary = process_supabase_cases(supabase=client)
    assert client.saved == {}, (
        "Default call must not write to rfi_records; dry_run defaults to True"
    )
    assert summary.persisted_cases == 0
    assert summary.successful_cases == 5


def test_explicit_dry_run_true_does_not_persist():
    """dry_run=True must never call the upsert."""
    client = _FakeSupabase(_case_rows())
    summary = process_supabase_cases(supabase=client, dry_run=True)
    assert client.saved == {}
    assert summary.persisted_cases == 0


def test_dry_run_false_persists_all_cases():
    """dry_run=False must persist every processed case."""
    client = _FakeSupabase(_case_rows())
    summary = process_supabase_cases(supabase=client, dry_run=False)
    assert summary.persisted_cases == 5
    assert len(client.saved) == 5


def test_successful_cases_counts_generation_not_persistence():
    """successful_cases reflects generation success, not write success."""
    client = _FakeSupabase(_case_rows())
    summary = process_supabase_cases(supabase=client, dry_run=True)
    # In dry-run, nothing is persisted but all 5 should be counted as generated.
    assert summary.successful_cases == 5
    assert summary.persisted_cases == 0


def test_persistence_failure_does_not_increment_persisted_cases():
    """A failing upsert must increment failed_cases, not persisted_cases."""

    class _BrokenUpsertSupabase(_FakeSupabase):
        """Like _FakeSupabase but the rfi_records upsert always raises."""
        def table(self, table_name):
            if table_name == "rfi_records":
                return _BrokenQuery(self, table_name)
            return super().table(table_name)

    class _BrokenQuery(_Query):
        def execute(self):
            raise RuntimeError("simulated upsert failure")

    client = _BrokenUpsertSupabase(_case_rows())
    summary = process_supabase_cases(supabase=client, dry_run=False)

    # Generation succeeded for all 5 cases.
    assert summary.successful_cases == 5
    # None were persisted because every upsert raised.
    assert summary.persisted_cases == 0
    # Every persistence failure counted as a failed case.
    assert summary.failed_cases == 5
    assert len(summary.failures) == 5
    assert all("persistence failed" in msg for msg in summary.failures)


def test_persistence_failure_does_not_stop_remaining_cases():
    """When one upsert fails the pipeline continues processing other cases."""

    fail_on = [_UUIDS[1]]  # only the second case fails to persist

    class _SelectiveBrokenSupabase(_FakeSupabase):
        def table(self, table_name):
            return _SelectiveQuery(self, table_name, fail_on)

    class _SelectiveQuery(_Query):
        def __init__(self, client, table, fail_ids):
            super().__init__(client, table)
            self._fail_ids = fail_ids

        def execute(self):
            if self.table_name == "rfi_records" and self.records["case_id"] in self._fail_ids:
                raise RuntimeError(f"simulated failure for {self.records['case_id']}")
            return super().execute()

    client = _SelectiveBrokenSupabase(_case_rows())
    summary = process_supabase_cases(supabase=client, dry_run=False)

    assert summary.cases_found == 5
    assert summary.successful_cases == 5          # all 5 generated OK
    assert summary.persisted_cases == 4           # 4 persisted
    assert summary.failed_cases == 1              # 1 persistence failure
    assert summary.skipped_cases == 0
    assert len(summary.failures) == 1
    assert "persistence failed" in summary.failures[0]
    assert len(client.saved) == 4                 # 4 rows actually saved


def test_skipped_cases_counted_separately_from_failed():
    """UnsupportedTeam2Result cases go to skipped_cases, not failed_cases."""
    rows = _case_rows()
    # Corrupt first row's case_number to trigger UnsupportedTeam2Result.
    rows[0]["case_number"] = "WRONG"
    client = _FakeSupabase(rows)
    summary = process_supabase_cases(supabase=client, dry_run=False)

    assert summary.cases_found == 5
    assert summary.skipped_cases == 1
    assert summary.successful_cases == 4
    assert summary.persisted_cases == 4
    assert summary.failed_cases == 0


def test_limit_forwarded_correctly():
    """The limit parameter restricts how many cases are fetched and processed."""
    client = _FakeSupabase(_case_rows())
    summary = process_supabase_cases(supabase=client, dry_run=True, limit=2)
    assert summary.cases_found == 2
    assert summary.successful_cases == 2


def test_case_ids_filter_forwarded():
    """When case_ids is supplied only matching rows are processed."""
    rows = _case_rows()
    target_uuid = _UUIDS[2]  # SP-02-003
    client = _FakeSupabase(rows)
    summary = process_supabase_cases(
        supabase=client, dry_run=True, case_ids=[target_uuid]
    )
    assert summary.cases_found == 1
    assert summary.successful_cases == 1


def test_rfi_html_count_matches_cases_needing_html():
    """rfi_html_count is incremented only when HTML was actually produced."""
    client = _FakeSupabase(_case_rows())
    # All five sample cases are INCOMPLETE → all should produce HTML.
    summary = process_supabase_cases(supabase=client, dry_run=True)
    assert summary.rfi_html_count == 5


def test_summary_counts_are_consistent():
    """successful + skipped + failed == cases_found (every case is accounted for)."""
    rows = _case_rows()
    # Make one case unsupported (skipped).
    rows[0]["case_number"] = "MISMATCH"
    client = _FakeSupabase(rows)
    summary = process_supabase_cases(supabase=client, dry_run=False)

    total_accounted = (
        summary.successful_cases + summary.skipped_cases + summary.failed_cases
    )
    assert total_accounted == summary.cases_found, (
        f"successful({summary.successful_cases}) + skipped({summary.skipped_cases}) "
        f"+ failed({summary.failed_cases}) != found({summary.cases_found})"
    )
