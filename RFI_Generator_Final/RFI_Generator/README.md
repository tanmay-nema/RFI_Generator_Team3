# RFI Generator

Sprint 2 module of the **AI-Assisted Prior Authorization & Fraud Intelligence System**.

## 1. Objective
Reads Team 2's package-matching and document-completeness JSON and produces, **per patient case**:
- a structured JSON result, and
- an HTML **Request for Information (RFI) draft** when mandatory documents are missing.

RFIs are **drafts only**. They are never sent automatically, and every one carries a
"human approval required" banner and `requires_human_approval: true` in its JSON.
The module has no Supabase, Django REST Framework, API, authentication or sending code.

## 2. Folder structure
```
RFI_Generator/
├── input/                  <- put Team 2 .json files here
├── services/
│   ├── input_validator.py  structure validation + consistency checks
│   ├── rfi_generator.py    business logic, builds the JSON result
│   └── html_generator.py   fills the HTML template (escapes every value)
├── templates/rfi_template.html
├── output/
│   ├── json_output/        one JSON per case
│   └── html_output/        one HTML per RFI-required case
├── tests/                  pytest suite + independent fixtures/
├── main.py                 entry point (file discovery and writing only)
├── requirements.txt
└── README.md
```

## 3. Python and dependencies
Python 3.10+. Dependencies: `pytest` (tests) and `tzdata` (timezone data, needed on Windows
for Asia/Kolkata). Templating uses the standard library `string.Template`
(no extra dependency; the template is plain HTML and all escaping is done in Python).

## 4-5. Virtual environment and install
```
python -m venv .venv
```
Windows PowerShell: `.\.venv\Scripts\Activate.ps1`
macOS / Linux: `source .venv/bin/activate`
```
pip install -r requirements.txt
```

## 6-9. Run it
Place Team 2 files in `input/` (a file may hold one case object or an array of cases), then:
```
python main.py
```
- JSON results: `output/json_output/<case_number>.json` (falls back to `case_id`)
- HTML RFI drafts: `output/html_output/<case_number>.html` (only for RFI-required cases)

File names are sanitised and made unique (`C001`, `C001_2`, ...). Input files are never modified.
Optional: `python main.py --input-dir other_folder`. Exit code is 0 on success, 1 if any case
or file failed.

**Old outputs are cleaned automatically.** Each run overwrites its own outputs and then deletes
outputs from the *previous* run that were not regenerated (for example after you replace the
input file with a different one). This works through a small hidden file
`.rfi_generated_files.json` in each output folder, which lists only the files this tool created.
Input files and any other file you put in the output folders are never deleted. Nothing is
cleaned up if no `.json` input file is found (e.g. wrong folder). Files produced by versions
before this feature have no record, so delete those once by hand.

## 10. Tests
```
pytest -v
```
Tests use `tests/fixtures/` and temporary directories only; they never touch `input/`.

## 11. The three scenarios
| Package | Completeness | `overall_status` | HTML RFI |
|---|---|---|---|
| MATCHED | COMPLETE | `COMPLETE` | No (`rfi: null`) |
| MATCHED | INCOMPLETE | `RFI_REQUIRED` | Yes, one consolidated letter |
| NO_MATCH | anything | `PACKAGE_NOT_MATCHED` | No, plus a manual-review note |

NO_MATCH always wins: `selected_package_code` is null, completeness is ignored, and no missing
documents or recommendations are produced. Only `MISSING` requirements are listed; a missing
reason becomes "Reason not provided by package verification output."

Invalid cases (bad status, duplicate requirement IDs, COMPLETE with a MISSING item, INCOMPLETE
with none, wrong types, ...) are reported with file name and case ID and are **not** auto-corrected.
Other valid cases in the same file are still processed.

## 12. Recommended (non-mandatory) documents
`recommended_not_mandatory` is optional (treated as empty when absent) and must be a list of
non-empty strings. It is copied to the JSON separately and shown in its own labelled table in
the letter. It is never counted as mandatory and never changes completeness. If empty or absent,
the whole section is hidden. For NO_MATCH cases it is set to `[]`.

## 13. Calling it from another Python module
```python
from services.rfi_generator import build_case_result, is_rfi_required
from services.html_generator import render_rfi_html

result = build_case_result(case_dict)      # raises CaseValidationError (.errors) if invalid
html = render_rfi_html(result) if is_rfi_required(result) else None

# or process a whole folder
from main import process_input_directory
summary = process_input_directory(input_dir, json_dir, html_dir)
```
