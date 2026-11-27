"""HTML RFI letter generation. Every dynamic value is escaped with html.escape."""
from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path
from string import Template
from typing import Any
from zoneinfo import ZoneInfo

from services.rfi_generator import is_rfi_required

TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "templates" / "rfi_template.html"
TIMEZONE_NAME = "Asia/Kolkata"

_RECOMMENDED_SECTION = Template(
    """<section class="section recommended">
    <h2>Additional Recommended Documents (Non-Mandatory)</h2>
    <p class="note">The following documents are recommended for additional clinical reference and claim documentation support. These are not mandatory package requirements.</p>
    <table>
      <thead><tr><th class="sno">S.No.</th><th>Recommended Document</th></tr></thead>
      <tbody>
$rows
      </tbody>
    </table>
  </section>"""
)


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def build_mandatory_rows(missing_documents: list[dict]) -> str:
    """One <tr> per mandatory missing document (S.No., name, reason)."""
    return "\n".join(
        f"        <tr><td class=\"sno\">{number}</td>"
        f"<td>{_esc(doc['document_name'])}</td>"
        f"<td>{_esc(doc['reason'])}</td></tr>"
        for number, doc in enumerate(missing_documents, start=1)
    )


def build_recommended_section(recommended: list[str]) -> str:
    """The whole recommended section, or '' when there is nothing to show."""
    if not recommended:
        return ""
    rows = "\n".join(
        f"        <tr><td class=\"sno\">{number}</td><td>{_esc(name)}</td></tr>"
        for number, name in enumerate(recommended, start=1)
    )
    return _RECOMMENDED_SECTION.substitute(rows=rows)


def format_generated_at(moment: datetime | None = None) -> str:
    """Date and time in Asia/Kolkata, generated in Python (never JavaScript)."""
    tz = ZoneInfo(TIMEZONE_NAME)
    moment = moment.astimezone(tz) if moment else datetime.now(tz)
    return moment.strftime("%d %B %Y, %I:%M %p IST")


def render_rfi_html(
    result: dict[str, Any],
    generated_at: datetime | None = None,
    template_path: Path = TEMPLATE_PATH,
) -> str:
    """Render the RFI letter for a case result whose status is RFI_REQUIRED."""
    if not is_rfi_required(result):
        raise ValueError("an RFI letter can only be generated for RFI_REQUIRED cases")
    template = Template(Path(template_path).read_text(encoding="utf-8"))
    return template.substitute(
        generated_at=_esc(format_generated_at(generated_at)),
        hospital_name=_esc(result["hospital_name"]),
        case_reference=_esc(result.get("case_number") or result["case_id"]),
        medication_number=_esc(result["medication_number"]),
        package_code=_esc(result["selected_package_code"]),
        diagnosis=_esc(result["diagnosis"]),
        procedure=_esc(result["procedure"]),
        subject=_esc(result["rfi"]["subject"]),
        mandatory_rows=build_mandatory_rows(result["missing_documents"]),
        recommended_section=build_recommended_section(result["recommended_not_mandatory"]),
    )
