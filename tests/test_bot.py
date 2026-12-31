"""Offline unit tests: no internet, no API keys."""
import os
import re
import sys
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import backtest  # noqa: E402
import broker  # noqa: E402
import config  # noqa: E402
import orb  # noqa: E402
import report  # noqa: E402
from strategy import (Bar, Setup, Sweep, SymbolDay, compute_levels, detect_sweeps,  # noqa: E402
                      find_fvg, position_size)

ET = ZoneInfo("America/New_York")


@pytest.fixture(autouse=True)
def original_spec(monkeypatch):
    """Tests use the original strategy spec, whatever config.py is tuned to."""
    for k, v in dict(MIN_FVG_SIZE=0.05, REWARD_RISK=2.0, USE_LEVELS=["PDH", "PDL", "ORH", "ORL"],
                     ENTRY_EDGE="near", STOP_BUFFER=0.05, DIRECTIONS=["long", "short"],
                     SWEEP_REQUIRE_OPEN_INSIDE=False, SWEEP_LOOKAHEAD_BARS=10,
                     ENTRY_TIMEOUT_BARS=15, RISK_PER_TRADE=50.0, MAX_SHARES=500,
                     SWEEP_WINDOW_END="11:00", WITH_GAP_MIN_ATR=None).items():
        monkeypatch.setattr(config, k, v)
D0, D1 = date(2026, 3, 9), date(2026, 3, 10)


def bar(d, hm, o, h, l, c):
    hh, mm = map(int, hm.split(":"))
    return Bar(datetime(d.year, d.month, d.day, hh, mm, tzinfo=ET), o, h, l, c)


def minutes(start, n):
    t = datetime(2000, 1, 1, *map(int, start.split(":")))
    return [(t + timedelta(minutes=i)).strftime("%H:%M") for i in range(n)]


def flat_day(d, price=100.0, start="09:30", end="15:59", spread=0.02):
    n = len(minutes(start, 10_000)[: (int(end[:2]) * 60 + int(end[3:])) - (int(start[:2]) * 60 + int(start[3:])) + 1])
    return [bar(d, hm, price, price + spread, price - spread, price) for hm in minutes(start, n)]


def prev_day():
    bars = flat_day(D0, 100.0)
    bars[10] = bar(D0, bars[10].t.strftime("%H:%M"), 100, 101.0, 100, 100)   # PDH 101
    bars[20] = bar(D0, bars[20].t.strftime("%H:%M"), 100, 100, 99.0, 100)    # PDL 99
    return bars


def short_setup_day(after_setup=None):
    """OR 99.90-100.50; 10:05 sweeps ORH; bearish FVG completes 10:08."""
    bars = []
    for hm in minutes("09:30", 30):
        bars.append(bar(D1, hm, 100.2, 100.5, 99.9, 100.2))
    for hm in minutes("10:00", 5):
        bars.append(bar(D1, hm, 100.3, 100.45, 100.25, 100.4))
    bars.append(bar(D1, "10:05", 100.4, 100.70, 100.35, 100.45))   # sweep ORH (high 100.7, close back in)
    bars.append(bar(D1, "10:06", 100.45, 100.46, 100.30, 100.32))  # b1 low 100.30
    bars.append(bar(D1, "10:07", 100.30, 100.31, 100.00, 100.02))  # displacement
    bars.append(bar(D1, "10:08", 100.02, 100.10, 99.95, 99.98))    # b3 high 100.10 -> gap .20
    rest = after_setup or []
    bars += rest
    last = bars[-1].t
    t = last + timedelta(minutes=1)
    while t.time() <= datetime(2000, 1, 1, 15, 59).time():
        bars.append(Bar(t, 99.0, 99.02, 98.98, 99.0))
        t += timedelta(minutes=1)
    return bars


# ------------------------------------------------------------------ strategy primitives

def test_levels():
    lv = compute_levels(prev_day(), short_setup_day())
    assert lv == {"PDH": 101.0, "PDL": 99.0, "ORH": 100.5, "ORL": 99.9}


def test_sweep_detection():
    lv = {"PDH": 101.0, "PDL": 99.0, "ORH": 100.5, "ORL": 99.9}
    s = detect_sweeps(bar(D1, "10:05", 100.4, 100.7, 100.35, 100.45), 0, lv)
    assert len(s) == 1 and s[0].direction == "short" and s[0].levels == ["ORH"] and s[0].wick == 100.7
    # closes beyond the level -> breakout, not a sweep
    assert detect_sweeps(bar(D1, "10:05", 100.4, 100.7, 100.35, 100.6), 0, lv) == []
    s = detect_sweeps(bar(D1, "10:05", 99.5, 99.96, 98.8, 99.95), 0, lv)
    assert s[0].direction == "long" and set(s[0].levels) == {"PDL", "ORL"} and s[0].wick == 98.8


