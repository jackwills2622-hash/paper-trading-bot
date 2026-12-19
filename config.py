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
PAPER_TRADING_ENABLED = False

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

# ---------------------------------------------------------------- strategy
SWEEP_LOOKAHEAD_BARS = 10    # FVG must form within this many bars after the sweep
MIN_FVG_SIZE = 0.50          # dollars (your original spec: 0.05)
ENTRY_EDGE = "near"          # "near" = edge of the gap closest to current price, "far" = other edge
ENTRY_TIMEOUT_BARS = 15      # cancel unfilled entry after this many bars
STOP_BUFFER = 0.05           # stop is this far beyond the sweep wick
REWARD_RISK = 3.0            # target = entry +/- 3x risk (your original spec: 2.0)
# Tuned 2026-12-19 on Nov 2025 - Sep 2026, checked on the last 90 days.
# Your original spec used all four levels: ["PDH", "PDL", "ORH", "ORL"].
USE_LEVELS = ["ORH", "ORL"]
DIRECTIONS = ["long", "short"]   # which sides to trade
SWEEP_REQUIRE_OPEN_INSIDE = False  # True = sweep bar must also open inside the level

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
