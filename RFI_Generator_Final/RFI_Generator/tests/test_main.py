"""Filesystem tests: always use pytest tmp_path, never the runtime input/ folder."""
import json
import shutil

from main import MANIFEST_NAME, process_input_directory, sanitize_filename, unique_stem
from tests.helpers import FIXTURES, make_case


def visible(directory):
    """Output files only; hidden bookkeeping files (.gitkeep, manifest) are ignored."""
    return sorted(p.name for p in directory.iterdir() if not p.name.startswith("."))


def _run(tmp_path, *fixture_names):
    input_dir = tmp_path / "in"
    input_dir.mkdir()
    for name in fixture_names:
        shutil.copy(FIXTURES / f"{name}.json", input_dir / f"{name}.json")
    out_json, out_html = tmp_path / "out" / "json", tmp_path / "out" / "html"
    summary = process_input_directory(input_dir, out_json, out_html)
    return summary, input_dir, out_json, out_html


def test_single_object_input_file(tmp_path):
    summary, _, out_json, out_html = _run(tmp_path, "matched_incomplete")
    assert (summary.total_cases, summary.successful_cases, summary.failed_cases) == (1, 1, 0)
    assert (out_json / "C002.json").exists() and (out_html / "C002.html").exists()


def test_multiple_cases_create_separate_files(tmp_path):
    summary, _, out_json, out_html = _run(tmp_path, "multiple_cases")
    assert visible(out_json) == ["C001.json", "C002.json", "C003.json"]
    assert visible(out_html) == ["C002.html"]
    assert (summary.json_files, summary.html_files) == (3, 1)
    for path in out_json.glob("*.json"):  # one patient per file
        assert isinstance(json.loads(path.read_text(encoding="utf-8")), dict)


def test_complete_and_no_match_get_json_only(tmp_path):
    summary, _, out_json, out_html = _run(tmp_path, "matched_complete", "no_match")
    assert summary.json_files == 2 and summary.html_files == 0
    assert visible(out_html) == []


def test_no_match_incomplete_generates_no_html(tmp_path):
    _, _, _, out_html = _run(tmp_path, "no_match")
    assert visible(out_html) == []


def test_invalid_case_does_not_corrupt_valid_cases(tmp_path):
    summary, _, out_json, out_html = _run(tmp_path, "invalid_input")
    assert (summary.total_cases, summary.successful_cases, summary.failed_cases) == (4, 2, 2)
    assert visible(out_json) == ["OK1.json", "OK2.json"]
    assert visible(out_html) == ["OK1.html"]
    joined = " | ".join(summary.failures)
    assert "invalid_input.json" in joined and "FX-DUP" in joined and "FX-BADSTATUS" in joined
    ok1 = json.loads((out_json / "OK1.json").read_text(encoding="utf-8"))
    assert len(ok1["missing_documents"]) == 2


def test_unparseable_file_reported_and_others_still_processed(tmp_path):
    input_dir = tmp_path / "in"
    input_dir.mkdir()
    (input_dir / "broken.json").write_text("{oops", encoding="utf-8")
    (input_dir / "good.json").write_text(json.dumps(make_case()), encoding="utf-8")
    summary = process_input_directory(input_dir, tmp_path / "j", tmp_path / "h")
    assert len(summary.file_errors) == 1 and "broken.json" in summary.file_errors[0]
    assert summary.successful_cases == 1


def test_input_files_are_untouched(tmp_path):
    _, input_dir, _, _ = _run(tmp_path, "multiple_cases")
    original = (FIXTURES / "multiple_cases.json").read_bytes()
    assert (input_dir / "multiple_cases.json").read_bytes() == original


def test_filename_collisions_are_prevented(tmp_path):
    input_dir = tmp_path / "in"
    input_dir.mkdir()
    cases = [make_case(case_id=f"ID-{i}", case_number="DUP") for i in range(3)]
    (input_dir / "a.json").write_text(json.dumps(cases), encoding="utf-8")
    summary = process_input_directory(input_dir, tmp_path / "j", tmp_path / "h")
    names = visible(tmp_path / "j")
    assert names == ["DUP.json", "DUP_2.json", "DUP_3.json"]
    assert summary.json_files == 3


def test_unsafe_names_are_sanitised_and_confined(tmp_path):
    assert sanitize_filename("../../etc/passwd") == "etc_passwd"
    assert sanitize_filename("a b\\c:d") == "a_b_c_d"
    assert sanitize_filename("CON") == "_CON"
    used: set[str] = set()
    assert unique_stem({"case_number": "///", "case_id": "SP-1"}, used) == "SP-1"
    assert unique_stem({"case_number": None, "case_id": None}, used) == "case"
    input_dir = tmp_path / "in"
    input_dir.mkdir()
    (input_dir / "a.json").write_text(
        json.dumps(make_case(case_number="../../evil")), encoding="utf-8")
    process_input_directory(input_dir, tmp_path / "j", tmp_path / "h")
    assert visible(tmp_path / "j") == ["evil.json"]
    assert not (tmp_path / "evil.json").exists()


