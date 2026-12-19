import sys, itertools, time
sys.path.insert(0, '.')
import config, backtest
from data import load_bars_csv, split_by_day
from datetime import date
B = load_bars_csv('data/bars_1min.csv.gz')
DAYS = {s: split_by_day(l) for s, l in B.items()}
SPLIT = date(2026, 9, 20)
DEFAULT = {k: getattr(config, k) for k in dir(config) if k.isupper()}

def run(params, lo=None, hi=None):
    for k, v in DEFAULT.items(): setattr(config, k, v)
    for k, v in params.items(): setattr(config, k, v)
    trades = []
    for s, days in DAYS.items():
        ks = list(days)
        for i in range(1, len(ks)):
            d = ks[i]
            if (lo and d < lo) or (hi and d >= hi): continue
            tr, _, _ = backtest.simulate_day(s, days[ks[i-1]], days[d])
            trades += tr
    trades.sort(key=lambda t: (t.date, t.entry_time))
    return backtest.stats(trades), trades

def fmt(s):
    pf = s['profit_factor']
    return f"n={s['trades']:3d} win={s['win_rate']:5.1f}% PF={pf:5.2f} P&L={s['total_pnl']:8.0f} DD={s['max_drawdown']:6.0f}"
