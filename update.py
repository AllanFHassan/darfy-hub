#!/usr/bin/env python3
"""Collects posters, IMDb ratings, dates and news, then writes site/data.json.
Runs on GitHub every hour. Needs only Python. Each source may fail without stopping the rest."""
import csv, datetime as dt, email.utils, gzip, html, io, json, os, re, sys, time, unicodedata
import urllib.parse, urllib.request, xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).parent
DATA, OUT = ROOT / 'data', ROOT / 'site' / 'data.json'
FEEDS = [  # name, kind (None = work it out from the story), address
    ('VGC', 'game', 'https://www.videogameschronicle.com/feed/'),
    ('Gematsu', 'game', 'https://www.gematsu.com/feed'),
    ('Push Square', 'game', 'https://www.pushsquare.com/feeds/latest'),
    ('Nintendo Life', 'game', 'https://www.nintendolife.com/feeds/latest'),
    ('GamesRadar', None, 'https://www.gamesradar.com/rss/'),
    ('SlashFilm', 'movie', 'https://www.slashfilm.com/feed/'),
    ('Collider', 'movie', 'https://collider.com/feed/')]
SKIP = re.compile(r'(^how to |^where to |^how long |^how many |, ranked\b|\branked from\b|patch notes|streaming must-|weekend binge|songs of all time)|\b(deals?|discount|sale|% off|save \$|walkthrough|codes|wordle|crossword|quiz|guide:|buying guide|where to buy|pre-?order guide|hints)\b', re.I)
UA = {'User-Agent': 'personal-movie-game-page/1.0 (non-commercial)'}
NOW = dt.datetime.now(dt.timezone.utc)
TODAY = NOW.date().isoformat()
log = lambda *a: print(*a, file=sys.stderr)


def get(url, data=None, headers=None, tries=3):
    for n in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers={**UA, **(headers or {})})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or n == tries - 1: raise
        except OSError:
            if n == tries - 1: raise
        time.sleep(2 * (n + 1))


def load(name, default):
    p = DATA / name
    return json.loads(p.read_text('utf8')) if p.exists() else default


def norm(s):
    s = unicodedata.normalize('NFKD', (s or '').replace('×', 'x')).encode('ascii', 'ignore').decode().lower().replace('&', ' and ')
    s = re.sub(r'\((remake)\)', '', s)
    roman = {'ii': '2', 'iii': '3', 'iv': '4', 'v': '5', 'vi': '6', 'vii': '7', 'viii': '8', 'ix': '9', 'x': '10', 'xi': '11', 'xii': '12'}
    return ' '.join(roman.get(w, w) for w in re.sub(r'[^a-z0-9]+', ' ', s).split())


def due(c, soon):
    age = (NOW - dt.datetime.fromisoformat(c['at'])).total_seconds() / 3600 if c.get('at') else 1e9
    return age > (12 if soon else 24 if not c.get('img') else 24 * 7)


# ---------- movies: TMDB ----------
def tmdb(path, key, **q):
    head = {'Accept': 'application/json'}
    if len(key) > 50: head['Authorization'] = 'Bearer ' + key
    else: q['api_key'] = key
    return json.loads(get('https://api.themoviedb.org/3' + path + '?' + urllib.parse.urlencode(q), headers=head))


def cinema_date(m):
    by = {r['iso_3166_1']: r['release_dates'] for r in m.get('release_dates', {}).get('results', [])}
    for land, label in (('DK', 'Danish cinemas'), ('US', 'US date')):
        for types in ((3,), (2,)):
            days = sorted(x['release_date'][:10] for x in by.get(land, []) if x['type'] in types and x.get('release_date'))
            if days: return days[0], label
    return (m['release_date'], 'First release date') if m.get('release_date') else (None, None)


def trailer(c, m):
    v = [v for v in m.get('videos', {}).get('results', []) if v['site'] == 'YouTube' and v['type'] == 'Trailer']
    v.sort(key=lambda v: not v.get('official'))
    if v and re.fullmatch(r'[\w-]+', v[0]['key']): c['trailer'] = 'https://www.youtube.com/watch?v=' + v[0]['key']