def test_fvg():
    b1 = bar(D1, "10:06", 100.45, 100.46, 100.30, 100.32)
    b2 = bar(D1, "10:07", 100.30, 100.31, 100.00, 100.02)
    b3 = bar(D1, "10:08", 100.02, 100.10, 99.95, 99.98)
    assert find_fvg(b1, b2, b3, "short") == (100.30, 100.10)
    assert find_fvg(b1, b2, b3, "long") is None
    small = bar(D1, "10:08", 100.02, 100.27, 99.95, 99.98)   # gap 0.03 < 0.05
    assert find_fvg(b1, b2, small, "short") is None
    u1, u3 = bar(D1, "10:00", 99, 99.10, 98.9, 99.05), bar(D1, "10:02", 99.3, 99.5, 99.2, 99.4)
    assert find_fvg(u1, b2, u3, "long") == (99.2, 99.10)


def test_position_size():
    assert position_size(100.10, 100.75) == 76          # 50 / 0.65
    assert position_size(100.00, 100.05) == 500         # 1000 capped at 500
    assert position_size(100.00, 100.00) == 0


def test_setup_from_state_machine():
    sd = SymbolDay("SPY", compute_levels(prev_day(), short_setup_day()))
    setups = []
    for b in short_setup_day():
        setups += [e for e in sd.on_bar(b) if isinstance(e, Setup)]
        if setups:
            break
    s = setups[0]
    assert (s.direction, s.entry, s.stop, s.qty) == ("short", 100.10, 100.75, 76)
    assert s.target == round(100.10 - 2 * 0.65, 2)
    assert s.t.strftime("%H:%M") == "10:08"


def test_no_setup_outside_window():
    bars = short_setup_day()
    shifted = []
    for b in bars:   # move everything 70 minutes later -> sweep at 11:15
        shifted.append(Bar(b.t + timedelta(minutes=70), b.o, b.h, b.l, b.c))
    pre = [Bar(datetime(2026, 3, 10, 9, 30, tzinfo=ET) + timedelta(minutes=i), 100.2, 100.5, 99.9, 100.2)
           for i in range(70)]
    sd = SymbolDay("SPY", compute_levels(prev_day(), pre))
    evs = [e for b in pre + shifted if b.t.hour < 16 for e in sd.on_bar(b)]
    assert not any(isinstance(e, Setup) for e in evs)


def test_fvg_must_come_within_lookahead():
    lv = {"ORH": 100.5}
    sd = SymbolDay("SPY", lv)
    sd.on_bar(bar(D1, "10:05", 100.4, 100.7, 100.35, 100.45))
    for hm in minutes("10:06", 12):   # 12 quiet bars
        sd.on_bar(bar(D1, hm, 100.4, 100.45, 100.35, 100.4))
    evs = sd.on_bar(bar(D1, "10:18", 100.4, 100.41, 100.0, 100.02))
    evs += sd.on_bar(bar(D1, "10:19", 100.02, 100.1, 99.9, 99.95))
    assert not any(isinstance(e, Setup) for e in evs)


# ------------------------------------------------------------------ backtest simulator

def test_trade_hits_target():
    retrace = [bar(D1, "10:09", 99.98, 100.12, 99.95, 100.05),          # fills short @100.10
               bar(D1, "10:10", 100.05, 100.06, 98.70, 98.75)]          # target 98.80
    trades, sweeps, setups = backtest.simulate_day("SPY", prev_day(), short_setup_day(retrace))
    assert len(trades) == 1
    t = trades[0]
    assert (t.reason, t.exit, t.qty) == ("target", 98.80, 76)
    assert t.pnl == round((100.10 - 98.80) * 76, 2) and t.r_multiple == 2.0


def test_trade_hits_stop_conservative_same_bar():
    retrace = [bar(D1, "10:09", 99.98, 100.12, 99.95, 100.05),
               bar(D1, "10:10", 100.05, 100.80, 98.70, 98.75)]          # both stop and target
    trades, _, _ = backtest.simulate_day("SPY", prev_day(), short_setup_day(retrace))
    assert trades[0].reason == "stop" and trades[0].pnl == round(-0.65 * 76, 2)


def test_entry_cancelled_after_15_bars():
    trades, _, setups = backtest.simulate_day("SPY", prev_day(), short_setup_day())
    assert setups == 1 and trades == []


def test_flatten_closes_open_trade():
    retrace = [bar(D1, "10:09", 99.98, 100.12, 99.95, 100.05)]
    trades, _, _ = backtest.simulate_day("SPY", prev_day(), short_setup_day(retrace))
    assert trades[0].reason == "flatten" and trades[0].exit_time == "15:25"


def test_one_trade_per_symbol_per_day():
    retrace = [bar(D1, "10:09", 99.98, 100.12, 99.95, 100.05),
               bar(D1, "10:10", 100.05, 100.80, 100.0, 100.4)]          # stopped out
    # a second sweep + FVG later in the window
    retrace += [bar(D1, "10:11", 100.4, 100.9, 100.35, 100.45),
                bar(D1, "10:12", 100.45, 100.46, 100.30, 100.32),
                bar(D1, "10:13", 100.30, 100.31, 100.00, 100.02),
                bar(D1, "10:14", 100.02, 100.10, 99.95, 99.98),
                bar(D1, "10:15", 99.98, 100.12, 99.95, 100.05)]
    trades, _, _ = backtest.simulate_day("SPY", prev_day(), short_setup_day(retrace))
    assert len(trades) == 1


