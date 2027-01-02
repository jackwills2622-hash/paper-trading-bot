"""Round 5 research: test the live rules and new ideas on 2016-2020, years no earlier round ever saw.

Alpaca's free plan serves the full-market (SIP) feed for anything older than 15 minutes, back to 2016.
That gives five unseen years, and complete SMH data (the IEX files miss most SMH days before 2024).
The bars are fetched inside GitHub Actions and never committed; only the result table is.

    python research/history_lab.py --fetch DIR [--which stocks]   # needs the Alpaca keys, ~5 min
    python research/history_lab.py --run DIR       # all tests, under a minute
"""
import argparse
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

CORE = ["QQQ", "SPY", "SMH"]
# Large, heavily traded names as of 2016, listed before looking at any result. Used only for the
# "breakout on the busiest stock of the day" idea.
STOCKS = ["AAPL", "AMZN", "MSFT", "GOOGL", "NFLX", "NVDA", "TSLA", "AMD", "MU", "INTC",
          "BAC", "JPM", "XOM", "BABA", "DIS", "GE"]
COST = 0.0045
EQ = 100_000.0
EXIT = 355          # 15:25
PERIODS = (("2016-20", 2016, 2020), ("2021-23", 2021, 2023), ("2024-26", 2024, 2026))


# ------------------------------------------------------------------ data
_lock, _next = threading.Lock(), [0.0]


def _get(params, headers):
    import requests
    for attempt in range(8):
        with _lock:                       # stay under Alpaca's 200 requests a minute
            wait = _next[0] - time.time()
            _next[0] = max(time.time(), _next[0]) + 0.4      # leaves room for the live bot
        if wait > 0:
            time.sleep(wait)
        try:
            r = requests.get("https://data.alpaca.markets/v2/stocks/bars", params=params,
                             headers=headers, timeout=60)
        except requests.RequestException:
            time.sleep(2 * (attempt + 1)); continue
        if r.status_code == 200:
            return r.json()
        if r.status_code not in (429, 500, 502, 503, 504):
            raise SystemExit(f"Alpaca said {r.status_code}: {r.text[:200]}")
        time.sleep(3 * (attempt + 1))
    raise SystemExit("Alpaca kept failing")


def _fetch(job):
    sym, year, headers, frame = job
    end = min(pd.Timestamp(f"{year + 1}-01-01", tz="UTC"), pd.Timestamp.now(tz="UTC") - pd.Timedelta("20min"))
    p = dict(symbols=sym, timeframe=frame, start=f"{year}-01-01T00:00:00Z", end=end.isoformat(),
             feed="sip", adjustment="split", limit=10000)
    rows = []
    while True:
        j = _get(p, headers)
        rows += [(b["t"], b["o"], b["h"], b["l"], b["c"], b["v"]) for b in (j.get("bars") or {}).get(sym, [])]
        if not j.get("next_page_token"):
            break
        p["page_token"] = j["next_page_token"]
    return sym, pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "v"])


