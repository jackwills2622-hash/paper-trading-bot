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
