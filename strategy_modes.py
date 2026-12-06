from dataclasses import dataclass


@dataclass(frozen=True)
class ModeConfig:
    name: str
    cpr_period: str                 # "daily", "weekly", or "monthly"
    tf_map: dict[str, tuple[str, str, int]]
    entry_start_ist: str | None
    entry_end_ist: str | None
    eod_exit: bool
    notes: str


MODE_CONFIGS: dict[str, ModeConfig] = {
    "intraday": ModeConfig(
        name="Intraday",
        cpr_period="daily",
        tf_map={
            "5m": ("minutes", "5", 10),
            "10m": ("minutes", "10", 15),
            "15m": ("minutes", "15", 20),
            "30m": ("minutes", "30", 35),
            "1h": ("minutes", "60", 60),
            "1d": ("days", "1", 120),
        },
        entry_start_ist="10:00",
        entry_end_ist="11:00",
        eod_exit=True,
        notes="Focus on 10:00-11:00 IST window, high TF alignment, and 15:15 IST square-off.",
    ),
    "btst": ModeConfig(
        name="BTST",
        cpr_period="daily",
        tf_map={
            "15m": ("minutes", "15", 20),
            "30m": ("minutes", "30", 35),
            "1h": ("minutes", "60", 60),
            "1d": ("days", "1", 150),
        },
        entry_start_ist="14:15",
        entry_end_ist="15:15",
        eod_exit=False,
        notes="Enter late session with strong 15m/1h/1d alignment above TC; watch overnight gap risk.",
    ),
    "swing": ModeConfig(
        name="Swing",
        cpr_period="weekly",
        tf_map={
            "1h": ("minutes", "60", 90),
            "1d": ("days", "1", 240),
            "1wk": ("days", "1", 600),  # resampled to weekly if needed
        },
        entry_start_ist=None,
        entry_end_ist=None,
        eod_exit=False,
        notes="Uses Weekly CPR; filters out 5m/10m noise for 3-15 day moves.",
    ),
    "positional": ModeConfig(
        name="Short-Term / Positional",
        cpr_period="monthly",
        tf_map={
            "1d": ("days", "1", 365),
            "1wk": ("days", "1", 800),
            "1mo": ("days", "1", 1500),
        },
        entry_start_ist=None,
        entry_end_ist=None,
        eod_exit=False,
        notes="Uses Monthly CPR and higher-TF trend alignment; trail stops on daily/weekly levels.",
    ),
    "longterm": ModeConfig(
        name="Long-Term",
        cpr_period="monthly",
        tf_map={
            "1wk": ("days", "1", 1000),
            "1mo": ("days", "1", 2200),
        },
        entry_start_ist=None,
        entry_end_ist=None,
        eod_exit=False,
        notes="Trend timing and accumulation aid only; combine with fundamental checks.",
    ),
    "options": ModeConfig(
        name="Options (Underlying Signal)",
        cpr_period="daily",
        tf_map={
            "15m": ("minutes", "15", 20),
            "1h": ("minutes", "60", 60),
            "1d": ("days", "1", 150),
        },
        entry_start_ist="10:00",
        entry_end_ist="11:00",
        eod_exit=True,
        notes="Evaluate signals on underlying spot/futures only; favor narrow CPR + momentum over wide/choppy CPR.",
    ),
}


def get_mode_config(mode: str | None) -> ModeConfig:
    key = (mode or "intraday").strip().lower()
    if key not in MODE_CONFIGS:
        raise ValueError(f"Unsupported TRADE_MODE '{mode}'. Choose from: {', '.join(MODE_CONFIGS)}")
    return MODE_CONFIGS[key]
