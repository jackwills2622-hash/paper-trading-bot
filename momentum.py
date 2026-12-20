"""Noise-area intraday momentum on QQQ (paper only).

Source: Zarattini, Aziz & Barbon (2024), "Beat the Market: An Effective Intraday
Momentum Strategy for S&P500 ETF (SPY)". Rules as published:

  * sigma(minute) = average over the last LOOKBACK_DAYS sessions of
    |close at that minute / that day's 9:30 open - 1|
  * upper band = max(today's open, yesterday's close) * (1 + BAND_MULT * sigma)
    lower band = min(today's open, yesterday's close) * (1 - BAND_MULT * sigma)
  * every 30 minutes from 10:00: long if price is above the upper band,
    short if below the lower band
  * exit a long when price drops below max(upper band, VWAP); a short when it
    rises above min(lower band, VWAP); a crossover to the other band reverses
  * everything is closed before the end of the day

The same functions drive the backtest and the live run, so they decide alike.

    python momentum.py --backtest data/bars_long.csv.gz   # backtest on a saved bar file
"""
from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import config

SESSION_MINUTES = 390          # 9:30 - 16:00


def cfg(key):
    return config.MOMENTUM[key]


def minute_index(t) -> int:
    """09:30 -> 0, 09:31 -> 1, ... 15:59 -> 389."""
    return t.hour * 60 + t.minute - 570


def minute_closes(bars) -> list:
    """Close at each session minute, carried forward over missing IEX bars (None before the first bar)."""
    by_min = {minute_index(b.t): b.c for b in bars}
    out, last = [None] * SESSION_MINUTES, None
    for m in range(SESSION_MINUTES):
        if m in by_min:
            last = by_min[m]
        out[m] = last
    return out


def sigma_at(history: list, m: int):
    """history = list of (open_0930, minute_closes) for previous sessions (oldest first).
    Returns the average absolute move from the open at minute m over the last LOOKBACK_DAYS of them."""
    hist = history[-cfg("LOOKBACK_DAYS"):]
    if len(hist) < cfg("LOOKBACK_DAYS"):
        return None
    vals = [abs(mc[m] / op - 1) for op, mc in hist if mc[m] is not None and op]
    return cfg("BAND_MULT") * sum(vals) / len(vals) if vals else None


def bands(today_open: float, prev_close: float, sigma: float) -> tuple[float, float]:
    return max(today_open, prev_close) * (1 + sigma), min(today_open, prev_close) * (1 - sigma)


def vwap(bars) -> float | None:
    v = sum(b.v for b in bars)
    if not v:
        return bars[-1].c if bars else None
    return sum((b.h + b.l + b.c) / 3 * b.v for b in bars) / v


def decide(pos: int, px: float, upper: float, lower: float, vw: float | None) -> tuple[int, str]:
    """pos: +1 long, -1 short, 0 flat. Returns (new position, reason).
    A position stopped out while price is still beyond the same band is simply kept (new == pos)."""
    use_vwap = cfg("USE_VWAP_STOP") and vw is not None
    if pos == 1:
        stop = max(upper, vw) if use_vwap else upper
        if px < stop:
            pos = 0
            reason = f"exit long: {px:.2f} < stop {stop:.2f}"
        else:
            return 1, f"hold long: {px:.2f} >= stop {stop:.2f}"
    elif pos == -1:
        stop = min(lower, vw) if use_vwap else lower
        if px > stop:
            pos = 0
            reason = f"exit short: {px:.2f} > stop {stop:.2f}"
        else:
            return -1, f"hold short: {px:.2f} <= stop {stop:.2f}"
    else:
        reason = "flat"
    # flat (or just exited): enter on a band break, which also covers a reversal
    if px > upper and "long" in cfg("SIDES"):
        return 1, f"{reason}; long: {px:.2f} > upper {upper:.2f}"
    if px < lower and "short" in cfg("SIDES"):
        return -1, f"{reason}; short: {px:.2f} < lower {lower:.2f}"
    return 0, f"{reason}; inside bands {lower:.2f}-{upper:.2f}"


def check_times() -> list[time]:
    h, mi = map(int, cfg("FIRST_CHECK").split(":"))
    last = tuple(map(int, cfg("LAST_CHECK").split(":")))
    out, t = [], datetime(2000, 1, 1, h, mi)
    while (t.hour, t.minute) <= last:
        out.append(t.time())
        t += timedelta(minutes=cfg("CHECK_EVERY_MIN"))
    return out


def shares_for(equity: float, price: float, leverage: float | None = None) -> int:
    lev = cfg("LEVERAGE") if leverage is None else leverage
    return int(math.floor(equity * lev / price)) if price > 0 else 0


# ------------------------------------------------------------------ backtest

@dataclass
class MTrade:
    date: str
    symbol: str
    side: str
    qty: int
    entry_time: str
    entry: float
    exit_time: str
    exit: float
    reason: str
    pnl: float


