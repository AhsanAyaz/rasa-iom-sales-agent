import os
import sys
from typing import Optional

from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError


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


def get_service(spreadsheet_id: str, creds_path: str):
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(creds_path, scopes=scopes)
    return build("sheets", "v4", credentials=creds, cache_discovery=False)


def get_sheet_metadata(service, spreadsheet_id: str):
    return service.spreadsheets().get(spreadsheetId=spreadsheet_id).execute()


def ensure_sheet_exists(service, spreadsheet_id: str, sheet_title: str) -> int:
    """Ensure a sheet with 'sheet_title' exists; return its sheetId."""
    meta = get_sheet_metadata(service, spreadsheet_id)
    for sh in meta.get("sheets", []):
        props = sh.get("properties", {})
        if props.get("title") == sheet_title:
            return int(props.get("sheetId"))
    # Create the sheet
    body = {
        "requests": [
            {
                "addSheet": {
                    "properties": {
                        "title": sheet_title,
                        "gridProperties": {"rowCount": 1000, "columnCount": 30},
                    }
                }
            }
        ]
    }
    resp = service.spreadsheets().batchUpdate(
        spreadsheetId=spreadsheet_id, body=body
    ).execute()
    add_resp = resp.get("replies", [{}])[0].get("addSheet", {}).get("properties", {})
    return int(add_resp.get("sheetId"))


def write_headers(service, spreadsheet_id: str, sheet_title: str):
    """Write headers to A1:U1 exactly in order."""
    range_name = f"{sheet_title}!A1:U1"
    body = {"values": [HEADERS]}
    service.spreadsheets().values().update(
        spreadsheetId=spreadsheet_id,
        range=range_name,
        valueInputOption="RAW",
        body=body,
    ).execute()


def freeze_top_row(service, spreadsheet_id: str, sheet_id: int):
    body = {
        "requests": [
            {
                "updateSheetProperties": {
                    "properties": {"sheetId": sheet_id, "gridProperties": {"frozenRowCount": 1}},
                    "fields": "gridProperties.frozenRowCount",
                }
            }
        ]
    }
    service.spreadsheets().batchUpdate(spreadsheetId=spreadsheet_id, body=body).execute()


def main():
    spreadsheet_id = os.getenv("SPREADSHEET_ID")
    sheet_title = os.getenv("SHEET_TAB", "Leads")
    creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")

    if not spreadsheet_id or not creds_path:
        print("Missing SPREADSHEET_ID or GOOGLE_APPLICATION_CREDENTIALS", file=sys.stderr)
        sys.exit(1)

    print(f"[init_sheet] Using sheet={spreadsheet_id} tab={sheet_title} creds={creds_path}", flush=True)

    try:
        service = get_service(spreadsheet_id, creds_path)
        sheet_id = ensure_sheet_exists(service, spreadsheet_id, sheet_title)
        write_headers(service, spreadsheet_id, sheet_title)
        freeze_top_row(service, spreadsheet_id, sheet_id)
        print("[init_sheet] Header written A1:U1 and first row frozen.", flush=True)
    except HttpError as he:
        print(f"[init_sheet] HttpError: {getattr(he, 'status_code', None)}", file=sys.stderr, flush=True)
        print(f"[init_sheet] Content: {getattr(he, 'content', None)}", file=sys.stderr, flush=True)
        raise
    except Exception as e:
        print(f"[init_sheet] Error: {e}", file=sys.stderr, flush=True)
        raise


if __name__ == "__main__":
    main()
