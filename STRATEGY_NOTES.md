# Strategy research notes (2026-12-19)

Data: Alpaca IEX 1-minute bars, SPY + QQQ, 2025-11-17 to 2026-12-18 (`data/bars_1min.csv.gz`).
Tuning used Nov 2025 - Sep 2026 only, split into two halves; a setting had to make money in **both**
halves. The last 90 days (Sep 20 - Dec 18 2026) were held back and only used to check.
$50 risk per trade, 1 trade per symbol per day, no commissions, limit fills assumed at the limit price.

## What the analysis found (original rules, training period, 243 trades)
- Only 43% of trades ever reach +1R before the stop, 32% reach +2R. The raw idea has no edge.
- **Time of the sweep matters most.** Sweeps from 10:00-10:15 made +12R at a 2R target;
  sweeps after 10:30 lost -29R. Late sweeps are mostly trend continuation, not reversals.
- **Opening gap.** Trading in the direction of a big opening gap (>= 3x the average 1-min range)
  made +27R at a 3R target; trading against it lost.
- Bigger fair value gaps (>= $0.20) do better; 5-10 cent gaps are noise at SPY/QQQ prices.
- Low-volume sweep bars (< 0.7x the opening-range average) lost -35R.
- Yesterday's high/low vs opening range, long vs short, symbol, weekday: no reliable difference.
- Breakeven stop at +1R did not help. Entering at the middle of the gap raises win rate at small targets.

## Profiles (real backtester, `config.STRATEGY_PROFILE`)
| profile | Nov25-Apr26 | Apr-Sep26 | last 90d (held out) | full year |
|---|---|---|---|---|
| original | 24% win, PF 0.62, -$1,683 | 35%, PF 1.08, +$298 | 41%, PF 1.41, +$836 | 313 trades, 32%, PF 0.95, **-$549**, DD $2,233 |
| tuned_v1 | 29%, PF 1.10, +$96 | 36%, PF 1.45, +$463 | 46%, PF 2.08, +$744 | 87 trades, 37%, PF 1.49, +$1,303, DD $296 |
| **early_sweep** (default) | 35%, PF 1.70, +$1,035 | 39%, PF 1.88, +$1,212 | 44%, PF 2.28, +$1,143 | 126 trades, 39%, PF 1.90, **+$3,390**, DD $548 |
| early_with_gap | 32%, PF 1.42, +$353 | 53%, PF 3.23, +$1,656 | 62%, PF 4.78, +$1,491 | 78 trades, 49%, PF 2.77, +$3,500, DD $396 |
| high_winrate | 48%, PF 1.41, +$325 | 52%, PF 1.60, +$448 | 67%, PF 3.01, +$895 | 89 trades, **55%**, PF 1.84, +$1,668, DD $199 |

Caveats: ~1,500 combinations were tried, so some of the in-sample edge is luck even with the
two-half rule. The held-out 90 days were good for almost every variant (a friendly period).
Paper trading is the real test.

# Round 2 research (2026-12-19): ideas from videos, articles and papers

**New data:** `data/bars_long.csv.gz` (workflow mode `fetch-long`), Alpaca IEX 1-min bars for SPY + QQQ,
Oct 2020 - Dec 2026. Nothing before Nov 17 2025 had ever been used for tuning, so Oct 2020 - Nov 2025
(~5 years) is a clean out-of-sample test. The newer year reproduces the round-1 numbers exactly.
Scripts: `research/ideas_lab.py`, `research/literature_lab.py`, `research/run_ideas.py`.

## 1. The current profiles do not hold up on the 5 older years
| profile | recent year (tuned on) | Oct 2020 - Nov 2025 (never seen) |
|---|---|---|
| early_sweep (live) | 126 trades, PF 1.90, +69R | 433 trades, 24% win, PF 0.88, **-38R** |
| early_with_gap | PF 2.77, +71R | PF 0.72, -53R |
| high_winrate | PF 1.84, +34R | PF 0.72, -65R |
| tuned_v1 | PF 1.49, +27R | PF 0.89, -14R |
| original | | 1,336 trades, PF 0.77, -221R |
The round-1 edge was mostly one good year plus the ~1,500 combinations tried.

## 2. Ideas from videos/articles added to the sweep + FVG bot (5 older years, early_sweep base)
None turned it profitable. Best was "skip stops wider than 3x the opening-range bar size" (PF 0.94, -12R).
Displacement candle (ICT/backtrex, body >= 70%): PF 0.93. Stop behind FVG candle 1: 0.93. VWAP side: 0.83-0.88.
Opening-range trend with/against: 0.87. Relative volume >= 1.2 (best in the recent year, PF 4.2): PF 0.58.
Time exit, breakeven at +1.5R: ~0.90. 5-minute FVGs (Silver Bullet video): 0.87 (1.02 on original rules).
TJR "inverse FVG" entry after a sweep: PF 0.77-0.87. Third-party mechanical tests of popular ICT YouTube
strategies (traderssecondbrain.com) show the same thing: most lose once the rules are fixed.