def test_stats():
    T = lambda p: SimpleNamespace(pnl=p)
    s = backtest.stats([T(100), T(-50), T(-50), T(100)])
    assert s["win_rate"] == 50 and s["profit_factor"] == 2.0 and s["total_pnl"] == 100 and s["max_drawdown"] == 100


# ------------------------------------------------------------------ safety

class FakeClient:
    def __init__(self, url, acct):
        self._base_url = SimpleNamespace(value=url)
        self._acct = SimpleNamespace(account_number=acct)

    def get_account(self):
        return self._acct


def test_paper_ok():
    broker.assert_paper(FakeClient("https://paper-api.alpaca.markets", "PA12345"))


def test_refuses_live_endpoint():
    with pytest.raises(SystemExit):
        broker.assert_paper(FakeClient("https://api.alpaca.markets", "PA12345"))


def test_refuses_live_account():
    with pytest.raises(SystemExit):
        broker.assert_paper(FakeClient("https://paper-api.alpaca.markets", "912345678"))


def test_refuses_env_override(monkeypatch):
    monkeypatch.setenv("APCA_API_BASE_URL", "https://api.alpaca.markets")
    with pytest.raises(SystemExit):
        broker.check_env_endpoint()


def test_code_never_uses_live():
    for fn in os.listdir(ROOT):
        if fn.endswith(".py"):
            src = open(os.path.join(ROOT, fn)).read()
            assert "paper=False" not in src and "url_override=" not in src


def test_flatten_window():
    at = lambda hm: datetime(2026, 3, 10, *map(int, hm.split(":")), tzinfo=ET)
    assert not broker.flatten_allowed(at("15:19"))
    assert broker.flatten_allowed(at("15:25"))
    assert not broker.flatten_allowed(at("16:01"))


# ------------------------------------------------------------------ schedule: both crons, both seasons

def crons():
    src = open(os.path.join(ROOT, ".github", "workflows", "bot.yml")).read()
    found = re.findall(r"cron:\s*'([^']+)'\s*#\s*(\w+)\s+(EDT|EST)", src)
    assert len(found) == 6
    return found


def expand(field):
    out = []
    for part in field.split(","):
        if "-" in part:
            a, b = map(int, part.split("-"))
            out += list(range(a, b + 1))
        else:
            out.append(int(part))
    return out


@pytest.mark.parametrize("day", [date(2027, 1, 12), date(2027, 7, 13)])   # winter (EST), summer (EDT)
def test_scheduled_runs_pass_guard_once_per_slot(day):
    from zoneinfo import ZoneInfo
    utc = ZoneInfo("UTC")
    passed = {}
    for expr, job, _ in crons():
        mins, hrs = expand(expr.split()[0]), expand(expr.split()[1])
        for hr in hrs:
            for mi in mins:
                t_et = datetime(day.year, day.month, day.day, hr, mi, tzinfo=utc).astimezone(ET)
                if broker.scheduled_run_ok(job, t_et):
                    passed.setdefault(job, []).append(t_et.strftime("%H:%M"))
    assert passed["flatten"] == ["15:25"] and passed["report"] == ["17:15"]
    assert passed["orb"] == ["09:31", "09:37", "09:43"]
    assert passed["momentum"] == ["10:03", "10:33", "11:03", "11:33", "12:03", "12:33", "13:03",
                                  "13:33", "14:03", "14:33", "15:03"]


# ------------------------------------------------------------------ report

def fill(sym, side, qty, px, hm, oid="o"):
    return {"symbol": sym, "side": side, "qty": qty, "price": px, "order_id": oid,
            "time": datetime(2026, 3, 10, *map(int, hm.split(":")), tzinfo=ET)}


def test_pair_fills():
    tr = report.pair_fills([
        fill("SPY", "sell", 76, 100.10, "10:09", "a"), fill("SPY", "buy", 76, 98.80, "10:20", "b"),
        fill("QQQ", "buy", 50, 400.0, "10:15"), fill("QQQ", "buy", 50, 400.2, "10:15"),
        fill("QQQ", "sell", 100, 399.0, "10:40", "c"),
    ])
    spy = next(t for t in tr if t["symbol"] == "SPY")
    qqq = next(t for t in tr if t["symbol"] == "QQQ")
    assert spy["side"] == "short" and spy["pnl"] == 98.8 and spy["result"] == "win" and spy["exit_order_id"] == "b"
    assert qqq["qty"] == 100 and qqq["pnl"] == -110.0 and qqq["result"] == "loss"


def test_upsert_replaces_day(tmp_path):
    p = str(tmp_path / "d.csv")
    F = ["date", "x"]
    report.upsert_day(p, "2026-03-09", [{"date": "2026-03-09", "x": 1}], F)
    report.upsert_day(p, "2026-03-10", [{"date": "2026-03-10", "x": 2}], F)
    rows = report.upsert_day(p, "2026-03-09", [{"date": "2026-03-09", "x": 9}], F)
    assert [(r["date"], str(r["x"])) for r in report.read_rows(p)] == [("2026-03-09", "9"), ("2026-03-10", "2")]
    assert len(rows) == 2


