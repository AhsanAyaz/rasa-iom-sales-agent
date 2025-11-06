import os
import sys
from typing import List, Tuple
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build


def non_empty_positions(row: List[str]) -> List[int]:
    return [i for i, v in enumerate(row, start=1) if str(v).strip() != ""]


def main() -> None:
    sid = os.getenv("SPREADSHEET_ID")
    tab = os.getenv("SHEET_TAB", "Leads")
    creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    if not sid or not creds_path:
        print("Missing SPREADSHEET_ID or GOOGLE_APPLICATION_CREDENTIALS", file=sys.stderr)
        sys.exit(1)

    print(f"[peek_sheet] Using sheet={sid} tab={tab} creds={creds_path}", flush=True)

    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    creds = Credentials.from_service_account_file(creds_path, scopes=scopes)
    svc = build("sheets", "v4", credentials=creds, cache_discovery=False)

    # Inspect a reasonably wide range to catch any shifted cells
    rng = f"{tab}!A1:AZ50"
    vals = svc.spreadsheets().values().get(spreadsheetId=sid, range=rng).execute().get("values", [])

    for i, row in enumerate(vals, start=1):
        cols = len(row)
        non_empty = non_empty_positions(row)
        preview = " | ".join(str(c) for c in row[:min(cols, 25)])
        print(f"row={i:02d} cols={cols:02d} non_empty_cols={non_empty} -> {preview}")


if __name__ == "__main__":
    main()