def show(c, key):  # Letterboxd also lists a few TV series
    m = tmdb(f"/tv/{c['tv']}", key, append_to_response='external_ids,videos')
    if m.get('poster_path'): c['img'] = 'https://image.tmdb.org/t/p/w342' + m['poster_path']
    c.update(tt=m.get('external_ids', {}).get('imdb_id') or c.get('tt'), ov=(m.get('overview') or '')[:420], genres=[g['name'] for g in m.get('genres', [])][:3])
    trailer(c, m)


def movie(x, c, key):
    if c.get('tv'): return show(c, key)
    if not c.get('tmdb'):
        me, year = norm(x['t']), int(x['y'] or 0)

        def best(hits):
            ok = []
            for h in hits:
                names = [norm(h.get(k)) for k in ('title', 'original_title', 'name', 'original_name')]
                y = int((h.get('release_date') or h.get('first_air_date') or '0')[:4] or 0)
                exact = me in names
                if not exact and not any(len(me) > 5 and n.startswith(me + ' ') for n in names): continue
                if year and abs(y - year) > (2 if exact else 1): continue
                ok.append((not h.get('poster_path'), not exact, abs(y - year) if year else 0, -h.get('popularity', 0), h['id']))
            return min(ok)[4] if ok else None
        found = best(tmdb('/search/movie', key, query=x['t'], primary_release_year=x['y'])['results']) if x.get('y') else None
        found = found or best(tmdb('/search/movie', key, query=x['t'])['results'])
        if not found and c.get('tt'):
            hit = tmdb(f"/find/{c['tt']}", key, external_source='imdb_id').get('movie_results', [])
            found = hit[0]['id'] if hit else None
        if not found:
            c['tv'] = best(tmdb('/search/tv', key, query=x['t'])['results'])
            if c['tv']: return show(c, key)
            return
        c['tmdb'] = found
    m = tmdb(f"/movie/{c['tmdb']}", key, append_to_response='release_dates,videos,credits')
    c['date'], c['datekind'] = cinema_date(m)
    if m.get('poster_path'): c['img'] = 'https://image.tmdb.org/t/p/w342' + m['poster_path']
    c.update(tt=m.get('imdb_id') or c.get('tt'), ov=(m.get('overview') or '')[:420], mins=m.get('runtime') or 0,
             genres=[g['name'] for g in m.get('genres', [])][:3])
    c['col'] = (m.get('belongs_to_collection') or {}).get('id')
    c['dirs'] = [[p['id'], p['name']] for p in m.get('credits', {}).get('crew', []) if p.get('job') == 'Director'][:2]
    trailer(c, m)


# ---------- movies: IMDb's own daily files, free for personal use ----------
def tsv(name):
    raw = get(f'https://datasets.imdbws.com/{name}.tsv.gz', tries=2)
    return csv.reader(io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(raw)), 'utf8', newline=''), delimiter='\t', quoting=csv.QUOTE_NONE)


def imdb(films, cache):
    todo = [x for x in films if not cache[x['id']].get('tt')]
    if todo and cache.get('_basics', '') < (NOW - dt.timedelta(days=7)).date().isoformat():
        want = {}
        for x in todo: want.setdefault(norm(x['t']), []).append(x)
        for r in tsv('title.basics'):
            if len(r) < 6 or r[1] not in ('movie', 'tvMovie', 'tvMiniSeries', 'tvSeries', 'video'): continue
            for x in want.get(norm(r[2]), []) if r[5].isdigit() else []:
                if x.get('y') and abs(int(r[5]) - int(x['y'])) <= 1:
                    cache[x['id']].setdefault('_tt', []).append([r[0], abs(int(r[5]) - int(x['y'])), r[1] != 'movie'])
        cache['_basics'] = TODAY
    need = {}
    for x in films:
        c = cache[x['id']]
        for t in [c['tt']] if c.get('tt') else [t[0] for t in c.get('_tt', [])]: need.setdefault(t, []).append(c)
    if not need or (cache.get('_ratings') == TODAY and not todo and all('rated' in cache[x['id']] for x in films if cache[x['id']].get('tt'))): return
    score = {r[0]: (float(r[1]), int(r[2])) for r in tsv('title.ratings') if r[0] in need}
    for x in films:
        c = cache[x['id']]
        if not c.get('tt') and c.get('_tt'):  # same name twice: closest year, then a film, then most votes
            c['tt'] = min(c['_tt'], key=lambda t: (t[2], t[1], -score.get(t[0], (0, 0))[1]))[0]
        c.pop('_tt', None)
        if c.get('tt'):
            c['rated'] = 1
            if c['tt'] in score: c['imdb'], c['votes'] = score[c['tt']]
    cache['_ratings'] = TODAY


