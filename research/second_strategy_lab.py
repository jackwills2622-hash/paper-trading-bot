"""Round 4 research: pick a second paper strategy that never trades QQQ.

Tests noise-area momentum and the 5-minute opening-range breakout (Zarattini & Aziz 2023) on
SPY, IWM, DIA, GLD, TLT, SMH and XLE, then QQQ momentum + each candidate as one account.
Needs data/bars_research.csv.gz (workflow mode fetch-research) and numpy + pandas.

    python research/second_strategy_lab.py
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import momentum_lab as L  # noqa: E402

D = os.path.join(L.ROOT, "data")


def orb(s, rr=10, lev=1.0, delay=0, cost=0.0045, exit_m=355, sides=(1, -1)):
    """5-min opening range breakout: trade the first 5-min candle direction at 9:35 (+delay),
    stop at the other end of the range, target rr x risk, else exit at the 15:25 flatten."""
    S=L.A[s]; O,H,Lo,C=S['O'],S['H'],S['L'],S['C']; n=len(C); out=np.zeros(n); tr=[]
    for d in range(1,n):
        o=O[d,0] if not np.isnan(O[d,0]) else S['op'][d]; c=C[d,4]
        if np.isnan(c) or c==o: continue
        dirn=1 if c>o else -1
        if dirn not in sides: continue
        hi=np.nanmax(H[d,:5]); lo=np.nanmin(Lo[d,:5])
        em=5+delay; e=O[d,em] if not np.isnan(O[d,em]) else C[d,em-1]
        stop=lo if dirn==1 else hi; risk=abs(e-stop)
        if risk<=0.01 or (dirn==1 and e<=stop) or (dirn==-1 and e>=stop): continue
        tgt=e+dirn*rr*risk; q=int(100000*lev/e); x=None
        for m in range(em,exit_m):
            h,l=H[d,m],Lo[d,m]
            if np.isnan(h): continue
            if (dirn==1 and l<=stop) or (dirn==-1 and h>=stop): x=stop; break
            if (dirn==1 and h>=tgt) or (dirn==-1 and l<=tgt): x=tgt; break
        if x is None:
            k=np.where(~np.isnan(O[d,exit_m:]))[0]; x=O[d,exit_m+k[0]] if len(k) else C[d,-1]
        p=dirn*(x-e)*q-2*cost*q; out[d]=p; tr.append((d,dirn,p))
    return out,tr


def main():
    L.use(L.load([os.path.join(D, "bars_long.csv.gz"), os.path.join(D, "bars_research.csv.gz")]))
    Q = L.A["QQQ"]; yq = np.array([d.year for d in Q["days"]])
    q = L.robust(sym="QQQ")[0]

    def on_qqq_days(s, d):
        idx = {dd: i for i, dd in enumerate(L.A[s]["days"])}
        return np.array([d[idx[dd]] if dd in idx else 0 for dd in Q["days"]])

    def show(name, d, y, t=((0, 1, 1),)):
        a = L.summ(d, list(t), mask=y <= 2023); b = L.summ(d, list(t), mask=y >= 2024)
        print(f"{name:26s} 2021-23 Sharpe {a['sharpe']:5} {a['ann']:5}%/yr | 2024-26 Sharpe {b['sharpe']:5} "
              f"{b['ann']:5}%/yr DD ${b['dd']:,}", flush=True)

    print("Each strategy alone, $100k at 1x:")
    for s in ["SPY", "IWM", "DIA", "GLD", "TLT", "SMH", "XLE"]:
        y = np.array([d.year for d in L.A[s]["days"]])
        if len(y) < 300:
            print(f"{s}: only {len(y)} days with full IEX data, skipped"); continue
        show(f"{s} momentum", L.robust(sym=s)[0], y)
        show(f"{s} 5-min ORB (1 min late)", orb(s, delay=1)[0], y)
    print("\nSPY ORB by entry delay (GitHub runs are often 5+ min late):")
    ys = np.array([d.year for d in L.A["SPY"]["days"]])
    for dl in (0, 1, 3, 5, 10):
        show(f"SPY ORB {dl} min late", orb("SPY", delay=dl)[0], ys)
    print("\nQQQ momentum + candidate in one account:")
    show("QQQ momentum alone", q, yq)
    for name, d in (("SPY momentum", L.robust(sym="SPY")[0]), ("SPY ORB", orb("SPY", delay=1)[0]),
                    ("SMH momentum", L.robust(sym="SMH")[0]), ("SMH ORB", orb("SMH", delay=1)[0])):
        sym = name.split()[0]
        for w in (0.5, 1.0):
            show(f"+ {name} x{w}", q + w * on_qqq_days(sym, d), yq)


if __name__ == "__main__":
    main()
