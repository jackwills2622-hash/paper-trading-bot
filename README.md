# Paper day-trading bot

**Active strategy (`config.STRATEGY = "momentum"`): QQQ noise-area intraday momentum** (`momentum.py`,
from Zarattini, Aziz & Barbon 2024). Every 30 minutes from 10:00 to 3:00 PM ET: buy QQQ if it is above
its "normal move" band for that time of day, short if below, exit when price crosses back through
max/min(band, VWAP). Position = account equity x `MOMENTUM["LEVERAGE"]`. Closed by the 3:25 PM flatten.
Backtest Oct 2020 - Dec 2026 and the research behind the switch: `STRATEGY_NOTES.md`.
`python momentum.py --backtest data/bars_long.csv.gz` reruns it.

The older sweep + FVG strategy below is kept (`config.STRATEGY = "ict"`), but lost money on 5 years
of data it was never tuned on.

## Sweep + FVG bot (inactive)

Trades SPY and QQQ on an **Alpaca paper account only** (fake money), every
weekday, from GitHub Actions. Results go to `daily_results.csv` and `trades.csv`
in this repo, which a Claude scheduled task copies into a Google Sheet.

## Strategy (all settings in `config.py`)
- Levels: yesterday's high/low (PDH/PDL) and the 9:30-10:00 opening range high/low (ORH/ORL).
- 10:00-11:00 ET only. A **sweep** is a 1-min bar that pokes past a level and closes back inside.
  Swept high -> look to sell; swept low -> look to buy.
- Within 10 bars of the sweep, a 3-bar **fair value gap** of at least $0.05 in the reversal direction.
- Bracket limit order at the near edge of the gap; cancelled after 15 bars or at 11:00 if unfilled.
  Stop $0.05 beyond the sweep wick, target 2R. A sweep is dropped if price trades through its stop level first.
- $50 risk per trade, max 500 shares, 1 trade per symbol per day. Everything closed at ~3:25 PM ET.

## Files
| file | what |
|---|---|
| `config.py` | every setting |
| `strategy.py` | signal logic (shared by backtest and live) |
| `data.py` | 1-min IEX bars from Alpaca |
| `broker.py` | paper-only client, safety checks, log, schedule guards |
| `backtest.py` | last 90 days: win rate, profit factor, P&L, max drawdown |
| `live_paper.py` | `--check`, `--dry-run`, `--morning`, `--momentum`, `--momentum-session`, `--orb`, `--flatten`, `--report` |
| `report.py` | writes `daily_results.csv` and `trades.csv` (re-running a day replaces it) |
| `tests/` | offline unit tests (`pytest -q`) |

## Safety
- Trading client is created with `paper=True` and no URL override; the bot exits if the endpoint
  is not `https://paper-api.alpaca.markets` or the account number does not start with `PA`.
- Keys only come from the `ALPACA_API_KEY` / `ALPACA_SECRET_KEY` repo secrets.

## Schedule (`.github/workflows/bot.yml`, Mon-Fri, cron is UTC)
| job | EDT cron (summer) | EST cron (winter) | allowed ET window for scheduled runs |
|---|---|---|---|
| momentum | `3,33 13-20 * * 1-5` (one line for both seasons) | | 9:15 AM-3:20 PM |
| flatten | `25 19 * * 1-5` | `25 20 * * 1-5` | 3:20-4:00 PM |
| report | `15 21 * * 1-5` | `15 22 * * 1-5` | 4:45-6:05 PM |

The morning (sweep + FVG) job has no schedule while `STRATEGY` is "momentum"; run it by hand if
you switch back. The twin that lands at the wrong hour logs `skip_wrong_hour` and exits. Manual runs: Actions tab ->
trading-bot -> Run workflow -> pick check / morning / flatten / report / backtest / dry-run.

**All-day session.** GitHub starts scheduled runs late and drops many of them, so the crons don't time the
QQQ checks. The first momentum or orb run of the morning starts the `session` job, which stays on until
3:00 PM ET and checks at every :00 and :30 by its own clock. Later crons do nothing unless it died, in
which case they restart it and catch up. On early-close days it closes out 35 minutes before the close.
It uses ~340 Actions minutes a day: free while the repo is public, far over the 2,000 a month of a private
one. If the repo is private, the bot goes back to one check per cron run.

Everything else runs one at a time (concurrency group). Holidays are skipped via Alpaca's calendar; on early-close
days the old morning run flattens 10 minutes before the close.

## Run locally
```
pip install -r requirements.txt pytest
pytest -q
export ALPACA_API_KEY=... ALPACA_SECRET_KEY=...   # paper keys
python live_paper.py --check
python backtest.py
```
