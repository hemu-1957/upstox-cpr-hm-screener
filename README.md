Upstox CPR + Hilega Milega Screener (GitHub Actions -> Google Sheets)
Runs completely in the cloud on GitHub Actions (no local Python installation required on your computer), supports Upstox's 1-year Analytics Token (no daily token reset), and logs matching setups directly into your hilegamilega Google Sheet.
Repository Contents
.github/workflows/screener.yml — Scheduled GitHub Actions workflow during NSE market hours + manual "Run workflow" button
config_and_instruments.py — Strategy settings, Nifty 50 / Nifty 200 lists, and Upstox NSE instrument loader
upstox_indicators.py — Upstox v2 candle fetcher, NSE market-aligned resampling, CPR, and RSI(9)/EMA(3)/WMA(21) calculations
google_sheets_logger.py — Authenticates via Google Cloud service account JSON and appends matches to hilegamilega
main_screener.py — Runs single-pass (--once) cloud scans or continuous local loops
requirements.txt — Python packages installed automatically on the GitHub runner
.gitignore — Keeps local cache files and JSON keys out of the repository
Browser-Only Setup Guide (No Local Python Needed)
Create a New GitHub Repository: Name it e.g. upstox-cpr-hm-screener and upload all files from the ZIP (make sure .github/workflows/screener.yml is included).
Prepare Google Sheet (hilegamilega):
Create a Google Sheet named hilegamilega.
In Google Cloud Console, enable Google Sheets API and Google Drive API, create a Service Account, and download its JSON key.
Share the hilegamilega Google Sheet with the service account's client_email as Editor.
Add GitHub Repository Secrets (Settings -> Secrets and variables -> Actions -> New repository secret):
UPSTOX_ACCESS_TOKEN: Paste your Upstox Analytics Token.
GCP_SERVICE_ACCOUNT_JSON: Paste the entire contents of your downloaded Google service account JSON file.
Test & Automate:
Go to the Actions tab in GitHub, select Upstox CPR + Hilega Milega Screener, and click Run workflow to verify it writes to hilegamilega.
Disclaimer
For educational and analytical research only; not investment or trading advice.
