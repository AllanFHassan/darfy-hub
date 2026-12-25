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


slug = lambda s: re.sub(r'[^a-z0-9]+', '-', s.lower())[:50]
STATES = {'movie': ('Want to watch', 'Watched'), 'game': ('Wishlist', 'Backlog', 'Playing', 'Finished', 'Played', 'Dropped')}


def add_log(lib, log):
    """What was logged on the site itself wins over the copied lists. Returns the library and the titles turned down."""
    by, no = {x['id']: x for x in lib}, set()
    for i, v in (log.get('items') or {}).items():
        k, t = v.get('kind'), str(v.get('title') or '').strip()[:120]
        if k not in STATES or not t or not re.fullmatch(r'[\w-]{1,120}', i): continue
        if v.get('gone'): no.add((k, norm(t))); by.pop(i, None); continue
        x = by.setdefault(i, dict(id=i, t=t, y=str(v.get('year') or '')[:4], k=k, r=0, here=1))
        x['st'] = v['status'] if v.get('status') in STATES[k] else STATES[k][0]
        x['r'] = v['rating'] if v.get('rating') in [n / 2 for n in range(11)] else 0
        if re.fullmatch(r'\d{4}-\d\d-\d\d', str(v.get('on') or '')): x['on'] = v['on']
        if x['st'] in ('Watched', 'Finished', 'Played', 'Dropped'): x.pop('sn', None)
        if isinstance(v.get('ref'), int) and v['ref'] > 0: x['ref'] = v['ref']  # the exact title picked from the search
    return list(by.values()), no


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
    if not need or (cache.get('_ratings') == TODAY and all('rated' in cache[x['id']] and '_tt' not in cache[x['id']] for x in films if cache[x['id']].get('tt') or cache[x['id']].get('_tt'))): return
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

    def ask(s, what, q):
        time.sleep(.27)
        return json.loads(get('https://api.igdb.com/v4/' + what, q.encode(), s.h))

    def games(s, q): return s.ask('games', q)


GAME = 'fields name,url,summary,first_release_date,aggregated_rating,aggregated_rating_count,total_rating_count,cover.image_id,genres.name,collections.name,involved_companies.developer,involved_companies.company.name,videos.video_id,release_dates.*,release_dates.platform.abbreviation;'


def game(x, c, db):
    F = GAME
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


def playtime(games, cache, db):
    """Average hours to finish, as reported by players on IGDB."""
    want = {cache[x['id']]['igdb']: cache[x['id']] for x in games if cache[x['id']].get('igdb') and cache[x['id']].get('hrs_at', '') < (NOW - dt.timedelta(days=20)).date().isoformat()}
    ids = list(want)
    for n in range(0, len(ids), 200):
        part = ids[n:n + 200]
        for h in db.ask('game_time_to_beats', f"fields *; where game_id = ({','.join(map(str, part))}); limit 500;"):
            secs = h.get('normally') or h.get('hastily') or h.get('completely')
            if secs and secs < 400 * 3600 and h.get('game_id') in want:  # a few entries are jokes
                want[h['game_id']]['hrs'] = max(1, round(secs / 3600))
        for i in part: want[i]['hrs_at'] = TODAY


# ---------- new titles that fit what you rated highest ----------
BIG = ('Capcom', 'Nintendo', 'Square', 'Ubisoft', 'Sega', 'Bandai', 'Electronic Arts', 'Konami', 'Monolith Soft', 'Rockstar')  # make too many different things


def because(why): return [t for t, _ in sorted(why.items(), key=lambda w: -w[1])][:2]


def rec_films(films, cache, key, no):
    loved = [x for x in films if x['r'] >= 4 and cache[x['id']].get('tmdb')]
    have, names = {cache[x['id']].get('tmdb') for x in films}, {norm(x['t']) for x in films} | {t for k, t in no if k == 'movie'}
    pool = {}
    for x in loved:
        for n, h in enumerate(tmdb(f"/movie/{cache[x['id']]['tmdb']}/recommendations", key).get('results', [])):
            if h['id'] in have or norm(h.get('title')) in names or h.get('vote_count', 0) < 1500 or h.get('vote_average', 0) < 7.2 or (h.get('release_date') or '9') > TODAY: continue
            w = (x['r'] - 3) * (1 - n / 40)
            p = pool.setdefault(h['id'], [0, h, {}]); p[0] += w; p[2][x['t']] = w
    out, series, given = [], {}, {}
    for score, h, why in sorted(pool.values(), key=lambda p: (len(p[2]) < 2, -(p[0] + p[1]['vote_average'] / 3))):
        top = because(why)[0]
        if given.get(top, 0) >= 4: continue  # no single favorite takes over
        given[top] = given.get(top, 0) + 1
        x = dict(id=f"r-m-{h['id']}", t=h['title'], y=(h.get('release_date') or '')[:4], k='movie', st='', r=0, because=because(why))
        c = cache.setdefault(x['id'], {}); c['tmdb'] = h['id']
        if not c.get('at'): movie(x, c, key); c['at'] = NOW.isoformat()
        if c.get('col'):
            series[c['col']] = series.get(c['col'], 0) + 1
            if series[c['col']] > 1: continue  # only the first of a series
        out.append(x)
        if len(out) == 30: break
    return out


def in_cinemas(films, cache, key, no):
    """Films showing in Denmark now: the ones you want to see, then a few that fit your taste."""
    mine, like = {cache[x['id']].get('tmdb'): x for x in films if cache[x['id']].get('tmdb')}, liking(films, cache)
    names, first, got = {norm(x['t']): x for x in films}, (NOW - dt.timedelta(days=75)).date().isoformat(), {}
    for p in (1, 2, 3):
        r = tmdb('/movie/now_playing', key, region='DK', page=p)
        for h in r.get('results', []):
            if h.get('title') and first <= (h.get('release_date') or '') <= TODAY: got[h['id']] = h
        if p >= r.get('total_pages', 1): break
    want, rest = [], []
    for i, h in got.items():
        x, row = mine.get(i) or names.get(norm(h['title'])), dict(t=h['title'], y=h['release_date'][:4], k='movie', st='', r=0, out=h['release_date'], ref=i)
        if x:
            if not seen(x): want.append(dict(row, id=x['id'], t=x['t'], y=x['y']))
        elif ('movie', norm(h['title'])) not in no and h.get('vote_count', 0) >= 40 and h.get('vote_average', 0) >= 6.5: rest.append((h, row))
    have, recent = {r['id'] for r in want}, (NOW - dt.timedelta(days=42)).date().isoformat()
    for x in films:  # the Danish list has gaps, so a watchlist film that just came out counts too
        d = cache[x['id']].get('date') or ''
        if x['st'] == 'Want to watch' and not x.get('sn') and x['id'] not in have and recent <= d <= TODAY:
            want.append(dict(id=x['id'], t=x['t'], y=x['y'], k='movie', st='', r=0, out=d, ref=cache[x['id']].get('tmdb')))
    for h, row in sorted(rest, key=lambda q: -q[0].get('popularity', 0))[:14]:
        row['id'] = f"r-m-{h['id']}"; c = cache.setdefault(row['id'], {}); c['tmdb'] = h['id']
        if due(c, False): movie(row, c, key); c['at'] = NOW.isoformat()
        fit = tidy(c.get('genres', []), like)
        row['why'], row['_s'] = f'You often love {fit}' if fit else '', h['vote_average'] + 2 * max([like.get(g, 0) for g in c.get('genres', [])] or [0])
    rest = sorted((r for _, r in rest if r.get('why')), key=lambda r: -r.pop('_s'))
    for r in rest: r.pop('_s', None)
    return sorted(want, key=lambda r: r['out'], reverse=True) + rest[:6]


