import os
import json
import traceback
from datetime import datetime

from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError


# Shared schema for A:U to anchor headers for debug appends as well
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


def _ensure_tab_and_headers(service, spreadsheet_id: str, sheet_tab: str) -> None:
    # Ensure target tab exists
    meta = service.spreadsheets().get(spreadsheetId=spreadsheet_id).execute()
    sheets = meta.get("sheets", []) or []
    sheet_id = None
    for sh in sheets:
        props = (sh.get("properties") or {})
        if props.get("title") == sheet_tab:
            try:
                sid_val = props.get("sheetId")
                sheet_id = int(sid_val) if sid_val is not None else None
            except Exception:
                sheet_id = None
            break
    if sheet_id is None:
        resp = service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={
                "requests": [
                    {
                        "addSheet": {
                            "properties": {"title": sheet_tab, "gridProperties": {"rowCount": 1000, "columnCount": 30}}
                        }
                    }
                ]
            },
        ).execute()
        sid_val = resp.get("replies", [{}])[0].get("addSheet", {}).get("properties", {}).get("sheetId")
        try:
            sheet_id = int(sid_val) if sid_val is not None else None
        except Exception:
            sheet_id = None

    # Ensure headers in A1:U1
    rng = f"{sheet_tab}!A1:U1"
    vals = service.spreadsheets().values().get(spreadsheetId=spreadsheet_id, range=rng).execute().get("values", [])
    need_write = True
    if vals and len(vals[0]) == len(HEADERS):
        existing = [str(c).strip() for c in vals[0]]
        if existing == HEADERS:
            need_write = False
    if need_write:
        service.spreadsheets().values().update(
            spreadsheetId=spreadsheet_id, range=rng, valueInputOption="RAW", body={"values": [HEADERS]}
        ).execute()

    # Freeze top row
    if sheet_id is not None:
        try:
            service.spreadsheets().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={
                    "requests": [
                        {
                            "updateSheetProperties": {
                                "properties": {"sheetId": sheet_id, "gridProperties": {"frozenRowCount": 1}},
                                "fields": "gridProperties.frozenRowCount",
                            }
                        }
                    ]
                },
            ).execute()
        except Exception:
            pass


def main():
    sid = os.getenv("SPREADSHEET_ID")
    tab = os.getenv("SHEET_TAB", "Leads")
    cred = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")

    print("ENV:", {"SPREADSHEET_ID": sid, "SHEET_TAB": tab, "GOOGLE_APPLICATION_CREDENTIALS": cred}, flush=True)
    print("Creds file exists:", os.path.exists(cred or ""), flush=True)

    try:
        scopes = [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ]
        creds = Credentials.from_service_account_file(cred, scopes=scopes)
        service = build("sheets", "v4", credentials=creds, cache_discovery=False)
        # Ensure debug writes cannot corrupt the table structure
        _ensure_tab_and_headers(service, sid, tab)
        body = {"values": [[
            "DEBUG", "container test append", sid, tab, datetime.utcnow().isoformat()
        ]]}
        resp = service.spreadsheets().values().append(
            spreadsheetId=sid,
            range=f"{tab}!A1:U1",
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body=body,
        ).execute()
        print("APPEND_OK:", json.dumps(resp), flush=True)
    except HttpError as he:
        status = getattr(getattr(he, "resp", None), "status", None)
        content = he.content.decode("utf-8", errors="ignore") if isinstance(getattr(he, "content", None), (bytes, bytearray)) else getattr(he, "content", None)
        print("APPEND_HTTP_ERR status:", status, flush=True)
        print("APPEND_HTTP_ERR content:", content, flush=True)
        traceback.print_exc()
    except Exception as e:
        print("APPEND_ERR:", repr(e), flush=True)
        traceback.print_exc()


if __name__ == "__main__":
    main()
