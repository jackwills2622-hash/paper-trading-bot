"""Run the strategy on the Alpaca PAPER account.

    python live_paper.py --check      # test keys, confirm paper account, fetch data
    python live_paper.py --dry-run    # replay the latest session, print what it would do, no orders
    python live_paper.py --morning    # sweep+FVG strategy: trade the 10:00-11:00 window, then exit
    python live_paper.py --momentum   # momentum strategy: one 30-minute check (run every 30 min)
    python live_paper.py --momentum-session  # momentum strategy: stay on all day, check at every :00/:30
    python live_paper.py --orb        # opening range breakout: one entry at ~9:36 (config.ORB_ENABLED)
    python live_paper.py --flatten    # cancel all orders + close all positions (3:20-4:00 PM ET only)
    python live_paper.py --report     # same as `python report.py`

Add --scheduled for runs started by a schedule: the run then skips itself if
it lands at the wrong Eastern hour (the EST/EDT twin cron).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time as _time
from datetime import datetime, timedelta

import config
from broker import (ET, NotPaperError, flatten_allowed, log_event, now_et, paper_client, read_log,
                    scheduled_run_ok, session_info)
from strategy import Setup, Sweep, SymbolDay, compute_levels, day_context, hhmm


# ------------------------------------------------------------------ check

def run_check():
    client = paper_client()
    acct = client.get_account()
    clock = client.get_clock()
    print("Paper endpoint: OK (", config.PAPER_TRADING_URL, ")")
    print(f"Account: paper, status {acct.status}, equity ${float(acct.equity):,.2f}, "
          f"buying power ${float(acct.buying_power):,.2f}, shorting {'on' if acct.shorting_enabled else 'off'}")
    print(f"Market is {'OPEN' if clock.is_open else 'closed'}; next open {clock.next_open}")
    from data import fetch_bars
    end = now_et() - timedelta(minutes=1)
    bars = fetch_bars(config.SYMBOLS, end - timedelta(days=5), end)
    for s in config.SYMBOLS:
        b = bars.get(s) or []
        last = f"last bar {b[-1].t:%Y-%m-%d %H:%M} close {b[-1].c}" if b else "NO BARS"
        print(f"IEX data {s}: {len(b)} bars in last 5 days, {last}")
    ok = all(bars.get(s) for s in config.SYMBOLS)
    import orb as O
    from data import fetch_daily_closes
    n = config.ORB["SWING_DAYS"]
    swing = O.daily_swing(fetch_daily_closes(config.ORB["SYMBOL"], now_et().date(), n + 1), n)
    size = (f"{config.ORB['SYMBOL']} daily swing {swing:.2%}" if swing else "swing unknown") + \
        f", breakout size {O.leverage_for(swing):.2f}x"
    print(size)
    log_event("check", "", "ok" if ok else "no_data", f"equity={acct.equity}; {size}")
    if not ok:
        sys.exit("Data check failed: no IEX bars returned.")
    print("CHECK PASSED")


# ------------------------------------------------------------------ dry run

def run_dry():
    """Replay the most recent completed session through the strategy. No orders."""
    from backtest import simulate_day
    from data import fetch_bars, regular_session, split_by_day
    client = paper_client()
    end = now_et() - timedelta(minutes=20)
    bars = fetch_bars(config.SYMBOLS, end - timedelta(days=7), end)
    print("DRY RUN: replaying the latest session. No orders are sent.")
    for s in config.SYMBOLS:
        days = split_by_day(regular_session(bars.get(s, [])))
        keys = list(days)
        if len(keys) < 2:
            print(f"{s}: not enough data")
            continue
        prev, today = days[keys[-2]], days[keys[-1]]
        levels = compute_levels(prev, today)
        trades, sweeps, setups = simulate_day(s, prev, today)
        print(f"{s} {keys[-1]}: levels {levels}; sweeps {sweeps}; setups {setups}")
        for t in trades:
            print(f"   would have traded: {t}")
        log_event("dry-run", s, "replay", f"{keys[-1]} sweeps={sweeps} setups={setups} trades={len(trades)}")
    _ = client


# ------------------------------------------------------------------ morning

def _sleep_until(t: datetime):
    while True:
        left = (t - now_et()).total_seconds()
        if left <= 0:
            return
        _time.sleep(min(left, 30))


def _order_tag(day, symbol, setup_time) -> str:
    return f"{config.ORDER_TAG}-{day:%Y%m%d}-{symbol}-{setup_time:%H%M}"


def _today_orders(client, day):
    from alpaca.trading.enums import QueryOrderStatus
    from alpaca.trading.requests import GetOrdersRequest
    start = datetime.combine(day, datetime.min.time(), ET)
    req = GetOrdersRequest(status=QueryOrderStatus.ALL, after=start, limit=500, nested=True)
    return [o for o in client.get_orders(req) if (o.client_order_id or "").startswith(config.ORDER_TAG)]


def submit_bracket(client, setup: Setup, day):
    from alpaca.trading.enums import OrderClass, OrderSide, TimeInForce
    from alpaca.trading.requests import LimitOrderRequest, StopLossRequest, TakeProfitRequest
    req = LimitOrderRequest(
        symbol=setup.symbol, qty=setup.qty,
        side=OrderSide.SELL if setup.direction == "short" else OrderSide.BUY,
        time_in_force=TimeInForce.DAY, limit_price=setup.entry,
        order_class=OrderClass.BRACKET,
        take_profit=TakeProfitRequest(limit_price=setup.target),
        stop_loss=StopLossRequest(stop_price=setup.stop),
        client_order_id=_order_tag(day, setup.symbol, setup.t),
    )
    return client.submit_order(req)


def describe(setup: Setup) -> str:
    return (f"{setup.direction} after {'+'.join(setup.sweep.levels)} sweep @{setup.sweep.t:%H:%M} "
            f"wick {setup.sweep.wick}; FVG {setup.fvg_bottom}-{setup.fvg_top}; "
            f"entry {setup.entry} stop {setup.stop} target {setup.target} qty {setup.qty}")


def run_morning(dry: bool = False):
    from data import fetch_bars, regular_session, split_by_day
    mode = "morning"
    if config.STRATEGY != "ict":
        log_event(mode, "", "skip", f"STRATEGY is {config.STRATEGY!r}; the morning run only trades the sweep+FVG bot")
        return
    if not config.PAPER_TRADING_ENABLED and not dry:
        log_event(mode, "", "skip", "PAPER_TRADING_ENABLED is False in config.py")
        return
    client = paper_client()
    today = now_et().date()
    is_open, prev_day, close_t = session_info(client, today)
    if not is_open:
        log_event(mode, "", "skip", "market closed today")
        return
    if any(r["date"] == today.isoformat() and r["mode"] == mode and r["event"] == "end" for r in read_log()):
        log_event(mode, "", "skip", "morning run already finished today")
        return
    if now_et().time() >= hhmm(config.TRADE_WINDOW_END):
        log_event(mode, "", "skip", "trade window already over")
        return

    # Restart-safe: count trades already taken today from our tagged orders.
    taken = {s: 0 for s in config.SYMBOLS}
    for o in _today_orders(client, today):
        if float(o.filled_qty or 0) > 0 and o.symbol in taken:
            taken[o.symbol] += 1
    log_event(mode, "", "start", f"prev session {prev_day}, close {close_t}, already taken {taken}")

    start_dt = datetime.combine(today, hhmm(config.TRADE_WINDOW_START), ET)
    end_dt = datetime.combine(today, hhmm(config.TRADE_WINDOW_END), ET)
    _sleep_until(start_dt + timedelta(seconds=10))

    sym_state: dict[str, SymbolDay] = {}
    fed: dict[str, int] = {s: 0 for s in config.SYMBOLS}
    pending: dict[str, dict] = {}       # symbol -> {"order": id, "setup": Setup, "bars": n}

    def check_pending(sym):
        p = pending.get(sym)
        if not p:
            return
        o = client.get_order_by_id(p["order"])
        st = str(getattr(o.status, "value", o.status))
        if float(o.filled_qty or 0) > 0:
            log_event(mode, sym, "filled", f"{o.filled_qty} @ {o.filled_avg_price} ({st})")
            sym_state[sym].trades_taken += 1
            sym_state[sym].order_pending = False
            pending.pop(sym)
        elif st in ("canceled", "expired", "rejected"):
            log_event(mode, sym, "order_" + st, describe(p["setup"]))
            sym_state[sym].order_pending = False
            pending.pop(sym)
        elif p["bars"] >= config.ENTRY_TIMEOUT_BARS or now_et() >= end_dt:
            client.cancel_order_by_id(p["order"])
            why = "timeout" if p["bars"] >= config.ENTRY_TIMEOUT_BARS else "window_end"
            log_event(mode, sym, "cancelled", f"{why}: {describe(p['setup'])}")
            sym_state[sym].order_pending = False
            pending.pop(sym)

    while True:
        now = now_et()
        bars = fetch_bars(config.SYMBOLS, datetime.combine(prev_day, hhmm("09:30"), ET), now)
        for sym in config.SYMBOLS:
            days = split_by_day(regular_session(bars.get(sym, [])))
            prev_b, today_b = days.get(prev_day, []), days.get(today, [])
            if sym not in sym_state:
                or_done = any(b.t.time() >= hhmm("09:59") for b in today_b)
                if not or_done and now < start_dt + timedelta(minutes=5):
                    continue   # wait for the 9:59 bar so the opening range is complete
                levels = compute_levels(prev_b, today_b)
                sym_state[sym] = SymbolDay(sym, levels, trades_taken=taken[sym], context=day_context(prev_b, today_b))
                fed[sym] = 0
                log_event(mode, sym, "levels", ", ".join(f"{k}={v:.2f}" for k, v in levels.items()))
            sd = sym_state[sym]
            complete = [b for b in today_b if b.t + timedelta(minutes=1) <= now]
            for bar in complete[fed[sym]:]:
                if sym in pending and bar.t.time() >= hhmm(config.TRADE_WINDOW_START):
                    pending[sym]["bars"] += 1
                check_pending(sym)
                for ev in sd.on_bar(bar):
                    if isinstance(ev, Sweep):
                        log_event(mode, sym, "sweep", f"{'+'.join(ev.levels)} {ev.direction} wick {ev.wick} @{ev.t:%H:%M}")
                    elif isinstance(ev, Setup):
                        log_event(mode, sym, "setup", describe(ev))
                        if sym in pending or sd.done():
                            continue
                        if dry:
                            log_event(mode, sym, "dry_run_order", describe(ev))
                            continue
                        try:
                            o = submit_bracket(client, ev, today)
                            pending[sym] = {"order": o.id, "setup": ev, "bars": 0}
                            sd.order_pending = True
                            log_event(mode, sym, "order_placed", f"id {o.id}: {describe(ev)}")
                        except Exception as e:  # keep running for the other symbol
                            log_event(mode, sym, "order_error", f"{type(e).__name__}: {e}")
            fed[sym] = len(complete)
            check_pending(sym)
        if now_et() >= end_dt and not pending:
            break
        if now_et() >= end_dt + timedelta(minutes=3):   # safety: never hang past the window
            for sym in list(pending):
                check_pending(sym)
            break
        nxt = (now_et() + timedelta(minutes=1)).replace(second=10, microsecond=0)
        _sleep_until(nxt)

    log_event(mode, "", "end", "trade window over; open positions keep their bracket stop/target")

    # Early-close day: the 3:25 PM flatten would be after the close, so flatten here.
    if close_t and close_t < hhmm("16:00"):
        flat_at = datetime.combine(today, close_t, ET) - timedelta(minutes=config.EARLY_CLOSE_FLATTEN_MINUTES)
        log_event(mode, "", "early_close", f"market closes {close_t}; flattening at {flat_at:%H:%M}")
        _sleep_until(flat_at)
        do_flatten(client, mode)


# ------------------------------------------------------------------ momentum

def _position(client, symbol) -> tuple[int, int]:
    """(direction, shares) of our open position in symbol."""
    for p in client.get_all_positions():
        if p.symbol == symbol:
            q = int(float(p.qty))
            return (1 if q > 0 else -1 if q < 0 else 0), abs(q)
    return 0, 0


def _market(client, symbol, qty, side, tag):
    from alpaca.trading.enums import OrderSide, TimeInForce
    from alpaca.trading.requests import MarketOrderRequest
    o = client.submit_order(MarketOrderRequest(symbol=symbol, qty=qty, time_in_force=TimeInForce.DAY,
                                               side=OrderSide.BUY if side == "buy" else OrderSide.SELL,
                                               client_order_id=tag))
    for _ in range(30):                       # wait up to ~30 s for the fill
        o = client.get_order_by_id(o.id)
        if str(getattr(o.status, "value", o.status)) in ("filled", "canceled", "expired", "rejected"):
            break
        _time.sleep(1)
    return o


def run_momentum(dry: bool = False):
    import momentum as M
    from data import fetch_bars, regular_session, split_by_day
    mode = "momentum"
    if config.STRATEGY != "momentum":
        log_event(mode, "", "skip", f"STRATEGY is {config.STRATEGY!r}")
        return
    if not config.PAPER_TRADING_ENABLED and not dry:
        log_event(mode, "", "skip", "PAPER_TRADING_ENABLED is False in config.py")
        return
    client = paper_client()
    now = now_et()
    today = now.date()
    is_open, prev_day, close_t = session_info(client, today)
    legs = config.momentum_legs()
    syms = [s for s, _ in legs]
    sym = syms[0]
    first, last = M.check_times()[0], M.check_times()[-1]
    in_hours = first <= now.time() <= (datetime.combine(today, last) + timedelta(minutes=20)).time()
    replay = dry and not (is_open and in_hours)
    if replay:
        # Dry run outside trading hours: replay the last check of the latest session instead.
        bars = fetch_bars(syms, now - timedelta(days=35), now)
        sessions_seen = sorted(split_by_day(regular_session(bars.get(sym, []))))
        if len(sessions_seen) < 2:
            log_event(mode, sym, "no_data", "no recent sessions to replay")
            return
        today, prev_day, close_t = sessions_seen[-1], sessions_seen[-2], None
        now = datetime.combine(today, last, ET) + timedelta(minutes=3)
        log_event(mode, sym, "replay", f"dry run outside hours: replaying {today} at {now:%H:%M}")
    elif not is_open:
        log_event(mode, "", "skip", "market closed today")
        return
    # Early close (e.g. 1 PM): no new checks in the last 40 minutes, flatten in the last 35.
    if close_t and close_t < hhmm("16:00"):
        close_dt = datetime.combine(today, close_t, ET)
        if now >= close_dt - timedelta(minutes=35):
            log_event(mode, "", "early_close", f"market closes {close_t}; flattening")
            if not dry:
                do_flatten(client, mode)
            return
    if not replay and not in_hours:
        log_event(mode, "", "skip", f"{now:%H:%M} is outside the check times {first:%H:%M}-{last:%H:%M}")
        return

    if not replay:
        bars = fetch_bars(syms, now - timedelta(days=35), now)
    for sym, lev in legs:
        _momentum_leg(client, M, sym, lev, bars, today, prev_day, now, replay, dry, mode)


def _momentum_leg(client, M, sym, lev, bars, today, prev_day, now, replay, dry, mode):
    """One symbol's check: same rules for every leg, sized at equity x lev."""
    from data import regular_session, split_by_day
    days = split_by_day(regular_session(bars.get(sym, [])))
    today_b = [b for b in days.pop(today, []) if b.t + timedelta(minutes=1) <= now]
    prev_b = days.get(prev_day, [])
    hist_days = [d for d in days if d < today and len(days[d]) >= 200]
    history = [(days[d][0].o, M.minute_closes(days[d])) for d in hist_days]
    if not today_b or not prev_b:
        log_event(mode, sym, "no_data", f"today bars {len(today_b)}, previous session bars {len(prev_b)}")
        return
    m = min(M.minute_index(today_b[-1].t), M.SESSION_MINUTES - 1)
    sigma = M.sigma_at(history, m)
    if sigma is None:
        log_event(mode, sym, "no_data", f"only {len(history)} past sessions for the band")
        return
    px = today_b[-1].c
    upper, lower = M.bands(today_b[0].o, prev_b[-1].c, sigma)
    vw = M.vwap(today_b)
    pos, held = (0, 0) if replay else _position(client, sym)
    new, why = M.decide(pos, px, upper, lower, vw)
    log_event(mode, sym, "check", f"{today_b[-1].t:%H:%M} price {px:.2f} band {lower:.2f}-{upper:.2f} "
              f"vwap {vw:.2f} position {pos:+d} ({held} sh): {why}")
    if new == pos:
        return
    if dry:
        log_event(mode, sym, "dry_run_order", f"would go from {pos:+d} to {new:+d}")
        return
    stamp = f"{config.ORDER_TAG}-mom-{now:%Y%m%d-%H%M%S}"
    if pos:
        o = _market(client, sym, held, "sell" if pos > 0 else "buy", stamp + "-x")
        log_event(mode, sym, "closed", f"{held} sh, status {getattr(o.status, 'value', o.status)}, "
                  f"avg {o.filled_avg_price}")
        if _position(client, sym)[0] != 0:
            log_event(mode, sym, "order_error", "position still open after exit order; not opening a new one")
            return
    if new:
        equity = float(client.get_account().equity)
        qty = M.shares_for(equity, px, lev)
        if qty < 1:
            log_event(mode, sym, "order_error", f"size 0 at equity {equity}")
            return
        o = _market(client, sym, qty, "buy" if new > 0 else "sell", stamp + "-e")
        log_event(mode, sym, "opened", f"{'long' if new > 0 else 'short'} {qty} sh, status "
                  f"{getattr(o.status, 'value', o.status)}, avg {o.filled_avg_price}")


