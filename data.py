"""Market data: 1-minute bars from Alpaca's free IEX feed.

Only the market-data endpoint is used here (it cannot place orders).
"""
from __future__ import annotations

import os
from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import config
from strategy import Bar

ET = ZoneInfo(config.TIMEZONE)


def get_keys() -> tuple[str, str]:
    key = os.environ.get("ALPACA_API_KEY", "").strip()
    secret = os.environ.get("ALPACA_SECRET_KEY", "").strip()
    if not key or not secret:
        raise SystemExit("ALPACA_API_KEY / ALPACA_SECRET_KEY are not set. "
                         "Add them as GitHub repo secrets (or env vars when running locally).")
    return key, secret


def data_client():
    from alpaca.data.historical import StockHistoricalDataClient
    key, secret = get_keys()
    return StockHistoricalDataClient(key, secret)


def fetch_bars(symbols: list[str], start: datetime, end: datetime, client=None) -> dict[str, list[Bar]]:
    """1-minute bars for each symbol, timestamps converted to US/Eastern."""
    from alpaca.data.enums import DataFeed
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame

    client = client or data_client()
    req = StockBarsRequest(symbol_or_symbols=symbols, timeframe=TimeFrame.Minute,
                           start=start, end=end, feed=DataFeed(config.DATA_FEED))
    resp = client.get_stock_bars(req)
    out: dict[str, list[Bar]] = {s: [] for s in symbols}
    for sym, rows in resp.data.items():
        out[sym] = [Bar(r.timestamp.astimezone(ET), float(r.open), float(r.high),
                        float(r.low), float(r.close), float(r.volume or 0)) for r in rows]
        out[sym].sort(key=lambda b: b.t)
    return out


def fetch_daily_closes(symbol: str, before: date, days: int, client=None) -> list[float]:
    """Split-adjusted closes of the last `days` sessions before `before`, oldest first."""
    from alpaca.data.enums import Adjustment, DataFeed
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame

    client = client or data_client()
    midnight = datetime.combine(before, datetime.min.time(), ET)
    resp = client.get_stock_bars(StockBarsRequest(
        symbol_or_symbols=symbol, timeframe=TimeFrame.Day, start=midnight - timedelta(days=days * 2 + 10),
        end=midnight, feed=DataFeed(config.DATA_FEED), adjustment=Adjustment.SPLIT))
    rows = sorted(resp.data.get(symbol, []), key=lambda r: r.timestamp)
    return [float(r.close) for r in rows if r.timestamp.astimezone(ET).date() < before][-days:]


def split_by_day(bars: list[Bar]) -> dict[date, list[Bar]]:
    days: dict[date, list[Bar]] = defaultdict(list)
    for b in bars:
        days[b.t.date()].append(b)
    return dict(sorted(days.items()))


def regular_session(bars: list[Bar]) -> list[Bar]:
    from strategy import session_bars
    return session_bars(bars, config.MARKET_OPEN, "16:00")


def fetch_today_and_prev(symbols: list[str], today: date, prev_day: date, client=None):
    """Bars for the previous session and today (so far)."""
    start = datetime.combine(prev_day, datetime.min.time(), ET).replace(hour=9, minute=30)
    end = datetime.now(ET)
    bars = fetch_bars(symbols, start, end, client)
    out = {}
    for s, bl in bars.items():
        days = split_by_day(regular_session(bl))
        out[s] = (days.get(prev_day, []), days.get(today, []))
    return out


def lookback_start(days: int) -> datetime:
    return datetime.now(ET) - timedelta(days=days)


def save_bars_csv(path: str, days: int, symbols: list[str] | None = None):
    """Download `days` calendar days of 1-min regular-session bars for all symbols to a gzipped CSV."""
    import csv
    import gzip
    end = datetime.now(ET) - timedelta(minutes=20)
    start = end - timedelta(days=days)
    rows = 0
    with gzip.open(path, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["symbol", "t", "o", "h", "l", "c", "v"])
        cur = start
        while cur < end:                       # chunk by 30 days to keep requests small
            nxt = min(cur + timedelta(days=30), end)
            bars = fetch_bars(symbols or config.SYMBOLS, cur, nxt)
            for s, bl in bars.items():
                for b in regular_session(bl):
                    w.writerow([s, b.t.isoformat(), b.o, b.h, b.l, b.c, b.v])
                    rows += 1
            cur = nxt
    print(f"saved {rows} bars to {path}")


def load_bars_csv(path: str) -> dict[str, list[Bar]]:
    import csv
    import gzip
    out: dict[str, list[Bar]] = defaultdict(list)
    with gzip.open(path, "rt", newline="") as f:
        for r in csv.DictReader(f):
            out[r["symbol"]].append(Bar(datetime.fromisoformat(r["t"]), float(r["o"]), float(r["h"]),
                                        float(r["l"]), float(r["c"]), float(r["v"])))
    return dict(out)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--save", metavar="DAYS", type=int, required=True)
    ap.add_argument("--out", default="data/bars_1min.csv.gz")
    ap.add_argument("--symbols", help="comma-separated; default config.SYMBOLS")
    a = ap.parse_args()
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    save_bars_csv(a.out, a.save, a.symbols.split(",") if a.symbols else None)
