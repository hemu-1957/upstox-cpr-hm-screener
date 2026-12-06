import os
import json
import time
from datetime import datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pandas as pd
import requests

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

try:
    import gspread
    from google.oauth2.service_account import Credentials
except ImportError:
    gspread = None
    Credentials = None

from config_and_instruments import load_upstox_instruments
from upstox_indicators import compute_hilega_milega, determine_mandate

V3_HIST_URL = "https://api.upstox.com/v3/historical-candle"
V3_INTRA_URL = "https://api.upstox.com/v3/historical-candle/intraday"
UPSTOX_ACCESS_TOKEN = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()
IST = ZoneInfo("Asia/Kolkata")

# (upstox_unit, upstox_interval, lookback_days)
TF_MAP = {
    "5m": ("minutes", "5", 10),
    "10m": ("minutes", "10", 15),
    "15m": ("minutes", "15", 20),
    "30m": ("minutes", "30", 35),
    "1h": ("minutes", "60", 60),
    "1d": ("days", "1", 120),
}

SHEET_HEADERS = [
    "Timestamp (IST)",
    "Symbol",
    "TF",
    "Close",
    "Signal",
    "CPR",
    "TC",
    "BC",
    "RSI9",
    "EMA3",
    "WMA21",
    "Mandate",
    "TF COUNT",
]


def _to_ist(ts: pd.Timestamp) -> pd.Timestamp:
    if ts.tzinfo is None:
        return ts.tz_localize(IST)
    return ts.tz_convert(IST)


def _candles_to_df(candles: list) -> pd.DataFrame:
    if not candles:
        return pd.DataFrame()
    df = pd.DataFrame(
        candles,
        columns=["timestamp", "open", "high", "low", "close", "volume", "oi"],
    )
    df["timestamp"] = pd.to_datetime(df["timestamp"]).apply(_to_ist)
    return df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)


def fetch_upstox_candles(instrument_key: str, tf: str, token: str) -> pd.DataFrame:
    """Fetches historical + current-day intraday candles and merges them cleanly."""
    unit, interval, lookback_days = TF_MAP[tf]
    encoded_key = quote(instrument_key, safe="")
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    }

    now_ist = datetime.now(IST)
    end_date = now_ist.strftime("%Y-%m-%d")
    start_date = (now_ist - timedelta(days=lookback_days)).strftime("%Y-%m-%d")

    frames = []

    # 1. Historical candles up to today
    hist_url = f"{V3_HIST_URL}/{encoded_key}/{unit}/{interval}/{end_date}/{start_date}"
    resp = requests.get(hist_url, headers=headers, timeout=20)
    if resp.status_code == 429:
        time.sleep(2.0)
        resp = requests.get(hist_url, headers=headers, timeout=20)

    if resp.status_code == 200:
        hist_df = _candles_to_df(resp.json().get("data", {}).get("candles", []))
        if not hist_df.empty:
            frames.append(hist_df)
    else:
        print(f"  [WARN] {tf} hist status={resp.status_code}")

    # 2. Live intraday candles for today (for intraday timeframes)
    if unit == "minutes":
        intra_url = f"{V3_INTRA_URL}/{encoded_key}/{unit}/{interval}"
        intra_resp = requests.get(intra_url, headers=headers, timeout=20)
        if intra_resp.status_code == 200:
            intra_df = _candles_to_df(intra_resp.json().get("data", {}).get("candles", []))
            if not intra_df.empty:
                frames.append(intra_df)

    if not frames:
        return pd.DataFrame()

    merged = pd.concat(frames, ignore_index=True)
    return merged.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)


def resample_30m_to_1h(df_30m: pd.DataFrame) -> pd.DataFrame:
    """Fallback 1h candle builder if Upstox V3 rejects 60-minute interval requests."""
    if df_30m.empty:
        return pd.DataFrame()

    d = df_30m.copy().sort_values("timestamp").set_index("timestamp")
    hourly = (
        d.resample("60min", label="left", closed="left")
        .agg(
            {
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
                "oi": "last",
            }
        )
        .dropna(subset=["open", "close"])
        .reset_index()
    )
    return hourly


def compute_today_cpr(daily_df: pd.DataFrame) -> dict | None:
    """Computes today's CPR levels from the previous completed daily trading session."""
    if len(daily_df) < 2:
        return None

    today_ist = datetime.now(IST).date()
    d = daily_df.copy()
    d["trade_date"] = d["timestamp"].apply(lambda t: _to_ist(t).date())

    completed = d[d["trade_date"] < today_ist]
    prev = completed.iloc[-1] if not completed.empty else d.iloc[-2]

    high, low, close = float(prev["high"]), float(prev["low"]), float(prev["close"])
    pivot = (high + low + close) / 3.0
    bc = (high + low) / 2.0
    tc = (pivot - bc) + pivot
    if bc > tc:
        bc, tc = tc, bc

    width_pct = round(((tc - bc) / pivot) * 100.0, 2) if pivot else 0.0
    if width_pct <= 0.25:
        cpr_label = f"Narrow ({width_pct:.2f}%)"
    elif width_pct >= 0.75:
        cpr_label = f"Wide ({width_pct:.2f}%)"
    else:
        cpr_label = f"Normal ({width_pct:.2f}%)"

    return {
        "pivot": round(pivot, 2),
        "tc": round(tc, 2),
        "bc": round(bc, 2),
        "width_pct": width_pct,
        "is_narrow": width_pct <= 0.25,
        "label": cpr_label,
    }


