"""Weekly self-review: re-test the strategy on the latest year of bars and
switch settings ONLY when a change holds up on data it was not tuned on.

    python data.py --save 400      # refresh bars first
    python weekly_review.py

Rules (to avoid chasing noise):
  * holdout = the most recent HOLDOUT_WEEKS; training = everything before it, split in two halves
  * a candidate must make money with PF >= MIN_PF in BOTH training halves (>= MIN_TRADES each)
    and make money in the holdout
  * score = the worse of the two training-half profit factors
  * switch only if the best candidate beats the current settings' score by SWITCH_MARGIN
    AND does at least as well as the current settings on the holdout
  * only strategy settings can change; risk per trade, max shares and the paper-only
    safety checks are never touched
Writes weekly_review.md, and auto_profile.json when the settings change.
"""
from __future__ import annotations

import itertools
import json
import os
from datetime import date, timedelta

import backtest
import config
from data import load_bars_csv

BARS = "data/bars_1min.csv.gz"
HOLDOUT_WEEKS = 8
MIN_PF = 1.2
MIN_TRADES = 20
SWITCH_MARGIN = 1.10
GRID = dict(
    SWEEP_WINDOW_END=["10:10", "10:15", "10:20", "10:30"],
    MIN_FVG_SIZE=[0.10, 0.20, 0.30, 0.50],
    REWARD_RISK=[2.0, 2.5, 3.0],
    WITH_GAP_MIN_ATR=[None, 2.0, 3.0],
    ENTRY_EDGE=["near", "mid"],
)
KEYS = list(config.PROFILES["original"])
BASE = {k: getattr(config, k) for k in dir(config) if k.isupper()}


def evaluate(params: dict, bars, periods) -> list[dict]:
    for k, v in BASE.items():
        setattr(config, k, v)
    for k, v in params.items():
        setattr(config, k, v)
    trades, _, _, _ = backtest.run_backtest(bars)
    out = []
    for lo, hi in periods:
        out.append(backtest.stats([t for t in trades if lo.isoformat() <= t.date < hi.isoformat()]))
    for k, v in BASE.items():
        setattr(config, k, v)
    return out


def score(res) -> float:
    a, b, _ = res
    if min(a["trades"], b["trades"]) < MIN_TRADES or a["total_pnl"] <= 0 or b["total_pnl"] <= 0:
        return 0.0
    return min(a["profit_factor"], b["profit_factor"])


def eligible(res) -> bool:
    return score(res) >= MIN_PF and res[2]["total_pnl"] > 0


def fmt(s) -> str:
    return (f"{s['trades']} trades, {s['win_rate']:.0f}% win, PF {s['profit_factor']:.2f}, "
            f"${s['total_pnl']:,.0f}, max DD ${s['max_drawdown']:,.0f}")


def paper_summary() -> str:
    from report import read_rows
    rows = read_rows(config.TRADES)
    if not rows:
        return "No paper trades yet."
    pnl = [float(r["pnl"]) for r in rows if r.get("pnl") not in ("", None)]
    wins = sum(p > 0 for p in pnl)
    recent = [float(r["pnl"]) for r in rows if r["date"] >= (date.today() - timedelta(days=7)).isoformat()]
    return (f"All paper trades: {len(pnl)} trades, {wins} wins, P&L ${sum(pnl):,.2f}. "
            f"Last 7 days: {len(recent)} trades, P&L ${sum(recent):,.2f}.")


def momentum_review():
    """Report-only health check for the momentum strategy. It never changes settings:
    re-tuning on one recent year is what made the sweep+FVG profiles look better than they were."""
    import momentum as M
    from data import regular_session, split_by_day
    bars = load_bars_csv(BARS)
    days = {s: split_by_day(regular_session(b)) for s, b in bars.items()}
    trades = M.run_backtest(days)
    last = max(t.date for t in trades) if trades else date.today().isoformat()
    cut8 = (date.fromisoformat(last) - timedelta(weeks=HOLDOUT_WEEKS)).isoformat()
    recent = [t for t in trades if t.date >= cut8]
    lines = [f"# Weekly review {date.today().isoformat()} (momentum, {config.MOMENTUM['SYMBOL']})", "",
             f"Paper account: {paper_summary()}", "",
             f"Backtest on the saved bars, $100,000 at {config.MOMENTUM['LEVERAGE']}x:",
             f"- whole file: {M.fmt(M.stats(trades))}",
             f"- last {HOLDOUT_WEEKS} weeks: {M.fmt(M.stats(recent))}", "",
             "Settings are not re-tuned automatically. A losing 8-week stretch is normal for this "
             "strategy (it happened in most years); look again if the last 8 weeks are worse than the "
             "worst drawdown in STRATEGY_NOTES.md."]
    text = "\n".join(lines) + "\n"
    with open("weekly_review.md", "w") as f:
        f.write(text)
    print(text)