# ---------- games: IGDB, the database behind Backloggd ----------
class IGDB:
    def __init__(s, cid, secret):
        body = urllib.parse.urlencode({'client_id': cid, 'client_secret': secret, 'grant_type': 'client_credentials'}).encode()
        s.h = {'Client-ID': cid, 'Authorization': 'Bearer ' + json.loads(get('https://id.twitch.tv/oauth2/token', body))['access_token']}

    def games(s, q):
        time.sleep(.27)
        return json.loads(get('https://api.igdb.com/v4/games', q.encode(), s.h))


def game(x, c, db):
    F = 'fields name,url,summary,first_release_date,aggregated_rating,aggregated_rating_count,total_rating_count,cover.image_id,genres.name,collections.name,involved_companies.developer,involved_companies.company.name,videos.video_id,release_dates.*,release_dates.platform.abbreviation;'
    if c.get('igdb'): hits = db.games(f"{F} where id = {int(c['igdb'])};")
    else:
        name = re.sub(r' \(remake\)$', '', x['t']).replace('"', '').replace('\\', '')
        name = re.sub(r': Nintendo Switch 2 Edition$', '', name)
        hits = [h for h in db.games(f'search "{name}"; {F} limit 25;') if norm(h['name']) == norm(name)]
        hits = hits or [h for h in db.games(f'{F} where name ~ "{name}"; limit 10;') if norm(h['name']) == norm(name)]
        if 'remake' in x['t'].lower() or x['st'] == 'Wishlist': hits.sort(key=lambda h: -(h.get('first_release_date') or 9e9))
        else: hits.sort(key=lambda h: -(h.get('total_rating_count') or 0))
    if not hits: return
    g = hits[0]
    c['igdb'] = g['id']
    if g.get('cover', {}).get('image_id'): c['img'] = f"https://images.igdb.com/igdb/image/upload/t_cover_big/{g['cover']['image_id']}.jpg"
    c.update(url=g.get('url'), ov=(g.get('summary') or '')[:420], genres=[y['name'] for y in g.get('genres', [])][:3])
    if g.get('aggregated_rating') and g.get('aggregated_rating_count', 0) >= 4: c['critics'] = round(g['aggregated_rating'])
    c['devs'] = [[i['company']['id'], i['company']['name']] for i in g.get('involved_companies', []) if i.get('developer') and isinstance(i.get('company'), dict)][:2]
    c['cols'] = [[k['id'], k['name']] for k in g.get('collections', []) if isinstance(k, dict)][:4]
    if g.get('videos'): c['trailer'] = 'https://www.youtube.com/watch?v=' + g['videos'][0]['video_id']
    exact = [r for r in g.get('release_dates', []) if r.get('date') and r.get('date_format', r.get('category')) == 0]
    c['date'] = c['datekind'] = None
    if exact:
        days = [r['date'] for r in exact]
        first = max(sorted(set(days)), key=days.count)  # the day most platforms and regions share, not early access
        c['date'] = dt.datetime.fromtimestamp(first, dt.timezone.utc).date().isoformat()
        c['datekind'] = ', '.join(dict.fromkeys(r['platform']['abbreviation'] for r in exact if r['date'] == first and isinstance(r.get('platform'), dict) and r['platform'].get('abbreviation'))) or 'Game'


# ---------- what to play or watch next: sequels, and new work by people you like ----------
DONE = ('Finished', 'Watched', 'Played')


def seen(x): return x['st'] in DONE or x.get('sn') or x.get('r', 0) > 0


