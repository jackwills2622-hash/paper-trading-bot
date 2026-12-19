"""Research harness: variants of the sweep+FVG bot plus two literature strategies.
Run from the repo root, e.g.  python research/run_ideas.py data/bars_long.csv.gz early_sweep"""
import sys, os, math
sys.path.insert(0, os.getcwd())
import config, strategy, backtest
from strategy import hhmm, find_fvg, make_setup, detect_sweeps, direction_allowed, SymbolDay
from data import load_bars_csv, split_by_day, regular_session
from datetime import time

BASE = {k: getattr(config, k) for k in dir(config) if k.isupper()}
EXTRA_DEFAULTS = dict(DISPLACEMENT=None, STOP_MODE="wick", VWAP_FILTER=None, OR_TREND=None,
                      RVOL_MIN=None, TIME_EXIT=None, BE_AT_R=None, TF=1, ATR_STOP_MAX=None, IFVG=False)

def setp(params):
    for k, v in BASE.items(): setattr(config, k, v)
    globals_ = dict(EXTRA_DEFAULTS); globals_.update({k: v for k, v in params.items() if k in EXTRA_DEFAULTS})
    for k, v in params.items():
        if k == "STRATEGY_PROFILE":
            for kk, vv in config.PROFILES[v].items(): setattr(config, kk, vv)
        elif k not in EXTRA_DEFAULTS: setattr(config, k, v)
    return globals_

def agg(bars, n):
    if n == 1: return bars
    out = []
    for i in range(0, len(bars) - n + 1, n):
        g = bars[i:i+n]
        out.append(strategy.Bar(g[-1].t, g[0].o, max(b.h for b in g), min(b.l for b in g), g[-1].c, sum(b.v for b in g)))
    return out

class LabDay(SymbolDay):
    X = {}
    def on_bar(self, bar):
        X = self.X
        self.bars.append(bar); idx = len(self.bars) - 1; events = []
        if not self.in_window(bar.t) or not self.levels: return events
        if idx >= 2 and not self.order_pending and not self.done():
            b1, b2, b3 = self.bars[idx-2], self.bars[idx-1], bar
            for sw in reversed(self.sweeps):
                if idx - sw.idx > config.SWEEP_LOOKAHEAD_BARS or self._invalidated(sw, idx): continue
                if idx - 2 < sw.idx: continue
                if X.get("IFVG"):
                    gap = None
                    opp = "long" if sw.direction == "short" else "short"
                    lo_i = max(2, sw.idx - 10)
                    for j in range(idx - 1, lo_i - 1, -1):     # opposite-direction gaps formed before this bar
                        g = find_fvg(self.bars[j-2], self.bars[j-1], self.bars[j], opp)
                        if not g: continue
                        top, bot = g
                        if sw.direction == "short" and bar.c < bot and b2.c >= bot: gap = (bot + 0.0, bot); break
                        if sw.direction == "long" and bar.c > top and b2.c <= top: gap = (top, top - 0.0); break
                    if not gap: continue
                    gap = (gap[0], gap[1]) if sw.direction == "short" else (gap[0], gap[1])
                else:
                    gap = find_fvg(b1, b2, b3, sw.direction)
                if not gap: continue
                if X["DISPLACEMENT"]:
                    rng = b2.h - b2.l
                    if rng <= 0 or abs(b2.c - b2.o) / rng < X["DISPLACEMENT"]: continue
                    if (b2.c > b2.o) != (sw.direction == "long"): continue
                st = make_setup(self.symbol, sw, idx, bar, gap)
                if st and X["STOP_MODE"] == "fvg":
                    # stop just beyond the first candle of the gap (tighter)
                    stop = round(b1.h + config.STOP_BUFFER, 2) if sw.direction == "short" else round(b1.l - config.STOP_BUFFER, 2)
                    risk = abs(st.entry - stop)
                    if (sw.direction == "short" and stop <= st.entry) or (sw.direction == "long" and stop >= st.entry): st = None
                    else:
                        st.stop = stop; st.risk_per_share = risk
                        st.target = round(st.entry - config.REWARD_RISK * risk if sw.direction == "short" else st.entry + config.REWARD_RISK * risk, 2)
                        st.qty = strategy.position_size(st.entry, stop)
                        if st.qty < 1: st = None
                if st and not self.accept(st, idx): continue
                if st:
                    self.setups.append(st); events.append(st); break
        if bar.t.time() >= hhmm(config.SWEEP_WINDOW_END): return events
        for sw in detect_sweeps(bar, idx, self.levels):
            if not direction_allowed(sw.direction, self.context): continue
            self.sweeps.append(sw); events.append(sw)
        return events

    def accept(self, st, idx):
        X, c = self.X, self.context or {}
        sgn = 1 if st.direction == "long" else -1
        if X["VWAP_FILTER"]:
            bs = self.bars[:idx+1]; v = sum(b.v for b in bs)
            vw = sum((b.h+b.l+b.c)/3*b.v for b in bs)/v if v else bs[-1].c
            above = st.entry > vw
            if X["VWAP_FILTER"] == "with" and above != (sgn > 0): return False      # long above vwap / short below
            if X["VWAP_FILTER"] == "against" and above == (sgn > 0): return False   # mean-reversion side
        if X["OR_TREND"]:
            ob = [b for b in self.bars if b.t.time() < hhmm(config.OPENING_RANGE_END)]
            tr = ob[-1].c - ob[0].o if ob else 0
            if X["OR_TREND"] == "with" and sgn * tr <= 0: return False
            if X["OR_TREND"] == "against" and sgn * tr >= 0: return False
        if X["RVOL_MIN"] is not None and c.get("rvol", 1) < X["RVOL_MIN"]: return False
        if X["ATR_STOP_MAX"] is not None and c.get("atr") and st.risk_per_share / c["atr"] > X["ATR_STOP_MAX"]: return False
        return True