def main():
    if config.STRATEGY == "momentum":
        return momentum_review()
    bars = load_bars_csv(BARS)
    last = max(b.t.date() for bl in bars.values() for b in bl)
    first = min(b.t.date() for bl in bars.values() for b in bl)
    hold_start = last - timedelta(weeks=HOLDOUT_WEEKS)
    mid = first + (hold_start - first) / 2
    periods = [(first, mid), (mid, hold_start), (hold_start, last + timedelta(days=1))]

    current_name = config.STRATEGY_PROFILE
    current = {k: getattr(config, k) for k in KEYS}
    cur_res = evaluate(current, bars, periods)

    cands = {f"profile:{n}": p for n, p in config.PROFILES.items() if n != "auto"}
    levels = current["USE_LEVELS"]
    for combo in itertools.product(*GRID.values()):
        p = dict(zip(GRID, combo), USE_LEVELS=levels)
        cands["grid:" + ",".join(f"{k}={v}" for k, v in zip(GRID, combo))] = p

    results = []
    for name, p in cands.items():
        res = evaluate(p, bars, periods)
        if eligible(res):
            results.append((score(res), name, p, res))
    results.sort(key=lambda r: -r[0])

    cur_score = score(cur_res)
    decision, new = "keep", None
    if results:
        best_score, best_name, best_p, best_res = results[0]
        same = all(best_p.get(k) == current.get(k) for k in KEYS)
        if (not same and best_score >= cur_score * SWITCH_MARGIN
                and best_res[2]["total_pnl"] >= cur_res[2]["total_pnl"]):
            decision, new = "switch", (best_name, best_p, best_res)

    lines = [f"# Weekly review {date.today().isoformat()}", "",
             f"Data {first} to {last}. Training halves {periods[0][0]} to {periods[1][1]}, "
             f"held-out last {HOLDOUT_WEEKS} weeks from {hold_start}.", "",
             f"Paper account: {paper_summary()}", "",
             f"Current settings ({current_name}): {json.dumps(current)}",
             f"- training half 1: {fmt(cur_res[0])}", f"- training half 2: {fmt(cur_res[1])}",
             f"- held-out: {fmt(cur_res[2])}", "",
             f"Tested {len(cands)} candidates; {len(results)} passed the rules.", ""]
    if decision == "switch":
        name, p, res = new
        lines += [f"DECISION: SWITCH to {name}", f"New settings: {json.dumps(p)}",
                  f"- training half 1: {fmt(res[0])}", f"- training half 2: {fmt(res[1])}",
                  f"- held-out: {fmt(res[2])}"]
        changed = {k: (current.get(k), p.get(k)) for k in KEYS if current.get(k) != p.get(k)}
        lines += ["Changed: " + "; ".join(f"{k} {a} -> {b}" for k, (a, b) in changed.items())]
        with open("auto_profile.json", "w") as f:
            json.dump(dict(p, chosen_by=name, chosen_on=date.today().isoformat()), f, indent=2)
    else:
        lines += ["DECISION: KEEP current settings (nothing beat them by enough on both training "
                  "halves and the held-out weeks)."]
    lines += ["", "Top 5 candidates:"]
    for sc, name, p, res in results[:5]:
        lines.append(f"- {name} | score {sc:.2f} | held-out {fmt(res[2])}")
    text = "\n".join(lines) + "\n"
    with open("weekly_review.md", "w") as f:
        f.write(text)
    print(text)


if __name__ == "__main__":
    main()
