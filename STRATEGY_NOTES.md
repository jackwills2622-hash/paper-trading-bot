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