def rec_games(games, cache, db, no):
    loved = {cache[x['id']]['igdb']: x for x in games if x['r'] >= 4.5 and cache[x['id']].get('igdb')}
    if not loved: return []
    have, names = {cache[x['id']].get('igdb') for x in games}, {norm(x['t']) for x in games} | {t for k, t in no if k == 'game'}
    pool = {}
    def vote(i, x, w):
        if i in have: return
        p = pool.setdefault(i, [0, {}]); p[0] += w; p[1][x['t']] = max(w, p[1].get(x['t'], 0))
    for g in db.games(f"fields similar_games; where id = ({','.join(map(str, loved))}); limit 100;"):
        for n, i in enumerate(g.get('similar_games', [])): vote(i, loved[g['id']], (loved[g['id']]['r'] - 3.5) * (1 - n / 30))
    devs = {}
    for x in loved.values():
        for i, n in cache[x['id']].get('devs', []):
            if not any(b in n for b in BIG): devs.setdefault(i, x)
    base = f"first_release_date < {int(NOW.timestamp())} & version_parent = null & parent_game = null & total_rating_count > 60 & total_rating >= 78"
    for g in db.games(f"fields involved_companies.company,involved_companies.developer; where involved_companies.company = ({','.join(map(str, devs))}) & {base}; sort total_rating desc; limit 200;") if devs else []:
        for i in g.get('involved_companies', []):
            if i.get('developer') and i.get('company') in devs: vote(g['id'], devs[i['company']], 1.3)
    out, series, ids = [], {}, sorted(pool, key=lambda i: -pool[i][0])[:300]
    rows = {g['id']: g for g in db.games(f"fields name,total_rating,first_release_date,collections; where id = ({','.join(map(str, ids))}) & {base}; limit 500;")} if ids else {}
    given = {}
    for i in sorted(rows, key=lambda i: -(pool[i][0] + rows[i]['total_rating'] / 50)):
        g, n, top = rows[i], norm(rows[i]['name']), because(pool[i][1])[0]
        if given.get(top, 0) >= 5 or dt.datetime.fromtimestamp(g['first_release_date'], dt.timezone.utc).year < 2004: continue
        given[top] = given.get(top, 0) + 1
        if n in names or any(len(m) > 6 and n.startswith(m + ' ') and re.search(r'edition|remaster|definitive|complete|director', n) for m in names): continue
        cs = g.get('collections', [])
        if any(series.get(q, 0) > 0 for q in cs): continue
        for q in cs: series[q] = 1
        x = dict(id=f'r-g-{i}', t=g['name'], y=str(dt.datetime.fromtimestamp(g['first_release_date'], dt.timezone.utc).year), k='game', st='', r=0, because=because(pool[i][1]))
        c = cache.setdefault(x['id'], {}); c['igdb'] = i
        if not c.get('at'): game(x, c, db); c['at'] = NOW.isoformat()
        out.append(x)
        if len(out) == 30: break
    return out


# ---------- upcoming titles that fit your taste, sequel or not ----------
def liking(rows, cache):
    """How often you loved a genre when you tried it, 0 to 1."""
    tried, loved = {}, {}
    for x in rows:
        if not (x['st'] in DONE or x.get('sn') or x['r']): continue
        for g in cache[x['id']].get('genres', []):
            tried[g] = tried.get(g, 0) + 1
            if x['r'] >= 4: loved[g] = loved.get(g, 0) + 1
    raw = {g: loved.get(g, 0) / (tried[g] + 6) for g in tried}
    top = max(raw.values(), default=0) or 1
    return {g: v / top for g, v in raw.items()}


def tidy(genres, like):
    short = {'Role-playing (RPG)': 'role-playing', "Hack and slash/Beat 'em up": 'hack and slash', 'Science Fiction': 'sci-fi', 'Real Time Strategy (RTS)': 'strategy', 'Turn-based strategy (TBS)': 'turn-based strategy'}
    best = [g for g in sorted(genres, key=lambda g: -like.get(g, 0)) if like.get(g, 0) >= .4][:2]
    return ' and '.join(short.get(g, g.lower()) for g in best)


def newness(cache, kind, ids):
    """Remember when each upcoming title was first noticed, so fresh announcements stand out."""
    seen, first = cache.setdefault('_noticed', {}), f'_noticed_{kind}' not in cache
    for i in ids: seen.setdefault(f'{kind}{i}', '' if first else TODAY)
    cache[f'_noticed_{kind}'] = 1
    week = (NOW - dt.timedelta(days=10)).date().isoformat()
    return {i for i in ids if seen[f'{kind}{i}'] >= week}


