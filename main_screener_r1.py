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

# Locked to your proven Intraday setup across all 6 timeframes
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


def resample_30m_to_1h(df_30m: pd.DataFrame) -> pd.DataFrame:
    if df_30m.empty:
        return pd.DataFrame()
    d = df_30m.copy().sort_values("timestamp").set_index("timestamp")
    return (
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


def fetch_upstox_candles(instrument_key: str, tf_spec: tuple[str, str, int], token: str) -> pd.DataFrame:
    unit, interval, lookback_days = tf_spec
    encoded_key = quote(instrument_key, safe="")
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    }

    now_ist = datetime.now(IST)
    end_date = now_ist.strftime("%Y-%m-%d")
    start_date = (now_ist - timedelta(days=lookback_days)).strftime("%Y-%m-%d")

    frames = []
    hist_url = f"{V3_HIST_URL}/{encoded_key}/{unit}/{interval}/{end_date}/{start_date}"
    resp = requests.get(hist_url, headers=headers, timeout=20)
    if resp.status_code == 429:
        time.sleep(2.0)
        resp = requests.get(hist_url, headers=headers, timeout=20)

    if resp.status_code == 200:
        hist_df = _candles_to_df(resp.json().get("data", {}).get("candles", []))
        if not hist_df.empty:
            frames.append(hist_df)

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


def compute_daily_cpr(daily_df: pd.DataFrame) -> dict | None:
    if daily_df is None or len(daily_df) < 2:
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
    if df is None or len(df) < 25:
        return None

    calc = compute_hilega_milega(df.copy())
    row = calc.iloc[-1]
    prev = calc.iloc[-2]
    if pd.isna(row["wma21"]) or pd.isna(prev["wma21"]):
        return None

    close = float(row["close"])
    rsi9 = float(row["rsi9"])
    ema3 = float(row["ema3"])
    wma21 = float(row["wma21"])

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

    mandate = determine_mandate(signal, cpr["is_narrow"], rsi9)
    return {
        "close": round(close, 2),
        "signal": signal,
        "direction": direction,
        "rsi9": round(rsi9, 1),
        "ema3": round(ema3, 1),
        "wma21": round(wma21, 1),
        "mandate": mandate,
    }


def scan_symbol(symbol: str, key: str, token: str) -> tuple[int, bool, list[dict]]:
    tf_dfs = {}
    for tf, tf_spec in TF_MAP.items():
        df = fetch_upstox_candles(key, tf_spec, token)
        if tf == "1h" and df.empty and "30m" in tf_dfs and not tf_dfs["30m"].empty:
            df = resample_30m_to_1h(tf_dfs["30m"])
        tf_dfs[tf] = df
        time.sleep(0.06)

    cpr = compute_daily_cpr(tf_dfs.get("1d"))
    if not cpr:
        return 0, False, []

    hits_by_tf = {}
    for tf in TF_MAP:
        res = evaluate_timeframe(tf_dfs.get(tf), cpr)
        if res:
            hits_by_tf[tf] = res

    if not hits_by_tf:
        return 0, False, []

    bull_count = sum(1 for v in hits_by_tf.values() if v["direction"] == "BULLISH")
    bear_count = sum(1 for v in hits_by_tf.values() if v["direction"] == "BEARISH")
    max_tf_count = max(bull_count, bear_count)

    # Keep only high-conviction setups (at least 5 aligned timeframes)
    if max_tf_count < 5:
        return 0, False, []

    run_ts = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    for tf in TF_MAP:
        if tf not in hits_by_tf:
            continue
        item = hits_by_tf[tf]
        tf_count = bull_count if item["direction"] == "BULLISH" else bear_count
        if tf_count < 5:
            continue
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
    return max_tf_count, cpr["is_narrow"], rows


def log_to_google_sheets(rows: list[dict], tab_name: str = "HilegaMilega") -> None:
    if not rows:
        print(f"[Google Sheets] No qualifying signals for tab '{tab_name}'.")
        return

    creds_raw = os.getenv("GOOGLE_SHEETS_CREDS", "").strip()
    sheet_name = os.getenv("GOOGLE_SHEET_NAME", "hilegamilega").strip()

    if not creds_raw:
        print("[Google Sheets] ERROR: GOOGLE_SHEETS_CREDS env var is empty.")
        return
    if gspread is None or Credentials is None:
        print("[Google Sheets] ERROR: Install 'gspread' and 'google-auth' in requirements.txt.")
        return

    if creds_raw.startswith("{"):
        creds_dict = json.loads(creds_raw)
    elif os.path.exists(creds_raw):
        with open(creds_raw, "r", encoding="utf-8") as f:
            creds_dict = json.load(f)
    else:
        print("[Google Sheets] ERROR: GOOGLE_SHEETS_CREDS is neither valid JSON nor an existing file path.")
        return

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    client = gspread.authorize(creds)
    spreadsheet = client.open(sheet_name)

    try:
        ws = spreadsheet.worksheet(tab_name)
    except gspread.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(title=tab_name, rows=1000, cols=max(20, len(SHEET_HEADERS)))

    existing = ws.get_all_values()
    if len(existing) == 0:
        ws.append_row(SHEET_HEADERS, value_input_option="USER_ENTERED")

    data_rows = [[r[col] for col in SHEET_HEADERS] for r in rows]
    ws.append_rows(data_rows, value_input_option="USER_ENTERED")
    print(f"[Google Sheets] Logged {len(data_rows)} row(s) to '{sheet_name}' -> '{tab_name}'.")
def main():
    if not UPSTOX_ACCESS_TOKEN:
        raise ValueError("UPSTOX_ACCESS_TOKEN is missing.")

    watchlist = load_upstox_instruments("NIFTY50")
    print("Scanning NIFTY50 for Intraday setups (TF COUNT >= 5, Top 7 stocks)...")

    qualified_stocks = []
    for symbol, key in watchlist.items():
        score, is_narrow, sym_rows = scan_symbol(symbol, key, UPSTOX_ACCESS_TOKEN)
        if sym_rows:
            qualified_stocks.append((score, is_narrow, symbol, sym_rows))

    if not qualified_stocks:
        print("No high-conviction NIFTY50 setups found right now.")
        return

    # Rank by highest TF alignment first, then Narrow CPR, and cap at Top 7 stocks
    qualified_stocks.sort(key=lambda x: (x[0], x[1]), reverse=True)
    top_stocks = qualified_stocks[:7]

    all_rows = []
    for _, _, _, sym_rows in top_stocks:
        all_rows.extend(sym_rows)

    print(pd.DataFrame(all_rows).to_string(index=False))
    log_to_google_sheets(all_rows, tab_name="Intraday")


if __name__ == "__main__":
    main()
