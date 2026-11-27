from datetime import datetime, timezone

import pytest

from services.html_generator import format_generated_at, render_rfi_html
from services.rfi_generator import build_case_result
from tests.helpers import load_fixture, make_case

FIXED = datetime(2026, 11, 27, 4, 30, tzinfo=timezone.utc)  # 10:00 AM IST


def _html(case):
    return render_rfi_html(build_case_result(case), FIXED)


def test_html_contains_all_mandatory_missing_documents():
    page = _html(load_fixture("matched_incomplete"))
    for text in ("Patient Photograph", "Investigation Report",
                 "Required for patient identification.",
                 "Required supporting investigation document."):
        assert text in page
    assert "Mandatory Documents Required" in page
    assert "Discharge Summary" not in page  # PRESENT document must not appear


def test_recommended_documents_in_separate_table():
    page = _html(load_fixture("matched_incomplete"))
    mandatory, recommended = page.split("Additional Recommended Documents (Non-Mandatory)")
    assert "ECG Report" in recommended and "Signed Surgical Consent" in recommended
    assert "ECG Report" not in mandatory and "Signed Surgical Consent" not in mandatory
    assert "not mandatory package requirements" in recommended
    assert recommended.count("<table>") == 1


@pytest.mark.parametrize("recommended", [None, []])
def test_recommendations_section_hidden_when_absent_or_empty(recommended):
    case = make_case()
    if recommended is not None:
        case["completeness"]["recommended_not_mandatory"] = recommended
    page = _html(case)
    assert "Additional Recommended Documents" not in page
    assert "not mandatory package requirements" not in page
    assert page.count("<table") == 2  # patient details + mandatory only


def test_html_escapes_dynamic_values():
    payload = '<script>alert("x")</script>'
    case = make_case(hospital_name=payload, diagnosis=payload, procedure=payload,
                     medication_number=payload)
    case["completeness"]["requirements"][0].update(document_name=payload, reason=payload)
    case["completeness"]["recommended_not_mandatory"] = [payload]
    page = _html(case)
    assert "<script>" not in page
    assert "&lt;script&gt;" in page


def test_one_rfi_for_multiple_missing_documents():
    page = _html(load_fixture("matched_incomplete"))
    assert page.count("Mandatory Documents Required") == 1
    assert page.count("<html") == 1
    assert page.count('<td class="sno">') == 4  # 2 mandatory + 2 recommended rows


def test_letter_has_required_parts_and_no_draft_banner_or_package_code():
    page = _html(make_case())
    assert "HUMAN APPROVAL REQUIRED" not in page
    assert "Internal use" not in page
    assert "Package Code" not in page
    assert "Kindly submit the requested information" in page
    assert "Pre-Authorization Medical Review Department" in page
    assert "The Medical Co-ordinator" in page


def test_generated_in_python_in_ist_no_javascript():
    page = _html(make_case())
    assert "10:00 AM IST" in page and "27 November 2026" in page
    assert "<script" not in page.lower()
    assert format_generated_at().endswith("IST")


@pytest.mark.parametrize("fixture", ["matched_complete", "no_match"])
def test_html_refused_for_cases_without_rfi(fixture):
    with pytest.raises(ValueError):
        render_rfi_html(build_case_result(load_fixture(fixture)))