def soon_films(films, cache, key, no, taken):
    like, have = liking(films, cache), {cache[x['id']].get('tmdb') for x in films}
    names = {norm(x['t']) for x in films} | {t for k, t in no if k == 'movie'} | {t for k, t in taken if k == 'movie'}
    gen = {g['id']: g['name'] for g in tmdb('/genre/movie/list', key)['genres']}
    makers = {}
    for x in films:
        if x['r'] >= 4:
            for i, _ in cache[x['id']].get('dirs', []):
                if x['r'] > makers.get(i, {'r': 0})['r']: makers[i] = x
    rows = {}
    for p in range(1, 16):
        for h in tmdb('/discover/movie', key, sort_by='popularity.desc', page=p, include_adult='false', **{'primary_release_date.gte': (NOW + dt.timedelta(days=1)).date().isoformat()}).get('results', []): rows[h['id']] = h
    new, stars = newness(cache, 'm', rows), {}
    for x in sorted((x for x in films if x['r'] >= 4 and cache[x['id']].get('tmdb')), key=lambda x: x['r']):  # the best-rated film wins
        c = cache[x['id']]
        if 'cast' not in c: c['cast'] = [[p['id'], p['name']] for p in tmdb(f"/movie/{c['tmdb']}/credits", key).get('cast', [])[:4]]
        for i, _ in c['cast']: stars[i] = x
    out, limit = [], (NOW + dt.timedelta(days=720)).date().isoformat()
    look = [h for h in sorted(rows.values(), key=lambda h: -h.get('popularity', 0)) if h['id'] not in have and norm(h['title']) not in names and h.get('poster_path') and h.get('overview')]
    for h in look[:110]:
        x = dict(id=f"r-m-{h['id']}", t=h['title'], y=h['release_date'][:4], k='movie', st='', r=0, ref=h['id'])
        c = cache.setdefault(x['id'], {}); c['tmdb'] = h['id']
        if due(c, True) or 'cast' not in c:
            movie(x, c, key); c['at'] = NOW.isoformat()
            c['cast'] = [[p['id'], p['name']] for p in tmdb(f"/movie/{h['id']}/credits", key).get('cast', [])[:6]]
        if not TODAY <= (c.get('date') or '0') <= limit or c.get('datekind') == 'First release date': continue  # needs a real cinema date
        by = next(((n, makers[i]) for i, n in c.get('dirs', []) if i in makers), None)
        who = [(n, stars[i]) for i, n in c['cast'] if i in stars]
        gs = c.get('genres', [])
        fit = sum(like.get(g, 0) for g in gs) / max(len(gs), 2)
        if by: why = f"{by[0]} made {by[1]['t']}, which you gave {by[1]['r']:g}★"
        elif who: why = f"With {who[0][0]} from {who[0][1]['t']}" + (f" and {who[1][0]}" if len(who) > 1 else '')
        elif fit >= .55 and ' and ' in tidy(gs, like) and h.get('popularity', 0) > 12: why = 'You often love ' + tidy(gs, like)
        else: continue
        out.append((3 * bool(by) + min(len(who), 2) * .8 + fit + min(h.get('popularity', 0), 60) / 60 + .3 * (h['id'] in new), dict(x, why=why, new=h['id'] in new)))
    return [x for _, x in sorted(out, key=lambda o: -o[0])[:18]]


def soon_games(games, cache, db, no, taken):
    like, loved = liking(games, cache), {cache[x['id']]['igdb']: x for x in games if x['r'] >= 4 and cache[x['id']].get('igdb')}
    have = {cache[x['id']].get('igdb') for x in games}
    names = {norm(x['t']) for x in games} | {t for k, t in no if k == 'game'} | {t for k, t in taken if k == 'game'}
    F, now, rows = 'fields name,hypes,genres.name,similar_games,first_release_date;', int(NOW.timestamp()), {}
    for w in (f'first_release_date > {now}', 'first_release_date = null'):
        for g in db.games(f'{F} where {w} & hypes > 8 & version_parent = null & parent_game = null; sort hypes desc; limit 400;'): rows[g['id']] = g
    new = newness(cache, 'g', rows)
    alike = lambda g: sorted((loved[i] for i in g.get('similar_games', []) if i in loved), key=lambda x: -x['r'])
    def score(g):
        gs = [y['name'] for y in g.get('genres', [])]
        return (sum(like.get(n, 0) for n in gs) / len(gs) if gs else 0) + min(len(alike(g)), 3) * .3 + min(g.get('hypes') or 0, 120) / 200 + (.35 if g.get('first_release_date') else 0) + (.25 if g['id'] in new else 0)
    out, waiting = [], 0
    for g in sorted(rows.values(), key=lambda g: -score(g)):
        if g['id'] in have or norm(g['name']) in names or re.search(r'\b(kit|bundle|pack|soundtrack|edition|pass|demo)\b', g['name'], re.I): continue
        a, t = alike(g), tidy([y['name'] for y in g.get('genres', [])], like)
        why = 'Similar to ' + ' and '.join(x['t'] for x in a[:2]) if a else f'You often love {t}' if t else ''
        if not why: continue
        x = dict(id=f"r-g-{g['id']}", t=g['name'], y='', k='game', st='', r=0, ref=g['id'])
        c = cache.setdefault(x['id'], {}); c['igdb'] = g['id']
        if due(c, True): game(x, c, db); c['at'] = NOW.isoformat()
        if not c.get('img') or (c.get('date') or '9') < TODAY: continue
        if not c.get('date'):
            if waiting >= 9: continue  # not too many without a date
            waiting += 1
        out.append(dict(x, why=why, new=g['id'] in new))
        if len(out) == 18: break
    return out


# ---------- the catalog behind "Log a game" and "Log a movie" ----------
def catalog_films(key):
    rows, year = {}, (NOW - dt.timedelta(days=400)).date().isoformat()
    for pages, q in ((200, {'sort_by': 'vote_count.desc'}), (40, {'sort_by': 'popularity.desc', 'primary_release_date.gte': TODAY}), (30, {'sort_by': 'popularity.desc', 'primary_release_date.gte': year, 'primary_release_date.lte': TODAY})):
        for p in range(1, pages + 1):
            r = tmdb('/discover/movie', key, page=p, include_adult='false', **q)
            for h in r.get('results', []):
                if h.get('title'): rows[h['id']] = [h['id'], h['title'], (h.get('release_date') or '')[:10], (h.get('poster_path') or '').strip('/'), round(min(99, (h.get('vote_count', 0) ** .5) / 2 + min(h.get('popularity', 0), 100) / 4))]
            if p >= r.get('total_pages', 1): break
    return [rows[i] for i in sorted(rows)]


