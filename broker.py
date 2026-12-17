"""Paper-only Alpaca trading client + shared helpers (logging, calendar, guards).

Every trading connection goes through paper_client(), which refuses to run
against anything but Alpaca's paper endpoint and a paper ("PA...") account.
"""
from __future__ import annotations

import csv
import os
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import config
from strategy import hhmm

ET = ZoneInfo(config.TIMEZONE)

LOG_FIELDS = ["timestamp_et", "date", "mode", "symbol", "event", "details"]


class NotPaperError(SystemExit):
    pass


# ------------------------------------------------------------------ safety

def check_env_endpoint():
    """Refuse if someone set an override URL that is not the paper endpoint."""
    for var in ("ALPACA_BASE_URL", "APCA_API_BASE_URL", "ALPACA_TRADING_URL"):
        val = os.environ.get(var, "").strip().rstrip("/")
        if val and val != config.PAPER_TRADING_URL:
            raise NotPaperError(f"REFUSING TO RUN: {var}={val} is not the paper endpoint.")


def endpoint_of(client) -> str:
    base = getattr(client, "_base_url", "")
    return str(getattr(base, "value", base)).rstrip("/")


def assert_paper(client, account=None):
    url = endpoint_of(client)
    if url != config.PAPER_TRADING_URL:
        raise NotPaperError(f"REFUSING TO RUN: trading endpoint is {url!r}, not paper.")
    account = account or client.get_account()
    num = str(getattr(account, "account_number", "") or "")
    if not num.startswith(config.PAPER_ACCOUNT_PREFIX):
        raise NotPaperError("REFUSING TO RUN: this is not a paper account "
                            f"(account number does not start with {config.PAPER_ACCOUNT_PREFIX}).")
    return account


def paper_client():
    from alpaca.trading.client import TradingClient
    from data import get_keys
    check_env_endpoint()
    key, secret = get_keys()
    client = TradingClient(key, secret, paper=True)   # paper endpoint only; no URL override
    assert_paper(client)
    return client


# ------------------------------------------------------------------ logging

def now_et() -> datetime:
    return datetime.now(ET)


def log_event(mode: str, symbol: str, event: str, details: str = "", path: str = config.LIVE_LOG, when=None):
    when = when or now_et()
    new = not os.path.exists(path) or os.path.getsize(path) == 0
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LOG_FIELDS)
        if new:
            w.writeheader()
        w.writerow({"timestamp_et": when.strftime("%Y-%m-%d %H:%M:%S"), "date": when.date().isoformat(),
                    "mode": mode, "symbol": symbol, "event": event, "details": details})
    print(f"[{when:%H:%M:%S}] {mode:8s} {symbol:4s} {event}: {details}", flush=True)


def read_log(path: str = config.LIVE_LOG) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


# ------------------------------------------------------------------ guards

def in_window(now: datetime, start: str, end: str) -> bool:
    return hhmm(start) <= now.time() <= hhmm(end)


def scheduled_run_ok(mode: str, now: datetime) -> bool:
    """For scheduled runs: is it the right Eastern hour for this job?"""
    win = config.SCHEDULE_WINDOWS.get(mode)
    return True if win is None else in_window(now, *win)


def flatten_allowed(now: datetime) -> bool:
    return in_window(now, config.FLATTEN_ALLOWED_START, config.FLATTEN_ALLOWED_END)


# ------------------------------------------------------------------ calendar

def sessions(client, start: date, end: date):
    from alpaca.trading.requests import GetCalendarRequest
    return client.get_calendar(GetCalendarRequest(start=start, end=end))


def session_info(client, day: date):
    """(is_trading_day, previous_trading_day, close_time) for `day`."""
    cal = sessions(client, day - timedelta(days=12), day)
    days = [c.date for c in cal]
    if not days or days[-1] != day:
        return False, (days[-1] if days else None), None
    close = cal[-1].close
    close_t = close.time() if hasattr(close, "time") else close
    return True, days[-2], close_t
