"""Every setting for the bot lives here.

API keys are NOT here. They come from the environment variables
ALPACA_API_KEY and ALPACA_SECRET_KEY (GitHub repo secrets in production).
"""

# ---------------------------------------------------------------- safety
# The only trading endpoint the bot will ever talk to. live_paper.py refuses
# to start if the client points anywhere else or the account is not paper.
PAPER_TRADING_URL = "https://paper-api.alpaca.markets"
# Alpaca paper account numbers start with "PA". Live ones do not.
PAPER_ACCOUNT_PREFIX = "PA"

# Master switch for placing paper orders. Off until the backtest has been
# reviewed; while False the morning run logs "skip" and places nothing.
PAPER_TRADING_ENABLED = True

# ---------------------------------------------------------------- market
SYMBOLS = ["SPY", "QQQ"]
TIMEZONE = "America/New_York"
DATA_FEED = "iex"            # Alpaca's free real-time feed

MARKET_OPEN = "09:30"
OPENING_RANGE_END = "10:00"  # opening range = bars from 09:30 up to (not incl.) 10:00
TRADE_WINDOW_START = "10:00"
TRADE_WINDOW_END = "11:00"   # no new setups at/after this; unfilled entries cancelled
FLATTEN_TIME = "15:25"       # backtest exit time; live flatten run is ~15:25
# Live --flatten is only allowed inside this window (ET).
FLATTEN_ALLOWED_START = "15:20"
FLATTEN_ALLOWED_END = "16:00"
# On early-close days (e.g. 1 PM close) the morning run flattens this many
# minutes before the close, because the 3:25 PM run would be too late.
EARLY_CLOSE_FLATTEN_MINUTES = 10

# ---------------------------------------------------------------- which strategy trades
# "momentum" = QQQ noise-area intraday momentum (momentum.py), checked every 30 min.
# "ict"      = the original sweep + FVG bot (strategy.py), 10:00-11:00 morning run.
# Research (STRATEGY_NOTES.md): the sweep + FVG profiles lost money over Oct 2020 - Nov 2025;
# the momentum strategy made money in every year 2021-2026.
STRATEGY = "momentum"

MOMENTUM = dict(
    SYMBOL="QQQ",
    LOOKBACK_DAYS=14,        # sessions averaged for the "normal move" band
    BAND_MULT=1.0,           # band width multiplier (paper default 1)
    USE_VWAP_STOP=True,      # trail with max(band, VWAP) for longs / min(band, VWAP) for shorts
    SIDES=["long", "short"],
    FIRST_CHECK="10:00",
    LAST_CHECK="15:00",      # positions still open are closed by the 3:25 PM flatten run
    CHECK_EVERY_MIN=30,
    LEVERAGE=1.0,            # position value = account equity x this (paper money)
    COST_PER_SHARE=0.0045,   # backtest only: slippage allowance per share per side
)

# Second paper strategy: the same momentum rules on SPY at half size, in the same account and the
# same 30-minute runs (no extra GitHub Actions minutes). Never trades QQQ, so it can't fight the
# main strategy. Backtest: research round 4 in STRATEGY_NOTES.md. Off until James switches it on.
MOMENTUM_SECOND = dict(SYMBOL="SPY", LEVERAGE=0.5)
MOMENTUM_SECOND_ENABLED = False


# Alternative second strategy: 5-minute opening range breakout on SMH (orb.py), one entry run at
# ~9:36 AM ET with a bracket order; the 3:25 PM flatten closes whatever is left. James switched it on 2026-12-20.
# Size: LEVERAGE x min(1, DAILY_SWING_TARGET / SMH's recent daily swing), so it trades smaller when SMH is
# wild (research round 5: about the same return with a smaller worst drawdown in all three periods tested).
ORB = dict(SYMBOL="SMH", LEVERAGE=0.5, REWARD_RISK=10.0,
           DAILY_SWING_TARGET=0.01,  # None = always the full LEVERAGE
           SWING_DAYS=14,
           EARLIEST_START="09:20",   # a run that starts earlier skips; 09:20-09:35 waits until 09:35
           LATEST_ENTRY="09:50")     # a run that starts later skips (late entries lose the edge)
ORB_ENABLED = True


def momentum_legs() -> list[tuple[str, float]]:
    """(symbol, leverage) for every momentum position the bot runs."""
    legs = [(MOMENTUM["SYMBOL"], MOMENTUM["LEVERAGE"])]
    if MOMENTUM_SECOND_ENABLED and MOMENTUM_SECOND["SYMBOL"] != MOMENTUM["SYMBOL"]:
        legs.append((MOMENTUM_SECOND["SYMBOL"], MOMENTUM_SECOND["LEVERAGE"]))
    return legs


# Settings chosen by the weekly review (weekly_review.momentum_review), stored in auto_momentum.json.
# Only these keys can be changed that way.
import json as _json
import os as _os
MOMENTUM_AUTO_KEYS = ("LOOKBACK_DAYS", "BAND_MULT", "FIRST_CHECK")
_AUTO_MOM = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "auto_momentum.json")
if _os.path.exists(_AUTO_MOM):
    with open(_AUTO_MOM) as _f:
        MOMENTUM.update({k: v for k, v in _json.load(_f).items() if k in MOMENTUM_AUTO_KEYS})

