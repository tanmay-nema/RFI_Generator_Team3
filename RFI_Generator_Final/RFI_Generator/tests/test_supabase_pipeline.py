import json
from pathlib import Path

import pytest

from services.database_pipeline import process_supabase_cases
from services.team2_adapter import UnsupportedTeam2Result, adapt_team2_output

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEAM2_SAMPLE = PROJECT_ROOT / "input" / "sprint2_package_matching_output.json"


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
            self.client.saved[self.records["case_id"]] = self.records
            return _Response([self.records])
        raise AssertionError(f"Unexpected table: {self.table_name}")


class _FakeSupabase:
    def __init__(self, cases):
        self.cases = cases
        self.saved = {}

    def table(self, table_name):
        return _Query(self, table_name)


def _case_rows():
    if TEAM2_SAMPLE.exists():
        samples = json.loads(TEAM2_SAMPLE.read_text(encoding="utf-8"))
    else:
        # Fallback when this test ZIP is run outside the combined source directory.
        samples = json.loads(
            (PROJECT_ROOT / "input" / "sprint2_package_matching_output.json").read_text(encoding="utf-8")
        )
    return [
        {
            "case_id": item["case_id"],
            "case_number": item.get("case_number"),
            "pipeline_stage": "COMPLETED",
            "case_audit_summary": {
                "sprint2_team2": {
                    "output": item,
                    "selected_package": {"confidence": 0.91},
                }
            },
        }
        for item in samples
    ]


def test_adapter_uses_database_uuid_and_keeps_team2_input_shape():
    item = _case_rows()[0]
    raw = item["case_audit_summary"]["sprint2_team2"]["output"]
    adapted = adapt_team2_output(
        raw, database_case_id="real-uuid-123", database_case_number=item["case_number"]
    )
    assert adapted["case_id"] == "real-uuid-123"
    assert adapted["package_match"]["status"] == "MATCHED"
    assert adapted["completeness"]["status"] == "INCOMPLETE"


def test_known_requirements_met_is_not_silently_called_complete():
    raw = {
        "case_number": "CASE-X",
        "package_match": {"status": "MATCHED", "selected_package_code": "PKG1"},
        "completeness": {"status": "KNOWN_REQUIREMENTS_MET", "requirements": []},
    }
    with pytest.raises(UnsupportedTeam2Result, match="not full COMPLETE"):
        adapt_team2_output(raw, database_case_id="uuid-x")


def test_database_pipeline_persists_json_and_html_for_incomplete_cases():
    client = _FakeSupabase(_case_rows())
    summary = process_supabase_cases(supabase=client)
    assert summary.cases_found == 5
    assert summary.successful_cases == 5
    assert summary.persisted_cases == 5
    assert summary.failed_cases == 0
    assert summary.skipped_cases == 0
    assert len(client.saved) == 5
    sample = next(iter(client.saved.values()))
    assert sample["team2_input_payload"]["package_match"]["status"] == "MATCHED"
    assert sample["rfi_payload"]["overall_status"] == "RFI_REQUIRED"
    assert sample["rfi_html"] and "Patient Information" in sample["rfi_html"]
    assert "patient photograph" in sample["rfi_html"].lower()
    assert sample["rfi_status"] == "missing_documents"


def test_dry_run_does_not_persist():
    client = _FakeSupabase(_case_rows())
    summary = process_supabase_cases(supabase=client, dry_run=True, limit=2)
    assert summary.successful_cases == 2
    assert summary.persisted_cases == 0
    assert client.saved == {}
