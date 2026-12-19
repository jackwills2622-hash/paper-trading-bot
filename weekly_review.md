# Weekly review 2026-12-19

Data 2025-11-17 to 2026-12-18. Training halves 2025-11-17 to 2026-10-23, held-out last 8 weeks from 2026-10-23.

Paper account: No paper trades yet.

Current settings (early_sweep): {"USE_LEVELS": ["PDH", "PDL", "ORH", "ORL"], "MIN_FVG_SIZE": 0.2, "REWARD_RISK": 3.0, "ENTRY_EDGE": "near", "SWEEP_WINDOW_END": "10:15", "WITH_GAP_MIN_ATR": null}
- training half 1: 53 trades, 32% win, PF 1.45, $787, max DD $448
- training half 2: 53 trades, 43% win, PF 2.23, $1,821, max DD $495
- held-out: 20 trades, 45% win, PF 2.44, $782, max DD $246

Tested 293 candidates; 49 passed the rules.

DECISION: KEEP current settings (nothing beat them by enough on both training halves and the held-out weeks).

Top 5 candidates:
- grid:SWEEP_WINDOW_END=10:10,MIN_FVG_SIZE=0.2,REWARD_RISK=2.5,WITH_GAP_MIN_ATR=None,ENTRY_EDGE=mid | score 1.77 | held-out 10 trades, 60% win, PF 3.75, $540, max DD $148
- grid:SWEEP_WINDOW_END=10:10,MIN_FVG_SIZE=0.2,REWARD_RISK=3.0,WITH_GAP_MIN_ATR=None,ENTRY_EDGE=mid | score 1.73 | held-out 10 trades, 60% win, PF 4.50, $687, max DD $148
- grid:SWEEP_WINDOW_END=10:20,MIN_FVG_SIZE=0.2,REWARD_RISK=3.0,WITH_GAP_MIN_ATR=3.0,ENTRY_EDGE=near | score 1.73 | held-out 15 trades, 60% win, PF 4.48, $1,028, max DD $148
- grid:SWEEP_WINDOW_END=10:20,MIN_FVG_SIZE=0.2,REWARD_RISK=3.0,WITH_GAP_MIN_ATR=2.0,ENTRY_EDGE=near | score 1.70 | held-out 17 trades, 59% win, PF 4.28, $1,128, max DD $148
- grid:SWEEP_WINDOW_END=10:10,MIN_FVG_SIZE=0.2,REWARD_RISK=3.0,WITH_GAP_MIN_ATR=None,ENTRY_EDGE=near | score 1.66 | held-out 11 trades, 55% win, PF 3.58, $636, max DD $148