def test_summarize_log_and_daily_row():
    log = [
        {"date": "2026-03-10", "mode": "morning", "symbol": "SPY", "event": "sweep", "details": "ORH short wick"},
        {"date": "2026-03-10", "mode": "morning", "symbol": "SPY", "event": "setup", "details": "x"},
        {"date": "2026-03-10", "mode": "morning", "symbol": "SPY", "event": "order_placed", "details": "x"},
        {"date": "2026-03-09", "mode": "morning", "symbol": "QQQ", "event": "setup", "details": "x"},
    ]
    setups, notes = report.summarize_log(log, "2026-03-10")
    assert setups == 1 and "SPY: swept ORH; order placed" in notes
    row = report.build_daily_row("2026-03-10", 100000, 100098.8,
                                 [{"result": "win"}], setups, notes, 99950)
    assert row["day_pnl"] == "98.80" and row["total_pnl"] == "148.80" and row["wins"] == 1
    assert report.summarize_log([], "2026-03-10") == (0, "no sweeps or setups")


def test_live_paper_wrong_hour_skips(monkeypatch, tmp_path):
    import live_paper
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(live_paper, "now_et", lambda: datetime(2027, 1, 12, 8, 35, tzinfo=ET))
    monkeypatch.setattr(broker, "now_et", lambda: datetime(2027, 1, 12, 8, 35, tzinfo=ET))
    assert live_paper.main(["--morning", "--scheduled"]) == 0
    assert "skip_wrong_hour" in open(tmp_path / "live_log.csv").read()


def test_sweep_invalidated_when_price_runs_through_stop():
    sd = SymbolDay("SPY", {"ORH": 100.5})
    sd.on_bar(bar(D1, "10:05", 100.4, 100.7, 100.35, 100.45))     # sweep, wick 100.7
    sd.on_bar(bar(D1, "10:06", 100.45, 101.2, 100.9, 101.0))       # runs through 100.75
    sd.on_bar(bar(D1, "10:07", 101.0, 101.0, 100.6, 100.62))
    evs = sd.on_bar(bar(D1, "10:08", 100.62, 100.7, 100.5, 100.55))  # gap 100.9 -> 100.7
    assert not any(isinstance(e, Setup) for e in evs)


def test_sweep_window_end(monkeypatch):
    monkeypatch.setattr(config, "SWEEP_WINDOW_END", "10:05")
    sd = SymbolDay("SPY", {"ORH": 100.5})
    assert sd.on_bar(bar(D1, "10:05", 100.4, 100.7, 100.35, 100.45)) == []   # too late to count
    monkeypatch.setattr(config, "SWEEP_WINDOW_END", "10:15")
    assert sd.on_bar(bar(D1, "10:06", 100.4, 100.7, 100.35, 100.45))


def test_with_gap_filter(monkeypatch):
    from strategy import direction_allowed
    monkeypatch.setattr(config, "WITH_GAP_MIN_ATR", 3.0)
    gap_up = {"gap_atr": 4.0}
    assert direction_allowed("long", gap_up) and not direction_allowed("short", gap_up)
    assert direction_allowed("short", {"gap_atr": -3.5}) and not direction_allowed("long", {"gap_atr": 1.0})
    monkeypatch.setattr(config, "WITH_GAP_MIN_ATR", None)
    assert direction_allowed("short", gap_up)


def test_mid_entry(monkeypatch):
    monkeypatch.setattr(config, "ENTRY_EDGE", "mid")
    sd = SymbolDay("SPY", compute_levels(prev_day(), short_setup_day()))
    s = next(e for b in short_setup_day() for e in sd.on_bar(b) if isinstance(e, Setup))
    assert s.entry == 100.20 and s.stop == 100.75


def test_profiles_complete():
    keys = set(config.PROFILES["original"])
    assert all(set(p) == keys for p in config.PROFILES.values())
    assert config.PROFILES["original"]["MIN_FVG_SIZE"] == 0.05 and config.PROFILES["original"]["REWARD_RISK"] == 2.0


def test_weekly_review_rules():
    import weekly_review as wr
    s = lambda n, pf, pnl: {"trades": n, "profit_factor": pf, "total_pnl": pnl}
    good = [s(30, 1.5, 300), s(25, 1.8, 400), s(10, 2.0, 100)]
    assert wr.score(good) == 1.5 and wr.eligible(good)
    assert not wr.eligible([s(30, 1.5, 300), s(25, 0.9, -50), s(10, 2.0, 100)])   # one half lost
    assert not wr.eligible([s(30, 1.5, 300), s(10, 1.8, 400), s(10, 2.0, 100)])   # too few trades
    assert not wr.eligible([s(30, 1.5, 300), s(25, 1.8, 400), s(10, 0.5, -100)])  # lost on held-out


# ------------------------------------------------------------------ momentum

import momentum as M  # noqa: E402


def trend_day(d, start=100.0, step=0.01, open_=None):
    """Steady climb all day: +step per minute."""
    out, px = [], start
    for i, hm in enumerate(minutes("09:30", 390)):
        o = open_ if (i == 0 and open_ is not None) else px
        out.append(Bar(datetime(d.year, d.month, d.day, int(hm[:2]), int(hm[3:]), tzinfo=ET),
                       o, px + 0.02, px - 0.02, px + step, 1000))
        px += step
    return out


