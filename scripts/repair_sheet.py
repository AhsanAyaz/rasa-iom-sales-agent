import os
import sys
from typing import List
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError


def first_non_empty_index(row: List[str]) -> int:
    for i, v in enumerate(row, start=1):
        if str(v).strip() != "":
            return i
    return 0


def compress_left_to_21(row: List[str], shift_left: int) -> List[str]:
    """
    Shift the row left by 'shift_left' positions (to remove ONLY leading empties),
    then take exactly 21 cells preserving internal empties so columns stay aligned
    to the header A:U.
    """
    new: List[str] = []
    n = len(row)
    # shift_left is zero-based count of columns to drop from the left
    for i in range(21):
        src = shift_left + i
        if 0 <= src < n:
            v = row[src]
            new.append("" if v is None else str(v))
        else:
            new.append("")
    return new


def main() -> None:
    sid = os.getenv("SPREADSHEET_ID")
    tab = os.getenv("SHEET_TAB", "Leads")
    creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    if not sid or not creds_path:
        print("Missing SPREADSHEET_ID or GOOGLE_APPLICATION_CREDENTIALS", file=sys.stderr)
        sys.exit(1)

    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    creds = Credentials.from_service_account_file(creds_path, scopes=scopes)
    svc = build("sheets", "v4", credentials=creds, cache_discovery=False)

    # Read a generous range to include misaligned rows
    rng = f"{tab}!A1:AZ500"
    vals = svc.spreadsheets().values().get(spreadsheetId=sid, range=rng).execute().get("values", [])

    if not vals:
        print("[repair_sheet] No data found.")
        return

    # Ensure header is present in row 1 and keep it as-is
    fixed = 0
    for r_index in range(2, len(vals) + 1):  # 1-based sheet rows
        row = vals[r_index - 1]
        if not row or all(str(c).strip() == "" for c in row):
            continue

        first_idx = first_non_empty_index(row)
        if first_idx == 0:
            continue

        # If data starts at col 1, assume it's already aligned to header A:U (or intentionally placed)
        if first_idx == 1:
            continue

        # For rows where values start after col 1 (e.g., 19), shift-left by (first_idx-1) and preserve internal empties
        new_values = compress_left_to_21(row, first_idx - 1)

        # Clear entire row, then write compressed values into A:U
        clear_range = f"{tab}!A{r_index}:AZ{r_index}"
        svc.spreadsheets().values().batchClear(
            spreadsheetId=sid, body={"ranges": [clear_range]}
        ).execute()

        update_range = f"{tab}!A{r_index}:U{r_index}"
        svc.spreadsheets().values().update(
            spreadsheetId=sid,
            range=update_range,
            valueInputOption="RAW",
            body={"values": [new_values]},
        ).execute()

        fixed += 1
        print(f"[repair_sheet] Row {r_index} fixed (first non-empty at col {first_idx})")

    print(f"[repair_sheet] Completed. Rows repaired: {fixed}")


if __name__ == "__main__":
    try:
        main()
    except HttpError as he:
        print(f"[repair_sheet] HttpError: {he}", file=sys.stderr)
        raise
    except Exception as e:
        print(f"[repair_sheet] Error: {e}", file=sys.stderr)
        raise
