import os
import json
from datetime import datetime
from zoneinfo import ZoneInfo
import gspread
from google.oauth2.service_account import Credentials

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

HEADERS = [
    "Timestamp (IST)", "Symbol", "TF", "Close", "Signal",
    "CPR", "TC", "BC", "RSI9", "EMA3", "WMA21"
]


def main():
    upstox_token = os.getenv("UPSTOX_ACCESS_TOKEN", "")
    gcp_json = os.getenv("GCP_SERVICE_ACCOUNT_JSON", "")
    sheet_name = os.getenv("GOOGLE_SHEET_NAME", "hilegamilega")

    print(f"UPSTOX_ACCESS_TOKEN present: {bool(upstox_token.strip())} (length: {len(upstox_token.strip())})")
    print(f"GCP_SERVICE_ACCOUNT_JSON present: {bool(gcp_json.strip())}")

    if not gcp_json.strip():
        raise ValueError("GCP_SERVICE_ACCOUNT_JSON secret is empty or missing.")

    info = json.loads(gcp_json)
    print(f"Service Account Email: {info.get('client_email')}")

    creds = Credentials.from_service_account_info(info, scopes=SCOPES)
    client = gspread.authorize(creds)
    sheet = client.open(sheet_name).sheet1

    if not sheet.get_all_values():
        sheet.append_row(HEADERS, value_input_option="USER_ENTERED")

    now_ist = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y-%m-%d %H:%M:%S")
    test_row = [now_ist, "TEST_OK", "1h", 0, "CONNECTION_TEST", "Normal (0.0%)", 0, 0, 50.0, 50.0, 50.0]
    sheet.append_row(test_row, value_input_option="USER_ENTERED")
    print(f"Successfully wrote test row to '{sheet_name}' at {now_ist} IST.")


if __name__ == "__main__":
    main()
