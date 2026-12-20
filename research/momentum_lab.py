"""Round 3 research: can the live QQQ noise-area momentum bot be improved?

Fast numpy re-implementation of momentum.py's backtest (it reproduces momentum.py's
yearly numbers exactly at delay 0), plus every variant tested in STRATEGY_NOTES.md round 3.
Research only; needs numpy + pandas (not in requirements.txt, which is for the live bot).

    python research/momentum_lab.py            # runs all experiments (~15 s)

Protocol: TRAIN = 2021-2023, TEST = 2024-2026. A change counts only if it helps in BOTH.
Every result is the average over fills 2, 4, 6, 8, 10 and 12 minutes after the check,
because live runs fire at :03/:33 and GitHub cron is often later, and single-delay
results swing a lot (Sharpe 1.2-1.75 depending on the exact minute).
"""
import os, sys
import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BARS = os.path.join(ROOT, "data", "bars_long.csv.gz")


def load(paths=(BARS,)):
    """Bars from one or more saved files (later files win on overlapping minutes)."""
    df = pd.concat([pd.read_csv(p) for p in paths if os.path.exists(p)], ignore_index=True)
    df = df.drop_duplicates(["symbol", "t"], keep="last")
    df["t"] = pd.to_datetime(df.t, utc=True).dt.tz_convert("America/New_York")
    df["d"] = df.t.dt.date
    df["m"] = df.t.dt.hour * 60 + df.t.dt.minute - 570
    df = df[(df.m >= 0) & (df.m < 390)]
    out = {}
    for s, g in df.groupby("symbol"):
        cnt = g.groupby("d").size(); days = sorted(cnt[cnt >= 200].index)
        g = g[g.d.isin(set(days))]
        di = {d: i for i, d in enumerate(days)}; n = len(days)
        A = {k: np.full((n, 390), np.nan) for k in "ohlcv"}
        r, m = g.d.map(di).values, g.m.values
        for k in "ohlcv":
            A[k][r, m] = g[k].values
        C = pd.DataFrame(A["c"]).ffill(axis=1).values
        V = np.nan_to_num(A["v"]); tp = np.nan_to_num((A["h"] + A["l"] + A["c"]) / 3)
        cv = np.cumsum(V, 1); vw = np.where(cv > 0, np.cumsum(tp * V, 1) / np.where(cv > 0, cv, 1), C)
        op = np.array([row[~np.isnan(row)][0] for row in A["o"]])
        out[s] = dict(days=np.array(days), C=C, O=A["o"], H=A["h"], L=A["l"], V=V, VW=vw, op=op, lastc=C[:, -1])
    return out


A = None   # set by use() or main()
_cache = {}


def use(arrays):
    """Point the simulator at a loaded bar set (clears the band cache)."""
    global A
    A = arrays
    _cache.clear()
def sigma_tab(S,lb,mult):
    mv=np.abs(S['C']/S['op'][:,None]-1)
    n=len(mv); sig=np.full_like(mv,np.nan)
    cs=np.nancumsum(mv,0); 
    for i in range(lb,n): sig[i]=np.nanmean(mv[i-lb:i],0)
    return mult*sig
def exit_px(S,d,em):
    o=S['O'][d,em:]; k=np.where(~np.isnan(o))[0]
    return o[k[0]] if len(k) else S['C'][d,-1]
def run(sym='QQQ',lb=14,mult=1.0,every=30,first=30,last=330,delay=0,exit_m=355,vwap=True,sides=(1,-1),
        cost=0.0045,eq=100_000,lev=None,filt=None,entry_cut=None,trail=None,cstop=False,slip=0.02):
    """returns daily pnl array (len days), trades list. lev: array of leverage per day (default 1).
    filt(d)->allowed sides set. entry_cut: last minute allowing new entries."""
    S=A[sym]; key=(sym,lb,mult)
    if key not in _cache: _cache[key]=sigma_tab(S,lb,mult)
    sig=_cache[key]; C=S['C']; VW=S['VW']; n=len(C)
    daily=np.zeros(n); trades=[]
    checks=list(range(first,last+1,every))
    for d in range(lb+1,n):
        if d==0: continue
        op,pc=S['op'][d],S['lastc'][d-1]
        L=1.0 if lev is None else lev[d]
        if L<=0: continue
        allowed=set(sides) if filt is None else set(sides)&filt(d)
        pos=0;q=0;e=0;pnl=0
        stop_lvl=None; prev_m=None
        for ct in checks:
            m=ct-1
            if cstop and pos and stop_lvl is not None:
                a0=prev_m+delay+1; a1=min(m+delay,exit_m-1)
                if a1>=a0:
                    seg=S['L'][d,a0:a1+1] if pos==1 else S['H'][d,a0:a1+1]
                    hit=np.where(seg<=stop_lvl)[0] if pos==1 else np.where(seg>=stop_lvl)[0]
                    if len(hit):
                        k=a0+hit[0]; o=S['O'][d,k]
                        x=(min(stop_lvl,o) if pos==1 else max(stop_lvl,o)) if not np.isnan(o) else stop_lvl
                        x-=pos*slip
                        p=pos*(x-e)*q-cost*q*2; pnl+=p; trades.append((d,pos,p)); pos=0; stop_lvl=None
            prev_m=m
            if m+delay>=exit_m: break
            s=sig[d,m]; px=C[d,m]; fx=C[d,min(m+delay,389)]
            if np.isnan(s) or np.isnan(px): continue
            ub=max(op,pc)*(1+s); lb_=min(op,pc)*(1-s); vw=VW[d,m]
            new=pos
            if pos==1:
                stop=max(ub,vw) if vwap else ub
                if px<stop: new=0
            elif pos==-1:
                stop=min(lb_,vw) if vwap else lb_
                if px>stop: new=0
            if new==0 and (entry_cut is None or m<entry_cut):
                if px>ub and 1 in allowed: new=1
                elif px<lb_ and -1 in allowed: new=-1
            if new!=pos:
                if pos:
                    p=pos*(fx-e)*q-cost*q*2; pnl+=p; trades.append((d,pos,p))
                pos=new
                if pos: q=int(eq*L/fx); e=fx
                if pos and q<1: pos=0
            if pos==1: stop_lvl=(max(ub,vw) if vwap else ub)
            elif pos==-1: stop_lvl=(min(lb_,vw) if vwap else lb_)
        if pos:
            x=exit_px(S,d,exit_m); p=pos*(x-e)*q-cost*q*2; pnl+=p; trades.append((d,pos,p))
        daily[d]=pnl
    return daily,trades