def test_old_outputs_removed_when_input_is_replaced(tmp_path):
    input_dir = tmp_path / "in"
    input_dir.mkdir()
    out_json, out_html = tmp_path / "j", tmp_path / "h"
    big = [make_case(case_id=f"B-{i}", case_number=f"BIG{i}") for i in range(12)]
    (input_dir / "team2.json").write_text(json.dumps(big), encoding="utf-8")
    first = process_input_directory(input_dir, out_json, out_html)
    assert (first.json_files, first.html_files, first.stale_removed) == (12, 12, 0)

    # replace the input file with a smaller, different one
    (input_dir / "team2.json").write_text(
        json.dumps([make_case(case_id="N-1", case_number="NEW1")]), encoding="utf-8")
    second = process_input_directory(input_dir, out_json, out_html)
    assert visible(out_json) == ["NEW1.json"]
    assert visible(out_html) == ["NEW1.html"]
    assert second.stale_removed == 24


def test_stale_html_removed_when_case_no_longer_needs_rfi(tmp_path):
    input_dir = tmp_path / "in"
    input_dir.mkdir()
    out_json, out_html = tmp_path / "j", tmp_path / "h"
    (input_dir / "a.json").write_text(json.dumps(make_case()), encoding="utf-8")
    process_input_directory(input_dir, out_json, out_html)
    assert visible(out_html) == ["T001.html"]
    complete = make_case()
    complete["completeness"] = {"status": "COMPLETE", "requirements": []}
    (input_dir / "a.json").write_text(json.dumps(complete), encoding="utf-8")
    process_input_directory(input_dir, out_json, out_html)
    assert visible(out_json) == ["T001.json"] and visible(out_html) == []


def test_cleanup_never_touches_files_it_did_not_generate(tmp_path):
    input_dir = tmp_path / "in"
    input_dir.mkdir()
    out_json, out_html = tmp_path / "j", tmp_path / "h"
    (input_dir / "a.json").write_text(json.dumps(make_case()), encoding="utf-8")
    process_input_directory(input_dir, out_json, out_html)
    (out_json / "notes.txt").write_text("mine", encoding="utf-8")
    (out_json / "manual.json").write_text("{}", encoding="utf-8")
    (input_dir / "a.json").write_text(
        json.dumps(make_case(case_number="OTHER")), encoding="utf-8")
    process_input_directory(input_dir, out_json, out_html)
    assert visible(out_json) == ["OTHER.json", "manual.json", "notes.txt"]
    assert (input_dir / "a.json").exists()


def test_no_cleanup_when_no_input_files_found(tmp_path):
    input_dir = tmp_path / "in"
    input_dir.mkdir()
    out_json, out_html = tmp_path / "j", tmp_path / "h"
    (input_dir / "a.json").write_text(json.dumps(make_case()), encoding="utf-8")
    process_input_directory(input_dir, out_json, out_html)
    (input_dir / "a.json").unlink()
    summary = process_input_directory(input_dir, out_json, out_html)
    assert summary.stale_removed == 0
    assert visible(out_json) == ["T001.json"]


def test_corrupt_or_tampered_manifest_deletes_nothing_unsafe(tmp_path):
    input_dir = tmp_path / "in"
    input_dir.mkdir()
    out_json, out_html = tmp_path / "j", tmp_path / "h"
    out_json.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    (out_json / MANIFEST_NAME).write_text(
        json.dumps({"files": ["../outside.json", "..\\outside.json", ".hidden.json"]}),
        encoding="utf-8")
    (input_dir / "a.json").write_text(json.dumps(make_case()), encoding="utf-8")
    process_input_directory(input_dir, out_json, out_html)
    assert outside.exists()
    (out_json / MANIFEST_NAME).write_text("not json", encoding="utf-8")
    process_input_directory(input_dir, out_json, out_html)
    assert visible(out_json) == ["T001.json"]


def test_many_files_with_one_patient_each(tmp_path):
    """Team 2 may deliver one file per patient; each file gets its own outputs."""
    input_dir = tmp_path / "in"
    input_dir.mkdir()
    cases = [make_case(case_id=f"P-{i}", case_number=f"P{i}") for i in range(1, 4)]
    complete = make_case(case_id="P-4", case_number="P4")
    complete["completeness"] = {"status": "COMPLETE", "requirements": []}
    no_match = make_case(case_id="P-5", case_number="P5",
                         package_match={"status": "NO_MATCH", "selected_package_code": None})
    for case in cases + [complete, no_match]:
        (input_dir / f"patient_{case['case_number']}.json").write_text(
            json.dumps(case), encoding="utf-8")
    summary = process_input_directory(input_dir, tmp_path / "j", tmp_path / "h")
    assert (summary.files_found, summary.total_cases, summary.successful_cases) == (5, 5, 5)
    assert visible(tmp_path / "j") == [f"P{i}.json" for i in range(1, 6)]
    assert visible(tmp_path / "h") == ["P1.html", "P2.html", "P3.html"]
    assert len(list(input_dir.glob("*.json"))) == 5  # inputs untouched
