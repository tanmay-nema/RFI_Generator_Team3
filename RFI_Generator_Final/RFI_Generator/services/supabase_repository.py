"""Supabase access for the database-driven RFI pipeline.

Stage 1 corrections (2026-11-28):
- Remove ambiguous SUPABASE_KEY fallback; require an explicitly named backend
  service credential (SUPABASE_SERVICE_KEY or SUPABASE_SERVICE_ROLE_KEY).
- confidence_score now accepted as an explicit parameter (validated numeric or None)
  extracted by the adapter from package_match.confidence_score.  The original Team 2
  JSON is passed as team2_input and stored verbatim — it is never replaced by the
  adapted RFI dict.
- Write the verified case_number to the rfi_records.case_number column.
- Preserve the original Team 2 input JSON (passed through without mutation).
- Upsert on case_id (existing architecture retained).

Integration-fix (2026-11-28):
- save_rfi_record now accepts confidence_score as an explicit separate parameter
  instead of reading it from an internal adapter key embedded in team2_input.
  team2_input is restored to meaning the original Team 2 JSON output, so the
  persisted team2_input_payload is the authentic audit record, not the adapted
  RFI input dict.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any


def get_supabase_client():
    """Create a server-side Supabase client using environment-only credentials.

    Accepted credential variable names (checked in order):
      SUPABASE_SERVICE_KEY       — name used by Team 2's db_runner.py
      SUPABASE_SERVICE_ROLE_KEY  — common Supabase service-role naming

    The generic SUPABASE_KEY fallback has been intentionally removed because it
    may be a publishable/anon key; a backend service must use an explicitly named
    server-side credential to prevent accidental exposure of the wrong key.
    """
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

    url = os.getenv("SUPABASE_URL")
    # Accept only explicitly named backend service credentials.
    key = (
        os.getenv("SUPABASE_SERVICE_KEY")
        or os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    )
    if not url or not key:
        raise RuntimeError(
            "Set SUPABASE_URL and SUPABASE_SERVICE_KEY (or SUPABASE_SERVICE_ROLE_KEY) "
            "in the server-side .env file. "
            "The generic SUPABASE_KEY name is not accepted; use an explicitly named "
            "service/secret credential to prevent accidental use of the anon key."
        )
    try:
        from supabase import create_client
    except ImportError as exc:
        raise RuntimeError(
            "Supabase dependency is missing. Run: pip install -r requirements.txt"
        ) from exc
    return create_client(url, key)


def fetch_team2_case_rows(
    supabase, *, case_ids: list[str] | None = None, limit: int | None = None
) -> list[dict[str, Any]]:
    """Fetch completed cases whose JSONB audit contains a Team 2 ``output`` object."""
    query = (
        supabase.table("claims_cases")
        .select("case_id, case_number, pipeline_stage, case_audit_summary")
        .eq("pipeline_stage", "COMPLETED")
    )
    if case_ids:
        if hasattr(query, "in_"):
            query = query.in_("case_id", case_ids)
    response = query.execute()
    rows = response.data or []
    wanted = set(case_ids or [])

    ready: list[dict[str, Any]] = []
    for row in rows:
        if wanted and str(row.get("case_id")) not in wanted:
            continue
        audit = row.get("case_audit_summary") or {}
        team2 = audit.get("sprint2_team2") if isinstance(audit, dict) else None
        output = team2.get("output") if isinstance(team2, dict) else None
        if not isinstance(output, dict):
            continue
        ready.append({
            "case_id": str(row.get("case_id")),
            "case_number": row.get("case_number"),
            "team2_output": output,
            "team2_details": team2,
        })
        if limit is not None and len(ready) >= limit:
            break
    return ready


def save_rfi_record(
    supabase, *, case_id: str, team2_input: dict[str, Any],
    rfi_result: dict[str, Any], rfi_html: str | None,
    case_number: str | None = None,
    confidence_score: float | None = None,
) -> dict[str, Any]:
    """Upsert input snapshot, structured output and optional HTML for one case.

    Parameters
    ----------
    team2_input:
        The **original** Team 2 JSON object extracted from
        ``claims_cases.case_audit_summary.sprint2_team2.output``.
        Stored verbatim as ``rfi_records.team2_input_payload`` for audit purposes.
        Must never be replaced with the adapted RFI input dict.
    confidence_score:
        Validated numeric confidence (0–1) extracted by the adapter from the real
        Team 2 field ``package_match.confidence_score``, or None when absent.
        Passed as an explicit parameter so the original Team 2 JSON is never
        contaminated with internal adapter keys and so the two objects stay separate.
    case_number:
        Verified case number (db == Team 2 output, confirmed by adapter) written to
        ``rfi_records.case_number``.
    """
    package_match = team2_input.get("package_match") or {}
    raw_match_status = str(package_match.get("status") or "UNKNOWN").lower()

    # confidence_score is an explicit validated parameter — no extraction from team2_input.
    # Defensive guard in case called outside the standard pipeline.
    confidence = confidence_score
    if isinstance(confidence, bool) or (
        confidence is not None and not isinstance(confidence, (int, float))
    ):
        confidence = None

    # team2_input is the original Team 2 JSON — stored verbatim, no stripping needed.
    team2_snapshot = team2_input

    overall = rfi_result.get("overall_status")
    if overall == "RFI_REQUIRED":
        rfi_status = "missing_documents"
        rfi_message = (rfi_result.get("rfi") or {}).get("subject", "Additional documentation required")
    elif overall == "PACKAGE_NOT_MATCHED":
        rfi_status = "uncertain"
        rfi_message = rfi_result.get("review_note", "Manual review required")
    elif overall == "COMPLETE":
        rfi_status = "complete"
        rfi_message = None
    else:
        rfi_status = "uncertain"
        rfi_message = "RFI result requires manual review"

    missing_names = [
        item.get("document_name")
        for item in (rfi_result.get("missing_documents") or [])
        if isinstance(item, dict) and item.get("document_name")
    ]
    record: dict[str, Any] = {
        "case_id": str(case_id),
        "matched_package_code": rfi_result.get("selected_package_code"),
        "match_status": raw_match_status[:30],
        "confidence_score": confidence,
        "rfi_status": rfi_status,
        "missing_documents": missing_names,
        "rfi_message": rfi_message,
        "rfi_payload": rfi_result,
        "team2_input_payload": team2_snapshot,
        "rfi_html": rfi_html,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    # Write the verified case_number to the existing rfi_records.case_number column.
    if case_number is not None:
        record["case_number"] = case_number

    response = (
        supabase.table("rfi_records")
        .upsert(record, on_conflict="case_id")
        .execute()
    )
    if not response.data:
        raise RuntimeError(f"Supabase did not return the saved RFI record for case_id={case_id}")
    return response.data[0]