def evaluate_timeframe(df: pd.DataFrame, cpr: dict) -> dict | None:
    """Evaluates latest Hilega Milega + Daily CPR signal on a single timeframe."""
    if len(df) < 25:
        return None

    calc = compute_hilega_milega(df.copy())
    calc["vol_sma20"] = calc["volume"].rolling(20).mean()

    row = calc.iloc[-1]
    prev = calc.iloc[-2]
    if pd.isna(row["wma21"]) or pd.isna(prev["wma21"]):
        return None

    close = float(row["close"])
    rsi9 = float(row["rsi9"])
    ema3 = float(row["ema3"])
    wma21 = float(row["wma21"])
    vol_ratio = (
        float(row["volume"] / row["vol_sma20"])
        if pd.notna(row["vol_sma20"]) and row["vol_sma20"] > 0
        else 1.0
    )

    bull_now = close > cpr["tc"] and ema3 > wma21 and rsi9 > wma21
    bull_prev = float(prev["close"]) > cpr["tc"] and float(prev["ema3"]) > float(prev["wma21"])

    bear_now = close < cpr["bc"] and ema3 < wma21 and rsi9 < wma21
    bear_prev = float(prev["close"]) < cpr["bc"] and float(prev["ema3"]) < float(prev["wma21"])

    if bull_now:
        signal = "BULLISH (Trend)" if bull_prev else "BULLISH (Fresh)"
        direction = "BULLISH"
    elif bear_now:
        signal = "BEARISH (Trend)" if bear_prev else "BEARISH (Fresh)"
        direction = "BEARISH"
    else:
        return None

    mandate = determine_mandate(signal, cpr["is_narrow"], rsi9, vol_ratio)
    return {
        "close": round(close, 2),
        "signal": signal,
        "direction": direction,
        "rsi9": round(rsi9, 1),
        "ema3": round(ema3, 1),
        "wma21": round(wma21, 1),
        "mandate": mandate,
    }


def scan_symbol(symbol: str, key: str, token: str) -> list[dict]:
    """Scans all 6 timeframes for a symbol and computes aligned TF COUNT."""
    tf_dfs = {}
    for tf in TF_MAP:
        df = fetch_upstox_candles(key, tf, token)
        if tf == "1h" and df.empty and "30m" in tf_dfs and not tf_dfs["30m"].empty:
            df = resample_30m_to_1h(tf_dfs["30m"])
        tf_dfs[tf] = df
        time.sleep(0.06)

    cpr = compute_today_cpr(tf_dfs["1d"])
    if not cpr:
        return []

    hits_by_tf = {}
    for tf in TF_MAP:
        res = evaluate_timeframe(tf_dfs[tf], cpr)
        if res:
            hits_by_tf[tf] = res

    if not hits_by_tf:
        return []

    bull_count = sum(1 for v in hits_by_tf.values() if v["direction"] == "BULLISH")
    bear_count = sum(1 for v in hits_by_tf.values() if v["direction"] == "BEARISH")

    run_ts = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    for tf in TF_MAP:
        if tf not in hits_by_tf:
            continue
        item = hits_by_tf[tf]
        tf_count = bull_count if item["direction"] == "BULLISH" else bear_count
        rows.append(
            {
                "Timestamp (IST)": run_ts,
                "Symbol": symbol,
                "TF": tf,
                "Close": item["close"],
                "Signal": item["signal"],
                "CPR": cpr["label"],
                "TC": cpr["tc"],
                "BC": cpr["bc"],
                "RSI9": item["rsi9"],
                "EMA3": item["ema3"],
                "WMA21": item["wma21"],
                "Mandate": item["mandate"],
                "TF COUNT": tf_count,
            }
        )
    return rows


def log_to_google_sheets(rows: list[dict]) -> None:
    """Appends only data rows to Google Sheets; writes header only if sheet is empty."""
    if not rows:
        print("[Google Sheets] No qualifying signals to log.")
        return

    creds_raw = os.getenv("GOOGLE_SHEETS_CREDS", "").strip()
    sheet_name = os.getenv("GOOGLE_SHEET_NAME", "hilegamilega").strip()
    if not creds_raw or gspread is None or Credentials is None:
        print("[Google Sheets] Skipped (missing GOOGLE_SHEETS_CREDS or gspread).")
        return

    creds_dict = json.loads(creds_raw) if creds_raw.startswith("{") else json.load(open(creds_raw))
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    client = gspread.authorize(creds)
    worksheet = client.open(sheet_name).sheet1

    existing = worksheet.get_all_values()
    if len(existing) == 0:
        worksheet.append_row(SHEET_HEADERS, value_input_option="USER_ENTERED")

    data_rows = [[r[col] for col in SHEET_HEADERS] for r in rows]
    worksheet.append_rows(data_rows, value_input_option="USER_ENTERED")
    print(f"[Google Sheets] Logged {len(data_rows)} row(s) to '{sheet_name}'.")


def main():
    if not UPSTOX_ACCESS_TOKEN:
        raise ValueError("UPSTOX_ACCESS_TOKEN is missing.")

    universe = os.getenv("SCREENER_UNIVERSE", "NIFTY50")
    min_tf_filter = int(os.getenv("MIN_TF_COUNT", "1"))
    watchlist = load_upstox_instruments(universe)

    all_rows = []
    for symbol, key in watchlist.items():
        sym_rows = scan_symbol(symbol, key, UPSTOX_ACCESS_TOKEN)
        sym_rows = [r for r in sym_rows if r["TF COUNT"] >= min_tf_filter]
        all_rows.extend(sym_rows)

    if not all_rows:
        print("No qualifying signals found.")
        return

    df_out = pd.DataFrame(all_rows)
    print(df_out.to_string(index=False))
    log_to_google_sheets(all_rows)


if __name__ == "__main__":
    main()
