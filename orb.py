"""5-minute opening range breakout (paper only).

Source: Zarattini & Aziz (2023), "Can Day Trading Really Be Profitable?". Rules:
  * the first 5-minute candle (9:30-9:35) sets the direction: up candle -> long, down -> short,
    no change -> no trade
  * enter at 9:35, stop at the other end of the 5-minute range,
    target REWARD_RISK x the risk, otherwise exit at the 3:25 PM flatten
Research round 4 (STRATEGY_NOTES.md, research/second_strategy_lab.py) picked SMH for this.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

import config


@dataclass
class OrbPlan:
    side: str          # "long" / "short"
    qty: int
    entry: float       # reference price (the order is a market order)
    stop: float
    target: float


def orb_direction(first5) -> tuple[int, float, float]:
    """first5 = bars from 9:30 up to 9:35. Returns (direction +1/-1/0, range high, range low)."""
    if not first5:
        return 0, 0.0, 0.0
    o, c = first5[0].o, first5[-1].c
    hi, lo = max(b.h for b in first5), min(b.l for b in first5)
    return (1 if c > o else -1 if c < o else 0), hi, lo


def daily_swing(closes: list[float], days: int) -> float | None:
    """Standard deviation of the last `days` close-to-close returns (closes: oldest first, today excluded)."""
    c = closes[-(days + 1):]
    if len(c) < days + 1:
        return None
    return statistics.stdev(b / a - 1 for a, b in zip(c, c[1:]))


def leverage_for(swing: float | None, cfg: dict | None = None) -> float:
    """LEVERAGE, scaled down when the recent daily swing is above target. Unknown swing: half size."""
    cfg = cfg or config.ORB
    target = cfg.get("DAILY_SWING_TARGET")
    if not target:
        return cfg["LEVERAGE"]
    if not swing:
        return cfg["LEVERAGE"] / 2
    return cfg["LEVERAGE"] * min(1.0, target / swing)


def orb_plan(first5, price: float, equity: float, cfg: dict | None = None,
             leverage: float | None = None) -> OrbPlan | None:
    cfg = cfg or config.ORB
    d, hi, lo = orb_direction(first5)
    if d == 0 or price <= 0:
        return None
    stop = lo if d > 0 else hi
    risk = (price - stop) * d
    if risk <= 0.01:                 # price already beyond the stop: the breakout failed
        return None
    qty = int(math.floor(equity * (cfg["LEVERAGE"] if leverage is None else leverage) / price))
    if qty < 1:
        return None
    return OrbPlan("long" if d > 0 else "short", qty, round(price, 2), round(stop, 2),
                   round(price + d * cfg["REWARD_RISK"] * risk, 2))