def quiet_history(n=14, wiggle=0.10):
    """n past sessions whose closes sit `wiggle` above the open all day (0.1% band at 100)."""
    days = []
    for k in range(n):
        d = date(2026, 2, 1) + timedelta(days=k)
        bars = [bar(d, hm, 100, 100.2, 99.8, 100 + wiggle) for hm in minutes("09:30", 390)]
        bars[0] = bar(d, "09:30", 100, 100.2, 99.8, 100 + wiggle)
        days.append(bars)
    return [(b[0].o, M.minute_closes(b)) for b in days]


def test_momentum_bands_and_sigma():
    hist = quiet_history()
    assert M.sigma_at(hist[:5], 100) is None                  # not enough history
    assert abs(M.sigma_at(hist, 100) - 0.001) < 1e-9
    up, lo = M.bands(101.0, 100.0, 0.01)
    assert abs(up - 102.01) < 1e-9 and abs(lo - 99.0) < 1e-9   # max/min of open and prev close


def test_momentum_decide():
    assert M.decide(0, 105, 104, 96, 100)[0] == 1
    assert M.decide(0, 95, 104, 96, 100)[0] == -1
    assert M.decide(0, 100, 104, 96, 100)[0] == 0
    assert M.decide(1, 101, 104, 96, 102)[0] == 0             # long exits below its trail
    assert M.decide(1, 104.5, 104, 96, 105)[0] == 1           # below VWAP but still above the band: hold
    assert M.decide(1, 106, 104, 96, 105)[0] == 1
    assert M.decide(1, 95, 104, 96, 100)[0] == -1             # reversal straight to short
    assert M.decide(-1, 97, 104, 96, 95)[0] == 0              # short exits above min(lower, vwap)


def test_momentum_backtest_trend_and_flat():
    hist = quiet_history()
    prev = flat_day(D0, 100.0)
    up = M.simulate_day("QQQ", hist, prev, trend_day(D1), 100_000, M.time(15, 25))
    assert len(up) == 1 and up[0].side == "long" and up[0].entry_time == "10:00"
    assert up[0].reason == "flatten" and up[0].pnl > 0
    assert M.simulate_day("QQQ", hist, prev, flat_day(D1, 100.0), 100_000, M.time(15, 25)) == []


def test_check_times():
    ct = M.check_times()
    assert ct[0].strftime("%H:%M") == "10:00" and ct[-1].strftime("%H:%M") == "15:00" and len(ct) == 11


class MomClient:
    def __init__(self, qty=0):
        self.qty, self.orders = qty, []

    def get_all_positions(self):
        return [SimpleNamespace(symbol="QQQ", qty=str(self.qty))] if self.qty else []

    def submit_order(self, req):
        side = str(getattr(req.side, "value", req.side))
        self.qty += req.qty if side == "buy" else -req.qty
        self.orders.append((side, req.qty, req.client_order_id))
        return SimpleNamespace(id=len(self.orders), status="filled", filled_avg_price=100.0)

    def get_order_by_id(self, i):
        return SimpleNamespace(id=i, status="filled", filled_avg_price=100.0)

    def get_account(self):
        return SimpleNamespace(equity="100000")


def _wire_momentum(monkeypatch, tmp_path, client, now):
    import data
    import live_paper
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "STRATEGY", "momentum")
    monkeypatch.setattr(config, "PAPER_TRADING_ENABLED", True)
    monkeypatch.setattr(live_paper, "now_et", lambda: now)
    monkeypatch.setattr(broker, "now_et", lambda: now)
    monkeypatch.setattr(live_paper, "paper_client", lambda: client)
    monkeypatch.setattr(live_paper, "session_info", lambda c, d: (True, D0, M.time(16, 0)))
    hist_days = []
    for k in range(14):
        d = D0 - timedelta(days=20 - k)
        hist_days += [bar(d, hm, 100, 100.2, 99.8, 100.1) for hm in minutes("09:30", 390)]
    all_bars = hist_days + flat_day(D0, 100.0) + [b for b in trend_day(D1) if b.t < now]
    monkeypatch.setattr(data, "fetch_bars", lambda syms, a, b: {"QQQ": all_bars})
    return live_paper


def test_live_momentum_opens_long(monkeypatch, tmp_path):
    client = MomClient()
    lp = _wire_momentum(monkeypatch, tmp_path, client, datetime(2026, 3, 10, 10, 3, tzinfo=ET))
    lp.run_momentum()
    assert len(client.orders) == 1 and client.orders[0][0] == "buy" and client.qty > 0
    assert "opened" in open(tmp_path / "live_log.csv").read()
    lp.run_momentum()                                          # second check: holds, no new order
    assert len(client.orders) == 1


def test_live_momentum_exits_short_then_goes_long(monkeypatch, tmp_path):
    client = MomClient(qty=-50)
    lp = _wire_momentum(monkeypatch, tmp_path, client, datetime(2026, 3, 10, 11, 3, tzinfo=ET))
    lp.run_momentum()
    assert client.orders[0][:2] == ("buy", 50) and client.orders[1][0] == "buy" and client.qty > 0