def summ(daily,trades,S=None,mask=None,eq=100_000):
    if mask is not None:
        daily=daily[mask]; ds=set(np.where(mask)[0]); trades=[t for t in trades if t[0] in ds]
    r=daily/eq; cum=np.cumsum(daily); dd=np.max(np.maximum.accumulate(cum)-cum) if len(cum) else 0
    p=np.array([t[2] for t in trades]) if trades else np.zeros(1)
    gl=-p[p<=0].sum()
    sh=r.mean()/r.std()*np.sqrt(252) if r.std()>0 else 0
    yrs=len(daily)/252
    return dict(n=len(trades),win=round((p>0).mean()*100),pf=round(p[p>0].sum()/gl,2) if gl else 99,
                pnl=round(daily.sum()),ann=round(daily.sum()/eq/yrs*100,1),sharpe=round(sh,2),dd=round(dd),
                calmar=round(daily.sum()/yrs/dd,2) if dd else 99)
def years(sym='QQQ'): return np.array([d.year for d in A[sym]['days']])

DEL=(2,4,6,8,10,12)
def robust(**kw):
    ds=[];ts=[]
    for dl in DEL:
        d,t=run(delay=dl,**kw); ds.append(d); ts+= [(a,b,c/len(DEL)) for a,b,c in t]
    return np.mean(ds,0),ts



# ------------------------------------------------------------------ experiments
def main():
    use(load())
    y = years(); tr = (y >= 2021) & (y <= 2023); te = y >= 2024
    Q = A["QQQ"]; dc = Q["lastc"]; n = len(dc); ret = np.r_[np.nan, dc[1:] / dc[:-1] - 1]

    def rvol(k):
        v = np.full(n, np.nan)
        for i in range(k + 1, n):
            v[i] = np.std(ret[i - k:i])
        return v

    def row(name, d, t=((0, 1, 1),)):
        a = summ(d, list(t), mask=tr); b = summ(d, list(t), mask=te)
        print(f"{name:36s} TRAIN Sharpe {a['sharpe']:5} {a['ann']:5}%/yr DD ${a['dd']:6,} | "
              f"TEST Sharpe {b['sharpe']:5} {b['ann']:5}%/yr DD ${b['dd']:6,}", flush=True)

    row("baseline (live settings)", *robust())
    for dl in (0, 3, 8):
        row(f"single fill delay {dl} min", *run(delay=dl))
    row("intrabar stop orders", *robust(cstop=True))
    row("checks every 60 min", *robust(every=60))
    row("first check 10:30", *robust(first=60))
    row("exit 15:55 instead of 15:25", *robust(exit_m=385))
    for lb, mu in ((10, 1), (20, 1), (14, 0.8), (14, 1.2)):
        row(f"lookback {lb}, band x{mu}", *robust(lb=lb, mult=mu))
    row("long only", *robust(sides=(1,)))
    row("short only", *robust(sides=(-1,)))
    sma = np.array([np.mean(dc[i - 20:i]) if i >= 20 else np.nan for i in range(n)])
    row("trend filter (20-day SMA side only)",
        *robust(filt=lambda d: {1, -1} if np.isnan(sma[d]) else ({1} if dc[d - 1] > sma[d] else {-1})))
    v30 = Q["V"][:, :30].sum(1); rv = np.array([v30[i] / np.mean(v30[i - 14:i]) if i >= 14 else 1 for i in range(n)])
    row("only days with 10:00 rel. volume >= 1", *robust(lev=(rv >= 1).astype(float)))
    gap = Q["op"] / np.r_[np.nan, dc[:-1]] - 1
    row("only in the opening-gap direction",
        *robust(filt=lambda d: {1, -1} if np.isnan(gap[d]) else ({1} if gap[d] > 0 else {-1})))
    v = rvol(14)
    for tgt, cap in ((0.01, 1), (0.015, 1.5), (0.02, 2), (0.02, 4)):
        row(f"vol target {tgt:.1%}/day, max {cap}x", *robust(lev=np.nan_to_num(np.minimum(cap, tgt / v))))
    S = A["SPY"]; idx = {d: i for i, d in enumerate(S["days"])}
    al = np.array([idx.get(d, -1) for d in Q["days"]])
    ds = robust(sym="SPY")[0]; ds = np.array([ds[i] if i >= 0 else 0 for i in al]); dq = robust()[0]
    row("SPY alone", ds); row("50/50 QQQ + SPY", (dq + ds) / 2)
    row("ensemble lookback 10/14/20 x band 0.8/1/1.2",
        np.mean([robust(lb=lb, mult=mu)[0] for lb in (10, 14, 20) for mu in (0.8, 1.0, 1.2)], 0))


if __name__ == "__main__":
    main()