def simulate_day(symbol, history, prev_bars, bars, equity, exit_t: time, delay_min: int = 0):
    """One session. Decisions at each check time use bars that closed before it; the trade is done
    at the close of the bar `delay_min` minutes later (0 = the bar just before the check)."""
    if not bars or not prev_bars:
        return []
    mc = minute_closes(bars)
    op, pc = bars[0].o, prev_bars[-1].c
    trades, pos, qty, entry, entry_t = [], 0, 0, 0.0, None
    cost = cfg("COST_PER_SHARE")

    def close(px, when, why):
        nonlocal pos, qty
        pnl = pos * (px - entry) * qty - cost * qty * 2
        trades.append(MTrade(bars[0].t.date().isoformat(), symbol, "long" if pos > 0 else "short", qty,
                             entry_t, round(entry, 4), when, round(px, 4), why, round(pnl, 2)))
        pos, qty = 0, 0

    exit_m = minute_index(exit_t)
    for ct in check_times():
        m = minute_index(ct) - 1                  # last bar that has closed at the check time
        if m + delay_min >= exit_m:
            break
        sig = sigma_at(history, m)
        px, fx = mc[m], mc[min(m + delay_min, SESSION_MINUTES - 1)]
        if sig is None or px is None or fx is None:
            continue
        upper, lower = bands(op, pc, sig)
        vw = vwap([b for b in bars if minute_index(b.t) <= m])
        new, why = decide(pos, px, upper, lower, vw)
        if new != pos:
            when = ct.strftime("%H:%M")
            if pos:
                close(fx, when, "stop")
            if new:
                pos, qty, entry, entry_t = new, shares_for(equity, fx), fx, when
                if qty < 1:
                    pos = 0
    if pos:
        ex = [b for b in bars if minute_index(b.t) >= exit_m]
        px = ex[0].o if ex else bars[-1].c
        close(px, exit_t.strftime("%H:%M"), "flatten")
    return trades


def run_backtest(days_by_symbol: dict, equity: float = 100_000.0, exit_t: time | None = None,
                 delay_min: int = 0, first_day: date | None = None) -> list[MTrade]:
    """days_by_symbol: {symbol: {date: [Bar, ...]}} (regular session only)."""
    exit_t = exit_t or datetime.strptime(config.FLATTEN_TIME, "%H:%M").time()
    sym = cfg("SYMBOL")
    days = days_by_symbol.get(sym, {})
    keys = [d for d in days if len(days[d]) >= 200]       # skip broken/half days for sigma history
    history, trades = [], []
    for i, d in enumerate(keys):
        bars = days[d]
        if i > 0 and (first_day is None or d >= first_day):
            trades += simulate_day(sym, history, days[keys[i - 1]], bars, equity, exit_t, delay_min)
        history.append((bars[0].o, minute_closes(bars)))
    return trades


def stats(trades: list[MTrade]) -> dict:
    pnls = [t.pnl for t in trades]
    wins = [p for p in pnls if p > 0]
    gl = -sum(p for p in pnls if p <= 0)
    daily: dict[str, float] = {}
    for t in trades:
        daily[t.date] = daily.get(t.date, 0.0) + t.pnl
    eq = peak = mdd = 0.0
    for d in sorted(daily):
        eq += daily[d]
        peak = max(peak, eq)
        mdd = max(mdd, peak - eq)
    return {"trades": len(trades), "win_rate": len(wins) / len(trades) * 100 if trades else 0.0,
            "profit_factor": sum(wins) / gl if gl else float("inf"), "total_pnl": round(sum(pnls), 2),
            "max_drawdown": round(mdd, 2), "days_traded": len(daily)}


def fmt(s: dict) -> str:
    return (f"{s['trades']} trades, {s['win_rate']:.0f}% win, PF {s['profit_factor']:.2f}, "
            f"P&L ${s['total_pnl']:,.0f}, max DD ${s['max_drawdown']:,.0f}")


def yearly_report(trades: list[MTrade]) -> list[str]:
    years = sorted({t.date[:4] for t in trades})
    return [f"{y}: {fmt(stats([t for t in trades if t.date.startswith(y)]))}" for y in years]


def main(argv=None):
    from data import load_bars_csv, regular_session, split_by_day
    ap = argparse.ArgumentParser()
    ap.add_argument("--backtest", metavar="BARS_CSV_GZ", required=True)
    ap.add_argument("--delay", type=int, default=0, help="minutes between signal and fill")
    a = ap.parse_args(argv)
    bars = load_bars_csv(a.backtest)
    days = {s: split_by_day(regular_session(b)) for s, b in bars.items()}
    trades = run_backtest(days, delay_min=a.delay)
    lines = [f"Momentum backtest, {cfg('SYMBOL')}, $100,000 at {cfg('LEVERAGE')}x, fills {a.delay} min late, "
             f"costs ${cfg('COST_PER_SHARE')}/share/side",
             "All: " + fmt(stats(trades))] + yearly_report(trades)
    print("\n".join(lines))
    return lines


if __name__ == "__main__":
    main()