def test_live_momentum_skips_outside_hours_and_when_off(monkeypatch, tmp_path):
    client = MomClient()
    lp = _wire_momentum(monkeypatch, tmp_path, client, datetime(2026, 3, 10, 15, 40, tzinfo=ET))
    lp.run_momentum()
    monkeypatch.setattr(config, "PAPER_TRADING_ENABLED", False)
    lp.run_momentum()
    monkeypatch.setattr(config, "PAPER_TRADING_ENABLED", True)
    monkeypatch.setattr(config, "STRATEGY", "ict")
    lp.run_momentum()
    assert client.orders == []
    assert open(tmp_path / "live_log.csv").read().count("skip") == 3


def _wire_session(monkeypatch, tmp_path, start, close=M.time(16, 0)):
    """run_momentum_session on a fake clock; returns (live_paper, clock, check times)."""
    import live_paper as lp
    clock, ran = {"now": start}, []
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(config, "STRATEGY", "momentum")
    monkeypatch.setattr(config, "PAPER_TRADING_ENABLED", True)
    for mod in (lp, broker):
        monkeypatch.setattr(mod, "now_et", lambda: clock["now"])
    monkeypatch.setattr(lp, "paper_client", lambda: None)
    monkeypatch.setattr(lp, "session_info", lambda c, d: (True, D0, close))

    def sleep_until(t):
        clock["now"] = max(clock["now"], t)

    def check():
        ran.append(clock["now"].strftime("%H:%M"))
        broker.log_event("momentum", "QQQ", "check")
    monkeypatch.setattr(lp, "_sleep_until", sleep_until)
    monkeypatch.setattr(lp._time, "sleep", lambda s: clock.update(now=clock["now"] + timedelta(seconds=s)))
    monkeypatch.setattr(lp, "run_momentum", check)
    return lp, clock, ran


ALL_SLOTS = ["10:00", "10:30", "11:00", "11:30", "12:00", "12:30", "13:00", "13:30", "14:00", "14:30", "15:00"]


def test_session_makes_every_check_on_time(monkeypatch, tmp_path):
    lp, clock, ran = _wire_session(monkeypatch, tmp_path, datetime(2026, 3, 10, 9, 18, tzinfo=ET))
    lp.run_momentum_session()
    assert ran == ALL_SLOTS
    lp.run_momentum_session()                       # a second starter finds nothing left to do
    assert ran == ALL_SLOTS


def test_session_restart_catches_up_only_a_missed_slot(monkeypatch, tmp_path):
    lp, clock, ran = _wire_session(monkeypatch, tmp_path, datetime(2026, 3, 10, 12, 41, tzinfo=ET))
    lp.run_momentum_session()                       # 12:30 was missed: check now, then carry on
    assert ran == ["12:41"] + ALL_SLOTS[6:]
    ran.clear()
    os.remove(tmp_path / "live_log.csv")
    clock["now"] = datetime(2026, 3, 10, 12, 31, tzinfo=ET)
    broker.log_event("momentum", "QQQ", "check")    # 12:30 was done: wait for 13:00
    clock["now"] = datetime(2026, 3, 10, 12, 41, tzinfo=ET)
    lp.run_momentum_session()
    assert ran == ALL_SLOTS[6:]


def test_session_early_close_ends_with_close_out(monkeypatch, tmp_path):
    lp, clock, ran = _wire_session(monkeypatch, tmp_path, datetime(2026, 3, 10, 9, 45, tzinfo=ET), M.time(13, 0))
    lp.run_momentum_session()
    assert ran == ["10:00", "10:30", "11:00", "11:30", "12:00", "12:25"]


def test_session_survives_errors_but_not_a_live_account(monkeypatch, tmp_path):
    lp, clock, ran = _wire_session(monkeypatch, tmp_path, datetime(2026, 3, 10, 14, 10, tzinfo=ET))
    broker.log_event("momentum", "QQQ", "check")
    good, calls = lp.run_momentum, []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionError("network")
        good()
    monkeypatch.setattr(lp, "run_momentum", flaky)
    lp.run_momentum_session()
    assert ran == ["14:30", "15:00"]                # the 14:30 retry worked, 15:00 still ran

    def always_down():
        raise ConnectionError("network")
    os.remove(tmp_path / "live_log.csv")
    clock["now"] = datetime(2026, 3, 10, 14, 58, tzinfo=ET)
    monkeypatch.setattr(lp, "run_momentum", always_down)
    with pytest.raises(SystemExit, match="1 momentum checks failed"):
        lp.run_momentum_session()

    def live_account():
        raise broker.NotPaperError("not paper")
    clock["now"] = datetime(2026, 3, 10, 14, 58, tzinfo=ET)
    monkeypatch.setattr(lp, "run_momentum", live_account)
    with pytest.raises(broker.NotPaperError):
        lp.run_momentum_session()


def test_session_start_window_fits_the_job_limit():
    start, end = config.SCHEDULE_WINDOWS["momentum_session"]
    src = open(os.path.join(ROOT, ".github", "workflows", "bot.yml")).read()
    limit = int(re.search(r"\n  session:\n.*?timeout-minutes:\s*(\d+)", src, re.S).group(1))
    last = M.check_times()[-1]
    assert limit < 360 and last.hour * 60 + last.minute + 5 - (int(start[:2]) * 60 + int(start[3:])) < limit


