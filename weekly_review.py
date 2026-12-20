"""Weekly self-review: re-test the strategy and switch settings ONLY when a change holds up
on data it was not tuned on.

Momentum strategy (config.STRATEGY == "momentum", the live one): see momentum_review().
Uses all saved bars (data/bars_long.csv.gz + the refreshed data/bars_1min.csv.gz), compares the
paper account with the backtest day by day, and tests a small grid of settings (MOM_GRID).
It switches only if a candidate beats the current Sharpe by MOM_SHARPE_MARGIN in each of three
periods (two older halves + the last year), earns at least as much in the last year, and the
last switch is MOM_MIN_WEEKS_BETWEEN weeks old. The choice goes to auto_momentum.json.
Round 3 research (STRATEGY_NOTES.md) found no change that would pass, so most weeks say KEEP.

Sweep + FVG strategy ("ict", no longer traded):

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
import sys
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


# ------------------------------------------------------------------ momentum review
# Settings the weekly review may change, and the values it may choose from. Everything else
# (symbol, sides, leverage, costs, check times, paper-only safety) is never touched.
MOM_GRID = dict(LOOKBACK_DAYS=[10, 14, 20], BAND_MULT=[0.8, 1.0, 1.2], FIRST_CHECK=["10:00", "10:30"])
MOM_SHARPE_MARGIN = 0.3     # a candidate must beat current Sharpe by this much in EVERY period
MOM_MIN_WEEKS_BETWEEN = 4   # no switch within this many weeks of the last one
MOM_RECENT_WEEKS = 52       # the most recent period; older data is split into two halves
AUTO_MOMENTUM = "auto_momentum.json"
LIVE_FILL_DELAY = 3         # live checks run at :03/:33


def mom_settings(params: dict) -> dict:
    """Map MOMENTUM settings to momentum_lab.run() arguments."""
    h, m = map(int, params["FIRST_CHECK"].split(":"))
    lh, lm = map(int, params["LAST_CHECK"].split(":"))
    return dict(lb=params["LOOKBACK_DAYS"], mult=params["BAND_MULT"], every=params["CHECK_EVERY_MIN"],
                first=h * 60 + m - 570, last=lh * 60 + lm - 570)


def mom_switch_decision(cur: list[dict], cands: dict, last_change: str | None, today: date):
    """cur: [stats per period] for the current settings; cands: {name: (params, [stats per period])}.
    stats need 'sharpe' and 'ann'. Returns (name, params, stats) of the switch, or None.
    Rules: beat current Sharpe by MOM_SHARPE_MARGIN in every period, earn at least as much per year
    in the most recent period, and the last switch is at least MOM_MIN_WEEKS_BETWEEN weeks old."""
    if last_change and (today - date.fromisoformat(last_change)).days < MOM_MIN_WEEKS_BETWEEN * 7:
        return None
    ok = [(min(s["sharpe"] - c["sharpe"] for s, c in zip(st, cur)), name, p, st)
          for name, (p, st) in cands.items()
          if all(s["sharpe"] >= c["sharpe"] + MOM_SHARPE_MARGIN for s, c in zip(st, cur))
          and st[-1]["ann"] >= cur[-1]["ann"]]
    if not ok:
        return None
    ok.sort(key=lambda r: -r[0])
    return ok[0][1:]


def live_vs_backtest(lab, daily_bt, days) -> list[str]:
    """Compare paper-account P&L per day with what the backtest made on the same days."""
    from report import read_rows
    sym = config.MOMENTUM["SYMBOL"]
    live: dict[str, float] = {}
    for r in read_rows(config.TRADES):
        if r.get("symbol") == sym and r.get("pnl") not in ("", None):
            live[r["date"]] = live.get(r["date"], 0.0) + float(r["pnl"])
    idx = {d.isoformat(): i for i, d in enumerate(days)}
    both = sorted(d for d in live if d in idx)
    if not both:
        return ["No paper trading days to compare with the backtest yet."]
    lt = sum(live[d] for d in both); bt = sum(daily_bt[idx[d]] for d in both)
    same = sum((live[d] > 0) == (daily_bt[idx[d]] > 0) for d in both)
    out = [f"{len(both)} paper days: paper P&L ${lt:,.0f} vs backtest ${bt:,.0f} on the same days "
           f"(fills {LIVE_FILL_DELAY} min after each check); same win/loss on {same} of {len(both)} days.",
           "Recent days (paper vs backtest):"]
    out += [f"- {d}: ${live[d]:,.0f} vs ${daily_bt[idx[d]]:,.0f}" for d in both[-7:]]
    gap = lt - bt
    if len(both) >= 10 and gap < -0.01 * 100_000:
        out.append(f"NOTE: paper is ${-gap:,.0f} behind the backtest. Check fill times in live_log.csv.")
    return out


def momentum_review(today: date | None = None):
    """Weekly review for the momentum strategy (see MOM_* rules above)."""
    import numpy as np
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "research"))
    import momentum_lab as lab
    today = today or date.today()
    lab.use(lab.load(["data/bars_long.csv.gz", BARS]))
    sym = config.MOMENTUM["SYMBOL"]
    days = lab.A[sym]["days"]
    first, last = days[0], days[-1]
    recent_start = last - timedelta(weeks=MOM_RECENT_WEEKS)
    older = days[(days < recent_start)]
    mid = older[len(older) // 2] if len(older) else recent_start
    masks = [(days < mid), (days >= mid) & (days < recent_start), days >= recent_start]
    labels = [f"{first} to {mid}", f"{mid} to {recent_start}", f"last {MOM_RECENT_WEEKS} weeks"]

    def evaluate(params):
        d, t = lab.robust(sym=sym, **mom_settings(params))
        return [lab.summ(d, t, mask=m) for m in masks], d

    current = dict(config.MOMENTUM)
    cur_stats, cur_daily = evaluate(current)
    cands = {}
    for combo in itertools.product(*MOM_GRID.values()):
        p = dict(current, **dict(zip(MOM_GRID, combo)))
        if all(p[k] == current[k] for k in MOM_GRID):
            continue
        cands[",".join(f"{k}={v}" for k, v in zip(MOM_GRID, combo))] = (p, evaluate(p)[0])

    last_change = None
    if os.path.exists(AUTO_MOMENTUM):
        with open(AUTO_MOMENTUM) as f:
            last_change = json.load(f).get("chosen_on")
    pick = mom_switch_decision(cur_stats, cands, last_change, today)

    def line(s):
        return (f"Sharpe {s['sharpe']}, {s['ann']}%/yr, {s['n']:.0f} trades, PF {s['pf']}, max DD ${s['dd']:,}")

    bt_live, _ = lab.run(sym=sym, delay=LIVE_FILL_DELAY, **mom_settings(current))
    all_dd = lab.summ(cur_daily, [(0, 1, 1)])["dd"]
    cur_txt = {k: current[k] for k in MOM_GRID}
    lines = [f"# Weekly review {today.isoformat()} (momentum, {sym})", "",
             f"Paper account: {paper_summary()}", "",
             "## Paper vs backtest", *live_vs_backtest(lab, bt_live, days), "",
             f"## Settings check (data {first} to {last}, fills 2-12 min late averaged)",
             f"Current settings {json.dumps(cur_txt)}:"]
    lines += [f"- {lab_}: {line(s)}" for lab_, s in zip(labels, cur_stats)]
    lines += [f"Worst backtest drawdown at these settings: ${all_dd:,}.", ""]
    if pick:
        name, p, st = pick
        changed = "; ".join(f"{k} {current[k]} -> {p[k]}" for k in MOM_GRID if current[k] != p[k])
        lines += [f"DECISION: SWITCH to {name}", f"Changed: {changed}"]
        lines += [f"- {lab_}: {line(s)}" for lab_, s in zip(labels, st)]
        with open(AUTO_MOMENTUM, "w") as f:
            json.dump(dict({k: p[k] for k in MOM_GRID}, chosen_by=name, chosen_on=today.isoformat()), f, indent=2)
    else:
        why = (f"last change was {last_change}, under {MOM_MIN_WEEKS_BETWEEN} weeks ago"
               if last_change and (today - date.fromisoformat(last_change)).days < MOM_MIN_WEEKS_BETWEEN * 7
               else f"no setting beat the current Sharpe by {MOM_SHARPE_MARGIN} in all three periods")
        lines += [f"DECISION: KEEP current settings ({why})."]
    best = sorted(cands.items(), key=lambda kv: -min(s["sharpe"] - c["sharpe"] for s, c in zip(kv[1][1], cur_stats)))
    lines += ["", f"Closest of {len(cands)} alternatives (Sharpe in each period vs current "
              f"{'/'.join(str(s['sharpe']) for s in cur_stats)}):"]
    lines += [f"- {n}: {'/'.join(str(s['sharpe']) for s in st)}" for n, (p, st) in best[:3]]
    text = "\n".join(lines) + "\n"
    with open("weekly_review.md", "w") as f:
        f.write(text)
    print(text)
    return text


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