# ------------------------------------------------------------------ momentum, all-day session

def session_slots(day, close_t) -> list[datetime]:
    """Every check time for `day`. On early-close days the last slot is the close-out run_momentum does."""
    import momentum as M
    slots = [datetime.combine(day, t, ET) for t in M.check_times()]
    if close_t and close_t < hhmm("16:00"):
        close_out = datetime.combine(day, close_t, ET) - timedelta(minutes=35)
        slots = [t for t in slots if t < close_out] + [close_out]
    return slots


def _slot_done(slot: datetime) -> bool:
    """Has a momentum check already run at or after this slot today?"""
    since = slot.strftime("%Y-%m-%d %H:%M:%S")
    return any(r["mode"] == "momentum" and r["event"] in ("check", "early_close")
               and r["date"] == slot.date().isoformat() and r["timestamp_et"] >= since for r in read_log())


def _save_results():
    """On GitHub, push the log after every check, so a run that dies later loses nothing."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        subprocess.run(["bash", ".github/save_results.sh", "momentum"], check=False)


def _session_check(attempts: int = 3) -> bool:
    """One check. A network or API error is retried and never ends the session."""
    for n in range(1, attempts + 1):
        try:
            run_momentum()
            return True
        except NotPaperError:
            raise
        except (Exception, SystemExit) as e:
            log_event("momentum", "", "run_error", f"try {n} of {attempts}: {type(e).__name__}: {e}")
            if n < attempts:
                _time.sleep(45)
    return False


def run_momentum_session():
    """Stay running and check at every :00 and :30, instead of relying on GitHub to start each check.

    Can start at any time: it catches up a slot that nobody checked, then carries on from there.
    """
    mode = "momentum"
    if config.STRATEGY != "momentum" or not config.PAPER_TRADING_ENABLED:
        run_momentum()                        # logs why it skips
        return
    client = paper_client()
    now = now_et()
    is_open, _, close_t = session_info(client, now.date())
    if not is_open:
        log_event(mode, "", "skip", "market closed today")
        return
    slots = session_slots(now.date(), close_t)
    past, todo = [t for t in slots if t <= now], [t for t in slots if t > now]
    # Catch up a missed slot, unless the next one is only minutes away.
    if past and not _slot_done(past[-1]) and (not todo or todo[0] - now > timedelta(minutes=5)):
        todo.insert(0, past[-1])
    if not todo:
        log_event(mode, "", "session_end", "no checks left today")
        return
    log_event(mode, "", "session_start", f"{len(todo)} checks to do, {todo[0]:%H:%M} to {todo[-1]:%H:%M}")
    missed = 0
    for slot in todo:
        _sleep_until(slot + timedelta(seconds=10))        # give the last one-minute bar time to arrive
        missed += not _session_check()
        _save_results()
    log_event(mode, "", "session_end", f"{len(todo) - missed} of {len(todo)} checks done")
    if missed:
        sys.exit(f"{missed} momentum checks failed.")


# ------------------------------------------------------------------ opening range breakout

def run_orb(dry: bool = False):
    import orb as O
    from data import fetch_bars, fetch_daily_closes, regular_session, split_by_day
    mode, cfg = "orb", config.ORB
    sym = cfg["SYMBOL"]
    if not config.ORB_ENABLED and not dry:
        log_event(mode, "", "skip", "ORB_ENABLED is False in config.py")
        return
    if not config.PAPER_TRADING_ENABLED and not dry:
        log_event(mode, "", "skip", "PAPER_TRADING_ENABLED is False in config.py")
        return
    if sym in [s for s, _ in config.momentum_legs()]:
        log_event(mode, sym, "skip", "momentum already trades this symbol")
        return
    client = paper_client()
    now = now_et()
    today = now.date()
    is_open, _, close_t = session_info(client, today)
    if not is_open:
        log_event(mode, "", "skip", "market closed today")
        return
    if not (hhmm(cfg["EARLIEST_START"]) <= now.time() <= hhmm(cfg["LATEST_ENTRY"])):
        log_event(mode, sym, "skip", f"{now:%H:%M} is outside {cfg['EARLIEST_START']}-{cfg['LATEST_ENTRY']}")
        return
    if close_t and close_t < hhmm("16:00"):
        log_event(mode, sym, "skip", f"early close at {close_t}")
        return
    if any(f"-orb-{today:%Y%m%d}" in (o.client_order_id or "") for o in _today_orders(client, today)):
        log_event(mode, sym, "skip", "already traded today")
        return
    if now.time() < hhmm("09:35"):
        # GitHub starts scheduled runs early or late by many minutes; an early run waits for the range.
        _sleep_until(datetime.combine(today, hhmm("09:35"), ET) + timedelta(seconds=15))
        now = now_et()
    bars = split_by_day(regular_session(fetch_bars([sym], now - timedelta(hours=1), now).get(sym, [])))
    today_b = [b for b in bars.get(today, []) if b.t + timedelta(minutes=1) <= now]
    first5 = [b for b in today_b if b.t.time() < hhmm("09:35")]
    if len(first5) < 3:
        log_event(mode, sym, "no_data", f"only {len(first5)} bars before 9:35")
        return
    px = today_b[-1].c
    equity = float(client.get_account().equity)
    swing = None
    if cfg.get("DAILY_SWING_TARGET"):
        try:
            swing = O.daily_swing(fetch_daily_closes(sym, today, cfg["SWING_DAYS"] + 1), cfg["SWING_DAYS"])
        except Exception as e:                       # sizing data must not cost the trade
            log_event(mode, sym, "swing_error", str(e)[:150])
    lev = O.leverage_for(swing, cfg)
    plan = O.orb_plan(first5, px, equity, leverage=lev)
    d, hi, lo = O.orb_direction(first5)
    log_event(mode, sym, "check", f"5-min range {lo:.2f}-{hi:.2f}, open {first5[0].o:.2f} close {first5[-1].c:.2f}, "
              f"price {px:.2f}, size {lev:.2f}x (daily swing "
              + (f"{swing:.1%}" if swing else "unknown") + "): " + (f"{plan.side} {plan.qty} sh stop {plan.stop} target {plan.target}"
                                     if plan else "no trade"))
    if not plan or dry:
        return
    from alpaca.trading.enums import OrderClass, OrderSide, TimeInForce
    from alpaca.trading.requests import MarketOrderRequest, StopLossRequest, TakeProfitRequest
    o = client.submit_order(MarketOrderRequest(
        symbol=sym, qty=plan.qty, side=OrderSide.BUY if plan.side == "long" else OrderSide.SELL,
        time_in_force=TimeInForce.DAY, order_class=OrderClass.BRACKET,
        take_profit=TakeProfitRequest(limit_price=plan.target), stop_loss=StopLossRequest(stop_price=plan.stop),
        client_order_id=f"{config.ORDER_TAG}-orb-{today:%Y%m%d}-{sym}"))
    log_event(mode, sym, "opened", f"{plan.side} {plan.qty} sh bracket, status {getattr(o.status, 'value', o.status)}")


# ------------------------------------------------------------------ flatten

def do_flatten(client, mode="flatten"):
    from alpaca.trading.enums import QueryOrderStatus
    from alpaca.trading.requests import GetOrdersRequest
    client.cancel_orders()
    positions = client.get_all_positions()
    for p in positions:
        log_event(mode, p.symbol, "closing", f"qty {p.qty} unrealized {p.unrealized_pl}")
    client.close_all_positions(cancel_orders=True)
    for _ in range(24):
        _time.sleep(5)
        if not client.get_all_positions():
            break
    left = client.get_all_positions()
    opened = client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN))
    log_event(mode, "", "flat" if not left else "NOT_FLAT",
              f"positions left {len(left)}, open orders {len(opened)}")
    if left:
        sys.exit("Positions still open after flatten.")


def run_flatten():
    now = now_et()
    if not flatten_allowed(now):
        log_event("flatten", "", "refused", f"{now:%H:%M} ET is outside "
                  f"{config.FLATTEN_ALLOWED_START}-{config.FLATTEN_ALLOWED_END}")
        return
    client = paper_client()
    do_flatten(client)


# ------------------------------------------------------------------ main

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--morning", action="store_true")
    g.add_argument("--momentum", action="store_true")
    g.add_argument("--momentum-dry", action="store_true", help="one momentum check, no orders")
    g.add_argument("--momentum-session", action="store_true", help="stay on all day and do every check")
    g.add_argument("--orb", action="store_true")
    g.add_argument("--orb-dry", action="store_true", help="opening range check, no orders")
    g.add_argument("--flatten", action="store_true")
    g.add_argument("--report", action="store_true")
    ap.add_argument("--scheduled", action="store_true",
                    help="started by a schedule: skip if this is the wrong-hour twin run")
    args = ap.parse_args(argv)

    mode = next(m for m in ("check", "dry_run", "morning", "momentum", "momentum_dry", "momentum_session",
                                 "orb", "orb_dry", "flatten", "report")
                if getattr(args, m))
    if args.scheduled and not scheduled_run_ok(mode, now_et()):
        log_event(mode, "", "skip_wrong_hour", f"scheduled run landed at {now_et():%H:%M} ET")
        return 0
    if mode == "check":
        run_check()
    elif mode == "dry_run":
        run_dry()
    elif mode == "morning":
        run_morning()
    elif mode == "momentum":
        run_momentum()
    elif mode == "momentum_dry":
        run_momentum(dry=True)
    elif mode == "momentum_session":
        run_momentum_session()
    elif mode == "orb":
        run_orb()
    elif mode == "orb_dry":
        run_orb(dry=True)
    elif mode == "flatten":
        run_flatten()
    elif mode == "report":
        import report
        report.main([])
    return 0


if __name__ == "__main__":
    sys.exit(main())
