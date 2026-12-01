import urllib.parse
from datetime import datetime, timedelta
import requests
import pandas as pd
import numpy as np
from config_and_instruments import ACCESS_TOKEN, IST


def fetch_upstox_candles(instrument_key, interval, days_back, include_intraday=True):
    """Fetches historical and intraday candles from Upstox v2 API."""
    if not ACCESS_TOKEN:
        raise ValueError("UPSTOX_ACCESS_TOKEN not found in environment variables.")

    encoded_key = urllib.parse.quote(instrument_key, safe="")
    to_date = datetime.now(IST).strftime("%Y-%m-%d")
    from_date = (datetime.now(IST) - timedelta(days=days_back)).strftime("%Y-%m-%d")

    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }

    hist_url = f"https://api.upstox.com/v2/historical-candle/{encoded_key}/{interval}/{to_date}/{from_date}"
    resp = requests.get(hist_url, headers=headers, timeout=15)
    resp.raise_for_status()
    candles = resp.json().get("data", {}).get("candles", [])

    if include_intraday:
        intra_url = f"https://api.upstox.com/v2/historical-candle/intraday/{encoded_key}/{interval}"
        intra_resp = requests.get(intra_url, headers=headers, timeout=15)
        if intra_resp.status_code == 200:
            intra_candles = intra_resp.json().get("data", {}).get("candles", [])
            candles = intra_candles + candles

    if not candles:
        return pd.DataFrame()

    cols = ["Timestamp", "Open", "High", "Low", "Close", "Volume", "OI"]
    df = pd.DataFrame(candles, columns=cols)
    df["Timestamp"] = pd.to_datetime(df["Timestamp"])
    return df.sort_values("Timestamp").drop_duplicates("Timestamp").set_index("Timestamp")


def resample_market_candles(df, rule):
    """Resamples Upstox candles aligned to NSE market open (09:15 IST)."""
    if not rule or df.empty:
        return df
    return df.resample(rule, origin="start_day", offset="9h15min").agg({
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum"
    }).dropna()


def calculate_rsi(series, period=9):
    """Wilder's RSI matching TradingView."""
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def calculate_wma(series, period=21):
    """Weighted Moving Average."""
    weights = np.arange(1, period + 1)
    return series.rolling(period).apply(lambda x: np.dot(x, weights) / weights.sum(), raw=True)


def calculate_cpr(prev_high, prev_low, prev_close):
    """Calculates TC, Pivot, BC, and CPR Width %."""
    pivot = (prev_high + prev_low + prev_close) / 3.0
    bc = (prev_high + prev_low) / 2.0
    tc = (pivot - bc) + pivot
    top_cpr = max(tc, bc)
    bottom_cpr = min(tc, bc)
    width_pct = ((top_cpr - bottom_cpr) / pivot) * 100
    return top_cpr, pivot, bottom_cpr, width_pct


def apply_hilega_milega(df):
    """Adds RSI(9), EMA(3) of RSI, and WMA(21) of RSI to DataFrame."""
    df = df.copy()
    df["RSI9"] = calculate_rsi(df["Close"], 9)
    df["EMA3_RSI"] = df["RSI9"].ewm(span=3, adjust=False).mean()
    df["WMA21_RSI"] = calculate_wma(df["RSI9"], 21)
    return df
Displaying upstox_indicators.py.
