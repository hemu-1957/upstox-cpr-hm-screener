import json
import os
import gspread
from google.oauth2.service_account import Credentials
from config_and_instruments import (
    GOOGLE_SHEET_NAME,
    GOOGLE_CREDS_FILE,
    GCP_SERVICE_ACCOUNT_JSON,
)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

HEADERS = [
    "Timestamp (IST)", "Symbol", "TF", "Close", "Signal",
    "CPR", "TC", "BC", "RSI9", "EMA3", "WMA21"
]


def _load_credentials():
    """Loads Google credentials from GCP_SERVICE_ACCOUNT_JSON env var or local JSON file."""
    if GCP_SERVICE_ACCOUNT_JSON and GCP_SERVICE_ACCOUNT_JSON.strip():
        info = json.loads(GCP_SERVICE_ACCOUNT_JSON)
        return Credentials.from_service_account_info(info, scopes=SCOPES)

    if os.path.exists(GOOGLE_CREDS_FILE):
        return Credentials.from_service_account_file(GOOGLE_CREDS_FILE, scopes=SCOPES)

    print(
        "[Google Sheets] No credentials found (set GCP_SERVICE_ACCOUNT_JSON secret or "
        f"place '{GOOGLE_CREDS_FILE}'). Skipping Google Sheets sync."
    )
    return None


def get_worksheet():
    """Authenticates and returns the target Google Sheet worksheet."""
    creds = _load_credentials()
    if creds is None:
        return None

    client = gspread.authorize(creds)
    sheet = client.open(GOOGLE_SHEET_NAME).sheet1

    existing = sheet.get_all_values()
    if not existing:
        sheet.append_row(HEADERS, value_input_option="USER_ENTERED")

    return sheet


def log_results_to_sheet(res_df, timestamp_str):
    """Appends matched screener rows to Google Sheet 'hilegamilega'."""
    if res_df.empty:
        return

    try:
        sheet = get_worksheet()
        if sheet is None:
            return

        rows_to_append = []
        for _, row in res_df.iterrows():
            rows_to_append.append([
                timestamp_str,
                row["Symbol"],
                row["TF"],
                row["Close"],
                row["Signal"],
                row["CPR"],
                row["TC"],
                row["BC"],
                row["RSI9"],
                row["EMA3"],
                row["WMA21"],
            ])

        sheet.append_rows(rows_to_append, value_input_option="USER_ENTERED")
        print(f"[Google Sheets] Logged {len(rows_to_append)} row(s) to '{GOOGLE_SHEET_NAME}'.")
    except Exception as e:
        print(f"[Google Sheets] Failed to write rows: {e}")
Displaying google_sheets_logger.py.
