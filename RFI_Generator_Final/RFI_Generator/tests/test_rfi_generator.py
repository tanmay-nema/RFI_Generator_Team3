import pytest

from services.rfi_generator import (DEFAULT_REASON, CaseValidationError,
                                    build_case_result, is_rfi_required)
from tests.helpers import load_fixture, make_case


def test_scenario_a_complete():
    result = build_case_result(load_fixture("matched_complete"))
    assert result["overall_status"] == "COMPLETE"
    assert result["selected_package_code"] == "SE020"
    assert result["missing_documents"] == []
    assert result["recommended_not_mandatory"] == ["ECG Report"]
    assert result["rfi"] is None
    assert not is_rfi_required(result)


def test_scenario_b_matches_spec_exactly():
    result = build_case_result(load_fixture("matched_incomplete"))
    assert result == {
        "case_id": "FX-002", "case_number": "C002", "medication_number": "MRN-0002",
        "diagnosis": "Test Diagnosis B", "procedure": "Test Procedure B",
        "hospital_name": "Fixture Hospital B", "selected_package_code": "SE020",
        "overall_status": "RFI_REQUIRED",
        "missing_documents": [
            {"requirement_id": "REQ-001", "document_name": "Patient Photograph",
             "reason": "Required for patient identification.",
             "source_reference": "Package checklist"},
            {"requirement_id": "REQ-003", "document_name": "Investigation Report",
             "reason": "Required supporting investigation document."},
        ],
        "recommended_not_mandatory": ["ECG Report", "Signed Surgical Consent"],
        "rfi": {"status": "DRAFT", "subject": "Additional Documentation Required",
                "requires_human_approval": True},
    }


def test_single_missing_document():
    result = build_case_result(make_case())
    assert [d["requirement_id"] for d in result["missing_documents"]] == ["REQ-001"]
    assert is_rfi_required(result)


def test_present_documents_excluded_from_missing():
    result = build_case_result(load_fixture("matched_incomplete"))
    names = [d["document_name"] for d in result["missing_documents"]]
    assert "Discharge Summary" not in names


def test_missing_reason_uses_neutral_fallback():
    case = make_case()
    del case["completeness"]["requirements"][0]["reason"]
    result = build_case_result(case)
    assert result["missing_documents"][0]["reason"] == DEFAULT_REASON


def test_source_reference_omitted_when_not_supplied():
    result = build_case_result(make_case())
    assert "source_reference" not in result["missing_documents"][0]


def test_scenario_c_no_match_ignores_incomplete_completeness():
    result = build_case_result(load_fixture("no_match"))
    assert result["overall_status"] == "PACKAGE_NOT_MATCHED"
    assert result["selected_package_code"] is None
    assert result["missing_documents"] == []
    assert result["recommended_not_mandatory"] == []
    assert result["rfi"] is None
    assert result["review_note"].startswith("Package matching was unsuccessful")
    assert not is_rfi_required(result)


def test_missing_recommended_field_becomes_empty_list():
    assert build_case_result(make_case())["recommended_not_mandatory"] == []


def test_empty_recommended_list_preserved():
    case = make_case()
    case["completeness"]["recommended_not_mandatory"] = []
    assert build_case_result(case)["recommended_not_mandatory"] == []


def test_multiple_recommended_documents_preserved_and_never_mandatory():
    case = make_case()
    case["completeness"]["recommended_not_mandatory"] = ["ECG", "USG", "Consent"]
    result = build_case_result(case)
    assert result["recommended_not_mandatory"] == ["ECG", "USG", "Consent"]
    assert all(d["document_name"] not in ("ECG", "USG", "Consent")
               for d in result["missing_documents"])


def test_recommended_documents_do_not_change_complete_status():
    case = load_fixture("matched_complete")
    case["completeness"]["recommended_not_mandatory"] = ["A", "B", "C"]
    assert build_case_result(case)["overall_status"] == "COMPLETE"


def test_invalid_case_raises_with_all_errors():
    case = make_case(package_match={"status": "BAD"})
    with pytest.raises(CaseValidationError) as info:
        build_case_result(case)
    assert info.value.errors


def test_input_is_not_mutated():
    import copy
    case = make_case()
    snapshot = copy.deepcopy(case)
    build_case_result(case)
    assert case == snapshot