def catalog_games(db):
    rows, now, F = {}, int(NOW.timestamp()), 'fields name,first_release_date,cover.image_id,total_rating_count,hypes;'
    for pages, where, sort in ((16, 'total_rating_count > 5', 'total_rating_count desc'), (5, f'first_release_date > {now} & hypes > 1', 'hypes desc'), (4, 'first_release_date = null & hypes > 1', 'hypes desc'), (4, f'first_release_date > {now - 35000000} & first_release_date <= {now} & total_rating_count > 0', 'total_rating_count desc')):
        for p in range(pages):
            got = db.games(f'{F} where {where} & version_parent = null; sort {sort}; limit 500; offset {p * 500};')
            for g in got:
                d = dt.datetime.fromtimestamp(g['first_release_date'], dt.timezone.utc).date().isoformat() if g.get('first_release_date') and g['first_release_date'] > 0 else ''
                rows[g['id']] = [g['id'], g['name'], d, (g.get('cover') or {}).get('image_id', '') if isinstance(g.get('cover'), dict) else '', round(min(99, (g.get('total_rating_count') or 0) ** .5 * 2 + (g.get('hypes') or 0) ** .5 * 3))]
            if len(got) < 500: break
    return [rows[i] for i in sorted(rows)]


def catalog(part, rows):
    p = ROOT / 'site' / 'search.json'
    d = json.loads(p.read_text('utf8')) if p.exists() else {'game': [], 'movie': []}
    if len(rows) > 100: d[part] = rows  # a half-empty answer never replaces a good catalog
    line = lambda rs: '[\n' + ',\n'.join(json.dumps(r, ensure_ascii=False, separators=(',', ':')) for r in rs) + '\n]'
    p.write_text('{"game":' + line(d['game']) + ',\n"movie":' + line(d['movie']) + '}', 'utf8')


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
    return dict(k=k, t=up['title'], ref=up['id'], d=d, when='First release date', by=by, why=why, steps=steps, url=f"https://www.themoviedb.org/movie/{up['id']}",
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
                if kind == 'Studio' and any(b in name for b in BIG): steps = []  # too big for "same studio" to mean much
                d = dt.datetime.fromtimestamp(g['first_release_date'], dt.timezone.utc).date().isoformat()
                late = d[5:] in ('12-31', '03-31', '06-30', '09-30')  # IGDB's way of saying "sometime by then"
                rate = f"You gave {best['t']} {best['r']:g}★." if best.get('r') else f"You're playing {best['t']}."
                out[g['id']] = dict(k='game', t=g['name'], ref=g['id'], d='' if late else d, when=d[:4] if late else 'Release date', by=kind, steps=steps[:4], url=g.get('url') or 'https://www.igdb.com/',
                                    why=(f"{name}'s next game. " if kind == 'Studio' else 'Next in a series you like. ') + rate,
                                    **({'img': f"https://images.igdb.com/igdb/image/upload/t_cover_big/{g['cover']['image_id']}.jpg"} if isinstance(g.get('cover'), dict) and g['cover'].get('image_id') else {}))
    return list(out.values())


# ---------- deals: what is on sale on Steam, in US dollars ----------
def steam_specials(pages=6):
    """The most popular discounted games right now, in Steam's own order."""
    out = {}
    for n in range(pages):
        q = urllib.parse.urlencode({'query': '', 'start': n * 100, 'count': 100, 'specials': 1, 'category1': 998, 'cc': 'us', 'l': 'english', 'infinite': 1, 'ndl': 1})
        page = json.loads(get('https://store.steampowered.com/search/results/?' + q)).get('results_html') or ''
        rows = re.split(r'(?=<a\b[^>]*search_result_row|<a\b[^>]*data-ds-appid)', page)[1:]
        for r in rows:
            f = lambda rx: (m := re.search(rx, r, re.S)) and html.unescape(m[1])
            app, name, now, pct, was = f(r'data-ds-itemkey="App_(\d+)"'), f(r'class="title">(.*?)</span>'), f(r'data-price-final="(\d+)"'), f(r'data-discount="(\d+)"'), f(r'discount_original_price">\s*\$([\d.,]+)')
            if not (app and name and now and was and int(pct or 0) > 0): continue  # bundles have no app number of their own
            tip, img = f(r'data-tooltip-html="(.*?)"') or '', f(r'<img src="(https://[^"]+)"')
            m = re.search(r'(\d+)% of the ([\d,]+)', tip)
            out.setdefault(int(app), dict(app=int(app), t=re.sub('[™®©]', '', name).strip(), was=round(float(was.replace(',', '')) * 100), now=int(now), pct=int(pct), img=img, rev=int(m[1]) if m else 0, n=int(m[2].replace(',', '')) if m else 0))
        if not rows: break
        time.sleep(1)
    return list(out.values())


def steam_prices(apps):
    """Current price of each Steam number: {number: (full price, price now, percent off)}."""
    out, apps = {}, sorted(apps)
    for n in range(0, len(apps), 50):
        r = json.loads(get(f"https://store.steampowered.com/api/appdetails?appids={','.join(map(str, apps[n:n + 50]))}&cc=us&filters=price_overview")) or {}
        for a, v in r.items():
            o = v.get('data') if v.get('success') else None
            if isinstance(o, dict) and o.get('price_overview', {}).get('currency') == 'USD':
                o = o['price_overview']; out[int(a)] = (o['initial'], o['final'], o['discount_percent'])
        time.sleep(1.5)
    return out


def steam_art(apps, cache):
    """The wide picture Steam shows for each game. Asked again after a few days, because makers change it for sales."""
    art, old = cache.setdefault('_art', {}), (NOW.date() - dt.timedelta(days=4)).isoformat()
    for a in [a for a in art if int(a) not in apps]: del art[a]
    ask = [a for a in sorted(apps) if art.get(str(a), ['', ''])[1] < old]
    try:
        for n in range(0, len(ask), 100):
            q = dict(ids=[dict(appid=a) for a in ask[n:n + 100]], context=dict(language='english', country_code='US'), data_request=dict(include_assets=True))
            got = json.loads(get('https://api.steampowered.com/IStoreBrowseService/GetItems/v1/?' + urllib.parse.urlencode({'input_json': json.dumps(q)})))
            for i in got.get('response', {}).get('store_items', []):
                f = i.get('assets') or {}; name = f.get('main_capsule') or f.get('header')
                art[str(i.get('appid'))] = [f['asset_url_format'].replace('${FILENAME}', name) if name and f.get('asset_url_format') else '', TODAY]
            time.sleep(1)
    except Exception as e: log('steam art failed:', type(e).__name__)
    return lambda a: art.get(str(a), [''])[0]


def metascores(apps, cache):
    """Metacritic scores that Steam shows, a few at a time so Steam isn't rushed. Remembered for weeks."""
    mc, day = cache.setdefault('_mc', {}), lambda n: (NOW - dt.timedelta(days=n)).date().isoformat()
    ask = [a for a in dict.fromkeys(apps) if str(a) not in mc or mc[str(a)][1] < day(60 if mc[str(a)][0] else 14)]
    most = 330 if len(mc) < 300 else 110
    for a in ask[:most]:
        try: v = (json.loads(get(f'https://store.steampowered.com/api/appdetails?appids={a}&cc=us&filters=metacritic', tries=1)) or {}).get(str(a)) or {}
        except Exception as e: log('metascores paused:', type(e).__name__, getattr(e, 'code', '')); break
        o = v.get('data') if isinstance(v.get('data'), dict) else {}
        mc[str(a)] = [int((o.get('metacritic') or {}).get('score') or 0), TODAY]
        time.sleep(1.5)
    log('metascores left', max(0, len(ask) - most))
    return lambda a: (mc.get(str(a)) or [0])[0]


def deals(games, cache, db, own, lib):
    """Everything on sale, plus the exact price of each wishlist and suggested game."""
    ids = cache.setdefault('_apps', {})  # game number on IGDB -> its Steam numbers
    want = {cache[x['id']]['igdb']: x for x in lib + games if cache.get(x['id'], {}).get('igdb')}
    old = (NOW - dt.timedelta(days=3)).date().isoformat()
    ask = [i for i in want if str(i) not in ids or (not ids[str(i)][0] and ids[str(i)][1] < old)] if db else []
    for n in range(0, len(ask), 60):
        part = ask[n:n + 60]
        got = db.ask('external_games', f"fields uid,game; where game = ({','.join(map(str, part))}) & external_game_source = 1; limit 500;")
        for i in part: ids[str(i)] = [sorted({int(g['uid']) for g in got if g.get('game') == i and str(g.get('uid', '')).isdigit()}), TODAY]
    rows = steam_specials()
    back = cache.setdefault('_info', {})  # Steam number -> what IGDB knows about the game
    cache.pop('_games', None)
    ask = [d['app'] for d in rows if str(d['app']) not in back] if db else []
    for n in range(0, len(ask), 200):
        part = ask[n:n + 200]
        got = db.ask('external_games', "fields uid,game.cover.image_id,game.name,game.summary,game.genres.name,game.aggregated_rating,game.aggregated_rating_count,game.first_release_date,game.videos.video_id; where uid = (" + ','.join(f'"{a}"' for a in part) + ") & external_game_source = 1; limit 500;")
        for a in part: back[str(a)] = 0
        for g in got:
            o = g.get('game')
            if not isinstance(o, dict): continue
            i = dict(ref=o['id'], img=(o.get('cover') or {}).get('image_id'), ov=(o.get('summary') or '')[:420], genres=[y['name'] for y in o.get('genres', [])][:3],
                     critics=round(o['aggregated_rating']) if o.get('aggregated_rating') and o.get('aggregated_rating_count', 0) >= 4 else 0,
                     y=str(dt.datetime.fromtimestamp(o['first_release_date'], dt.timezone.utc).year) if o.get('first_release_date', 0) > 0 else '',
                     trailer='https://www.youtube.com/watch?v=' + o['videos'][0]['video_id'] if o.get('videos') else '')
            back[str(g['uid'])] = {k: v for k, v in i.items() if v}
    for d in rows:
        b = back.get(str(d['app']))
        if b:
            d['ref'] = b['ref']
            if b.get('critics'): d['critics'] = b['critics']
            if b.get('img'): d['img'] = f"https://images.igdb.com/igdb/image/upload/t_cover_big/{b['img']}.jpg"
    here, names = {d['app']: d for d in rows}, {norm(d['t']): d['app'] for d in rows}
    mine = {}
    for x in games:
        g = cache.get(x['id'], {}).get('igdb')
        a = [own[x['id']]] if own.get(x['id']) else (ids.get(str(g)) or [[]])[0]
        if not a and norm(x['t']) in names: a = [names[norm(x['t'])]]
        if a: mine[x['id']] = a
    price = steam_prices({a for v in mine.values() for a in v})
    for x in games:
        got = [(price[a][0], a) for a in mine.get(x['id'], []) if a in price]
        if not got: continue
        a = max(got, key=lambda g: (g[0], here.get(g[1], {}).get('n', -1)))[1]; was, now, pct = price[a]  # the game itself costs more than a soundtrack listed beside it
        if pct <= 0: continue
        d = here.setdefault(a, dict(app=a, t=x['t']))
        d.update(was=was, now=now, pct=pct, id=x['id'])
        if x.get('img'): d['img'] = x['img']
        if cache.get(x['id'], {}).get('igdb'): d['ref'] = cache[x['id']]['igdb']
    by = {cache.get(x['id'], {}).get('igdb'): x['id'] for x in lib if cache.get(x['id'], {}).get('igdb')}
    said = {norm(x['t']): x['id'] for x in lib}
    for d in here.values():  # recognise everything in the library, whatever Steam calls it
        if not d.get('id'):
            i = by.get(d.get('ref')) or said.get(norm(d['t']))
            if i: d['id'] = i
    best = {}  # Steam sometimes sells one game twice (regional editions): keep the one most people reviewed
    for d in here.values():
        if d.get('id') and d.get('n', 0) > best.get(d['id'], {}).get('n', -1): best[d['id']] = d
    here = {a: d for a, d in here.items() if not d.get('id') or best[d['id']] is d}
    nums = lambda x: [own[x['id']]] if own.get(x['id']) else (ids.get(str(cache.get(x['id'], {}).get('igdb'))) or [[]])[0][:3]
    score = metascores([d['app'] for d in here.values() if d.get('id')] + [a for x in games + lib for a in nums(x)] + [d['app'] for d in here.values()], cache)
    for x in games + lib:
        s = max([score(a) for a in nums(x)] + [score(d['app']) for d in here.values() if d.get('id') == x['id']] or [0])
        if s: cache[x['id']]['mc'] = s
    for d in here.values():
        s = score(d['app']) or cache.get(d.get('id'), {}).get('mc')
        if s: d['mc'] = s
        elif not d.get('critics') and cache.get(d.get('id'), {}).get('critics'): d['critics'] = cache[d['id']]['critics']
        d.pop('rev', None)
    art = steam_art(set(here), cache)
    for d in here.values():
        if art(d['app']): d['wide'] = art(d['app'])
    more = {str(a): {k: back[str(a)][k] for k in ('ov', 'genres', 'trailer', 'y') if k in back[str(a)]} for a in here if back.get(str(a))}
    return dict(more=more, at=NOW.isoformat(), steam=list(here.values()), found=len(mine), priced=len(price))


# ---------- news ----------
SAFE = re.compile(r'box office|billion|million|record|surpass|tickets?|trailer|teaser|poster|streaming|release date|delay|patch|performance|sells|sold|copies', re.I)
SPOIL = re.compile(r"\b(ending|explain\w*|dies|dead|deaths?|kill\w*|cameos?|post-?credits?|spoil\w*|finale|twist|fate|leak\w*|final (?:shot|scene|boss)|true identity)\b", re.I)


def spoilers(news, lib, extra):
    """Marks stories that may give away something the person hasn't finished. The site hides them until it's logged."""
    fresh = (NOW - dt.timedelta(days=150)).date().isoformat()
    watch = []
    for x in lib:
        if x['st'] not in ('Want to watch', 'Backlog', 'Playing', 'Wishlist') or x.get('sn'): continue
        out = bool(x.get('date')) and x['date'] <= TODAY
        words = [x['t']] + [w for e in extra if norm(e['t']) == norm(x['t']) for w in e.get('words', [])]
        if len(norm(x['t'])) > 5: watch.append((x, out and x['date'] >= fresh, re.compile(r'(?<!\w)(' + '|'.join(map(re.escape, words)) + r')(?!\w)', re.I)))
    for n in news:
        n.pop('sp', None); n.pop('ex', None)
        t = n['t'].replace('’', "'").replace('‘', "'")
        for x, new, r in watch:
            if r.search(t) and (SPOIL.search(t) or new and not SAFE.search(t)):
                n['sp'] = [x['id'], x['t'], x['k']]; break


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


# ---------- newly announced shows, found in the news ----------
SHOWS = re.compile(r"\b(Nintendo Direct(?: Mini|:? Partner Showcase)?|(?:[A-Z0-9][\w'’é&-]*:? ){1,4}Direct\b(?! (?:sequel|control|impact))|State of Play|PlayStation Showcase|Xbox (?:Games )?Showcase|(?:Xbox )?Developer[_ ]Direct|Xbox Partner (?:Preview|Showcase)|Indie World(?: Showcase)?|Pok[eé]mon Presents|Summer Game Fest|The Game Awards|Capcom Spotlight|Ubisoft Forward|Opening Night Live)")
SURE = re.compile(r"\b(announc\w*|confirm\w*|set for|airs?|airing|scheduled|coming|dated?|tomorrow|today|tonight|next week|this week|returns?|will|kicks? off|begins?|starts?|on (?:mon|tues|wednes|thurs|fri|satur|sun)day)\b", re.I)
UNSURE = re.compile(r"\b(recap|round-?up|everything|every|all the|biggest|best|reactions?|rumou?r\w*|report(?:s|ed|edly)?|predict\w*|leak\w*|insider|expect\w*|wish\w*|hop(?:e|es|ing)|could|might|may be|should|opinion|poll|winners?|winning|nomin\w*|viewers?|viewership|fake|cancel\w*)\b|\?", re.I)
MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december']
MON = r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?'
DAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']


def show_day(part, told):
    """The day a sentence gives for a show, counted from the day the story was written."""
    t = part.lower()
    m = re.search(MON + r'\s+(\d{1,2})(?:st|nd|rd|th)?\b(?!:)', t) or re.search(r'\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?' + MON + r'\b', t)
    if m:
        a, b = m[1], m[2]
        mon, d = (a, b) if b.isdigit() else (b, a)
        n = next(i for i, x in enumerate(MONTHS, 1) if x.startswith(mon[:3]))
        for y in (told.year, told.year + 1):
            try: day = dt.date(y, n, int(d))
            except ValueError: return None
            if day >= told: return day
    if re.search(r'\btomorrow\b', t): return told + dt.timedelta(days=1)
    if re.search(r'\b(today|tonight)\b', t): return told
    m = re.search(r'\b(?:this|next|on|coming)\s+(?:coming\s+)?(' + '|'.join(DAYS) + r')\b', t)
    if m: return told + dt.timedelta(days=(DAYS.index(m[1]) - told.weekday()) % 7 or 7)


def danish_time(part, day):
    """Turns '2pm PT' into Danish day and time, because late shows in America land on the next day here."""
    from zoneinfo import ZoneInfo
    for m in re.finditer(r'\b(\d{1,2})(?:[:.](\d\d))?\s*(am|pm|a\.m\.|p\.m\.)?\s*(cet|cest|gmt|bst|uk|pt|pst|pdt|pacific|et|est|edt|eastern)\b', part.lower()):
        zone = {'c': 'Europe/Copenhagen', 'g': 'Europe/London', 'b': 'Europe/London', 'u': 'Europe/London', 'p': 'America/Los_Angeles', 'e': 'America/New_York'}[m[4][0]]
        h = int(m[1]) % 12 + 12 * m[3].startswith('p') if m[3] else int(m[1])
        if h > 23 or (not m[3] and zone.startswith('America')): continue
        at = dt.datetime(day.year, day.month, day.day, h, int(m[2] or 0), tzinfo=ZoneInfo(zone)).astimezone(ZoneInfo('Europe/Copenhagen'))
        return at.date(), at.strftime('%H:%M')
    return day, ''


def find_show(title, body, told):
    t = title.replace('’', "'")
    m = SHOWS.search(t)
    if not m or UNSURE.search(t) or not SURE.search(t): return None
    name = re.sub(r'^(?:The First|First|New|Next|A|Another|Watch|Surprise|Today\'s|Tomorrow\'s|January|February|Xbox\'s|Sony\'s|Nintendo\'s|Nintendo Announces?|Announces?)\s+', '', m[1].replace('_', ' ').strip())
    if name in ('Direct', 'Nintendo'): name = 'Nintendo Direct'
    if name == 'Developer Direct': name = 'Xbox Developer Direct'
    text_ = body.replace('’', "'")
    lines = [x for x in re.split(r'(?<=[.!?])\s+(?=[A-Z"\'])', text_[:1500])]
    key = name.split()[-1].lower()
    for part in [t] + [x for x in lines if key in x.lower() or re.search(r'\b(broadcast|livestream|stream|show|presentation|airs?|tune in)\b', x, re.I)]:
        if UNSURE.search(part) and part is not t: continue
        day = show_day(part, told)
        if day and told <= day <= told + dt.timedelta(days=45):
            day, clock = danish_time(part + ' ' + ' '.join(lines[:4]), day)
            return name, day.isoformat(), clock


def add_shows(cur, found, cache):
    """Keeps shows until they are over. Hand-checked events win over found ones."""
    got = cache.setdefault('_shows', {})
    for name, day, clock, url, told, img in sorted(found, key=lambda f: f[4]): got[name] = dict(img=img or got.get(name, {}).get('img') or '', d=day, clock=clock or (got.get(name, {}).get('clock', '') if got.get(name, {}).get('d') == day else ''), url=url)
    for n in [n for n, v in got.items() if v['d'] < TODAY]: del got[n]
    words = lambda t: {w for w in norm(t).split() if w not in ('nintendo', 'xbox', 'playstation', 'the', 'direct', 'showcase')} or set(norm(t).split())
    out = [dict(x) for x in cur.get('events', [])]
    for name, v in got.items():
        day = dt.date.fromisoformat(v['d'])
        same = next((x for x in out if (words(x['t']) <= words(name) or words(name) <= words(x['t'])) and (x.get('when') or abs((dt.date.fromisoformat(x['d']) - day).days) <= 1)), None)
        clock = f"Starts at {v['clock']} Danish time." if v['clock'] else ''
        if same:
            if same.get('when'): same.update(d=v['d'], when='', url=v['url'])  # a guess that is now a real date
            if clock and 'Danish time' not in same.get('note', ''): same['note'] = (same.get('note', '') + ' ' + clock).strip()
        elif not any(name == 'Nintendo Direct' and 'Direct' in x['t'] and x['d'] == v['d'] for x in out):
            out.append(dict(k='game', t=name, d=v['d'], to='', when='', note=(clock or 'Newly announced.'), url=v['url'], img=v.get('img', '')))
    return out


def feeds(match, shows=None):
    items = []
    for src, kind, url in FEEDS + [('PlayStation Blog', '', 'https://blog.playstation.com/feed/'), ('Xbox Wire', '', 'https://news.xbox.com/en-us/feed/')]:
        try: root = ET.fromstring(get(url))
        except Exception as e: log('news feed failed:', src, e); continue
        for it in list(root.iter('item'))[:60]:
            t, link, desc = text(it.findtext('title')), (it.findtext('link') or '').strip(), it.findtext('description')
            try:
                when = email.utils.parsedate_to_datetime(it.findtext('pubDate'))
                when = (when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)).astimezone(dt.timezone.utc)
            except (TypeError, ValueError): continue
            if shows is not None and link.startswith('https://') and kind != 'movie' and when <= NOW + dt.timedelta(hours=2):
                body = text(it.findtext('{http://purl.org/rss/1.0/modules/content/}encoded') or '')[:3000]
                hit = find_show(t, text(desc) + ' ' + body, when.date())
                if hit: shows.append((*hit, link, when.isoformat(), picture(it, desc)))
            if kind == '': continue  # the makers' own blogs are only read for shows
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
    lib, no = add_log(lib, load('log.json', {}))
    names = {(x['k'], norm(x['t'])) for x in lib}
    steps = {}  # catch-up titles that are not in the library still deserve a picture and a length
    for n in cur.get('next', []) + cache.get('_nextf', []) + cache.get('_nextg', []):
        for q in n['steps']:
            if (n['k'], norm(q['t'])) not in names:
                i = f"s-{n['k'][0]}-{slug(q['t'])}-{q.get('y') or ''}"
                steps[i] = dict(id=i, t=q['t'], y=q.get('y') or '', k=n['k'], st='Backlog', r=0)
    for x in lib + list(steps.values()):
        c = cache.setdefault(x['id'], {})
        if x.get('ref'): c.setdefault('tmdb' if x['k'] == 'movie' else 'igdb', x['ref'])
    films, games = [x for x in lib if x['k'] == 'movie'], [x for x in lib if x['k'] == 'game']
    more = lambda k: [x for x in steps.values() if x['k'] == k]
    status, sale = {}, {}
    for c in cache.values():
        if isinstance(c, dict) and isinstance(c.get('hrs'), int) and c['hrs'] > 400: del c['hrs']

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
    jobs = [('posters', key, lambda: run(films + more('movie'), movie, key)), ('games', cid and sec, lambda: run(games + more('game'), game, IGDB(cid, sec)))]
    tried = f"v3 {TODAY} {sum(x['r'] >= 4.5 for x in lib)} {len(lib)} {len(no)}"  # again tomorrow, or when something new is logged
    if cache.get('_rec') != tried:
        jobs += [('film ideas', key, lambda: cache.__setitem__('_recf', rec_films(films, cache, key, no))), ('game ideas', cid and sec, lambda: cache.__setitem__('_recg', rec_games(games, cache, IGDB(cid, sec), no)))]
    taken = {(n['k'], norm(n['t'])) for n in cur.get('next', []) + cache.get('_nextf', []) + cache.get('_nextg', [])}
    if cache.get('_soon') != tried:
        jobs += [('coming films', key, lambda: cache.__setitem__('_soonf', soon_films(films, cache, key, no, taken))), ('coming games', cid and sec, lambda: cache.__setitem__('_soong', soon_games(games, cache, IGDB(cid, sec), no, taken)))]
    for part, on, fn in (('movie', key, lambda: catalog_films(key)), ('game', cid and sec, lambda: catalog_games(IGDB(cid, sec)))):
        if cache.get('_cat_' + part) != TODAY: jobs.append((part + ' catalog', on, lambda part=part, fn=fn: (catalog(part, fn()), cache.__setitem__('_cat_' + part, TODAY))))
    ideas = lambda: cache.get('_recf', []) + cache.get('_recg', [])
    jobs += [('playtime', cid and sec, lambda: playtime(games + more('game') + cache.get('_recg', []), cache, IGDB(cid, sec))),
             ('deals', True, lambda: sale.update(deals([x for x in games if x['st'] == 'Wishlist'] + cache.get('_recg', []) + cache.get('_soong', []), cache, IGDB(cid, sec) if cid and sec else None, cur.get('steam', {}), games))),
             ('imdb', True, lambda: imdb(films + more('movie') + cache.get('_recf', []) + [x for x in cache.get('_cine', []) if x['id'].startswith('r-m-')], cache))]
    if cache.get('_cine_v2', '') < (NOW - dt.timedelta(hours=6)).isoformat():
        jobs.append(('cinemas', key, lambda: cache.update(_cine=in_cinemas(films, cache, key, no), _cine_v2=NOW.isoformat())))
    if cache.get('_next') != TODAY:  # once a day is plenty
        def fresh(name, fn): cache[name] = fn()
        jobs += [('next films', key, lambda: fresh('_nextf', lambda: next_films(films, cache, key))), ('next games', cid and sec, lambda: fresh('_nextg', lambda: next_games(games, cache, IGDB(cid, sec))))]
    for name, on, job in jobs:
        if not on: status[name] = 'no key yet'; continue
        try: job(); status[name] = 'ok'
        except Exception as e:  # only the site and error number: a full URL could hold a key
            status[name] = 'failed'; log(name, 'failed:', type(e).__name__, getattr(e, 'code', ''), urllib.parse.urlparse(getattr(e, 'url', '') or '').hostname or '', (getattr(e, 'url', '') or '').split('?')[0][-40:])

    if status.get('next films') == 'ok' or status.get('next games') == 'ok': cache['_next'] = TODAY
    if 'ok' in (status.get('film ideas'), status.get('game ideas')): cache['_rec'] = tried
    if status.get('coming films') == status.get('coming games') == 'ok': cache['_soon'] = tried
    extra = ('hrs', 'img', 'imdb', 'votes', 'critics', 'mc', 'ov', 'trailer', 'date', 'datekind', 'genres', 'mins', 'url', 'tt')
    for x in lib: x.update({k: cache[x['id']][k] for k in extra if cache[x['id']].get(k)})
    idx = {(x['k'], norm(x['t'])): x for x in reversed(lib)}

    def find(k, t):
        n = norm(t)
        return idx.get((k, n)) or next((x for (kk, m), x in idx.items() if kk == k and len(n) > 8 and (m.endswith(' ' + n) or n.endswith(' ' + m))), None)
    for part in ('picks', 'releases', 'scores'):
        for r in cur.get(part, []):
            x = find(r['k'], r['t'])
            if x: r.update({k: x[k] for k in ('img', 'imdb') if x.get(k)}, id=x['id'])
            if x and part == 'scores': x['mc'] = r['s']  # checked by hand on Metacritic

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
    for i, w in rel.items():  # one date everywhere
        x = next((x for x in lib if x['id'] == i), None)
        if x: x['date'], x['datekind'] = w['d'], w['p']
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
    plain = lambda n: norm(re.sub(r'^untitled ', '', n['t'], flags=re.I))
    known = {(n['k'], plain(n)): n for n in paths}
    for n in cache.get('_nextf', []) + cache.get('_nextg', []):
        same = known.get((n['k'], plain(n)))
        if same:  # keep the hand-written reason, take the picture and any new game date
            if n.get('img'): same['img'] = n['img']
        elif not n['d'] or n['d'] >= TODAY: paths.append(n); known[(n['k'], plain(n))] = n
    for n in paths:
        x = find(n['k'], n['t'])
        if x:
            if x.get('img'): n.setdefault('img', x['img'])
            near = n['d'] and x.get('date') and abs((dt.date.fromisoformat(n['d']) - dt.date.fromisoformat(x['date'])).days) <= 7
            if x.get('date') and x['date'] >= TODAY and not near and not (n['when'] == 'Danish cinemas' and x['datekind'] != 'Danish cinemas'): n['d'], n['when'] = x['date'], x['datekind']
        for st in n['steps']:
            y = next((x for x in lib if x['k'] == n['k'] and x['t'] == st['t'] and (not st.get('y') or x['y'] == st['y'])), None)
            if y: st.update({k: y[k] for k in ('img', 'imdb', 'hrs', 'mins') if y.get(k)}, id=y['id'])
            else: st.update({k: v for k, v in cache.get(f"s-{n['k'][0]}-{slug(st['t'])}-{st.get('y') or ''}", {}).items() if k in ('img', 'imdb', 'hrs', 'mins') and v})
    paths.sort(key=lambda n: (n['d'] or '9999', n['t']))
    shows = []
    news = merge_news(old, feeds(matcher(lib, taste), shows), cur.get('news', []))
    try: cur['events'] = add_shows(cur, shows, cache)
    except Exception as e: log('shows failed:', type(e).__name__)
    log('shows', [(s[0], s[1], s[2]) for s in shows])
    spoilers(news, lib, cur.get('spoilers', []))
    out = dict(updated=TODAY, at=NOW.isoformat(), status=status, picks=picks, news=news, releases=sorted((r for r in rel.values() if r['d'] >= TODAY), key=lambda r: r['d']),
               later=cur.get('later', ''), scores=cur.get('scores', []), next=paths, list=lib, events=sorted((x for x in cur.get('events', []) if (x.get('to') or x['d']) >= TODAY), key=lambda x: x['d']), sales=[x for x in cur.get('sales', []) if x['to'] >= TODAY],
               cinema=[dict({k: v for k, v in x.items() if k not in ('st', 'r')}, **{k: cache[x['id']][k] for k in extra if cache.get(x['id'], {}).get(k) and k not in ('date', 'datekind')}) for x in cache.get('_cine', []) if ('movie', norm(x['t'])) not in no],
               soon=[dict({k: v for k, v in x.items() if k not in ('st', 'r')}, **{k: cache[x['id']][k] for k in extra if cache.get(x['id'], {}).get(k)}) for x in cache.get('_soonf', []) + cache.get('_soong', [])
                     if (x['k'], norm(x['t'])) not in names and (x['k'], norm(x['t'])) not in no and (cache.get(x['id'], {}).get('date') or '9') >= TODAY],
               ideas=[dict({k: v for k, v in x.items() if k not in ('st', 'r')}, **{k: cache[x['id']][k] for k in extra if cache.get(x['id'], {}).get(k) and k not in ('date', 'datekind')}) for x in ideas()
                      if x['id'] in cache and (x['k'], norm(x['t'])) not in names and (x['k'], norm(x['t'])) not in no
                      and cache[x['id']].get('imdb', 10) >= 7.1])
    if len(sale.get('steam', [])) > 20:  # a failed or empty answer keeps the last good prices
        more = sale.pop('more')
        (ROOT / 'site' / 'more.json').write_text(json.dumps(more, ensure_ascii=False, separators=(',', ':')).replace('},"', '},\n"'), 'utf8')
        (ROOT / 'site' / 'deals.json').write_text(json.dumps(sale, ensure_ascii=False, separators=(',', ':')).replace('},{', '},\n{'), 'utf8')
        log('deals', len(sale['steam']), 'found', sale['found'], 'priced', sale['priced'])
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(',', ':')), 'utf8')
    (DATA / 'cache.json').write_text(json.dumps(cache, ensure_ascii=False, indent=0, sort_keys=True), 'utf8')
    (DATA / 'news.json').write_text(json.dumps([n for n in news if n.get('src')], ensure_ascii=False, indent=0), 'utf8')
    log('done', status, len(news), 'stories', sum('img' in x for x in lib), 'pictures', sum('imdb' in x for x in lib), 'IMDb ratings')


if __name__ == '__main__': main()