## 3. Published strategies tested on the same 6 years (net of $0.0045/share/side)
- **Noise-area intraday momentum** (Zarattini, Aziz, Barbon 2024, "Beat the Market"): QQQ 1x notional,
  +15.5%/yr, Sharpe 1.62, max DD 5.5%, positive every full year 2021-2026 (Sharpe 1.1-3.0). Still Sharpe
  1.2-1.4 with 2-10 minute late fills or 2c/share costs, and with lookback 10/20, band x0.8/1.2, checks
  every 15/60 min. SPY: Sharpe 1.0, but weak since 2024 (0.4-0.7).
- **5-min opening range breakout** (Zarattini & Aziz 2023): avg +0.18R (QQQ) / +0.21R (SPY) per trade,
  Sharpe 0.6-0.9, flat years (2023 QQQ, 2024 SPY). An independent futures replication found costs eat it.

## Live version (momentum.py), backtest Oct 2020 - Dec 2026, QQQ, $100k at 1x, $0.0045/share/side
Checks 10:00-15:00 every 30 min, exit at the 3:25 PM flatten.
| | trades | win | PF | P&L | max DD |
|---|---|---|---|---|---|
| all | 1,191 | 43% | 1.44 | +$84,247 | $5,577 |
| 2021 | 194 | 43% | 1.54 | +$14,326 | $3,887 |
| 2022 | 235 | 41% | 1.25 | +$13,905 | $5,577 |
| 2023 | 191 | 43% | 1.66 | +$16,562 | $1,805 |
| 2024 | 186 | 43% | 1.44 | +$11,269 | $2,612 |
| 2025 | 178 | 45% | 1.41 | +$11,562 | $4,528 |
| 2026 | 185 | 46% | 1.57 | +$16,537 | $2,734 |
With fills 5 minutes late (GitHub cron delays): PF 1.33, +$63,579, max DD $6,021.

# Round 3 research (2026-12-20): trying to improve the live QQQ momentum bot

