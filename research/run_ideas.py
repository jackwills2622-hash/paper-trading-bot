import sys, os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import ideas_lab as lab
from datetime import date
path = sys.argv[1] if len(sys.argv) > 1 else "data/bars_1min.csv.gz"
B = {'STRATEGY_PROFILE':'early_sweep'}
V = {
 'baseline early_sweep': {},
 'A displacement body>=60%': {'DISPLACEMENT':0.6},
 'A displacement body>=70%': {'DISPLACEMENT':0.7},
 'B stop behind FVG candle 1': {'STOP_MODE':'fvg'},
 'C VWAP with-trend': {'VWAP_FILTER':'with'},
 'C VWAP against (reversion)': {'VWAP_FILTER':'against'},
 'D OR-trend with': {'OR_TREND':'with'},
 'D OR-trend against': {'OR_TREND':'against'},
 'E rel volume >= 1.0': {'RVOL_MIN':1.0},
 'E rel volume >= 1.2': {'RVOL_MIN':1.2},
 'F exit by 12:00': {'TIME_EXIT':'12:00'},
 'F exit by 13:00': {'TIME_EXIT':'13:00'},
 'G breakeven at +1.5R': {'BE_AT_R':1.5},
 'H 5-min FVG (silver bullet)': {'TF':5, 'SWEEP_LOOKAHEAD_BARS':6, 'ENTRY_TIMEOUT_BARS':4, 'SWEEP_WINDOW_END':'10:30'},
 'I skip wide stops (>3 ATR)': {'ATR_STOP_MAX':3.0},
 'J silver bullet window 10-11 sweeps': {'SWEEP_WINDOW_END':'11:00'},
}
for prof in sys.argv[2:] or ['early_sweep']:
    print(f"== profile {prof} on {path}")
    for name, p in V.items():
        q = {'STRATEGY_PROFILE': prof}; q.update(p)
        t = lab.run(q, path, hi=date(2025,11,17))
        yr = {}
        for x in t: yr[x.date[:4]] = yr.get(x.date[:4],0)+x.r_multiple
        print(f"{name:38s} {lab.fmt(lab.stats(t))} | " + " ".join(f"{k[2:]}:{v:+.0f}" for k,v in sorted(yr.items())))
