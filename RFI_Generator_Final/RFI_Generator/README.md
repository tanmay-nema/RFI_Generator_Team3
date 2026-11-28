# RFI Generator - Supabase Integrated

Sprint 2 module of the **AI-Assisted Prior Authorization & Fraud Intelligence System**.

## 1. What this version does

The default execution path is now database-driven:

1. Reads completed cases from `public.claims_cases`.
2. Reads the Team 2 output at `case_audit_summary -> sprint2_team2 -> output`.
3. Passes the adapted case into Tanmay's existing RFI business logic.
4. Generates a structured RFI JSON result and, when required, an HTML draft.
5. Upserts the input snapshot and outputs into `public.rfi_records`.

The original validation, RFI decision logic and HTML rendering functions in `services/input_validator.py`, `services/rfi_generator.py` and `services/html_generator.py` are preserved. `services/team2_adapter.py` is an integration layer for Team 2's persisted JSON contract.

**RFI documents are drafts only. Nothing is sent automatically; human approval is required.**

## 2. Exact database contract

### Input written by Subteam 2

Table: `public.claims_cases`

Row key: `case_id` (the real UUID from the table)

JSONB path:

```text
claims_cases.case_audit_summary.sprint2_team2.output
```

The value at `output` must be the JSON object produced by Team 2's `to_output(result, case_row.get("case_id"))` function. The surrounding `sprint2_team2` object may also contain engine metadata, `selected_package`, `written_columns`, etc. The RFI module reads only its `output` member as the agreed input contract.

### Output written by this RFI module

Table: `public.rfi_records`

| Column | Content |
|---|---|
| `case_id` | Same actual UUID as `claims_cases.case_id` |
| `team2_input_payload` | Exact Team 2 `output` JSON snapshot |
| `rfi_payload` | Structured RFI result from Tanmay's generator |
| `rfi_html` | HTML RFI draft; `NULL` when no letter is needed |
| `matched_package_code` | Selected package code, if available |
| `match_status` | Team 2 package status in lowercase |
| `confidence_score` | Selected package confidence when available; otherwise `NULL` |
| `rfi_status` | `complete`, `missing_documents`, or `uncertain` |
| `missing_documents` | Array of missing document names |
| `rfi_message` | RFI subject or manual-review note |

The row is upserted on `case_id`, so rerunning a case updates its single current RFI record. The complete Team 2 input snapshot is retained separately from the generated RFI output.

## 3. Apply database migrations

Run these SQL files in order in the Supabase SQL Editor (or your migration runner):

1. `database/migrations/002_create_rfi_records.sql`
2. `database/migrations/003_add_team2_input_and_rfi_html.sql`

Migration 003 adds `team2_input_payload` and `rfi_html` to the existing Member 2 table. Both statements use `IF NOT EXISTS` and can be safely re-run.

## 4. Configure environment

Create a `.env` file in this project folder using `.env.example` as a guide:

```env
SUPABASE_URL=https://YOUR_PROJECT.supabase.co
SUPABASE_SERVICE_KEY=YOUR_SERVICE_ROLE_KEY
```

`SUPABASE_SERVICE_KEY` is the preferred variable name because it matches Subteam 2's `db_runner.py`. For compatibility, `SUPABASE_SERVICE_ROLE_KEY` and `SUPABASE_KEY` are also accepted.

**Security:** This code must run only in a trusted backend/server environment. Never expose the service-role key in browser/frontend code or commit the real `.env` file.

## 5. Install dependencies

Python 3.10+ is recommended.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

## 6. Run the database-driven pipeline

Default command reads from Supabase and writes to `rfi_records`:

```bash
python main.py
```

Process one real Supabase case UUID:

```bash
python main.py --case-id YOUR-REAL-CASE-UUID
```

Process a limited number of ready cases:

```bash
python main.py --limit 5
```

Validate and generate in memory without saving anything:

```bash
python main.py --dry-run --limit 5
```

The pipeline only considers rows with `pipeline_stage = 'COMPLETED'` and a dictionary at `case_audit_summary.sprint2_team2.output`. Cases without Team 2 output are not treated as ready.

## 7. Conservative status handling

Team 2's current engine uses statuses that are not identical to the original RFI input contract. The adapter handles them conservatively:

- `MATCHED` + `INCOMPLETE`: runs the RFI generator. `EXPIRED` requirements are treated as missing evidence and the reason records that the document is expired.
- `NO_MATCH`, `AMBIGUOUS`, `NEEDS_REVIEW`: uses Tanmay's existing no-match/manual-review branch. It does not create an RFI asking for documents when the package itself is unconfirmed.
- `KNOWN_REQUIREMENTS_MET`: skipped. It is **not** relabelled as `COMPLETE`, because Team 2's engine says package-specific treatment guidelines have not yet been loaded.
- Completeness or individual requirements marked `NEEDS_REVIEW`, and `NOT_CHECKED`: skipped for human review rather than silently converted into missing/complete.

Skipped cases are listed in the console summary and are not written as misleading RFI results. When the project adopts a formally approved review-status output contract, the adapter can be extended.

If an optional field such as MRN or hospital name is absent, a transparent “Not provided” display value is used; no identifier or clinical fact is invented. The original Team 2 input remains in `team2_input_payload`.

## 8. Offline folder mode (for development only)

The existing file-based mode is retained for Tanmay's original tests and offline demos. It is no longer the default production path.

```bash
python main.py --source folder
python main.py --source folder --input-dir another_folder
```

It reads JSON from `input/` and writes local files under `output/`.

## 9. Tests

```bash
pytest -v
```

The original unit tests remain, and `tests/test_supabase_pipeline.py` uses a fake in-memory Supabase client to test database flow without requiring project credentials or writing to a live database.
