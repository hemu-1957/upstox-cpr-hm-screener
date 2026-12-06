import time
from datetime import datetime, timedelta
from urllib.parse import quote
import pandas as pd
import numpy as np
import requests

V3_HIST_URL = "https://api.upstox.com/v3/historical-candle"
V3_INTRA_URL = "https://api.upstox.com/v3/historical-candle/intraday"

TF_MAP = {
    "5m": ("minutes", "5", 10),
    "10m": ("minutes", "10", 15),
    "15m": ("minutes", "15", 20),
    "30m": ("minutes", "30", 35),
    "1h": ("minutes", "60", 60),
    "1d": ("days", "1", 120),
}

def _headers(token: str) -> dict:
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token.strip()}",
    }


def fetch_candles_v3(instrument_key: str, tf: str, token: str) -> pd.DataFrame:
    """Fetches historical + today's intraday candles for 5m, 10m, 15m, 30m, or 1d."""
    if tf not in TF_MAP:
        raise ValueError(f"Unsupported timeframe '{tf}'. Choose from {list(TF_MAP.keys())}")

    unit, interval, lookback_days = TF_MAP[tf]
    encoded_key = quote(instrument_key, safe="")
    to_date = datetime.now().strftime("%Y-%m-%d")
    from_date = (datetime.now() - timedelta(days=lookback_days)).strftime("%Y-%m-%d")

    candles = []

    # 1. Historical candles
    hist_url = f"{V3_HIST_URL}/{encoded_key}/{unit}/{interval}/{to_date}/{from_date}"
    r_hist = requests.get(hist_url, headers=_headers(token), timeout=15)
    if r_hist.status_code == 200:
        candles.extend(r_hist.json().get("data", {}).get("candles", []))

    # 2. Today's intraday candles (for minute timeframes)
    if unit == "minutes":
        intra_url = f"{V3_INTRA_URL}/{encoded_key}/{unit}/{interval}"
        r_intra = requests.get(intra_url, headers=_headers(token), timeout=15)
        if r_intra.status_code == 200:
            candles.extend(r_intra.json().get("data", {}).get("candles", []))

    if not candles:
        return pd.DataFrame()

    df = pd.DataFrame(candles, columns=["timestamp", "open", "high", "low", "close", "volume", "oi"])
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
    return df


def compute_cpr(daily_df: pd.DataFrame) -> dict:
    """Computes today's CPR (Pivot, TC, BC, Width %) from the previous completed trading day."""
    if len(daily_df) < 2:
        return {}

    prev = daily_df.iloc[-2]
    high, low, close = float(prev["high"]), float(prev["low"]), float(prev["close"])

    pivot = (high + low + close) / 3.0
    bc = (high + low) / 2.0
    tc = (pivot - bc) + pivot
    if bc > tc:
        bc, tc = tc, bc

    width_pct = round(((tc - bc) / pivot) * 100.0, 2)
    cpr_type = "Narrow" if width_pct <= 0.25 else ("Wide" if width_pct >= 0.75 else "Normal")

    return {
        "pivot": round(pivot, 2),
        "tc": round(tc, 2),
        "bc": round(bc, 2),
        "width_pct": width_pct,
        "cpr_label": f"{cpr_type} ({width_pct}%)",
        "is_narrow": width_pct <= 0.25,
    }


def compute_hilega_milega(df: pd.DataFrame) -> pd.DataFrame:
    """Computes RSI(9), EMA(3) of RSI(9), and WMA(21) of RSI(9)."""
    delta = df["close"].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(alpha=1 / 9, min_periods=9, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 9, min_periods=9, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    df["rsi9"] = 100 - (100 / (1 + rs))

    df["ema3"] = df["rsi9"].ewm(span=3, adjust=False).mean()

    weights = np.arange(1, 22)
    df["wma21"] = df["rsi9"].rolling(21).apply(
        lambda x: np.dot(x, weights) / weights.sum(), raw=True
    )
    return df


def determine_mandate(signal: str, is_narrow: bool, rsi9: float) -> str:
    """Returns a clear, actionable trading mandate from CPR + Hilega Milega alignment."""
    is_bull = signal.startswith("BULLISH")
    is_fresh = "(Fresh)" in signal

    if is_bull:
        if rsi9 >= 70:
            return "WAIT (Overbought)"
        if is_fresh and is_narrow and rsi9 > 55:
            return "STRONG BUY (Breakout)"
        if is_fresh and rsi9 > 55:
            return "STRONG BUY"
        if 52 <= rsi9 < 70:
            return "BUY / TREND"
        return "WATCH (Bullish)"
    else:
        if rsi9 <= 30:
            return "WAIT (Oversold)"
        if is_fresh and is_narrow and rsi9 < 45:
            return "STRONG SELL (Breakdown)"
        if is_fresh and rsi9 < 45:
            return "STRONG SELL"
        if 30 < rsi9 <= 48:
            return "SELL / TREND"
        return "WATCH (Bearish)"


def evaluate_symbol(symbol: str, instrument_key: str, tf: str, token: str, daily_df: pd.DataFrame) -> dict | None:
    """Evaluates CPR + Hilega Milega on a single timeframe and returns a match dict or None."""
    cpr = compute_cpr(daily_df)
    if not cpr:
        return None

    df = daily_df.copy() if tf == "1d" else fetch_candles_v3(instrument_key, tf, token)
    if len(df) < 25:
        return None

    df = compute_hilega_milega(df)
    curr = df.iloc[-1]
    prev = df.iloc[-2]

    if pd.isna(curr["wma21"]) or pd.isna(prev["wma21"]):
        return None

    close = round(float(curr["close"]), 2)
    rsi9 = round(float(curr["rsi9"]), 1)
    ema3 = round(float(curr["ema3"]), 1)
    wma21 = round(float(curr["wma21"]), 1)

    bull_now = close > cpr["tc"] and ema3 > wma21 and rsi9 > wma21
    bull_prev = float(prev["close"]) > cpr["tc"] and float(prev["ema3"]) > float(prev["wma21"])

    bear_now = close < cpr["bc"] and ema3 < wma21 and rsi9 < wma21
    bear_prev = float(prev["close"]) < cpr["bc"] and float(prev["ema3"]) < float(prev["wma21"])

    if bull_now:
        signal = "BULLISH (Trend)" if bull_prev else "BULLISH (Fresh)"
    elif bear_now:
        signal = "BEARISH (Trend)" if bear_prev else "BEARISH (Fresh)"
    else:
        return None

    mandate = determine_mandate(signal, cpr["is_narrow"], rsi9)

    return {
        "Symbol": symbol,
        "TF": tf,
        "Close": close,
        "Signal": signal,
        "Mandate": mandate,
        "CPR": cpr["cpr_label"],
        "TC": cpr["tc"],
        "BC": cpr["bc"],
        "RSI9": rsi9,
        "EMA3": ema3,
        "WMA21": wma21,
    }