def fetch(folder, which):
    """Core ETFs as 1-minute bars; stocks as 5-minute bars (a third of the download, enough for the breakout)."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from data import get_keys
    k, s = get_keys()
    h = {"APCA-API-KEY-ID": k, "APCA-API-SECRET-KEY": s}
    os.makedirs(folder, exist_ok=True)
    want = [x for x in (CORE if which == "core" else STOCKS) if not os.path.exists(os.path.join(folder, x + ".npz"))]
    frame = "1Min" if which == "core" else "5Min"
    jobs = [(sym, y, h, frame) for sym in want for y in range(2016, pd.Timestamp.now().year + 1)]
    parts = {}
    with ThreadPoolExecutor(12) as ex:
        for sym, df in ex.map(_fetch, jobs):
            parts.setdefault(sym, []).append(df)
    for sym, dfs in parts.items():
        a = to_arrays(pd.concat(dfs, ignore_index=True), 150 if which == 'core' else 40)
        np.savez_compressed(os.path.join(folder, sym + ".npz"), **a)
        print(sym, len(a["days"]), "days", a["days"][0], a["days"][-1], flush=True)


def to_arrays(g, min_bars=150):
    t = pd.to_datetime(g.t, utc=True).dt.tz_convert("America/New_York")
    m = (t.dt.hour * 60 + t.dt.minute - 570).values
    d = t.dt.strftime("%Y-%m-%d").values
    keep = (m >= 0) & (m < 390)
    g, m, d = g[keep], m[keep], d[keep]
    days, r, cnt = np.unique(d.astype(str), return_inverse=True, return_counts=True)
    out = {"days": days}
    for k in "ohlcv":
        x = np.full((len(days), 390), np.nan, dtype=np.float32 if k != "v" else np.float64)
        x[r, m] = g[k].values
        out[k] = x[cnt >= min_bars]
    out["days"] = days[cnt >= min_bars].astype("U10")
    return out


def prep(a):
    o, h, l, v = (a[k].astype(float) for k in "ohlv")
    C = pd.DataFrame(a["c"].astype(float)).ffill(axis=1).values
    V = np.nan_to_num(v)
    cv = np.cumsum(V, 1)
    vw = np.where(cv > 0, np.cumsum(np.nan_to_num((h + l + a["c"]) / 3) * V, 1) / np.maximum(cv, 1), C)
    first = np.argmax(~np.isnan(o), 1)
    op = o[np.arange(len(o)), first]
    full = (~np.isnan(a["c"][:, 300:])).any(1)          # early-close days are skipped, like the live bot
    pc = np.r_[np.nan, C[:-1, -1]]
    # exit price: first traded open at/after 15:25
    tail = pd.DataFrame(o[:, EXIT:]).bfill(axis=1).values[:, 0]
    x = np.where(np.isnan(tail), C[:, -1], tail)
    dret = np.r_[np.nan, C[1:, -1] / C[:-1, -1] - 1]
    vol = pd.Series(dret).rolling(14).std().shift(1).values
    rng = np.nanmax(h, 1) - np.nanmin(l, 1)
    atr = pd.Series(rng).rolling(14).mean().shift(1).values
    return dict(days=a["days"], O=o, H=h, L=l, C=C, V=V, VW=vw, op=op, pc=pc, full=full, exit=x, vol=vol, atr=atr,
                move=np.abs(C / op[:, None] - 1), year=np.array([int(d[:4]) for d in a["days"]]))


def load(folder):
    out = {}
    for f in sorted(os.listdir(folder)):
        if f.endswith(".npz"):
            with np.load(os.path.join(folder, f)) as z:
                out[f[:-4]] = prep({k: z[k] for k in z.files})
    return out


# ------------------------------------------------------------------ strategies (all days at once)
def bands(S, m, lb=14, mult=1.0):
    s = pd.Series(S["move"][:, m]).rolling(lb).mean().shift(1).values * mult
    return np.maximum(S["op"], S["pc"]) * (1 + s), np.minimum(S["op"], S["pc"]) * (1 - s)


def momentum(S, delay=1, first=30, last=330, every=30, lev=None, stop="both", confirm=None, cut=None,
             scale_in=False, lb=14, mult=1.0, log=None):
    """Same rules as momentum.py. Returns P&L per day on $100k.
    stop: both = max(band, VWAP) (live), band, vwap. confirm: second market that must agree on entry."""
    n = len(S["op"])
    pos, q, e, pnl = np.zeros(n), np.zeros(n), np.zeros(n), np.zeros(n)
    L = np.ones(n) if lev is None else np.nan_to_num(lev)
    ok = S["full"]
    for ct in range(first, last + 1, every):
        m = ct - 1
        if m + delay >= EXIT:
            break
        px, fx, vw = S["C"][:, m], S["C"][:, m + delay], S["VW"][:, m]
        ub, lo = bands(S, m, lb, mult)
        good = ok & ~np.isnan(ub) & ~np.isnan(px)
        ls = {"both": np.maximum(ub, vw), "band": ub, "vwap": vw}[stop]
        ss = {"both": np.minimum(lo, vw), "band": lo, "vwap": vw}[stop]
        new = np.where((pos > 0) & (px < ls), 0, np.where((pos < 0) & (px > ss), 0, pos))
        up, dn = px > ub, px < lo
        if confirm is not None:
            T, ix = confirm
            tub, tlo = bands(T, m, lb, mult)
            tp = T["C"][:, m]
            up = up & np.where(ix >= 0, (tp > tub)[ix], False)
            dn = dn & np.where(ix >= 0, (tp < tlo)[ix], False)
        if cut is None or ct < cut:
            new = np.where((new == 0) & up, 1, np.where((new == 0) & dn, -1, new))
        new = np.where(good, new, pos)
        ch = new != pos
        cl = ch & (pos != 0)
        pnl += np.where(cl, pos * (fx - e) * q - 2 * COST * q, 0)
        opn = ch & (new != 0)
        add = scale_in & ~ch & (pos != 0) & good
        size = np.floor(EQ * L / fx * (0.5 if scale_in else 1.0))
        full_q = np.floor(EQ * L / fx)
        more = np.where(add, np.maximum(full_q - q, 0), 0)
        e = np.where(opn, fx, np.where(more > 0, (e * q + fx * more) / np.maximum(q + more, 1), e))
        q = np.where(opn, size, np.where(ch, 0, q + more))
        if log is not None:
            log.append((ct, px, ub, lo, vw, pos.copy(), new.copy(), fx))
        pos = new
    return pnl + np.where(pos != 0, pos * (S["exit"] - e) * q - 2 * COST * q, 0)


def orb(S, delay=1, rr=10.0, lev=None, filt=None, stop_atr=None, risk_pct=None, cap=1.0, trail=None, slip=0.0):
    """5-minute opening range breakout, same rules as orb.py. filt: bool per day.
    slip: fraction of price lost on the entry and again on a stop fill.
    trail='vwap': every 30 min from 10:00, leave if price is on the wrong side of VWAP."""
    n = len(S["op"])
    O, H, Lo, C = S["O"], S["H"], S["L"], S["C"]
    c5 = C[:, 4]
    dirn = np.sign(np.nan_to_num(c5 - S["op"]))
    hi, lo = np.nanmax(np.where(np.isnan(H[:, :5]), -1, H[:, :5]), 1), np.nanmin(np.where(np.isnan(Lo[:, :5]), 1e9, Lo[:, :5]), 1)
    em = 5 + delay
    e = np.where(np.isnan(O[:, em]), C[:, em - 1], O[:, em])
    e = e * (1 + dirn * slip)
    stop = np.where(dirn > 0, lo, hi)
    if stop_atr:
        stop = e - dirn * stop_atr * S["atr"]
    risk = (e - stop) * dirn
    go = (dirn != 0) & (risk > 0.01) & S["full"]
    if filt is not None:
        go &= filt
    tgt = e + dirn * rr * risk
    h, l = H[:, em:EXIT], Lo[:, em:EXIT]
    with np.errstate(invalid="ignore"):
        hs = np.where(dirn[:, None] > 0, l <= stop[:, None], h >= stop[:, None])
        ht = np.where(dirn[:, None] > 0, h >= tgt[:, None], l <= tgt[:, None])
    big = 10 ** 6
    ts = np.where(hs.any(1), hs.argmax(1), big)
    tt = np.where(ht.any(1), ht.argmax(1), big)
    # a bar that opens beyond the stop fills at that open, not at the stop
    so = O[np.arange(n), np.minimum(em + np.minimum(ts, EXIT - em - 1), EXIT - 1)]
    sfill = np.where(np.isnan(so), stop, np.where(dirn > 0, np.minimum(stop, so), np.maximum(stop, so))) * (1 - dirn * slip)
    x, t = S["exit"].copy(), np.full(n, big)
    if trail == "vwap":
        for ct in range(330, 29, -30):
            m = ct - 1
            bad = (C[:, m] - S["VW"][:, m]) * dirn < 0
            t = np.where(bad, m - em, t); x = np.where(bad, C[:, m + 1], x)
    x = np.where((tt < ts) & (tt < t), tgt, np.where(ts <= np.minimum(tt, t), np.where(ts < big, sfill, x), x))
    L = np.full(n, 1.0) if lev is None else np.nan_to_num(lev)
    if risk_pct:
        L = np.minimum(cap, risk_pct / np.maximum(risk / e, 1e-6))
    q = np.floor(EQ * L / e)
    return np.where(go, dirn * (x - e) * q - 2 * COST * q, 0.0)


# ------------------------------------------------------------------ scoring
def score(d, mask):
    r = d[mask] / EQ
    cum = np.cumsum(r)
    dd = float(np.max(np.maximum.accumulate(np.r_[0, cum]) - np.r_[0, cum]))
    sh = r.mean() / r.std() * 252 ** .5 if r.std() > 0 else 0.0
    return sh, r.mean() * 252 * 100, dd * 100


def show(name, d, S, base=None):
    s = f"{name:44s}"
    better = 0
    for lab, a, b in PERIODS:
        k = (S["year"] >= a) & (S["year"] <= b)
        if k.sum() < 60:
            s += " |       no data        "; continue
        sh, ann, dd = score(d, k)
        s += f" | {sh:5.2f} {ann:6.1f}% {dd:5.1f}%"
        better += base is not None and sh > score(base, k)[0]
    if base is not None:                       # paired test after scaling both to the same volatility
        k = S["year"] >= PERIODS[0][1]
        z = d[k] / (d[k].std() or 1) - base[k] / (base[k].std() or 1)
        s += f" | {better}/3 t={z.mean() / (z.std() or 1) * len(z) ** .5:5.2f}"
    print(s, flush=True)


def align(src, dst):
    ix = {d: i for i, d in enumerate(src["days"])}
    return np.array([ix.get(d, -1) for d in dst["days"]])


def put(x, ix):
    return np.where(ix >= 0, x[ix], 0.0)


def main(folder):
    A = load(folder)
    Q, P, M = A["QQQ"], A["SPY"], A["SMH"]
    print("Sharpe, return a year, worst drawdown, on $100k. Last column: periods with a better Sharpe than")
    print("the live rules, and t-stat of the difference (2+ would be real evidence for a single test).")
    print(f"{'':44s}" + "".join(f" | {p[0]:^21s}" for p in PERIODS))
    DEL = (0, 1, 2, 3)

    def mom(**k):
        return np.mean([momentum(Q, delay=x, **k) for x in DEL], 0)

    print("\nQQQ momentum at 1x")
    b = mom()
    show("LIVE RULES", b, Q)
    ixp = align(P, Q)
    for off in (5, 10, 15, 20, 25):
        show(f"checks shifted {off} min", mom(first=30 + off), Q, b)
    show("two halves: :00/:30 and :15/:45", (b + mom(first=45)) / 2, Q, b)
    show("three thirds: 10 min apart", (b + mom(first=40) + mom(first=50)) / 3, Q, b)
    show("six sixths: 5 min apart", np.mean([mom(first=30 + o) for o in range(0, 30, 5)], 0), Q, b)
    show("SPY must break its band too", mom(confirm=(P, ixp)), Q, b)
    show("exit on band only", mom(stop="band"), Q, b)
    show("exit on VWAP only", mom(stop="vwap"), Q, b)
    show("half in, other half a check later", mom(scale_in=True), Q, b)
    for c, n in ((240, "13:30"), (270, "14:00"), (300, "14:30")):
        show(f"no new trades from {n}", mom(cut=c), Q, b)
    show("size to 1% daily swing, max 1x", mom(lev=np.minimum(1, .01 / Q["vol"])), Q, b)
    show("size to 2% daily swing, max 2x", mom(lev=np.minimum(2, .02 / Q["vol"])), Q, b)

    print("\nSMH 5-minute breakout at 1x (live runs it at 0.5x)")

    def o(S=M, **k):
        return np.mean([orb(S, delay=x, **k) for x in (0, 1, 3)], 0)
    ob = o()
    show("LIVE RULES", ob, M)
    ixq = align(Q, M)
    dq = put(np.sign(Q["C"][:, 4] - Q["op"]), ixq)
    dm = np.sign(M["C"][:, 4] - M["op"])
    v5 = M["V"][:, :5].sum(1)
    rv = v5 / pd.Series(v5).rolling(14).mean().shift(1).values
    r5 = np.nanmax(np.nan_to_num(M["H"][:, :5]), 1) - np.nanmin(np.where(np.isnan(M["L"][:, :5]), 1e9, M["L"][:, :5]), 1)
    body = np.abs(M["C"][:, 4] - M["op"]) / np.maximum(r5, .01)
    gap = np.sign(M["op"] - M["pc"])
    show("no profit target", o(rr=1000), M, ob)
    show("QQQ first candle must agree", o(filt=dq == dm), M, ob)
    show("only with above-normal opening volume", o(filt=np.nan_to_num(rv) >= 1), M, ob)
    show("skip small-body first candles (<30%)", o(filt=body >= .3), M, ob)
    show("only in the opening-gap direction", o(filt=gap == dm), M, ob)
    show("only against the opening gap", o(filt=gap == -dm), M, ob)
    show("stop at 10% of daily range", o(stop_atr=.10), M, ob)
    show("stop at 25% of daily range", o(stop_atr=.25), M, ob)
    show("leave when VWAP is lost", o(trail="vwap"), M, ob)
    show("risk 0.5% a trade, max 1x", o(risk_pct=.005), M, ob)
    show("size to 1% daily swing, max 1x", o(lev=np.minimum(1, .01 / M["vol"])), M, ob)
    for s in ("QQQ", "SPY"):
        show(f"same rules on {s}", o(A[s]), A[s])

    st = [s for s in STOCKS if s in A]
    if st:
        print("\nBreakout on the busiest of 16 big 2016-era stocks (opening volume vs its 14-day normal)")
        def busiest(k, names=st, delay=0, slip=0.0, stop=.10):
            pn, rvs = [], []
            for s in names:
                S = A[s]; ix = align(S, Q); v = S["V"][:, :5].sum(1)
                pn.append(put(orb(S, delay=delay, stop_atr=stop, slip=slip), ix))
                rvs.append(np.nan_to_num(put(v / pd.Series(v).rolling(14).mean().shift(1).values, ix)))
            pn, rvs = np.array(pn), np.array(rvs)
            rk = (-rvs).argsort(0).argsort(0)
            return np.where((rk < k) & (rvs > 1), pn, 0).sum(0) / k

        for k in (1, 3, 5):
            show(f"top {k}, equal split, 1x total", busiest(k), Q)
        show("top 3, 0.02% slippage", busiest(3, slip=.0002), Q)
        show("top 3, 0.05% slippage", busiest(3, slip=.0005), Q)
        show("top 3, entered 5 min late", busiest(3, delay=5), Q)
        show("top 3, stop at 5% of daily range", busiest(3, stop=.05), Q)
        show("top 3, stop at 20% of daily range", busiest(3, stop=.20), Q)
        rest = [s for s in st if s not in ("NVDA", "TSLA", "AMD")]
        show("top 3 without NVDA, TSLA, AMD", busiest(3, rest), Q)
        show("top 3, 0.05% slip, without those three", busiest(3, rest, slip=.0005), Q)
        show("for comparison: SMH, 0.05% slippage", o(slip=.0005), M)

    print("\nWhole account: QQQ momentum 1x + SMH breakout 0.5x")
    ixm = align(M, Q); os_ = put(ob, ixm)
    acct = b + .5 * os_
    show("LIVE ACCOUNT", acct, Q)
    three = (b + mom(first=40) + mom(first=50)) / 3
    show("QQQ in three thirds + SMH 0.5x", three + .5 * os_, Q, acct)
    show("QQQ only", b, Q, acct)
    show("QQQ 1x + SMH 0.25x", b + .25 * os_, Q, acct)
    swing = put(o(lev=np.minimum(1, .01 / M["vol"])), ixm)
    show("QQQ 1x + SMH 0.5x sized to daily swing", b + .5 * swing, Q, acct)
    show("same, SMH up to 1x", b + swing, Q, acct)
    if st:
        show("QQQ 1x + top-3 stocks 0.5x, 0.05% slip", b + .5 * busiest(3, slip=.0005), Q, acct)
    k = Q["year"] >= 2016
    print(f"daily correlation of the two: {np.corrcoef(b[k], os_[k])[0, 1]:.2f}")

    print("\nLive account by year (QQQ $, SMH at 0.5x $)")
    for y in np.unique(Q["year"]):
        k = Q["year"] == y
        print(f"  {y}: {b[k].sum():9,.0f} {(.5 * os_)[k].sum():9,.0f}")

    print("\nQQQ checks, last sessions (fill 1 minute after the check)")
    log = []
    pnl = momentum(Q, delay=0, log=log)
    for i in range(-min(8, len(Q["days"])), 0):
        print(f"  {Q['days'][i]}: ${pnl[i]:,.0f}")
        for ct, px, ub, lo, vw, p0, p1, fx in log:
            if p0[i] != p1[i] or Q["days"][i] == "2026-12-30":
                print(f"    {9 + (30 + ct) // 60}:{(30 + ct) % 60:02d} price {px[i]:.2f} band {lo[i]:.2f}-{ub[i]:.2f} "
                      f"vwap {vw[i]:.2f} position {p0[i]:+.0f} -> {p1[i]:+.0f}")
        print(f"    close-out 15:25 at {Q['exit'][i]:.2f}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch"); ap.add_argument("--run")
    ap.add_argument("--which", choices=["core", "stocks"], default="core")
    a = ap.parse_args()
    if a.fetch:
        fetch(a.fetch, a.which)
    if a.run:
        main(a.run)
