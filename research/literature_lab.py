"""Literature strategies on 1-min bars: (1) noise-area intraday momentum (Zarattini/Aziz/Barbon 2024),
(2) 5-min opening range breakout (Zarattini/Aziz 2023). Returns per-day % returns at 1x notional, net of costs."""
import sys, os, math
sys.path.insert(0, os.getcwd()); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from datetime import time
import ideas_lab as lab
COST_PER_SHARE = 0.0045   # commission-equivalent + slippage per side, as in the paper (Alpaca: slippage only)

def minute_closes(bars):
    """dict minute-index(0..389) -> close, forward filled."""
    out = [None]*390; last = None; j = 0
    bm = {(b.t.hour*60+b.t.minute-570): b for b in bars}
    for i in range(390):
        if i in bm: last = bm[i].c
        out[i] = last
    return out

def noise_momentum(days, lookback=14, vm=1.0, check_every=30, use_vwap=True, sides=("long","short"), delay=0):
    ks = list(days); res = []
    mc = {d: minute_closes(days[d]) for d in ks}
    for i in range(lookback+1, len(ks)):
        d, pd = ks[i], ks[i-1]
        bars = days[d]
        if len(bars) < 300: continue
        op = bars[0].o; pc = days[pd][-1].c
        hist = ks[i-lookback:i]
        sig = []
        for m in range(390):
            vals = [abs(mc[h][m]/days[h][0].o - 1) for h in hist if mc[h][m] is not None]
            sig.append(vm*sum(vals)/len(vals) if vals else None)
        ub_base, lb_base = max(op, pc), min(op, pc)
        pos = 0; entry = 0; pnl = 0.0; ntr = 0
        cumpv = cumv = 0.0; bi = 0
        bm = {(b.t.hour*60+b.t.minute-570): b for b in bars}
        for m in range(390):
            b = bm.get(m)
            if b: cumpv += (b.h+b.l+b.c)/3*b.v; cumv += b.v
            px = mc[d][m]
            if px is None or sig[m] is None: continue
            vw = cumpv/cumv if cumv else px
            ub, lb = ub_base*(1+sig[m]), lb_base*(1-sig[m])
            last = m == 389
            if (m+1) % check_every == 0 and m >= 29 or last:   # checks at 10:00, 10:30 ... (bar closing at HH:29 -> act at HH:30)
                if last:
                    if pos: pnl += pos*(px-entry)/entry - COST_PER_SHARE/entry; pos = 0
                    break
                fx = mc[d][min(m+delay, 388)] or px   # price actually traded (late cron)
                # exits
                if pos == 1:
                    stop = max(ub, vw) if use_vwap else ub
                    if px < stop: pnl += (fx-entry)/entry - COST_PER_SHARE/entry; pos = 0
                elif pos == -1:
                    stop = min(lb, vw) if use_vwap else lb
                    if px > stop: pnl += (entry-fx)/entry - COST_PER_SHARE/entry; pos = 0
                if pos == 0:
                    if px > ub and "long" in sides: pos, entry = 1, fx; pnl -= COST_PER_SHARE/fx; ntr += 1
                    elif px < lb and "short" in sides: pos, entry = -1, fx; pnl -= COST_PER_SHARE/fx; ntr += 1
        res.append((d, pnl, ntr))
    return res

def orb5(days, rr=10.0, sides=("long","short")):
    ks = list(days); res = []
    for i in range(1, len(ks)):
        d = ks[i]; bars = days[d]
        first = [b for b in bars if b.t.time() < time(9,35)]
        rest = [b for b in bars if b.t.time() >= time(9,35)]
        if len(first) < 3 or not rest: continue
        o, c = first[0].o, first[-1].c; hi = max(b.h for b in first); lo = min(b.l for b in first)
        if c == o: res.append((d, 0.0, 0, 0.0)); continue
        dirn = 1 if c > o else -1
        if ("long" if dirn==1 else "short") not in sides: res.append((d,0.0,0,0.0)); continue
        entry = rest[0].o; stop = lo if dirn == 1 else hi
        risk = abs(entry-stop)
        if risk <= 0.01: res.append((d,0.0,0,0.0)); continue
        tgt = entry + dirn*rr*risk; ex = None
        for b in rest:
            if b.t.time() >= time(15,59): ex = b.c; break
            if (dirn==1 and b.l <= stop) or (dirn==-1 and b.h >= stop): ex = stop; break
            if (dirn==1 and b.h >= tgt) or (dirn==-1 and b.l <= tgt): ex = tgt; break
        if ex is None: ex = rest[-1].c
        R = (dirn*(ex-entry) - 2*COST_PER_SHARE)/risk
        res.append((d, dirn*(ex-entry)/entry, 1, R))
    return res

def summarize(rows, label):
    r = [x[1] for x in rows]
    n = len(r); 
    if not n: return f"{label}: no days"
    mu = sum(r)/n; sd = (sum((x-mu)**2 for x in r)/max(1,n-1))**.5
    sharpe = mu/sd*math.sqrt(252) if sd else 0
    eq = 1; peak = 1; mdd = 0
    for x in r: eq *= 1+x; peak = max(peak, eq); mdd = max(mdd, 1-eq/peak)
    yrs = n/252
    cagr = eq**(1/yrs)-1 if yrs > 0 else 0
    tr = sum(x[2] for x in rows)
    extra = ""
    if len(rows[0]) > 3:
        Rs = [x[3] for x in rows if x[2]]
        extra = f" avgR={sum(Rs)/len(Rs):+.3f} winR={sum(1 for x in Rs if x>0)/len(Rs)*100:.0f}%"
    return f"{label}: days={n} trades={tr} ann.return(1x)={cagr*100:+.1f}% Sharpe={sharpe:.2f} maxDD={mdd*100:.1f}%{extra}"