Script: `research/momentum_lab.py` (fast copy of momentum.py's backtest, matches it exactly; runs every test below).
**Protocol:** settings judged on 2021-2023 (train) and 2024-2026 (test) separately; a change has to help in both.
Each number is the average over fills 2-12 minutes after the check, because a single fill minute is noisy:
the live settings score Sharpe 1.75 with an instant fill, 1.21 three minutes late, 1.58 eight minutes late.
With ~3 years per half, the standard error of a Sharpe ratio is about 0.6, so differences under ~0.3 are noise.

| change | train Sharpe | train %/yr | test Sharpe | test %/yr | test max DD |
|---|---|---|---|---|---|
| **live settings** | 1.50 | 11.7 | 1.32 | 10.7 | $5,467 |
| stop orders between checks | 2.10 | 13.0 | 1.20 | 6.7 | $7,564 |
| checks every 60 min | 1.44 | 11.6 | 1.37 | 10.7 | $5,406 |
| first check 10:30 | 1.85 | 12.6 | 1.24 | 9.7 | $4,401 |
| hold to 15:55 | 1.67 | 13.6 | 1.10 | 9.6 | $6,098 |
| lookback 10 / 20, band x0.8 / x1.2 | 1.38-1.52 | | 0.97-1.25 | | |
| long only / short only | 1.76 / 0.45 | | 0.97 / 0.87 | | |
| 20-day trend filter | 1.50 | 9.0 | 1.45 | 6.9 | $4,218 |
| high relative volume days only | 0.38 | 1.9 | 1.27 | 8.9 | $4,243 |
| opening-gap direction only | 1.46 | 9.4 | 1.30 | 7.4 | $6,089 |
| SPY + QQQ 50/50 | 1.63 | 10.5 | 1.24 | 7.5 | $3,835 |
| 9-setting ensemble | 1.51 | 11.1 | 1.11 | 8.5 | $6,166 |
| vol-target 2%/day, max 2x (paper's sizing) | 1.73 | 19.3 | 1.34 | 15.4 | $10,507 |
| vol-target 2%/day, max 4x | 1.76 | 21.6 | 1.26 | 16.7 | $18,023 |
| vol-target 1%/day, max 1x | 1.73 | 9.6 | 1.34 | 7.7 | $5,248 |
Also failed: weekday filters (flip between periods), trading against the gap, "last half hour" momentum
(Gao et al. 2018) after costs.

**Findings**
- Nothing beat the live settings by more than noise in both periods. Filters that looked great in one
  half (intrabar stops, 10:30 start, high-volume days, long-only) fell apart in the other: textbook overfitting.
- The live settings are not a lucky pick: neighbours (lookback 10-20, band 0.8-1.2) all make money.
- Volatility-targeted sizing (the paper's own method) is the only change that never hurt: same Sharpe,
  smaller size in wild markets. With a leverage cap above 1x it raises return and drawdown together.
- Weekly re-tuning of this strategy would chase noise; better to monitor it against these backtest numbers.

# Round 4 (2026-12-20): a second paper strategy that never trades QQQ

Data: `data/bars_research.csv.gz` (mode `fetch-research`), IEX 1-min bars Oct 2020 - Dec 2026 for
IWM, DIA, GLD, TLT, SMH, XLE. IEX is thin for some (DIA ~350 full days, GLD ~820, SMH ~970 mostly
2022 onward). Script: `research/second_strategy_lab.py`. Same split: 2021-2023 vs 2024-2026.

| alone, $100k at 1x | 2021-23 Sharpe | 2024-26 Sharpe | 2024-26 %/yr | DD |
|---|---|---|---|---|
| SPY momentum | 1.42 | 0.88 | 4.4 | $3,165 |
| SMH momentum | 0.72 | 0.92 | 10.9 | $9,116 |
| SMH 5-min ORB | 1.87 | 0.77 | 13.0 | $12,518 |
| SPY 5-min ORB | 0.84 | 0.63 | 3.6 | $5,130 |
| IWM, TLT, XLE momentum | < 0 | < 0 | | |
| IWM, TLT, DIA, GLD, XLE ORB | mixed | 0.4 or less | | |

The momentum rules only work on QQQ/SPY/SMH (big-tech-driven ETFs). SPY ORB collapses with a
5-minute late entry (Sharpe 0.05); SMH ORB holds (0.58-0.82 at 0-10 min late).

| one account, QQQ momentum 1x + | 2021-23 Sharpe | 2024-26 Sharpe | 2024-26 %/yr | 2024-26 DD |
|---|---|---|---|---|
| nothing | 1.43 | 1.32 | 10.7 | $5,467 |
| SMH ORB at 0.5x | 1.65 | 1.30 | 16.6 | $6,510 |
| SPY momentum at 0.5x | 1.51 | 1.29 | 12.9 | $6,565 |
| SPY ORB at 0.5x | 1.47 | 1.36 | 12.4 | $6,292 |
| SMH momentum at 0.5x | 1.31 | 1.28 | 15.7 | $9,063 |

Both finalists are built and OFF: `config.ORB_ENABLED` (SMH ORB, `orb.py`, `live_paper.py --orb`)
and `config.MOMENTUM_SECOND_ENABLED` (SPY momentum inside the 30-minute runs). Turning ORB on
also needs its two crons ('36 13 * * 1-5' EDT, '36 14 * * 1-5' EST, mode orb, window 09:35-09:50).

**2026-12-20: James picked SMH ORB at 0.5x; ORB_ENABLED = True and its crons are on (first trade Mon Dec 21).**

# Round 5 (2026-12-31): five unseen years, and about 40 new tests

Script `research/history_lab.py`, full table in `research/history_results.txt` (workflow modes `history-lab`,
`history-lab-stocks`). Data: Alpaca's full-market (SIP) 1-minute bars from 2016, fetched inside Actions and never
committed. 2016-2020 had never been used by any earlier round. The fast code matches the older lab on QQQ.

| at 1x: Sharpe, return a year, max DD | 2016-20 (unseen) | 2021-23 | 2024-26 |
|---|---|---|---|
| QQQ momentum, live rules | 1.01, 7.0%, 5.1% | 1.60, 13.2%, 4.3% | 1.35, 10.6%, 6.6% |
| SMH breakout, live rules | 0.27, 3.0%, 19.2% | 0.81, 12.7%, 19.5% | 0.47, 7.9%, 19.0% |
| account: QQQ 1x + SMH 0.5x | 0.84, 8.5%, 12.4% | 1.51, 19.5%, 8.1% | 1.12, 14.5%, 9.0% |
| account: QQQ 1x + SMH 0.5x sized to daily swing | 0.98, 8.6%, 6.4% | 1.71, 17.3%, 5.5% | 1.37, 13.2%, 7.2% |

- **QQQ momentum holds up.** Positive every year 2016-2026, though 2018 is 59% of the 2016-20 profit.
- **Round 4 overstated SMH.** IEX was missing many SMH days, and round 4 assumed stops fill exactly at the stop price.
- **SMH has almost no room for slippage.** 0.05% lost on each entry and stop fill turns every period negative.
  Watch live fills against the logged check price before ever raising its size.
- **QQQ ideas that did not beat the live rules:** shifted check times, splitting into tranches, SPY confirmation,
  VWAP-only exits, scaling in, cutting off afternoon entries. Shifting checks 15 min was worse in all three periods,
  so some of the :00/:30 result may be luck.
- **SMH ideas:** gap, volume, candle-body and QQQ-agreement filters, ATR stops, VWAP exit: none convincing.
- **Breakout on the 3 busiest of 16 big stocks** looked best at first (Sharpe 1.10 / 1.40 / 0.82), then failed the
  stress test: 0.02% slippage or a 5-minute-late entry removes the edge. Rejected.
- **Sizing SMH to its daily swing** (0.5x times 1% / 14-day swing, never above 0.5x) helped the account in all three
  periods (t = 2.1). That is the best of about 40 tests, so treat it as risk reduction, not proof of extra return.
- Dec 30 replay: with on-time checks QQQ shorts at 14:00 near $668 and loses about $100, against the live -$251.
