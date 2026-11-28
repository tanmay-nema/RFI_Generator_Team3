"""Database-driven orchestration for Team 2 output -> RFI result -> rfi_records."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from services.html_generator import render_rfi_html
from services.rfi_generator import CaseValidationError, build_case_result, is_rfi_required
from services.supabase_repository import (
    fetch_team2_case_rows, get_supabase_client, save_rfi_record,
)
from services.team2_adapter import UnsupportedTeam2Result, adapt_team2_output


@dataclass
class DatabaseProcessingSummary:
    cases_found: int = 0
    successful_cases: int = 0
    persisted_cases: int = 0
    failed_cases: int = 0
    skipped_cases: int = 0
    rfi_html_count: int = 0
    failures: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def process_supabase_cases(
    *,
    supabase=None,
    case_ids: list[str] | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    generated_at: datetime | None = None,
) -> DatabaseProcessingSummary:
    """Process ready Team 2 records directly from Supabase.

    In dry-run mode it performs fetch, adaptation, validation and rendering, but
    does not write to ``rfi_records``.
    """
    client = supabase or get_supabase_client()
    rows = fetch_team2_case_rows(client, case_ids=case_ids, limit=limit)
    summary = DatabaseProcessingSummary(cases_found=len(rows))

    for row in rows:
        case_id = row["case_id"]
        label = row.get("case_number") or case_id
        try:
            adapted = adapt_team2_output(
                row["team2_output"],
                database_case_id=case_id,
                database_case_number=row.get("case_number"),
            )
            result = build_case_result(adapted)
            html_text = (
                render_rfi_html(result, generated_at) if is_rfi_required(result) else None
            )
            summary.successful_cases += 1
            if html_text is not None:
                summary.rfi_html_count += 1
            if not dry_run:
                save_rfi_record(
                    client, case_id=case_id, team2_input=row["team2_output"],
                    rfi_result=result, rfi_html=html_text,
                    team2_details=row.get("team2_details"),
                )
                summary.persisted_cases += 1
        except UnsupportedTeam2Result as exc:
            summary.skipped_cases += 1
            summary.skipped.append(f"{label} ({case_id}): {exc}")
        except CaseValidationError as exc:
            summary.failed_cases += 1
            summary.failures.append(f"{label} ({case_id}): validation failed: {'; '.join(exc.errors)}")
        except Exception as exc:
            summary.failed_cases += 1
            summary.failures.append(f"{label} ({case_id}): {type(exc).__name__}: {exc}")

    return summary


def print_database_summary(
    summary: DatabaseProcessingSummary, *, dry_run: bool = False
) -> None:
    print("=" * 60)
    print("RFI Generator - Supabase processing summary")
    print("=" * 60)
    print(f"Ready Team 2 cases found : {summary.cases_found}")
    print(f"Successfully processed  : {summary.successful_cases}")
    print(f"Persisted to rfi_records: {summary.persisted_cases}")
    print(f"HTML RFI drafts created : {summary.rfi_html_count}")
    print(f"Skipped for review/state: {summary.skipped_cases}")
    print(f"Failed cases            : {summary.failed_cases}")
    if dry_run:
        print("DRY RUN: no database records were written.")
    for message in summary.skipped:
        print(f"  SKIPPED - {message}")
    for message in summary.failures:
        print(f"  FAILED  - {message}")
    print("RFI letters are drafts only. Nothing is sent automatically.")
