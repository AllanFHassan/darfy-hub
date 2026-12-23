# Darfy's movies and games

A personal page that updates itself every hour with posters, IMDb ratings, release dates and news.

- `site/` is the website.
- `update.py` collects everything. It runs from `.github/workflows/update.yml`.
- `data/library.json` holds your titles, `data/curated.json` the hand-picked parts, `data/taste.json` the words news is matched on.

Keys live in Settings > Secrets and variables > Actions, never in these files: `TMDB_KEY`, `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET`.
Without them the site still works, just without pictures.