def test_morning_run_skips_when_momentum(monkeypatch, tmp_path):
    import live_paper
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "STRATEGY", "momentum")
    live_paper.run_morning()
    assert "only trades the sweep+FVG bot" in open(tmp_path / "live_log.csv").read()


def test_momentum_dry_run_replays_when_closed(monkeypatch, tmp_path):
    client = MomClient()
    lp = _wire_momentum(monkeypatch, tmp_path, client, datetime(2026, 3, 11, 20, 0, tzinfo=ET))
    monkeypatch.setattr(lp, "session_info", lambda c, d: (False, D1, None))
    lp.run_momentum(dry=True)
    log = open(tmp_path / "live_log.csv").read()
    assert "replaying 2026-03-10 at 15:03" in log and "dry_run_order" in log and client.orders == []


def test_momentum_switch_rules():
    import weekly_review as wr
    from datetime import date
    cur = [dict(sharpe=1.0, ann=10.0)] * 3
    better = [dict(sharpe=1.4, ann=12.0)] * 3
    one_bad = [dict(sharpe=1.4, ann=12.0), dict(sharpe=1.2, ann=12.0), dict(sharpe=1.4, ann=12.0)]
    less_money = [dict(sharpe=1.4, ann=12.0)] * 2 + [dict(sharpe=1.4, ann=9.0)]
    today = date(2027, 2, 6)
    assert wr.mom_switch_decision(cur, {"a": ({}, one_bad), "b": ({}, less_money)}, None, today) is None
    name, p, st = wr.mom_switch_decision(cur, {"a": ({"x": 1}, better), "b": ({}, one_bad)}, None, today)
    assert name == "a" and p == {"x": 1}
    assert wr.mom_switch_decision(cur, {"a": ({}, better)}, "2027-01-20", today) is None   # too soon
    assert wr.mom_switch_decision(cur, {"a": ({}, better)}, "2027-01-02", today) is not None


def test_mom_settings_maps_check_times():
    import weekly_review as wr
    s = wr.mom_settings(dict(config.MOMENTUM, FIRST_CHECK="10:30"))
    assert s["first"] == 60 and s["last"] == 330 and s["every"] == 30


class MultiMomClient(MomClient):
    """MomClient with positions per symbol."""
    def __init__(self):
        super().__init__()
        self.pos = {}

    def get_all_positions(self):
        return [SimpleNamespace(symbol=s, qty=str(q)) for s, q in self.pos.items() if q]

    def submit_order(self, req):
        side = str(getattr(req.side, "value", req.side))
        self.pos[req.symbol] = self.pos.get(req.symbol, 0) + (req.qty if side == "buy" else -req.qty)
        self.orders.append((side, req.qty, req.client_order_id, req.symbol))
        return SimpleNamespace(id=len(self.orders), status="filled", filled_avg_price=100.0)


def test_second_strategy_off_by_default_and_half_size_when_on(monkeypatch, tmp_path):
    import data
    assert config.MOMENTUM_SECOND_ENABLED is False
    assert config.momentum_legs() == [("QQQ", 1.0)]
    client = MultiMomClient()
    lp = _wire_momentum(monkeypatch, tmp_path, client, datetime(2026, 3, 10, 10, 3, tzinfo=ET))
    qqq = data.fetch_bars(["QQQ"], None, None)["QQQ"]
    monkeypatch.setattr(data, "fetch_bars", lambda syms, a, b: {s: qqq for s in syms})
    lp.run_momentum()
    assert [o[3] for o in client.orders] == ["QQQ"]
    monkeypatch.setattr(config, "MOMENTUM_SECOND_ENABLED", True)
    client2 = MultiMomClient()
    monkeypatch.setattr(lp, "paper_client", lambda: client2)
    lp.run_momentum()
    by_sym = {o[3]: o[1] for o in client2.orders}
    assert set(by_sym) == {"QQQ", "SPY"} and abs(by_sym["SPY"] - by_sym["QQQ"] / 2) <= 1


# ------------------------------------------------------------------ opening range breakout
import orb as ORB  # noqa: E402


def test_orb_plan_long_short_and_none():
    up = [bar(D1, hm, 100 + i * 0.1, 100.15 + i * 0.1, 99.9 + i * 0.1, 100.1 + i * 0.1)
          for i, hm in enumerate(minutes("09:30", 5))]
    cfg = dict(LEVERAGE=0.5, REWARD_RISK=10.0)
    p = ORB.orb_plan(up, 100.5, 100_000, cfg)
    assert p.side == "long" and p.stop == 99.9 and p.qty == 497 and p.target == round(100.5 + 10 * 0.6, 2)
    down = [bar(D1, hm, 100 - i * 0.1, 100.1 - i * 0.1, 99.85 - i * 0.1, 99.9 - i * 0.1)
            for i, hm in enumerate(minutes("09:30", 5))]
    p = ORB.orb_plan(down, 99.5, 100_000, cfg)
    assert p.side == "short" and p.stop == 100.1 and p.target < 99.5
    assert ORB.orb_plan(up, 99.8, 100_000, cfg) is None          # already below the stop
    flat = [bar(D1, hm, 100, 100.1, 99.9, 100) for hm in minutes("09:30", 5)]
    assert ORB.orb_plan(flat, 100, 100_000, cfg) is None