def simulate_day(sym, prev, bars, X, rvol):
    tf = X["TF"]
    levels = strategy.compute_levels(prev, bars)
    ctx = strategy.day_context(prev, bars) or {}
    ctx["rvol"] = rvol
    LabDay.X = X
    sd = LabDay(sym, levels, context=ctx)
    feed = agg(bars, tf)  # signal bars
    trades = []; pending = None; pos = None; waited = 0; be = False
    window_end = hhmm(config.TRADE_WINDOW_END); flat_t = backtest.flatten_time_for(bars)
    texit = hhmm(X["TIME_EXIT"]) if X["TIME_EXIT"] else None
    # Execution on 1-min bars; signals on tf-min bars (setup available after agg bar closes).
    fi = 0; sig_by_close = {}
    for b in feed: sig_by_close[b.t] = b
    for bar in bars:
        tod = bar.t.time()
        if pos is not None:
            if tod >= flat_t or (texit and tod >= texit):
                trades.append(backtest._close(pos, fill_t, bar.t, bar.o, "flatten")); pos = None
            else:
                hs = bar.h >= pos.stop if pos.direction == "short" else bar.l <= pos.stop
                ht = bar.l <= pos.target if pos.direction == "short" else bar.h >= pos.target
                if hs: trades.append(backtest._close(pos, fill_t, bar.t, pos.stop, "stop")); pos = None
                elif ht: trades.append(backtest._close(pos, fill_t, bar.t, pos.target, "target")); pos = None
                elif X["BE_AT_R"]:
                    r = X["BE_AT_R"] * pos.risk_per_share
                    if pos.direction == "long" and bar.h >= pos.entry + r: pos.stop = max(pos.stop, pos.entry)
                    if pos.direction == "short" and bar.l <= pos.entry - r: pos.stop = min(pos.stop, pos.entry)
        elif pending is not None:
            if tod >= window_end: pending = None; sd.order_pending = False
            else:
                touched = bar.h >= pending.entry if pending.direction == "short" else bar.l <= pending.entry
                if touched:
                    pos, fill_t, pending = pending, bar.t, None
                    pos.stop0 = pos.stop
                    sd.order_pending = False; sd.trades_taken += 1
                    hs = bar.h >= pos.stop if pos.direction == "short" else bar.l <= pos.stop
                    if hs: trades.append(backtest._close(pos, fill_t, bar.t, pos.stop, "stop")); pos = None
                else:
                    waited += 1
                    if waited >= config.ENTRY_TIMEOUT_BARS * tf: pending = None; sd.order_pending = False
        if bar.t in sig_by_close:
            for ev in sd.on_bar(sig_by_close[bar.t]):
                if isinstance(ev, strategy.Setup) and pending is None and pos is None and not sd.done():
                    pending, waited = ev, 0; sd.order_pending = True
    if pos is not None:
        trades.append(backtest._close(pos, fill_t, bars[-1].t, bars[-1].c, "eod"))
    # R multiples relative to original stop
    return trades

_CACHE = {}
def days_for(path):
    if path not in _CACHE:
        B = load_bars_csv(path)
        D = {}
        for s, l in B.items():
            days = split_by_day(regular_session(l))
            days = {d: v for d, v in days.items() if len(v) >= 200}   # skip broken days
            D[s] = days
        # relative volume: first-30-min volume vs mean of previous 20 days
        RV = {}
        for s, days in D.items():
            ks = list(days); vols = []
            for d in ks:
                v = sum(b.v for b in days[d] if b.t.time() < time(10, 0))
                RV[(s, d)] = v / (sum(vols[-20:]) / len(vols[-20:])) if len(vols) >= 10 and sum(vols[-20:]) else 1.0
                vols.append(v)
        _CACHE[path] = (D, RV)
    return _CACHE[path]

def run(params, path="data/bars_1min.csv.gz", lo=None, hi=None):
    X = setp(params)
    D, RV = days_for(path)
    trades = []
    for s, days in D.items():
        if s not in config.SYMBOLS: continue
        ks = list(days)
        for i in range(1, len(ks)):
            d = ks[i]
            if (lo and d < lo) or (hi and d >= hi): continue
            trades += simulate_day(s, days[ks[i-1]], days[d], X, RV[(s, d)])
    trades.sort(key=lambda t: (t.date, t.entry_time))
    setp({})
    return trades

def stats(tr):
    s = backtest.stats(tr)
    s["R"] = round(sum(t.r_multiple for t in tr), 1)
    return s

def fmt(s):
    pf = s['profit_factor']
    return f"n={s['trades']:4d} win={s['win_rate']:5.1f}% PF={pf:5.2f} P&L={s['total_pnl']:8.0f} R={s['R']:6.1f} DD={s['max_drawdown']:6.0f}"
