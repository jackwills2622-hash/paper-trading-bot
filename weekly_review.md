# Weekly review 2026-12-26 (momentum, QQQ)

Paper account: All paper trades: 3 trades, 3 wins, P&L $2,167.48. Last 7 days: 3 trades, P&L $2,167.48.

## Paper vs backtest
No paper trading days to compare with the backtest yet.

## Settings check (data 2020-10-22 to 2026-12-24, fills 2-12 min late averaged)
Current settings {"LOOKBACK_DAYS": 14, "BAND_MULT": 1.0, "FIRST_CHECK": "10:00"}:
- 2020-10-22 to 2023-05-22: Sharpe 1.23, 9.9%/yr, 3126 trades, PF 1.27, max DD $5,960
- 2023-05-22 to 2025-12-25: Sharpe 1.07, 8.5%/yr, 2898 trades, PF 1.3, max DD $5,467
- last 52 weeks: Sharpe 2.62, 18.8%/yr, 1116 trades, PF 1.75, max DD $3,264
Worst backtest drawdown at these settings: $5,960.

DECISION: KEEP current settings (no setting beat the current Sharpe by 0.3 in all three periods).

Closest of 17 alternatives (Sharpe in each period vs current 1.23/1.07/2.62):
- LOOKBACK_DAYS=20,BAND_MULT=1.0,FIRST_CHECK=10:00: 1.2/0.96/2.53
- LOOKBACK_DAYS=14,BAND_MULT=1.0,FIRST_CHECK=10:30: 1.56/1.11/2.3
- LOOKBACK_DAYS=20,BAND_MULT=1.0,FIRST_CHECK=10:30: 1.56/1.01/2.27
