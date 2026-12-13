#!/bin/bash
# Collect pins from RSS every 45 s for HOURS hours (default 8) and push them to GitHub
# every 30 min. Used while moving old pins to the second board.
cd "$(dirname "$0")/.." || exit 1
end=$(( $(date +%s) + ${HOURS:-8} * 3600 )); last_push=0
push() {
  git add data/pins.json
  git diff --cached --quiet && return
  git commit -q -m "Collected pins" && git pull -q --rebase && git push -q && echo "$(date +%H:%M) pushed"
}
while [ "$(date +%s)" -lt "$end" ]; do
  out=$(python3 scripts/fetch_rss.py 2>&1 | tail -1)
  case "$out" in *"added 0 "*) ;; *) echo "$(date +%H:%M:%S) $out";; esac
  if [ $(( $(date +%s) - last_push )) -ge 1800 ]; then push; last_push=$(date +%s); fi
  sleep 45
done
push
