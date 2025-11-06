import os
import uuid
from typing import Any, Dict, List

import pytest

# Import helpers and sheet append from the agent
from actions.actions import (
    _parse_budget,
    _parse_timeline_months,
    _score_lead,
    _select_persona,
    _compliance_check,
    _append_to_sheet,
)

# Google API (available in action_server image)
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build

# Header schema for A1:U1 (21 columns)
HEADERS = [
    "timestamp_utc",
    "company_name",
    "website",
    "industry",
    "company_size",
    "budget_raw",
    "budget_monthly_usd",
    "budget_quarterly_usd",
    "timeline_raw",
    "timeline_months",
    "use_case",
    "preferred_stack",
    "region",
    "contact_name",
    "email",
    "phone",
    "disallowed_industry",
    "disallowed_term",
    "lead_status",
    "persona_id",
    "meeting_link",
]


# -------------------------
# Unit tests: parsing/scoring/routing/compliance
# -------------------------

def test_parse_budget_variants():
    b1 = _parse_budget("$30k per quarter")
    assert b1["quarterly_usd"] == 30000
    assert b1["monthly_usd"] == 10000

    b2 = _parse_budget("$20k/mo")
    assert b2["monthly_usd"] == 20000
    assert b2["quarterly_usd"] == 60000

    b3 = _parse_budget("$120000 per year")
    assert b3["monthly_usd"] == 10000
    assert b3["quarterly_usd"] == 30000

    b4 = _parse_budget("30k")
    assert b4["quarterly_usd"] == 30000 or b4["monthly_usd"] == 30000


def test_parse_timeline_months():
    assert _parse_timeline_months("6 weeks") in (1, 2)  # rounded to ~1-2 months
    assert _parse_timeline_months("2 months") == 2
    assert _parse_timeline_months("3-4 months") in (3, 4)  # average and round
    assert _parse_timeline_months("5") == 5


def test_score_lead_qualified_nurture_disqualified():
    thresholds: Dict[str, Any] = {
        "company_size": {"qualified_min": 50, "nurture_min": 10},
        "budget": {"qualified_monthly_min": 5000, "qualified_quarterly_min": 20000},
        "timeline_months": {"qualified_max": 3, "nurture_max": 6},
    }

    # Qualified case
    budget_info = {"monthly_usd": 10000, "quarterly_usd": 30000, "raw": "$30k/quarter"}
    status = _score_lead(size=60, budget=budget_info, months=2, thresholds=thresholds, disallowed=False)
    assert status == "qualified"

    # Nurture case (timeline a bit longer)
    status = _score_lead(size=60, budget=budget_info, months=5, thresholds=thresholds, disallowed=False)
    assert status == "nurture"

    # Disqualified by policy
    status = _score_lead(size=100, budget=budget_info, months=1, thresholds=thresholds, disallowed=True)
    assert status == "disqualified"


def test_select_persona_routing():
    routing_keywords = {
        "ahsan": ["angular", "frontend", "ai"],
        "siraj": ["backend", "react native", "flutter"],
        "yawar": ["salesforce", "pm", "ba"],
    }
    assert _select_persona("Angular/Frontend/AI", "support bot", routing_keywords) == "ahsan"
    assert _select_persona("Backend", "mobile app (React Native)", routing_keywords) == "siraj"
    # Fallback when no keyword match: if contains web/ai choose ahsan, else yawar
    assert _select_persona(None, "crm migration salesforce", routing_keywords) == "yawar"


def test_compliance_check():
    disallowed = ["Alcohol", "Adult", "Dating", "Gambling", "Usury"]
    bad, term = _compliance_check("Adult entertainment", disallowed)
    assert bad and term.lower() == "adult"

    ok, term = _compliance_check("SaaS", disallowed)
    assert not ok and term is None


# -------------------------
# Integration: Sheets append on Leads_Test
# -------------------------

def _get_sheets_service():
    sid = os.getenv("SPREADSHEET_ID")
    creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    assert sid and creds_path, "SPREADSHEET_ID/GOOGLE_APPLICATION_CREDENTIALS must be set"
    scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
    creds = Credentials.from_service_account_file(creds_path, scopes=scopes)
    svc = build("sheets", "v4", credentials=creds, cache_discovery=False)
    return sid, svc


def _ensure_headers(tab: str) -> None:
    """Ensure the tab has the exact A1:U1 header row before appends."""
    sid, svc = _get_sheets_service()
    # Clear entire row 1 to remove any legacy header drift like S1:... then write A1:U1
    svc.spreadsheets().values().batchClear(
        spreadsheetId=sid,
        body={"ranges": [f"{tab}!A1:AZ1"]},
    ).execute()
    svc.spreadsheets().values().update(
        spreadsheetId=sid,
        range=f"{tab}!A1:U1",
        valueInputOption="RAW",
        body={"values": [HEADERS]},
    ).execute()


def _find_row_with_marker(svc, sid: str, tab: str, marker: str) -> List[str]:
    rng = f"{tab}!A1:AZ200"
    vals = svc.spreadsheets().values().get(spreadsheetId=sid, range=rng).execute().get("values", [])
    for row in vals:
        if any((marker in str(c)) for c in row):
            return row
    return []


def test_sheets_append_on_leads_test_aligned():
    # Use a non-destructive tab
    os.environ["SHEET_TAB"] = "Leads_Test"
    _ensure_headers("Leads_Test")

    # Generate a unique marker and build a 21-column row (aligned with header A:U)
    marker = f"TEST_ROW_{uuid.uuid4().hex[:8]}"
    row = [
        "1970-01-01T00:00:00Z",          # timestamp_utc
        f"{marker} Co",                  # company_name
        "marker.example.com",            # website
        "SaaS",                          # industry
        "42",                            # company_size
        "$30k per quarter",              # budget_raw
        "10000",                         # budget_monthly_usd
        "30000",                         # budget_quarterly_usd
        "2 months",                      # timeline_raw
        "2",                             # timeline_months
        "support bot",                   # use_case
        "Angular/Frontend/AI",           # preferred_stack
        "EU",                            # region
        "Test User",                     # contact_name
        "test@example.com",              # email
        "+49 000 000",                   # phone
        "no",                            # disallowed_industry
        "",                              # disallowed_term
        "qualified",                     # lead_status
        "ahsan",                         # persona_id
        "https://calendar.example.com",  # meeting_link
    ]
    assert len(row) == 21

    # Append
    ok, err = _append_to_sheet(row)
    assert ok, f"Append failed: {err}"

    # Verify alignment by reading back values and ensuring the marker row starts near column A
    sid, svc = _get_sheets_service()
    found = _find_row_with_marker(svc, sid, os.getenv("SHEET_TAB", "Leads_Test"), marker)
    assert found, "Appended row not found in first 200 rows of Leads_Test"

    # Ensure that the found row begins with timestamp and marker appears in second cell or early columns
    # Sheets API trims trailing empties, but order must be correct at the front.
    assert found[0] in ("1970-01-01T00:00:00Z", row[0])
    assert any(marker in c for c in found[:5]), f"Marker not in early columns: {found[:5]}"


if __name__ == "__main__":
    # Allow running this file directly if needed
    pytest.main(["-q", __file__])
