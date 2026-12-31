#!/usr/bin/env bash
# Commit the bot's result files and push them. Usage: save_results.sh <mode>
set -u
git config user.name  "trading-bot"
git config user.email "trading-bot@users.noreply.github.com"
for f in live_log.csv daily_results.csv trades.csv backtest_results.txt backtest_trades.csv \
         data/bars_1min.csv.gz data/bars_long.csv.gz data/bars_research.csv.gz \
         weekly_review.md research/history_results.txt auto_profile.json auto_momentum.json; do
  [ -f "$f" ] && git add "$f"
done
if git diff --cached --quiet; then echo "nothing to save"; exit 0; fi
git commit -q -m "bot: $1 $(date +%F)"
# Two jobs can save at once: the loser of the race pulls and tries again.
for i in 1 2 3 4 5; do
  git pull --rebase -q && git push -q && exit 0
  git rebase --abort 2>/dev/null
  sleep $((i * 3))
done
echo "could not push the results"
exit 1
