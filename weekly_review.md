# Weekly review 2027-01-02 (momentum, QQQ)

Paper account: All paper trades: 9 trades, 7 wins, P&L $3,853.00. Last 7 days: 6 trades, P&L $1,685.52.

## Paper vs backtest
2 paper days: paper P&L $-40 vs backtest $-39 on the same days (fills 3 min after each check); same win/loss on 2 of 2 days.
Recent days (paper vs backtest):
- 2026-12-30: $-251 vs $-120
- 2026-12-31: $211 vs $81

## Settings check (data 2020-10-22 to 2026-12-31, fills 2-12 min late averaged)
Current settings {"LOOKBACK_DAYS": 14, "BAND_MULT": 1.0, "FIRST_CHECK": "10:00"}:
- 2020-10-22 to 2023-05-24: Sharpe 1.23, 9.9%/yr, 3138 trades, PF 1.27, max DD $5,960
- 2023-05-24 to 2026-01-01: Sharpe 1.07, 8.5%/yr, 2886 trades, PF 1.3, max DD $5,467
- last 52 weeks: Sharpe 2.61, 18.7%/yr, 1128 trades, PF 1.74, max DD $3,264
Worst backtest drawdown at these settings: $5,960.

DECISION: KEEP current settings (no setting beat the current Sharpe by 0.3 in all three periods).

Closest of 17 alternatives (Sharpe in each period vs current 1.23/1.07/2.61):
- LOOKBACK_DAYS=20,BAND_MULT=1.0,FIRST_CHECK=10:00: 1.19/0.97/2.54
- LOOKBACK_DAYS=20,BAND_MULT=1.0,FIRST_CHECK=10:30: 1.55/1.02/2.29
- LOOKBACK_DAYS=14,BAND_MULT=1.0,FIRST_CHECK=10:30: 1.55/1.11/2.28
