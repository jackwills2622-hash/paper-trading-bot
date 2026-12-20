"""End-of-day report: one row per trading day in daily_results.csv and one row
per round-trip trade in trades.csv. Re-running a day replaces that day's rows.

    python report.py                  # today (ET)
    python report.py --date 2027-01-05
"""
from __future__ import annotations

import argparse
import csv
import os
from datetime import date, datetime, timedelta

import config

DAILY_FIELDS = ["date", "start_balance", "end_balance", "day_pnl", "total_pnl",
                "trades", "wins", "losses", "setups_seen", "notes"]
TRADE_FIELDS = ["date", "symbol", "side", "qty", "entry_time", "entry_price",
                "exit_time", "exit_price", "pnl", "result", "exit_reason"]


# ------------------------------------------------------------------ pure helpers (unit-tested)

def read_rows(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def upsert_day(path: str, day: str, new_rows: list[dict], fields: list[str]) -> list[dict]:
    """Drop every row for `day`, add new_rows, sort by date, write."""
    rows = [r for r in read_rows(path) if r.get("date") != day] + new_rows
    rows.sort(key=lambda r: (r["date"], r.get("entry_time", "")))
    write_rows(path, rows, fields)
    return rows


def write_rows(path: str, rows: list[dict], fields: list[str]):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def pair_fills(fills: list[dict]) -> list[dict]:
    """Turn a day's fills into round trips, per symbol, in time order.

    fill = {symbol, side ('buy'|'sell'|'sell_short'), qty, price, time (datetime), order_id}
    """
    trades = []
    by_sym: dict[str, list] = {}
    for f in sorted(fills, key=lambda x: x["time"]):
        by_sym.setdefault(f["symbol"], []).append(f)
    for sym, fl in by_sym.items():
        pos = 0.0
        cur = None
        for f in fl:
            signed = f["qty"] if f["side"] == "buy" else -f["qty"]
            if pos == 0:
                cur = {"symbol": sym, "side": "long" if signed > 0 else "short", "open": [], "close": []}
            opening = (pos == 0) or (pos > 0) == (signed > 0)
            (cur["open"] if opening else cur["close"]).append(f)
            pos = round(pos + signed, 6)
            if pos == 0 and cur:
                trades.append(_finish(cur))
                cur = None
        if cur:   # still open (should not happen after flatten)
            trades.append(_finish(cur))
    return trades


def _vwap(fs):
    q = sum(f["qty"] for f in fs)
    return (sum(f["qty"] * f["price"] for f in fs) / q) if q else 0.0, q


def _finish(cur) -> dict:
    ep, eq = _vwap(cur["open"])
    xp, xq = _vwap(cur["close"])
    sign = 1 if cur["side"] == "long" else -1
    pnl = round(sign * (xp - ep) * xq, 2) if xq else 0.0
    return {
        "symbol": cur["symbol"], "side": cur["side"], "qty": int(eq),
        "entry_time": cur["open"][0]["time"].strftime("%H:%M:%S"), "entry_price": round(ep, 4),
        "exit_time": cur["close"][-1]["time"].strftime("%H:%M:%S") if cur["close"] else "",
        "exit_price": round(xp, 4) if xq else "",
        "pnl": pnl, "result": ("open" if not xq else "win" if pnl > 0 else "loss"),
        "exit_order_id": cur["close"][-1]["order_id"] if cur["close"] else "",
    }


def summarize_log(log_rows: list[dict], day: str) -> tuple[int, str]:
    rows = [r for r in log_rows if r.get("date") == day]
    setups = sum(1 for r in rows if r["event"] == "setup")
    notes = []
    for sym in config.SYMBOLS:
        ev = [r for r in rows if r["symbol"] == sym]
        sweeps = [r["details"].split(" ")[0] for r in ev if r["event"] == "sweep"]
        bits = []
        if sweeps:
            bits.append("swept " + ",".join(dict.fromkeys(sweeps)))
        for r in ev:
            if r["event"] in ("order_placed", "filled", "cancelled", "order_error", "opened", "closed"):
                bits.append(r["event"].replace("_", " "))
        if bits:
            notes.append(f"{sym}: {'; '.join(bits)}")
    for r in rows:
        if r["event"] in ("NOT_FLAT", "order_error", "skip") and r["symbol"] == "":
            notes.append(f"{r['mode']} {r['event']}: {r['details']}")
    if not notes:
        notes.append("no sweeps or setups")
    return setups, " | ".join(notes)


def build_daily_row(day: str, start_bal: float, end_bal: float, trades: list[dict],
                    setups: int, notes: str, first_start: float) -> dict:
    wins = sum(1 for t in trades if t["result"] == "win")
    losses = sum(1 for t in trades if t["result"] == "loss")
    return {
        "date": day, "start_balance": f"{start_bal:.2f}", "end_balance": f"{end_bal:.2f}",
        "day_pnl": f"{end_bal - start_bal:.2f}", "total_pnl": f"{end_bal - first_start:.2f}",
        "trades": len(trades), "wins": wins, "losses": losses, "setups_seen": setups, "notes": notes,
    }


# ------------------------------------------------------------------ Alpaca reads

def get_fills(client, day: date) -> list[dict]:
    from broker import ET
    raw = client.get("/account/activities/FILL", {"date": day.isoformat(), "direction": "asc", "page_size": 100})
    out = []
    for a in raw or []:
        t = datetime.fromisoformat(str(a["transaction_time"]).replace("Z", "+00:00")).astimezone(ET)
        out.append({"symbol": a["symbol"], "side": "buy" if a["side"] == "buy" else "sell",
                    "qty": float(a["qty"]), "price": float(a["price"]), "time": t, "order_id": a["order_id"]})
    return out


def exit_reason(client, order_id: str) -> str:
    if not order_id:
        return ""
    try:
        o = client.get_order_by_id(order_id)
        typ = str(getattr(o.order_type or o.type, "value", o.order_type or o.type))
        return {"limit": "target", "stop": "stop", "stop_limit": "stop", "market": "flatten"}.get(typ, typ)
    except Exception:
        return ""


def balances(client, day: date) -> tuple[float, float]:
    """(start, end) equity for `day`."""
    from broker import ET, now_et
    if day == now_et().date():
        acct = client.get_account()
        return float(acct.last_equity), float(acct.equity)
    from alpaca.trading.requests import GetPortfolioHistoryRequest
    h = client.get_portfolio_history(GetPortfolioHistoryRequest(period="3M", timeframe="1D"))
    days = [datetime.fromtimestamp(ts, ET).date() for ts in h.timestamp]
    if day in days:
        i = days.index(day)
        end = float(h.equity[i])
        start = float(h.equity[i - 1]) if i > 0 else end - float(h.profit_loss[i] or 0)
        return start, end
    raise SystemExit(f"No balance history for {day}")


def main(argv=None):
    from broker import now_et, paper_client, read_log, session_info
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="YYYY-MM-DD (default: today ET)")
    args = ap.parse_args(argv)
    day = date.fromisoformat(args.date) if args.date else now_et().date()
    client = paper_client()
    is_open, _, _ = session_info(client, day)
    if not is_open:
        print(f"{day}: market closed, nothing to report.")
        return
    start_bal, end_bal = balances(client, day)
    trades = pair_fills(get_fills(client, day))
    for t in trades:
        t["date"] = day.isoformat()
        t["exit_reason"] = exit_reason(client, t.pop("exit_order_id"))
    upsert_day(config.TRADES, day.isoformat(), trades, TRADE_FIELDS)

    setups, notes = summarize_log(read_log(), day.isoformat())
    existing = [r for r in read_rows(config.DAILY_RESULTS) if r["date"] != day.isoformat()]
    if config.STARTING_BALANCE is not None:
        first_start = float(config.STARTING_BALANCE)
    else:
        earlier = sorted(existing + [{"date": day.isoformat(), "start_balance": start_bal}], key=lambda r: r["date"])
        first_start = float(earlier[0]["start_balance"])
    row = build_daily_row(day.isoformat(), start_bal, end_bal, trades, setups, notes, first_start)
    rows = upsert_day(config.DAILY_RESULTS, day.isoformat(), [row], DAILY_FIELDS)
    # Keep total_pnl consistent for every row if an earlier day was (re)added.
    for r in rows:
        r["total_pnl"] = f"{float(r['end_balance']) - first_start:.2f}"
    write_rows(config.DAILY_RESULTS, rows, DAILY_FIELDS)
    print(f"{day}: start ${start_bal:,.2f} end ${end_bal:,.2f} day P&L ${end_bal - start_bal:,.2f}, "
          f"{len(trades)} trades, {setups} setups. {notes}")


if __name__ == "__main__":
    main()
