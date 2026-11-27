import json

import pytest

from services.input_validator import (InputFileError, load_cases_from_file,
                                      validate_case)
from tests.helpers import load_fixture, make_case


def test_valid_fixtures_have_no_errors():
    for name in ("matched_complete", "matched_incomplete", "no_match"):
        assert validate_case(load_fixture(name)) == []


def test_single_object_root_is_accepted(tmp_path):
    path = tmp_path / "one.json"
    path.write_text(json.dumps(make_case()), encoding="utf-8")
    assert len(load_cases_from_file(path)) == 1


def test_array_root_is_accepted():
    path = __import__("tests.helpers", fromlist=["FIXTURES"]).FIXTURES / "multiple_cases.json"
    assert len(load_cases_from_file(path)) == 3


def test_malformed_json_gives_clear_error(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(InputFileError, match="invalid JSON"):
        load_cases_from_file(path)


def test_scalar_root_rejected(tmp_path):
    path = tmp_path / "scalar.json"
    path.write_text("42", encoding="utf-8")
    with pytest.raises(InputFileError, match="root must be"):
        load_cases_from_file(path)


def test_non_object_case_rejected():
    assert validate_case("nope") == ["case must be a JSON object"]


def test_missing_metadata_reported():
    case = make_case()
    del case["hospital_name"]
    assert any("hospital_name" in e for e in validate_case(case))


def test_missing_recommended_field_is_valid():
    assert "recommended_not_mandatory" not in make_case()["completeness"]
    assert validate_case(make_case()) == []


def test_empty_recommended_list_is_valid():
    case = make_case()
    case["completeness"]["recommended_not_mandatory"] = []
    assert validate_case(case) == []


@pytest.mark.parametrize("bad", ["ECG", [""], ["ok", 5], [None], None, {"a": 1}])
def test_invalid_recommended_type_rejected(bad):
    case = make_case()
    case["completeness"]["recommended_not_mandatory"] = bad
    assert any("recommended_not_mandatory" in e for e in validate_case(case))


def test_missing_reason_is_allowed():
    case = make_case()
    del case["completeness"]["requirements"][0]["reason"]
    assert validate_case(case) == []


def test_duplicate_requirement_ids_rejected():
    case = make_case()
    case["completeness"]["requirements"][1]["requirement_id"] = "REQ-001"
    assert any("duplicate requirement_id 'REQ-001'" in e for e in validate_case(case))


def test_complete_with_missing_requirement_rejected():
    case = make_case()
    case["completeness"]["status"] = "COMPLETE"
    assert any("COMPLETE but" in e for e in validate_case(case))


def test_incomplete_without_missing_requirement_rejected():
    case = make_case()
    case["completeness"]["requirements"][0]["status"] = "PRESENT"
    assert any("INCOMPLETE but no requirement" in e for e in validate_case(case))


def test_invalid_package_status_rejected():
    case = make_case()
    case["package_match"]["status"] = "MAYBE"
    assert any("package_match.status" in e for e in validate_case(case))


@pytest.mark.parametrize("code", [None, "", "  "])
def test_matched_without_package_code_rejected(code):
    case = make_case()
    case["package_match"]["selected_package_code"] = code
    assert any("selected_package_code is required" in e for e in validate_case(case))


def test_no_match_with_package_code_rejected():
    case = make_case(package_match={"status": "NO_MATCH", "selected_package_code": "SE020"})
    assert any("must be null" in e for e in validate_case(case))


def test_matched_requires_completeness_object():
    case = make_case()
    del case["completeness"]
    assert any("completeness" in e for e in validate_case(case))


def test_invalid_requirement_fields_reported():
    case = make_case()
    case["completeness"]["requirements"][0] = {"document_name": "", "status": "??"}
    errors = validate_case(case)
    assert any("requirement_id" in e for e in errors)
    assert any("document_name" in e for e in errors)
    assert any("status must be one of" in e for e in errors)