# ---------------------------------------------------------------- sweep + FVG strategy ("ict")
# Pick a profile. Each one is a branch of your original idea; the numbers are
# from backtests on Nov 2025 - Dec 2026 IEX data (see STRATEGY_NOTES.md).
STRATEGY_PROFILE = "early_sweep"

PROFILES = {
    # Your original spec.
    "original": dict(USE_LEVELS=["PDH", "PDL", "ORH", "ORL"], MIN_FVG_SIZE=0.05, REWARD_RISK=2.0,
                     ENTRY_EDGE="near", SWEEP_WINDOW_END="11:00", WITH_GAP_MIN_ATR=None),
    # First tuning pass: opening-range levels only, big gaps, 3R.
    "tuned_v1": dict(USE_LEVELS=["ORH", "ORL"], MIN_FVG_SIZE=0.50, REWARD_RISK=3.0,
                     ENTRY_EDGE="near", SWEEP_WINDOW_END="11:00", WITH_GAP_MIN_ATR=None),
    # Branch A: only sweeps in the first 15 minutes of the window, FVG >= $0.20, 3R.
    "early_sweep": dict(USE_LEVELS=["PDH", "PDL", "ORH", "ORL"], MIN_FVG_SIZE=0.20, REWARD_RISK=3.0,
                        ENTRY_EDGE="near", SWEEP_WINDOW_END="10:15", WITH_GAP_MIN_ATR=None),
    # Branch C: early sweeps (by 10:30) that go WITH a big opening gap, 3R. Fewer trades, highest PF.
    "early_with_gap": dict(USE_LEVELS=["PDH", "PDL", "ORH", "ORL"], MIN_FVG_SIZE=0.20, REWARD_RISK=3.0,
                           ENTRY_EDGE="near", SWEEP_WINDOW_END="10:30", WITH_GAP_MIN_ATR=3.0),
    # Branch B: highest win rate. Same gap filter, entry at the middle of the FVG, 1.5R target.
    "high_winrate": dict(USE_LEVELS=["PDH", "PDL", "ORH", "ORL"], MIN_FVG_SIZE=0.05, REWARD_RISK=1.5,
                         ENTRY_EDGE="mid", SWEEP_WINDOW_END="10:30", WITH_GAP_MIN_ATR=3.0),
}

SWEEP_LOOKAHEAD_BARS = 10    # FVG must form within this many bars after the sweep
ENTRY_TIMEOUT_BARS = 15      # cancel unfilled entry after this many bars
STOP_BUFFER = 0.05           # stop is this far beyond the sweep wick
DIRECTIONS = ["long", "short"]   # which sides to trade
SWEEP_REQUIRE_OPEN_INSIDE = False  # True = sweep bar must also open inside the level

# "auto" = settings chosen by the weekly review (weekly_review.py), stored in auto_profile.json.
_AUTO = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "auto_profile.json")
if _os.path.exists(_AUTO):
    with open(_AUTO) as _f:
        PROFILES["auto"] = {k: v for k, v in _json.load(_f).items() if k in PROFILES["original"]}
    STRATEGY_PROFILE = "auto"

# Filled in from the chosen profile (edit PROFILES above, not these):
USE_LEVELS = MIN_FVG_SIZE = REWARD_RISK = ENTRY_EDGE = SWEEP_WINDOW_END = WITH_GAP_MIN_ATR = None
globals().update(PROFILES[STRATEGY_PROFILE])

# ---------------------------------------------------------------- risk
RISK_PER_TRADE = 50.0        # dollars
MAX_SHARES = 500
MAX_TRADES_PER_SYMBOL_PER_DAY = 1

# ---------------------------------------------------------------- backtest
BACKTEST_DAYS = 90           # calendar days back from today

# ---------------------------------------------------------------- scheduling guards
# A *scheduled* run (cron or backup task) only acts if the Eastern time is in
# its window. Each job has two crons (EDT + EST); the one landing at the wrong
# hour falls outside its window and skips itself.
SCHEDULE_WINDOWS = {
    "morning": ("09:25", "10:30"),
    "momentum": ("09:58", "15:20"),
    "momentum_session": ("09:15", "15:20"),   # started early, it waits for the 10:00 check
    "orb": ("09:20", "09:50"),
    "flatten": ("15:20", "16:00"),
    "report": ("16:45", "18:05"),
}

# ---------------------------------------------------------------- files
LIVE_LOG = "live_log.csv"
DAILY_RESULTS = "daily_results.csv"
TRADES = "trades.csv"
BACKTEST_TRADES = "backtest_trades.csv"
BACKTEST_SUMMARY = "backtest_results.txt"

# Starting balance used for "total P&L". None = use the first day's start balance.
STARTING_BALANCE = None

# Prefix on every client_order_id this bot creates.
ORDER_TAG = "ictbot"