def test_live_orb_switch_and_late_guard(monkeypatch, tmp_path):
    import data
    import live_paper
    client = MultiMomClient()
    client.get_orders = lambda req: []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "PAPER_TRADING_ENABLED", True)
    monkeypatch.setattr(live_paper, "paper_client", lambda: client)
    monkeypatch.setattr(live_paper, "session_info", lambda c, d: (True, D0, M.time(16, 0)))
    up = [bar(D1, hm, 100 + i * 0.1, 100.15 + i * 0.1, 99.9 + i * 0.1, 100.1 + i * 0.1)
          for i, hm in enumerate(minutes("09:30", 8))]
    monkeypatch.setattr(data, "fetch_bars", lambda syms, a, b: {"SMH": up})
    monkeypatch.setattr(data, "fetch_daily_closes", lambda sym, before, n: [100, 102] * 8)
    monkeypatch.setattr(live_paper, "now_et", lambda: datetime(2026, 3, 10, 9, 38, tzinfo=ET))
    monkeypatch.setattr(config, "ORB_ENABLED", False)
    live_paper.run_orb()
    assert client.orders == []                                     # off
    monkeypatch.setattr(config, "ORB_ENABLED", True)
    live_paper.run_orb()
    assert len(client.orders) == 1 and client.orders[0][0] == "buy" and client.orders[0][3] == "SMH"
    sized = client.orders[0][1]                                    # ~2% daily swing: about half of 0.5x
    client.orders.clear()

    def broken(*a):
        raise RuntimeError("no daily bars")
    monkeypatch.setattr(data, "fetch_daily_closes", broken)
    live_paper.run_orb()                                           # still trades, at half size
    assert len(client.orders) == 1
    full = client.orders[0][1] * 2
    assert 0.45 * full < sized < 0.55 * full
    monkeypatch.setattr(live_paper, "now_et", lambda: datetime(2026, 3, 10, 9, 58, tzinfo=ET))
    client2 = MultiMomClient()
    monkeypatch.setattr(live_paper, "paper_client", lambda: client2)
    live_paper.run_orb()
    assert client2.orders == []                                    # too late


def test_live_orb_early_run_waits_for_the_range(monkeypatch, tmp_path):
    import data
    import live_paper
    client = MultiMomClient()
    client.get_orders = lambda req: []
    clock = {"now": datetime(2026, 3, 10, 9, 25, tzinfo=ET)}
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "PAPER_TRADING_ENABLED", True)
    monkeypatch.setattr(config, "ORB_ENABLED", True)
    monkeypatch.setattr(live_paper, "paper_client", lambda: client)
    monkeypatch.setattr(live_paper, "session_info", lambda c, d: (True, D0, M.time(16, 0)))
    monkeypatch.setattr(live_paper, "now_et", lambda: clock["now"])
    slept = []

    def fake_sleep_until(t):
        slept.append(t)
        clock["now"] = t
    monkeypatch.setattr(live_paper, "_sleep_until", fake_sleep_until)
    up = [bar(D1, hm, 100 + i * 0.1, 100.15 + i * 0.1, 99.9 + i * 0.1, 100.1 + i * 0.1)
          for i, hm in enumerate(minutes("09:30", 6))]
    monkeypatch.setattr(data, "fetch_bars", lambda syms, a, b: {"SMH": up})
    monkeypatch.setattr(data, "fetch_daily_closes", lambda sym, before, n: [100, 102] * 8)
    live_paper.run_orb()
    assert slept and slept[0].strftime("%H:%M:%S") == "09:35:15"
    assert len(client.orders) == 1 and client.orders[0][3] == "SMH"
    clock["now"] = datetime(2026, 3, 10, 9, 10, tzinfo=ET)      # far too early: skip, no wait
    slept.clear(); client.orders.clear()
    live_paper.run_orb()
    assert not slept and client.orders == []
    assert broker.scheduled_run_ok("orb", datetime(2026, 3, 10, 9, 25, tzinfo=ET))
    assert not broker.scheduled_run_ok("orb", datetime(2026, 3, 10, 8, 37, tzinfo=ET))


def test_orb_size_follows_daily_swing():
    calm, wild = [100 * 1.004 ** (i % 2) for i in range(15)], [100 * 1.03 ** (i % 2) for i in range(15)]
    cfg = dict(config.ORB, LEVERAGE=0.5, DAILY_SWING_TARGET=0.01)
    assert orb.leverage_for(orb.daily_swing(calm, 14), cfg) == 0.5           # never above LEVERAGE
    assert orb.leverage_for(orb.daily_swing(wild, 14), cfg) == pytest.approx(0.5 * 0.01 / 0.0306, rel=0.03)
    assert orb.daily_swing(calm[:10], 14) is None and orb.leverage_for(None, cfg) == 0.25
    assert orb.leverage_for(0.03, dict(cfg, DAILY_SWING_TARGET=None)) == 0.5
