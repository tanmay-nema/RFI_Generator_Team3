"""Small builders so tests stay readable and independent of runtime files."""
from __future__ import annotations

import copy
import json
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def make_case(**overrides):
    """A valid MATCHED + INCOMPLETE case with one MISSING and one PRESENT requirement."""
    case = {
        "case_id": "T-001",
        "case_number": "T001",
        "medication_number": "MRN-1",
        "diagnosis": "Dx",
        "procedure": "Proc",
        "hospital_name": "Test Hospital",
        "package_match": {"status": "MATCHED", "selected_package_code": "PK1"},
        "completeness": {
            "status": "INCOMPLETE",
            "requirements": [
                {"requirement_id": "REQ-001", "document_name": "Doc A",
                 "status": "MISSING", "reason": "Because A."},
                {"requirement_id": "REQ-002", "document_name": "Doc B", "status": "PRESENT"},
            ],
        },
    }
    case = copy.deepcopy(case)
    case.update(overrides)
    return case
