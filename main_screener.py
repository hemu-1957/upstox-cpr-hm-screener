import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd

import os
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd

from config_and_instruments import load_upstox_instruments
from upstox_indicators import fetch_candles_v3, evaluate_symbol
from google_sheets_logger import log_results_to_sheet

DEFAULT_TIMEFRAMES = ["5m", "10m", "15m", "30m", "1d"]
UPSTOX_ACCESS_TOKEN = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()

def run_scan(timeframes: list[str], universe: str):
    if not UPSTOX_ACCESS_TOKEN:
        raise ValueError("UPSTOX_ACCESS_TOKEN is missing.")

    watchlist = load_upstox_instruments(universe)
    now_ist = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y-%m-%d %H:%M:%S")
    print(f"Running scan | Time (IST): {now_ist} | Universe: {universe.upper()} | TFs: {','.join(timeframes)}")

    matches = []
    for symbol, instrument_key in watchlist.items():
        daily_df = fetch_candles_v3(instrument_key, "1d", UPSTOX_ACCESS_TOKEN)
        if daily_df.empty:
            continue

        for tf in timeframes:
            result = evaluate_symbol(symbol, instrument_key, tf, UPSTOX_ACCESS_TOKEN, daily_df)
            if result:
                matches.append(result)
            time.sleep(0.05)

    if not matches:
        print("No matches found across selected timeframes.")
        return

    res_df = pd.DataFrame(matches)
    print(f"\n=== [{now_ist} IST] Total Matches: {len(res_df)} ===")
    print(res_df.to_string(index=False))

    log_results_to_sheet(res_df, now_ist)


def main():
    args = [a for a in sys.argv[1:] if a != "--once"]
    tf_arg = args[0] if len(args) >= 1 else ",".join(DEFAULT_TIMEFRAMES)
    universe = args[1] if len(args) >= 2 else "NIFTY50"
    timeframes = [t.strip() for t in tf_arg.split(",") if t.strip()]
    run_scan(timeframes, universe)


if __name__ == "__main__":
    main()
