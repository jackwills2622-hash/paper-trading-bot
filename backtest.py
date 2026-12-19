"""Run the strategy over the last N days of 1-minute IEX bars.

    python backtest.py            # last config.BACKTEST_DAYS calendar days
    python backtest.py --days 30

Fill model (deliberately conservative):
  * The limit order is placed after the bar that completes the FVG closes.
    It fills on a later bar that trades through the limit price.
  * Unfilled after ENTRY_TIMEOUT_BARS bars, or at TRADE_WINDOW_END -> cancelled.
  * On the fill bar only the stop is checked. After that, if one bar touches
    both stop and target, the stop is assumed to hit first.
  * Anything still open is closed at the open of the FLATTEN_TIME bar
    (or shortly before an early close).
  * No commissions (Alpaca has none), no slippage on limit/stop prices.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta

import config
from strategy import Bar, Setup, SymbolDay, compute_levels, day_context, hhmm


@dataclass
class Trade:
    date: str
    symbol: str
    direction: str
    levels: str
    setup_time: str
    entry_time: str
    entry: float
    stop: float
    target: float
    qty: int
    exit_time: str
    exit: float
    reason: str
    pnl: float
    r_multiple: float


def flatten_time_for(bars: list[Bar]):
    ft = hhmm(config.FLATTEN_TIME)
    if bars:
        last = bars[-1].t
        early = (datetime.combine(last.date(), last.time()) -
                 timedelta(minutes=config.EARLY_CLOSE_FLATTEN_MINUTES - 1)).time()
        if early < ft:
            return early
    return ft


def _close(setup: Setup, fill_t, exit_t, exit_px, reason) -> Trade:
    sign = 1 if setup.direction == "long" else -1
    pnl = round(sign * (exit_px - setup.entry) * setup.qty, 2)
    r = round(sign * (exit_px - setup.entry) / setup.risk_per_share, 2)
    return Trade(setup.t.date().isoformat(), setup.symbol, setup.direction, "+".join(setup.sweep.levels),
                 setup.t.strftime("%H:%M"), fill_t.strftime("%H:%M"), setup.entry, setup.stop,
                 setup.target, setup.qty, exit_t.strftime("%H:%M"), round(exit_px, 2), reason, pnl, r)


def simulate_day(symbol: str, prev_bars: list[Bar], bars: list[Bar]):
    """Returns (trades, n_sweeps, n_setups) for one symbol-day."""
    levels = compute_levels(prev_bars, bars)
    sd = SymbolDay(symbol, levels, context=day_context(prev_bars, bars))
    trades: list[Trade] = []
    pending: Setup | None = None
    waited = 0
    pos: Setup | None = None
    fill_t = None
    window_end = hhmm(config.TRADE_WINDOW_END)
    flat_t = flatten_time_for(bars)

    for bar in bars:
        tod = bar.t.time()
        # --- manage open position
        if pos is not None:
            if tod >= flat_t:
                trades.append(_close(pos, fill_t, bar.t, bar.o, "flatten"))
                pos = None
            else:
                hit_stop = bar.h >= pos.stop if pos.direction == "short" else bar.l <= pos.stop
                hit_tgt = bar.l <= pos.target if pos.direction == "short" else bar.h >= pos.target
                if hit_stop:
                    trades.append(_close(pos, fill_t, bar.t, pos.stop, "stop"))
                    pos = None
                elif hit_tgt:
                    trades.append(_close(pos, fill_t, bar.t, pos.target, "target"))
                    pos = None
        # --- manage pending entry
        elif pending is not None:
            if tod >= window_end:
                pending = None
                sd.order_pending = False
            else:
                touched = bar.h >= pending.entry if pending.direction == "short" else bar.l <= pending.entry
                if touched:
                    pos, fill_t, pending = pending, bar.t, None
                    sd.order_pending = False
                    sd.trades_taken += 1
                    hit_stop = bar.h >= pos.stop if pos.direction == "short" else bar.l <= pos.stop
                    if hit_stop:
                        trades.append(_close(pos, fill_t, bar.t, pos.stop, "stop"))
                        pos = None
                else:
                    waited += 1
                    if waited >= config.ENTRY_TIMEOUT_BARS:
                        pending = None
                        sd.order_pending = False

        # --- strategy sees the closed bar
        for ev in sd.on_bar(bar):
            if isinstance(ev, Setup) and pending is None and pos is None and not sd.done():
                pending, waited = ev, 0
                sd.order_pending = True

    if pos is not None and bars:
        last = bars[-1]
        trades.append(_close(pos, fill_t, last.t, last.c, "eod"))
    return trades, len(sd.sweeps), len(sd.setups)


def stats(trades: list[Trade]) -> dict:
    pnls = [t.pnl for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    gross_win, gross_loss = sum(wins), -sum(losses)
    eq = peak = mdd = 0.0
    for p in pnls:
        eq += p
        peak = max(peak, eq)
        mdd = max(mdd, peak - eq)
    return {
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": (len(wins) / len(trades) * 100) if trades else 0.0,
        "profit_factor": (gross_win / gross_loss) if gross_loss > 0 else (float("inf") if gross_win else 0.0),
        "total_pnl": round(sum(pnls), 2),
        "max_drawdown": round(mdd, 2),
        "avg_win": round(gross_win / len(wins), 2) if wins else 0.0,
        "avg_loss": round(-gross_loss / len(losses), 2) if losses else 0.0,
    }


def run_backtest(bars_by_symbol: dict[str, list[Bar]], first_day=None):
    from data import regular_session, split_by_day
    all_trades, n_sweeps, n_setups, n_days = [], 0, 0, set()
    for sym, bars in bars_by_symbol.items():
        days = split_by_day(regular_session(bars))
        keys = list(days)
        for i in range(1, len(keys)):
            if first_day and keys[i] < first_day:
                continue
            tr, sw, st = simulate_day(sym, days[keys[i - 1]], days[keys[i]])
            all_trades += tr
            n_sweeps += sw
            n_setups += st
            n_days.add(keys[i])
    all_trades.sort(key=lambda t: (t.date, t.entry_time, t.symbol))
    return all_trades, n_sweeps, n_setups, len(n_days)


def format_summary(s: dict, days: int, sweeps: int, setups: int, start, end) -> str:
    pf = "inf" if s["profit_factor"] == float("inf") else f"{s['profit_factor']:.2f}"
    return "\n".join([
        f"Profile: {config.STRATEGY_PROFILE}",
        f"Backtest {start:%Y-%m-%d} to {end:%Y-%m-%d}  ({days} trading days, {', '.join(config.SYMBOLS)}, IEX 1-min)",
        f"Sweeps seen:   {sweeps}",
        f"Setups (FVG):  {setups}",
        f"Trades filled: {s['trades']}  (wins {s['wins']}, losses {s['losses']})",
        f"Win rate:      {s['win_rate']:.1f}%",
        f"Profit factor: {pf}",
        f"Total P&L:     ${s['total_pnl']:,.2f}",
        f"Max drawdown:  ${s['max_drawdown']:,.2f}",
        f"Avg win/loss:  ${s['avg_win']:,.2f} / ${s['avg_loss']:,.2f}",
    ])


def main():
    from data import ET, fetch_bars
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=config.BACKTEST_DAYS)
    args = ap.parse_args()
    end = datetime.now(ET) - timedelta(minutes=20)
    start = end - timedelta(days=args.days + 5)   # +5 so the first day has a "yesterday"
    bars = fetch_bars(config.SYMBOLS, start, end)
    trades, sweeps, setups, ndays = run_backtest(bars, (end - timedelta(days=args.days)).date())
    s = stats(trades)
    summary = format_summary(s, ndays, sweeps, setups, end - timedelta(days=args.days), end)
    print(summary)
    with open(config.BACKTEST_SUMMARY, "w") as f:
        f.write(summary + "\n")
    with open(config.BACKTEST_TRADES, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(Trade.__dataclass_fields__))
        w.writeheader()
        for t in trades:
            w.writerow(asdict(t))
    print(f"\nWrote {config.BACKTEST_TRADES} ({len(trades)} trades) and {config.BACKTEST_SUMMARY}")


if __name__ == "__main__":
    main()
