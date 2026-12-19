"""Signal logic: liquidity sweep + fair value gap (ICT / TJR style).

Pure Python, no network. Used by both backtest.py and live_paper.py so the
backtest and the live bot make exactly the same decisions.

Times are US/Eastern, naive-or-aware datetimes are both fine as long as the
caller is consistent; comparisons are done on wall-clock time of day.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Optional

import config


def hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


@dataclass
class Bar:
    t: datetime
    o: float
    h: float
    l: float
    c: float
    v: float = 0.0


@dataclass
class Sweep:
    idx: int
    t: datetime
    direction: str          # "short" (swept a high) or "long" (swept a low)
    levels: list            # names of levels swept, e.g. ["PDH"]
    level_price: float
    wick: float             # bar high for a short, bar low for a long


@dataclass
class Setup:
    symbol: str
    direction: str
    sweep: Sweep
    idx: int                # index of the bar that completed the FVG
    t: datetime
    fvg_top: float
    fvg_bottom: float
    entry: float
    stop: float
    target: float
    qty: int
    risk_per_share: float

    @property
    def side(self) -> str:
        return "sell" if self.direction == "short" else "buy"


# ------------------------------------------------------------------ levels

def session_bars(bars: list[Bar], start: str = config.MARKET_OPEN, end: str = "16:00") -> list[Bar]:
    s, e = hhmm(start), hhmm(end)
    return [b for b in bars if s <= b.t.time() < e]


def high_low(bars: list[Bar]) -> tuple[Optional[float], Optional[float]]:
    if not bars:
        return None, None
    return max(b.h for b in bars), min(b.l for b in bars)


def compute_levels(prev_day_bars: list[Bar], today_bars: list[Bar]) -> dict:
    """PDH/PDL from yesterday's regular session; ORH/ORL from 9:30-10:00 today."""
    pdh, pdl = high_low(session_bars(prev_day_bars))
    orh, orl = high_low(session_bars(today_bars, config.MARKET_OPEN, config.OPENING_RANGE_END))
    levels = {"PDH": pdh, "PDL": pdl, "ORH": orh, "ORL": orl}
    return {k: v for k, v in levels.items() if v is not None and k in config.USE_LEVELS}


def day_context(prev_day_bars: list[Bar], today_bars: list[Bar]) -> dict:
    """Opening gap measured in 'ATR' units (average 1-min bar range of the opening range)."""
    orb = session_bars(today_bars, config.MARKET_OPEN, config.OPENING_RANGE_END)
    prev = session_bars(prev_day_bars)
    if not orb or not prev:
        return {}
    atr = sum(b.h - b.l for b in orb) / len(orb)
    return {"prev_close": prev[-1].c, "open": orb[0].o, "atr": atr,
            "gap_atr": (orb[0].o - prev[-1].c) / atr if atr else 0.0}


def direction_allowed(direction: str, ctx: Optional[dict]) -> bool:
    """WITH_GAP_MIN_ATR: only trade in the direction of a big opening gap."""
    if config.WITH_GAP_MIN_ATR is None:
        return True
    if not ctx:
        return False
    g = ctx["gap_atr"] if direction == "long" else -ctx["gap_atr"]
    return g >= config.WITH_GAP_MIN_ATR


HIGH_LEVELS = ("PDH", "ORH")
LOW_LEVELS = ("PDL", "ORL")


# ------------------------------------------------------------------ primitives

def detect_sweeps(bar: Bar, idx: int, levels: dict) -> list[Sweep]:
    """A sweep pokes past a level and closes back inside it."""
    out = []
    inside = config.SWEEP_REQUIRE_OPEN_INSIDE
    highs = [(n, p) for n, p in levels.items()
             if n in HIGH_LEVELS and bar.h > p and bar.c < p and (not inside or bar.o <= p)]
    lows = [(n, p) for n, p in levels.items()
            if n in LOW_LEVELS and bar.l < p and bar.c > p and (not inside or bar.o >= p)]
    if "short" not in config.DIRECTIONS:
        highs = []
    if "long" not in config.DIRECTIONS:
        lows = []
    if highs:
        name_price = max(highs, key=lambda x: x[1])
        out.append(Sweep(idx, bar.t, "short", [n for n, _ in highs], name_price[1], bar.h))
    if lows:
        name_price = min(lows, key=lambda x: x[1])
        out.append(Sweep(idx, bar.t, "long", [n for n, _ in lows], name_price[1], bar.l))
    return out


