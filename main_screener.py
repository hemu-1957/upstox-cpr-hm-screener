import os
import sys
import time
from datetime import datetime
import pandas as pd
from config_and_instruments import (
    DEFAULT_TIMEFRAME, UNIVERSE, LOOP_INTERVAL_MINUTES,
    NARROW_CPR_PCT, IST, MARKET_OPEN, MARKET_CLOSE,
    TIMEFRAME_MAP, load_upstox_instruments
)
from upstox_indicators import (
    fetch_upstox_candles, resample_market_candles,
    calculate_cpr, apply_hilega_milega
)
from google_sheets_logger import log_results_to_sheet

IS_CI = os.getenv("GITHUB_ACTIONS") == "true"

try:
    if IS_CI:
        HAS_PLYER = False
    else:
        from plyer import notification
        HAS_PLYER = True
except ImportError:
    HAS_PLYER = False


def show_popup(title, message):
    """Triggers a desktop alert locally, or prints a log line in CI/GitHub Actions."""
    if IS_CI:
        print(f"[ALERT] {title}: {message}")
        return

    if HAS_PLYER:
        notification.notify(
            title=title,
            message=message,
            app_name="Upstox CPR + HM Screener",
            timeout=12
        )
    elif sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, title, 0x40)
    elif sys.platform == "darwin":
        os.system(f'''osascript -e 'display notification "{message}" with title "{title}"' ''')
    else:
        print(f"\n[POPUP ALERT] {title}: {message}")


def evaluate_stock(symbol, inst_key, timeframe, cpr_cache):
    """Evaluates CPR + Hilega Milega criteria for a single stock."""
    tf_cfg = TIMEFRAME_MAP[timeframe]
    today_date = datetime.now(IST).date()

    if symbol not in cpr_cache:
        daily_df = fetch_upstox_candles(inst_key, "day", days_back=10, include_intraday=False)
        if len(daily_df) < 1:
            return None
        prev_day = daily_df.iloc[-2] if daily_df.index[-1].date() == today_date else daily_df.iloc[-1]
        cpr_cache[symbol] = calculate_cpr(prev_day["High"], prev_day["Low"], prev_day["Close"])
        time.sleep(0.08)

    tc, pivot, bc, width_pct = cpr_cache[symbol]

    if timeframe == "1d":
        df = fetch_upstox_candles(inst_key, "day", days_back=120, include_intraday=True)
    else:
        raw_df = fetch_upstox_candles(inst_key, tf_cfg["interval"], tf_cfg["days"], include_intraday=True)
        df = resample_market_candles(raw_df, tf_cfg["resample"])

    time.sleep(0.08)
    if len(df) < 35:
        return None

    df = apply_hilega_milega(df)
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    close_price = float(latest["Close"])

    hm_bullish = (
        latest["RSI9"] > 50 and
        latest["EMA3_RSI"] > latest["WMA21_RSI"] and
        latest["RSI9"] > latest["EMA3_RSI"]
    )
    fresh_bull = (prev["EMA3_RSI"] <= prev["WMA21_RSI"]) and (latest["EMA3_RSI"] > latest["WMA21_RSI"])

    hm_bearish = (
        latest["RSI9"] < 50 and
        latest["EMA3_RSI"] < latest["WMA21_RSI"] and
        latest["RSI9"] < latest["EMA3_RSI"]
    )
    fresh_bear = (prev["EMA3_RSI"] >= prev["WMA21_RSI"]) and (latest["EMA3_RSI"] < latest["WMA21_RSI"])

    signal = None
    if hm_bullish and close_price > tc:
        signal = "BULLISH (Fresh)" if fresh_bull else "BULLISH (Trend)"
    elif hm_bearish and close_price < bc:
        signal = "BEARISH (Fresh)" if fresh_bear else "BEARISH (Trend)"

    if not signal:
        return None

    cpr_type = "Narrow" if width_pct < NARROW_CPR_PCT else "Normal"
    return {
        "Symbol": symbol,
        "TF": timeframe,
        "Close": round(close_price, 2),
        "Signal": signal,
        "CPR": f"{cpr_type} ({round(width_pct, 2)}%)",
        "TC": round(tc, 2),
        "BC": round(bc, 2),
        "RSI9": round(float(latest["RSI9"]), 1),
        "EMA3": round(float(latest["EMA3_RSI"]), 1),
        "WMA21": round(float(latest["WMA21_RSI"]), 1),
    }