def next_films(films, cache, key):
    by = {cache[x['id']]['tmdb']: x for x in films if cache[x['id']].get('tmdb')}
    cols, dirs, out = {}, {}, {}
    for x in films:
        c = cache[x['id']]
        if seen(x) and c.get('col'): cols.setdefault(c['col'], []).append(x)
        if x.get('r', 0) >= 4 or x['st'] == 'Want to watch' and x.get('r'):
            for i, n in c.get('dirs', []): dirs.setdefault((i, n), []).append(x)
    for cid, have in list(cols.items())[:150]:
        parts = sorted((p for p in tmdb(f'/collection/{cid}', key).get('parts', [])), key=lambda p: p.get('release_date') or '9999')
        for up in parts:
            if (up.get('release_date') or '') < TODAY: continue
            steps = [dict(t=p['title'], y=p['release_date'][:4], note='On your watchlist' if p['id'] in by else "You haven't logged it")
                     for p in parts if p.get('release_date') and p['release_date'] < TODAY and not (p['id'] in by and seen(by[p['id']]))]
            out[up['id']] = entry('movie', up, 'Series', f"You've seen {have[0]['t']}" + (f" and {len(have) - 1} more in the series." if len(have) > 1 else '.'), steps[:6])
    for (pid, name), have in sorted(dirs.items(), key=lambda d: -max(x['r'] for x in d[1]))[:60]:
        jobs = {p['id']: p for p in tmdb(f'/person/{pid}/movie_credits', key).get('crew', []) if p.get('job') == 'Director'}
        for up in jobs.values():
            if (up.get('release_date') or '') < TODAY or up['id'] in out: continue
            best = max(have, key=lambda x: x['r'])
            steps = [dict(t=by[i]['t'], y=by[i]['y'], note='On your watchlist') for i in jobs if i in by and by[i]['st'] == 'Want to watch' and not seen(by[i]) and (cache[by[i]['id']].get('date') or '') < TODAY]
            out[up['id']] = entry('movie', up, 'Director', f"{name}'s next film. You gave {best['t']} {best['r']:g}★.", steps[:4])
    return list(out.values())


def entry(k, up, by, why, steps):
    d = up['release_date']
    return dict(k=k, t=up['title'], d=d, when='First release date', by=by, why=why, steps=steps, url=f"https://www.themoviedb.org/movie/{up['id']}",
                **({'img': 'https://image.tmdb.org/t/p/w342' + up['poster_path']} if up.get('poster_path') else {}))


def next_games(games, cache, db):
    devs, cols, out = {}, {}, {}
    for x in games:
        c = cache[x['id']]
        if x.get('r', 0) >= 4.5:
            for i, n in c.get('devs', []): devs.setdefault(i, (n, []))[1].append(x)
        if x.get('r', 0) >= 4 or x['st'] == 'Playing':
            for i, n in c.get('cols', []): cols.setdefault(i, (n, []))[1].append(x)
    now = int(NOW.timestamp())
    F = 'fields name,url,first_release_date,cover.image_id,collections,involved_companies.developer,involved_companies.company;'
    for kind, group, where in (('Series', cols, 'collections = ({})'), ('Studio', devs, 'involved_companies.company = ({})')):
        ids = list(group)
        for n in range(0, len(ids), 40):
            q = where.format(','.join(map(str, ids[n:n + 40])))
            for g in db.games(f'{F} where {q} & first_release_date > {now} & version_parent = null; sort first_release_date asc; limit 100;'):
                if g['id'] in out or re.search(r'\b(kit|bundle|pack|soundtrack|edition|pass)\b', g['name'], re.I): continue
                hit = g.get('collections', []) if kind == 'Series' else [i['company'] for i in g.get('involved_companies', []) if i.get('developer')]
                hit = [h['id'] if isinstance(h, dict) else h for h in hit]
                me = next((i for i in hit if i in group), None)
                if me is None: continue
                name, have = group[me]
                best = max(have, key=lambda x: x.get('r', 0))
                field = 'cols' if kind == 'Series' else 'devs'
                steps = [dict(t=x['t'], y='', note='In your backlog' if x['st'] == 'Backlog' else 'On your wishlist') for x in games
                         if x['st'] in ('Backlog', 'Wishlist') and any(i == me for i, _ in cache[x['id']].get(field, [])) and (cache[x['id']].get('date') or '9') < TODAY]
                if kind == 'Studio' and name in ('Capcom', 'Nintendo', 'Square Enix', 'Ubisoft', 'Sega', 'Bandai Namco Entertainment', 'Electronic Arts', 'Konami'): steps = []  # too big for "same studio" to mean much
                d = dt.datetime.fromtimestamp(g['first_release_date'], dt.timezone.utc).date().isoformat()
                late = d[5:] in ('12-31', '03-31', '06-30', '09-30')  # IGDB's way of saying "sometime by then"
                rate = f"You gave {best['t']} {best['r']:g}★." if best.get('r') else f"You're playing {best['t']}."
                out[g['id']] = dict(k='game', t=g['name'], d='' if late else d, when=d[:4] if late else 'Release date', by=kind, steps=steps[:4], url=g.get('url') or 'https://www.igdb.com/',
                                    why=(f"{name}'s next game. " if kind == 'Studio' else 'Next in a series you like. ') + rate,
                                    **({'img': f"https://images.igdb.com/igdb/image/upload/t_cover_big/{g['cover']['image_id']}.jpg"} if isinstance(g.get('cover'), dict) and g['cover'].get('image_id') else {}))
    return list(out.values())


