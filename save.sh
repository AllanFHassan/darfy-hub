#!/bin/bash
# Saves what update.py made on top of the newest version, so a log saved meanwhile can never clash with it.
set -e
made="data/cache.json data/news.json site/data.json site/deals.json site/more.json site/search.json"
keep=$(mktemp -d)
for f in $made; do if [ -f "$f" ]; then mkdir -p "$keep/$(dirname "$f")"; cp "$f" "$keep/$f"; fi; done
for try in 1 2 3 4 5; do
  git fetch -q origin main
  git reset -q --hard origin/main
  cp -r "$keep"/. .
  git add $(cd "$keep" && find . -type f)
  git diff --cached --quiet && exit 0
  git commit -q -m "Hourly update"
  git push -q origin HEAD:main && exit 0
  sleep $((try * 2))
done
exit 1
