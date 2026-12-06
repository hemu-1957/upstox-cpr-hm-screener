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

MODE_CONFIGS = {
    "intraday": {
        "tab": "Intraday",
        "cpr": "daily",
        "tf_map": {
            "5m": ("minutes", "5", 10),
            "10m": ("minutes", "10", 15),
            "15m": ("minutes", "15", 20),
            "30m": ("minutes", "30", 35),
            "1h": ("minutes", "60", 60),
            "1d": ("days", "1", 120),
        },
    },
    "btst": {
        "tab": "BTST",
        "cpr": "daily",
        "tf_map": {
            "15m": ("minutes", "15", 20),
            "30m": ("minutes", "30", 35),
            "1h": ("minutes", "60", 60),
            "1d": ("days", "1", 150),
        },
    },
    "swing": {
        "tab": "Swing",
        "cpr": "weekly",
        "tf_map": {
            "1h": ("minutes", "60", 90),
            "1d": ("days", "1", 240),
            "1wk": ("days", "1", 600),
        },
    },
    "positional": {
        "tab": "Positional",
        "cpr": "monthly",
        "tf_map": {
            "1d": ("days", "1", 365),
            "1wk": ("days", "1", 800),
            "1mo": ("days", "1", 1500),
        },
    },
    "longterm": {
        "tab": "LongTerm",
        "cpr": "monthly",
        "tf_map": {
            "1wk": ("days", "1", 1000),
            "1mo": ("days", "1", 2200),
        },
    },
    "options": {
        "tab": "Options",
        "cpr": "daily",
        "tf_map": {
            "15m": ("minutes", "15", 20),
            "1h": ("minutes", "60", 60),
            "1d": ("days", "1", 150),
        },
    },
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


def resample_candles(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame()
    d = df.copy().sort_values("timestamp").set_index("timestamp")
    out = (
        d.resample(rule, label="left", closed="left")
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
    return out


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
    else:
        print(f"  [WARN] {unit}/{interval} hist status={resp.status_code}")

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


def compute_cpr(daily_df: pd.DataFrame, period: str = "daily") -> dict | None:
    if daily_df is None or len(daily_df) < 2:
        return None

    d = daily_df.copy().sort_values("timestamp")
    d["ts_ist"] = d["timestamp"].apply(_to_ist)

    if period == "weekly":
        d["bucket"] = d["ts_ist"].dt.to_period("W-SUN")
    elif period == "monthly":
        d["bucket"] = d["ts_ist"].dt.to_period("M")
    else:
        d["bucket"] = d["ts_ist"].dt.date

    now_ist = datetime.now(IST)
    if period == "weekly":
        curr_bucket = pd.Timestamp(now_ist).tz_localize(None).to_period("W-SUN")
    elif period == "monthly":
        curr_bucket = pd.Timestamp(now_ist).tz_localize(None).to_period("M")
    else:
        curr_bucket = now_ist.date()

    grouped = (
        d.groupby("bucket", as_index=False)
        .agg({"open": "first", "high": "max", "low": "min", "close": "last"})
        .sort_values("bucket")
    )

    completed = grouped[grouped["bucket"] < curr_bucket]
    if len(completed) >= 1:
        prev = completed.iloc[-1]
    elif len(grouped) >= 2:
        prev = grouped.iloc[-2]
    else:
        return None

    high, low, close = float(prev["high"]), float(prev["low"]), float(prev["close"])
    pivot = (high + low + close) / 3.0
    bc = (high + low) / 2.0
    tc = (pivot - bc) + pivot
    if bc > tc:
        bc, tc = tc, bc

    width_pct = round(((tc - bc) / pivot) * 100.0, 2) if pivot else 0.0
    tag = period.capitalize()
    if width_pct <= 0.25:
        cpr_label = f"{tag} Narrow ({width_pct:.2f}%)"
    elif width_pct >= 0.75:
        cpr_label = f"{tag} Wide ({width_pct:.2f}%)"
    else:
        cpr_label = f"{tag} Normal ({width_pct:.2f}%)"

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


def scan_symbol(symbol: str, key: str, mode_cfg: dict, token: str) -> list[dict]:
    tf_map = mode_cfg["tf_map"]
    tf_dfs = {}

    for tf, tf_spec in tf_map.items():
        df = fetch_upstox_candles(key, tf_spec, token)
        if tf == "1h" and df.empty and "30m" in tf_dfs and not tf_dfs["30m"].empty:
            df = resample_candles(tf_dfs["30m"], "60min")
        elif tf == "1wk" and not df.empty:
            df = resample_candles(df, "W-MON")
        elif tf == "1mo" and not df.empty:
            df = resample_candles(df, "MS")
        tf_dfs[tf] = df
        time.sleep(0.06)

    cpr_source_df = tf_dfs.get("1d")
    if cpr_source_df is None or cpr_source_df.empty:
        cpr_source_df = fetch_upstox_candles(key, ("days", "1", 240), token)

def scan_symbol(symbol: str, key: str, mode_cfg: dict, token: str) -> list[dict]:
    tf_map = mode_cfg["tf_map"]
    tf_dfs = {}

    for tf, tf_spec in tf_map.items():
        df = fetch_upstox_candles(key, tf_spec, token)
        if tf == "1h" and df.empty and "30m" in tf_dfs and not tf_dfs["30m"].empty:
            df = resample_candles(tf_dfs["30m"], "60min")
        elif tf == "1wk" and not df.empty:
            df = resample_candles(df, "W-MON")
        elif tf == "1mo" and not df.empty:
            df = resample_candles(df, "MS")
        tf_dfs[tf] = df
        time.sleep(0.06)

    cpr_source_df = tf_dfs.get("1d")
    if cpr_source_df is None or cpr_source_df.empty:
        cpr_source_df = fetch_upstox_candles(key, ("days", "1", 240), token)

    cpr = compute_cpr(cpr_source_df, period=mode_cfg["cpr"])
    if not cpr:
        return []

    hits_by_tf = {}
    for tf in tf_map:
        res = evaluate_timeframe(tf_dfs.get(tf), cpr)
        if res:
            hits_by_tf[tf] = res

    if not hits_by_tf:
        return []

    bull_count = sum(1 for v in hits_by_tf.values() if v["direction"] == "BULLISH")
    bear_count = sum(1 for v in hits_by_tf.values() if v["direction"] == "BEARISH")

    run_ts = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    for tf in tf_map:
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


def get_or_create_tab(spreadsheet, tab_name: str):
    try:
        ws = spreadsheet.worksheet(tab_name)
    except gspread.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(title=tab_name, rows=1000, cols=max(20, len(SHEET_HEADERS)))

    existing = ws.get_all_values()
    if len(existing) == 0:
        ws.append_row(SHEET_HEADERS, value_input_option="USER_ENTERED")
    return ws


def log_to_google_sheets(rows: list[dict], tab_name: str = "Intraday") -> None:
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

    trade_mode = os.getenv("TRADE_MODE", "intraday").strip().lower()
    if trade_mode not in MODE_CONFIGS:
        raise ValueError(f"Invalid TRADE_MODE='{trade_mode}'. Valid: {list(MODE_CONFIGS.keys())}")

    mode_cfg = MODE_CONFIGS[trade_mode]
    universe = os.getenv("SCREENER_UNIVERSE", "NIFTY50")
    min_tf_filter = int(os.getenv("MIN_TF_COUNT", "1"))
    watchlist = load_upstox_instruments(universe)

    print(f"Running TRADE_MODE={trade_mode} | Tab={mode_cfg['tab']} | Universe={universe}")
    all_rows = []
    for symbol, key in watchlist.items():
        sym_rows = scan_symbol(symbol, key, mode_cfg, UPSTOX_ACCESS_TOKEN)
        sym_rows = [r for r in sym_rows if r["TF COUNT"] >= min_tf_filter]
        all_rows.extend(sym_rows)

    if not all_rows:
        print("No qualifying signals found.")
        return

    print(pd.DataFrame(all_rows).to_string(index=False))
    log_to_google_sheets(all_rows, mode_cfg["tab"])


if __name__ == "__main__":
    main()
