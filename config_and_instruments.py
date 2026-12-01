import os
import gzip
import json
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo
import requests

# ==========================================
# USER SETTINGS
# ==========================================
ACCESS_TOKEN = os.getenv("UPSTOX_ACCESS_TOKEN")
GOOGLE_SHEET_NAME = os.getenv("GOOGLE_SHEET_NAME", "HilegaMilegaIntra")
GOOGLE_CREDS_FILE = os.getenv("GOOGLE_CREDS_FILE", "service_account.json")
GCP_SERVICE_ACCOUNT_JSON = os.getenv("GCP_SERVICE_ACCOUNT_JSON")

DEFAULT_TIMEFRAME = os.getenv("DEFAULT_TIMEFRAME", "1h")   # "5m", "15m", "30m", "1h", "1d"
UNIVERSE = os.getenv("UNIVERSE", "NIFTY50")                 # "NIFTY50", "NIFTY200"
LOOP_INTERVAL_MINUTES = int(os.getenv("LOOP_INTERVAL_MINUTES", "15"))
NARROW_CPR_PCT = float(os.getenv("NARROW_CPR_PCT", "0.25"))

IST = ZoneInfo("Asia/Kolkata")
MARKET_OPEN = dt_time(9, 15)
MARKET_CLOSE = dt_time(15, 30)

TIMEFRAME_MAP = {
    "5m":  {"interval": "1minute",  "resample": "5min",  "days": 10},
    "15m": {"interval": "1minute",  "resample": "15min", "days": 20},
    "30m": {"interval": "30minute", "resample": None,    "days": 45},
    "1h":  {"interval": "30minute", "resample": "1h",    "days": 60},
    "1d":  {"interval": "day",      "resample": None,    "days": 120},
}

NIFTY_50_SYMBOLS = [
    "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK",
    "BAJAJ-AUTO", "BAJFINANCE", "BAJAJFINSV", "BEL", "BHARTIARTL",
    "BPCL", "BRITANNIA", "CIPLA", "COALINDIA", "DRREDDY",
    "EICHERMOT", "GRASIM", "HCLTECH", "HDFCBANK", "HDFCLIFE",
    "HEROMOTOCO", "HINDALCO", "HINDUNILVR", "ICICIBANK", "INDUSINDBK",
    "INFY", "ITC", "JIOFIN", "JSWSTEEL", "KOTAKBANK",
    "LT", "M&M", "MARUTI", "NESTLEIND", "NTPC",
    "ONGC", "POWERGRID", "RELIANCE", "SBILIFE", "SBIN",
    "SHRIRAMFIN", "SUNPHARMA", "TATACONSUM", "TATAMOTORS", "TATASTEEL",
    "TCS", "TECHM", "TITAN", "TRENT", "ULTRACEMCO", "WIPRO"
]

NIFTY_200_EXTRA = [
    "ABB", "ABCAPITAL", "ABFRL", "ACC", "ALKEM", "AMBUJACEM", "APLAPOLLO",
    "ASHOKLEY", "ASTRAL", "AUBANK", "AUROPHARMA", "BALKRISIND", "BANDHANBNK",
    "BANKBARODA", "BANKINDIA", "BATAINDIA", "BHARATFORG", "BHEL", "BIOCON",
    "BOSCHLTD", "CANBK", "CGPOWER", "CHOLAFIN", "COFORGE", "COLPAL",
    "CONCOR", "CUMMINSIND", "DABUR", "DALBHARAT", "DEEPAKNTR", "DIVISLAB",
    "DIXON", "DLF", "ESCORTS", "EXIDEIND", "FEDERALBNK", "FORTIS",
    "GAIL", "GLENMARK", "GMRAIRPORT", "GODREJCP", "GODREJPROP", "GUJGASLTD",
    "HAL", "HAVELLS", "HDFCAMC", "HINDPETRO", "ICICIGI", "ICICIPRULI",
    "IDEA", "IDFCFIRSTB", "IGL", "INDHOTEL", "INDUSTOWER", "IOB",
    "IRCTC", "IRFC", "JINDALSTEL", "JSWENERGY", "JUBLFOOD", "KALYANKJIL",
    "KPITTECH", "LTF", "LTTS", "LUPIN", "MANAPPURAM", "MARICO",
    "MAXHEALTH", "MAZDOCK", "MFSL", "MOTHERSON", "MPHASIS", "MRF",
    "MUTHOOTFIN", "NATIONALUM", "NAUKRI", "NHPC", "NMDC", "OBEROIRLTY",
    "OFSS", "OIL", "PAGEIND", "PATANJALI", "PAYTM", "PERSISTENT",
    "PETRONET", "PFC", "PIDILITIND", "PIIND", "PNB", "POLICYBZR",
    "POLYCAB", "POONAWALLA", "PRESTIGE", "RECLTD", "RVNL", "SAIL",
    "SBICARD", "SHREECEM", "SIEMENS", "SJVN", "SOLARINDS", "SONACOMS",
    "SRF", "SUNDARMFIN", "SUPREMEIND", "SUZLON", "SYNGENE", "TATACHEM",
    "TATACOMM", "TATAELXSI", "TATAPOWER", "TIINDIA", "TORNTPOWER", "TVSMOTOR",
    "UNIONBANK", "UNITDSPR", "UPL", "VBL", "VEDL", "VOLTAS",
    "YESBANK", "ZEEL", "ZOMATO", "ZYDUSLIFE"
]


def load_upstox_instruments(universe="NIFTY50"):
    """Downloads and caches Upstox NSE master file once per day."""
    today_tag = datetime.now(IST).strftime("%Y%m%d")
    cache_file = f"upstox_nse_master_{today_tag}.json"
    url = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"

    if os.path.exists(cache_file):
        with open(cache_file, "r", encoding="utf-8") as f:
            instruments = json.load(f)
    else:
        print("Downloading Upstox NSE master instrument file...")
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        instruments = json.loads(gzip.decompress(resp.content).decode("utf-8"))
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(instruments, f)

    target_symbols = set(NIFTY_50_SYMBOLS)
    if universe.upper() == "NIFTY200":
        target_symbols.update(NIFTY_200_EXTRA)

    watchlist = {}
    for item in instruments:
        if item.get("segment") == "NSE_EQ" and item.get("instrument_type") == "EQ":
            sym = item.get("trading_symbol", "").upper()
            if sym in target_symbols:
                watchlist[sym] = item["instrument_key"]

    print(f"Loaded {len(watchlist)} instruments for {universe.upper()}.
")
    return dict(sorted(watchlist.items()))
Displaying config_and_instruments.py.