def run_scan_cycle(watchlist, timeframe, cpr_cache, alerted_today):
    """Scans all stocks in the watchlist and logs matches to Google Sheets."""
    results = []
    for symbol, inst_key in watchlist.items():
        try:
            match = evaluate_stock(symbol, inst_key, timeframe, cpr_cache)
            if match:
                results.append(match)
        except Exception as e:
            print(f"[{symbol}] Skipped: {e}")

    res_df = pd.DataFrame(results)
    now_dt = datetime.now(IST)
    now_str = now_dt.strftime("%H:%M:%S")
    full_ts = now_dt.strftime("%Y-%m-%d %H:%M:%S")

    if not res_df.empty:
        print(f"\n=== [{now_str} IST] Matches on {timeframe} ===")
        print(res_df.to_string(index=False))

        log_results_to_sheet(res_df, full_ts)

        new_alerts = []
        for _, row in res_df.iterrows():
            alert_key = (row["Symbol"], row["Signal"])
            if alert_key not in alerted_today:
                alerted_today.add(alert_key)
                new_alerts.append(f"{row['Symbol']} ({row['Signal']})")

        if new_alerts:
            popup_msg = ", ".join(new_alerts[:5])
            if len(new_alerts) > 5:
                popup_msg += f" +{len(new_alerts) - 5} more"
            show_popup(f"CPR + HM [{timeframe}] New Signal", popup_msg)
    else:
        print(f"[{now_str} IST] No matches found on [{timeframe}].")


def is_market_open(now_ist):
    """Checks if current IST time is within NSE trading hours (Mon-Fri, 09:15-15:30)."""
    if now_ist.weekday() >= 5:
        return False
    return MARKET_OPEN <= now_ist.time() <= MARKET_CLOSE


def parse_cli_args():
    """Parses optional flags (--once) and positional args [timeframe] [universe]."""
    run_once = False
    positional = []

    for arg in sys.argv[1:]:
        if arg == "--once":
            run_once = True
        else:
            positional.append(arg)

    timeframe = positional[0] if len(positional) > 0 else DEFAULT_TIMEFRAME
    universe = positional[1] if len(positional) > 1 else UNIVERSE
    return run_once, timeframe, universe


def main():
    run_once, timeframe, universe = parse_cli_args()

    if timeframe not in TIMEFRAME_MAP:
        raise ValueError(f"Unsupported timeframe '{timeframe}'. Choose from {list(TIMEFRAME_MAP.keys())}")

    watchlist = load_upstox_instruments(universe)
    cpr_cache = {}
    alerted_today = set()

    if run_once:
        now_ist = datetime.now(IST)
        print(f"Running single scan | Time (IST): {now_ist.strftime('%Y-%m-%d %H:%M:%S')} | Universe: {universe} | TF: {timeframe}")
        run_scan_cycle(watchlist, timeframe, cpr_cache, alerted_today)
        return

    active_date = None
    print(f"Starting Screener | Universe: {universe} | Timeframe: {timeframe} | Loop: {LOOP_INTERVAL_MINUTES}m")
    print("Press Ctrl+C to stop.\n")

    while True:
        now_ist = datetime.now(IST)
        if active_date != now_ist.date():
            cpr_cache.clear()
            alerted_today.clear()
            active_date = now_ist.date()

        if is_market_open(now_ist):
            run_scan_cycle(watchlist, timeframe, cpr_cache, alerted_today)
            print(f"Sleeping {LOOP_INTERVAL_MINUTES} minutes until next scan...\n")
            time.sleep(LOOP_INTERVAL_MINUTES * 60)
        else:
            if not cpr_cache:
                print(f"[{now_ist.strftime('%H:%M IST')}] Market closed — running snapshot scan...")
                run_scan_cycle(watchlist, timeframe, cpr_cache, alerted_today)
            print(f"[{now_ist.strftime('%H:%M IST')}] Waiting for NSE market hours (09:15 - 15:30 IST)...")
            time.sleep(60)


if __name__ == "__main__":
    main()
Displaying google_sheets_logger.py.
