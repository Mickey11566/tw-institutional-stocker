#!/bin/bash
# 把這次更新的資料存回 GitHub（update.yml 用）
set -e
git config user.name "github-actions[bot]"
git config user.email "github-actions[bot]@users.noreply.github.com"
MODE=$(python what_to_save.py)  # 抓到的比已經存的舊會失敗，不會存
git add data docs/data
if [ "$MODE" = light ]; then
  git restore --staged --worktree -- docs/data/timeseries data/twse_flows.csv data/tpex_flows.csv data/twse_foreign.csv data/tpex_foreign.csv
fi

if ! git diff --cached --quiet; then
  git commit -m "chore: update data ($(date -u '+%Y-%m-%d'))"
  # 一般 commit + push（不再 --amend / --force，避免被分支保護擋下導致資料不更新）
  git pull --rebase --autostash origin main  # 合併不了就讓這次失敗，會寄信；不能當作成功
  git push origin HEAD:main
else
  echo "No changes to commit."
fi