def find_fvg(b1: Bar, b2: Bar, b3: Bar, direction: str, min_size: Optional[float] = None):
    """3-bar fair value gap. Returns (top, bottom) or None.

    Bearish: bar1 low is above bar3 high (gap = b3.h .. b1.l).
    Bullish: bar1 high is below bar3 low (gap = b1.h .. b3.l).
    """
    if min_size is None:
        min_size = config.MIN_FVG_SIZE
    if direction == "short":
        top, bottom = b1.l, b3.h
    else:
        top, bottom = b3.l, b1.h
    if top - bottom >= min_size - 1e-9:
        return round(top, 4), round(bottom, 4)
    return None


def position_size(entry: float, stop: float,
                  risk_dollars: Optional[float] = None,
                  max_shares: Optional[int] = None) -> int:
    risk_dollars = config.RISK_PER_TRADE if risk_dollars is None else risk_dollars
    max_shares = config.MAX_SHARES if max_shares is None else max_shares
    risk = abs(entry - stop)
    if risk <= 0:
        return 0
    return int(min(max_shares, math.floor(risk_dollars / risk + 1e-9)))


def make_setup(symbol: str, sweep: Sweep, idx: int, bar: Bar, gap: tuple) -> Optional[Setup]:
    top, bottom = gap
    mid = (top + bottom) / 2
    if sweep.direction == "short":
        entry = {"near": bottom, "far": top, "mid": mid}[config.ENTRY_EDGE]
        stop = sweep.wick + config.STOP_BUFFER
        risk = stop - entry
        target = entry - config.REWARD_RISK * risk
    else:
        entry = {"near": top, "far": bottom, "mid": mid}[config.ENTRY_EDGE]
        stop = sweep.wick - config.STOP_BUFFER
        risk = entry - stop
        target = entry + config.REWARD_RISK * risk
    entry, stop, target = round(entry, 2), round(stop, 2), round(target, 2)
    # Entry must be on the right side of the stop, otherwise the idea is already invalid.
    if (sweep.direction == "short" and entry >= stop) or (sweep.direction == "long" and entry <= stop):
        return None
    risk = abs(entry - stop)
    qty = position_size(entry, stop)
    if qty < 1:
        return None
    return Setup(symbol, sweep.direction, sweep, idx, bar.t, top, bottom, entry, stop, target, qty, risk)


# ------------------------------------------------------------------ state machine

@dataclass
class SymbolDay:
    """Feed it one symbol's 1-minute bars for one day, in order.

    on_bar() returns any new Sweep / Setup objects. The executor (backtest or
    live) tells it when an entry is pending or a trade has been taken, so it
    stops producing new setups.
    """
    symbol: str
    levels: dict
    bars: list = field(default_factory=list)
    sweeps: list = field(default_factory=list)
    setups: list = field(default_factory=list)
    order_pending: bool = False
    trades_taken: int = 0
    context: Optional[dict] = None

    def done(self) -> bool:
        return self.trades_taken >= config.MAX_TRADES_PER_SYMBOL_PER_DAY

    def in_window(self, t: datetime) -> bool:
        return hhmm(config.TRADE_WINDOW_START) <= t.time() < hhmm(config.TRADE_WINDOW_END)

    def _invalidated(self, sw: Sweep, idx: int) -> bool:
        """A sweep is dead once price trades through where its stop would be."""
        later = self.bars[sw.idx + 1: idx + 1]
        if sw.direction == "short":
            return any(b.h >= sw.wick + config.STOP_BUFFER for b in later)
        return any(b.l <= sw.wick - config.STOP_BUFFER for b in later)

    def on_bar(self, bar: Bar) -> list:
        self.bars.append(bar)
        idx = len(self.bars) - 1
        events = []
        if not self.in_window(bar.t) or not self.levels:
            return events

        # 1) FVG check first, using sweeps from earlier bars.
        if idx >= 2 and not self.order_pending and not self.done():
            b1, b2, b3 = self.bars[idx - 2], self.bars[idx - 1], bar
            for sw in reversed(self.sweeps):
                if idx - sw.idx > config.SWEEP_LOOKAHEAD_BARS or self._invalidated(sw, idx):
                    continue
                if idx - 2 < sw.idx:          # gap must form after the sweep bar
                    continue
                gap = find_fvg(b1, b2, b3, sw.direction)
                if gap:
                    setup = make_setup(self.symbol, sw, idx, bar, gap)
                    if setup:
                        self.setups.append(setup)
                        events.append(setup)
                        break

        # 2) New sweeps on this bar (only before SWEEP_WINDOW_END, only allowed directions).
        if bar.t.time() >= hhmm(config.SWEEP_WINDOW_END):
            return events
        for sw in detect_sweeps(bar, idx, self.levels):
            if not direction_allowed(sw.direction, self.context):
                continue
            self.sweeps.append(sw)
            events.append(sw)
        return events
