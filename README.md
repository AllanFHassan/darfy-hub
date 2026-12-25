# Queue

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

## Deals and spoilers

- `site/deals.json` is written by `update.py`: Steam's most popular discounts plus exact prices (US dollars) for wishlist and suggested games. No key needed.
- `data/curated.json` → `sales`: `{store, name, from, to, url, note}` for each big sale. Finished ones disappear by themselves.
- `data/curated.json` → `steam`: optional `{library id: Steam number}` for a game that isn't matched on its own.
- `data/curated.json` → `spoilers`: `{t, words}`. Extra words that make a headline risky until that title is logged as finished.
- Opening the site with a connected token and data over an hour old starts an update (`repository_dispatch`, type `refresh`).
- `site/more.json` holds descriptions for games on sale; the page loads it when one is opened.
- Metacritic scores for games come from Steam's store data, a few per update, and are kept in `data/cache.json` (`_mc`). Games without one show IGDB's critics' average, labelled "Critics".
- `site/playstation.json`: PlayStation Store prices, looked up by hand for one sale (`at` checked, `to` last day). Nothing updates it; after `to` the prices stop showing. `id` and `ref` tie a game to the library. `pc` is the Steam number of the PC version, 1 when it is sold elsewhere on PC and 0 when there is none; 0 puts it under Exclusive. `wide` and `logo` are the store's own artwork.
- `data/curated.json` → `events`: `{k, t, d, to, when, note, url, img, pics}`. `img` is the event's own wide artwork, loaded from where it is published. If it is missing or fails, `pics` (titles on the site whose covers belong to the event) or a drawn picture is shown. `d` is the day (or, for an unconfirmed one, the last likely day), `to` the last day, `when` the text shown for unconfirmed dates.
- Newly announced shows (Nintendo Direct, State of Play and so on) are found in the news feeds by `find_show` and added to the events until they are over. Hand-written events win.