# ---------- news ----------
def text(s): return ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', html.unescape(s or ''))).split())


def matcher(lib, taste):
    full = {norm(t) for t in taste['needs_full_title']}
    rules = []
    for x in lib:
        names = {x['t'], re.sub(r' \(remake\)$', '', x['t'])}
        why = {'Wishlist': 'On your wishlist', 'Want to watch': 'On your watchlist', 'Backlog': 'In your backlog', 'Playing': "You're playing it"}.get(x['st']) or (f"You gave it {x['r']:g}★" if x.get('r', 0) >= 4 else None)
        if why:
            for n in names:
                if norm(n) not in full and len(norm(n)) > 3: rules.append((n, why, x['k'], 5 if x['st'] in ('Wishlist', 'Want to watch', 'Playing') else 4))
    rules += [(k, w, None, 3) for k, w in taste['keywords'].items()]
    rules = [(re.compile(r'(?<!\w)' + re.escape(n).replace(r'\ ', r'\s+') + r'(?!\w)'), w, k, p) for n, w, k, p in rules]

    def match(title, kind):
        flat = title.replace('’', "'").replace('‘', "'")
        best = max(((p, len(m.group()), w, k) for r, w, k, p in rules if (m := r.search(flat)) and (k in (None, kind) or kind is None or p == 5)), default=None)
        return (best[0], best[2], best[3]) if best else (0, '', None)
    return match


def picture(it, desc):
    for tag in ('{http://search.yahoo.com/mrss/}content', '{http://search.yahoo.com/mrss/}thumbnail', 'enclosure'):
        for e in it.iter(tag):
            u = e.get('url', '')
            if u.startswith('https://') and not e.get('type', 'image').startswith(('video', 'audio')): return u
    m = re.search(r'<img[^>]+src=["\'](https://[^"\']+)', html.unescape(desc or ''))
    return m[1] if m else None


def feeds(match):
    items = []
    for src, kind, url in FEEDS:
        try: root = ET.fromstring(get(url))
        except Exception as e: log('news feed failed:', src, e); continue
        for it in list(root.iter('item'))[:60]:
            t, link, desc = text(it.findtext('title')), (it.findtext('link') or '').strip(), it.findtext('description')
            try:
                when = email.utils.parsedate_to_datetime(it.findtext('pubDate'))
                when = (when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)).astimezone(dt.timezone.utc)
            except (TypeError, ValueError): continue
            if not t or not link.startswith('https://') or SKIP.search(t) or when > NOW + dt.timedelta(hours=2): continue
            score, why, k2 = match(t, kind)
            cats = ' '.join(e.text or '' for e in it.iter('category')).lower() + ' ' + link.lower()
            k = kind or k2 or ('movie' if re.search(r'movie|film|marvel-movies|dc-movies|entertainment', cats) else 'game')
            if kind and k2 and k2 != kind: k = 'both'
            items.append(dict(d=when.date().isoformat(), at=when.isoformat(), k=k, t=t, s='', why=why, score=score, url=link, src=src, img=picture(it, desc)))
    return items


