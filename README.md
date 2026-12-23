# Darfy's movies and games

A personal page that updates itself every hour with posters, IMDb ratings, release dates and news.

- `site/` is the website.
- `update.py` collects everything. It runs from `.github/workflows/update.yml`.
- `data/library.json` holds your titles, `data/curated.json` the hand-picked parts, `data/taste.json` the words news is matched on.

Keys live in Settings > Secrets and variables > Actions, never in these files: `TMDB_KEY`, `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET`.
Without them the site still works, just without pictures.

## Hand-picked parts (`data/curated.json`)

Everything else updates by itself. This file holds what needs judgement: `picks`, `next` (what to play or watch before a follow-up, and why), `scores` (Metacritic) and `later`. Pushing a change starts an update.
Do not edit `site/data.json`, `data/cache.json` or `data/news.json` by hand: the hourly run rewrites them.

## The log (`data/log.json`)

What you log on the site itself. The site writes it through GitHub with a token kept in your browser, and it wins over `library.json`.
