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