def merge_news(old, new, curated):
    seen, words, out = set(), [], []
    old = [n for n in old if not SKIP.search(n['t'])]
    for n in sorted(new + old, key=lambda n: n.get('at', n['d']), reverse=True):
        if n['url'] in seen or n['d'] < (NOW - dt.timedelta(days=14)).date().isoformat(): continue
        w = {a for a in norm(n['t']).split() if len(a) > 3}
        if any(len(w & v) >= .6 * min(len(w), len(v)) for v in words if len(w) > 2 and len(v) > 2): continue  # same story elsewhere
        seen.add(n['url']); words.append(w); out.append(n)
    keep = [n for n in out if n.get('score')][:60] + [n for n in out if not n.get('score')][:60]
    keep += [dict(c, score=4 if c.get('why') else 0) for c in curated if c['url'] not in seen and c['d'] >= (NOW - dt.timedelta(days=14)).date().isoformat()]
    return sorted(keep, key=lambda n: n.get('at', n['d']), reverse=True)


# ---------- putting it together ----------
def main():
    lib, cur, taste = load('library.json', []), load('curated.json', {}), load('taste.json', {'keywords': {}, 'needs_full_title': []})
    cache, old = load('cache.json', {}), load('news.json', [])
    for x in lib: cache.setdefault(x['id'], {})
    films, games = [x for x in lib if x['k'] == 'movie'], [x for x in lib if x['k'] == 'game']
    status = {}

    def run(rows, fn, *a):
        bad = 0
        rows = sorted(rows, key=lambda x: x['st'] in DONE and not x.get('r'))
        for x in rows:
            c = cache[x['id']]
            soon = not c.get('date') and x['st'] in ('Wishlist', 'Want to watch') or (c.get('date') or '') >= TODAY
            if not due(c, soon): continue
            try: fn(x, c, *a); c['at'] = NOW.isoformat()
            except Exception as e:
                bad += 1; log('skipped', x['t'], type(e).__name__)
                if bad > 8: raise RuntimeError('too many failures')

    key, cid, sec = (os.environ.get(k, '').strip() for k in ('TMDB_KEY', 'TWITCH_CLIENT_ID', 'TWITCH_CLIENT_SECRET'))
    jobs = [('posters', key, lambda: run(films, movie, key)), ('games', cid and sec, lambda: run(games, game, IGDB(cid, sec))), ('imdb', True, lambda: imdb(films, cache))]
    if cache.get('_next') != TODAY:  # once a day is plenty
        def fresh(name, fn): cache[name] = fn()
        jobs += [('next films', key, lambda: fresh('_nextf', lambda: next_films(films, cache, key))), ('next games', cid and sec, lambda: fresh('_nextg', lambda: next_games(games, cache, IGDB(cid, sec))))]
    for name, on, job in jobs:
        if not on: status[name] = 'no key yet'; continue
        try: job(); status[name] = 'ok'
        except Exception as e: status[name] = 'failed'; log(name, 'failed:', type(e).__name__)  # no details: a URL could hold a key

    if status.get('next films') == 'ok' or status.get('next games') == 'ok': cache['_next'] = TODAY
    extra = ('img', 'imdb', 'votes', 'critics', 'ov', 'trailer', 'date', 'datekind', 'genres', 'mins', 'url', 'tt')
    for x in lib: x.update({k: cache[x['id']][k] for k in extra if cache[x['id']].get(k)})
    idx = {(x['k'], norm(x['t'])): x for x in reversed(lib)}

    def find(k, t):
        n = norm(t)
        return idx.get((k, n)) or next((x for (kk, m), x in idx.items() if kk == k and len(n) > 8 and (m.endswith(' ' + n) or n.endswith(' ' + m))), None)
    for part in ('picks', 'releases', 'scores'):
        for r in cur.get(part, []):
            x = find(r['k'], r['t'])
            if x: r.update({k: x[k] for k in ('img', 'imdb') if x.get(k)}, id=x['id'])

    rel = {}
    for r in cur.get('releases', []): rel[r.get('id') or r['t']] = r
    for x in lib:
        if x.get('date') and x['st'] in ('Wishlist', 'Want to watch'):
            was = rel.get(x['id'])
            if x['date'] >= TODAY:
                if was and was.get('d') and abs((dt.date.fromisoformat(was['d']) - dt.date.fromisoformat(x['date'])).days) <= 7: continue  # small gaps are early access or time zones
                # a hand-checked Danish date beats a US one from the database
                if was and was['p'] == 'Danish cinemas' and x['datekind'] != 'Danish cinemas': continue
                rel[x['id']] = dict(d=x['date'], k=x['k'], t=x['t'], p=x['datekind'], mine=0, id=x['id'], img=x.get('img'),
                                    url=f"https://www.themoviedb.org/movie/{cache[x['id']]['tmdb']}" if x['k'] == 'movie' else x.get('url') or 'https://www.igdb.com/')
    picks = cur.get('picks', [])
    if (cur.get('updated') or '') < (NOW - dt.timedelta(days=10)).date().isoformat():  # nobody has hand-picked lately
        films_ = sorted((x for x in films if x['st'] == 'Want to watch' and x.get('votes', 0) > 20000), key=lambda x: -x['imdb'])
        day = NOW.timetuple().tm_yday
        films_ = [films_[(day * 6 + i) % len(films_)] for i in range(min(6, len(films_)))]
        soon = sorted((r for r in rel.values() if r['k'] == 'game' and r['d'] >= TODAY), key=lambda r: r['d'])[:6]
        auto = [dict(t=x['t'], k='movie', why='On your watchlist', note=x.get('ov', '')[:160], score=None, url=f"https://www.imdb.com/title/{x['tt']}/", img=x.get('img'), imdb=x['imdb'], id=x['id']) for x in films_]
        auto += [dict(t=r['t'], k='game', why='On your wishlist', note='Coming soon on ' + r['p'] + '.', score=None, url=r['url'], img=r.get('img'), id=r.get('id')) for r in soon]
        picks = auto or picks
    paths = [n for n in cur.get('next', []) if not n['d'] or n['d'] >= TODAY]
    names = lambda n: norm(re.sub(r'^untitled ', '', n['t'], flags=re.I))
    known = {(n['k'], names(n)): n for n in paths}
    for n in cache.get('_nextf', []) + cache.get('_nextg', []):
        same = known.get((n['k'], names(n)))
        if same:  # keep the hand-written reason, take the picture and any new game date
            if n.get('img'): same['img'] = n['img']
        elif not n['d'] or n['d'] >= TODAY: paths.append(n); known[(n['k'], names(n))] = n
    for n in paths:
        x = find(n['k'], n['t'])
        if x:
            if x.get('img'): n.setdefault('img', x['img'])
            near = n['d'] and x.get('date') and abs((dt.date.fromisoformat(n['d']) - dt.date.fromisoformat(x['date'])).days) <= 7
            if x.get('date') and x['date'] >= TODAY and not near and not (n['when'] == 'Danish cinemas' and x['datekind'] != 'Danish cinemas'): n['d'], n['when'] = x['date'], x['datekind']
        for st in n['steps']:
            y = next((x for x in lib if x['k'] == n['k'] and x['t'] == st['t'] and (not st.get('y') or x['y'] == st['y'])), None)
            if y: st.update({k: y[k] for k in ('img', 'imdb') if y.get(k)}, id=y['id'])
    paths.sort(key=lambda n: (n['d'] or '9999', n['t']))
    news = merge_news(old, feeds(matcher(lib, taste)), cur.get('news', []))
    out = dict(updated=TODAY, at=NOW.isoformat(), status=status, picks=picks, news=news, releases=sorted((r for r in rel.values() if r['d'] >= TODAY), key=lambda r: r['d']),
               later=cur.get('later', ''), scores=cur.get('scores', []), next=paths, list=lib)
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(',', ':')), 'utf8')
    (DATA / 'cache.json').write_text(json.dumps(cache, ensure_ascii=False, indent=0, sort_keys=True), 'utf8')
    (DATA / 'news.json').write_text(json.dumps([n for n in news if n.get('src')], ensure_ascii=False, indent=0), 'utf8')
    log('done', status, len(news), 'stories', sum('img' in x for x in lib), 'pictures', sum('imdb' in x for x in lib), 'IMDb ratings')


if __name__ == '__main__': main()
