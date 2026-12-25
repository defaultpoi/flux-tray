"""TMDb for the library: trending, lists, a title's details, the genre names (docs/MEDIA-PLAN.md, sections 3, 4 and 8).

Standard library only, and nothing here knows GTK or the old media code. Every call is made with the owner's API Read
Access Token as a Bearer token, so no address that is asked for or logged holds a key. A call that cannot be made, or
whose answer is not what TMDb documents, raises `TmdbError`: it is never taken for "TMDb has no such title" (that is a
404, which `tmdb_get` gives as None). What these functions expect of TMDb's answers is what the owner's own run of
`tools/tmdb_samples.py` and `tools/tmdb_probe.py` showed (docs/samples/), which the tests use as their fixtures.
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

# The two API versions: the catalogs and the details are v3, the lists are v4 (they carry the comments).
TMDB_V3 = 'https://api.themoviedb.org/3'
TMDB_V4 = 'https://api.themoviedb.org/4'
TMDB_POSTER_BASE = 'https://image.tmdb.org/t/p/w300'
TMDB_PAGES = 3  # the pages of trending that make the catalog: 20 titles each, so about 60 a day
MAX_LIST_PAGES = 50  # a list is read page by page up to this many (20 titles a page)
MAX_TMDB_REPLY = 2_000_000  # bytes
TMDB_TIMEOUT = 10  # seconds
# A browser-like User-Agent, as the old metadata code sent (a choice made on purpose there; kept).
API_USER_AGENT = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'

_DATE_RE = re.compile(r'\d{4}-\d{2}-\d{2}')
_rate_limited_until = [0.0]  # time.time() before which TMDb is not asked again (it said 429)


class TmdbError(Exception):
    """TMDb could not be asked, refused the key, or answered with something unusable. No verdict on the title."""


# ---- asking ----------------------------------------------------------------

def tmdb_get(base, path, token, **params):
    """TMDb's JSON for `path` under `base` (TMDB_V3 or TMDB_V4), or None where TMDb has nothing (404). Raises TmdbError
    when it cannot be asked: no network, a key it refuses, a rate limit (waited out, as its Retry-After says, before
    another request goes), a reply that is too large or not JSON."""
    if time.time() < _rate_limited_until[0]:
        raise TmdbError('TMDb is rate limiting')
    url = base + path + ('?' + urllib.parse.urlencode(params) if params else '')
    request = urllib.request.Request(url, headers={'User-Agent': API_USER_AGENT, 'Authorization': f'Bearer {token}',
                                                   'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=TMDB_TIMEOUT) as response:
            body = response.read(MAX_TMDB_REPLY + 1)
    except urllib.error.HTTPError as error:
        code, retry_after = error.code, error.headers.get('Retry-After')
        error.close()
        if code == 404:
            return None
        if code == 429:
            try:
                wait = int(retry_after)
            except (TypeError, ValueError):
                wait = 10
            _rate_limited_until[0] = time.time() + wait
        if code in (401, 403):
            raise TmdbError(f'TMDb refused the key (HTTP {code})') from None
        raise TmdbError(f'TMDb answered HTTP {code}') from None
    except (OSError, ValueError) as error:
        raise TmdbError(f'TMDb could not be reached ({type(error).__name__})') from error
    if len(body) > MAX_TMDB_REPLY:
        raise TmdbError('TMDb answered with more than it should')
    try:
        return json.loads(body.decode('utf-8'))
    except ValueError as error:
        raise TmdbError('TMDb did not answer with JSON') from error


def read_season_names(token, tmdb_id, season):
    """{episode number: name} of one season of a show; empty where TMDb has none."""
    data = tmdb_get(TMDB_V3, f'/tv/{int(tmdb_id)}/season/{int(season)}', token)
    episodes = data.get('episodes') if isinstance(data, dict) else None
    return {e['episode_number']: ' '.join(e['name'].split())[:200] for e in episodes or ()
            if isinstance(e, dict) and isinstance(e.get('episode_number'), int) and isinstance(e.get('name'), str)}


# ---- what TMDb says of a title, made safe to keep --------------------------

def title_key(kind, tmdb_id):
    """The key of a title, `movie:603` or `tv:1399`: fixed when the title first appears and never changed."""
    return f'{kind}:{tmdb_id}'


def poster_url(path):
    """The address of a poster, from the path TMDb gives (None for none)."""
    return TMDB_POSTER_BASE + path if isinstance(path, str) and path.startswith('/') else None


def _number(value, cast, default):
    return cast(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def parse_result(item, default_kind=None):
    """A title from one result of trending or of a list: {'key', 'type' ('movie' or 'tv'), 'tmdb_id', 'title', 'year',
    'date', 'poster' (TMDb's path or None), 'overview', 'genre_ids', 'vote', 'votes', 'language' (the original language's
    code, lower case, or None where TMDb gives none)}. None for what is not a film or a show (a person), has no id, or
    has no name. `date` is a full YYYY-MM-DD or ''."""
    if not isinstance(item, dict):
        return None
    kind = item.get('media_type') or default_kind
    ident = item.get('id')
    if kind not in ('movie', 'tv') or not isinstance(ident, int) or isinstance(ident, bool):
        return None
    title = item.get('title' if kind == 'movie' else 'name') or item.get('name') or item.get('title')
    if not isinstance(title, str) or not title.strip():
        return None
    date = item.get('release_date') or item.get('first_air_date') or ''
    date = date if isinstance(date, str) and _DATE_RE.fullmatch(date) else ''
    poster = item.get('poster_path')
    overview = item.get('overview')
    language = item.get('original_language')
    return {'key': title_key(kind, ident), 'type': kind, 'tmdb_id': ident, 'title': title.strip(), 'year': date[:4], 'date': date,
            'poster': poster if isinstance(poster, str) and poster.startswith('/') else None,
            'overview': overview if isinstance(overview, str) else '',
            'genre_ids': [g for g in item.get('genre_ids') or [] if isinstance(g, int) and not isinstance(g, bool)],
            'vote': _number(item.get('vote_average'), float, 0.0), 'votes': _number(item.get('vote_count'), int, 0),
            'language': language.strip().lower() if isinstance(language, str) and language.strip() else None}


def parse_results(results, default_kind=None):
    """The titles in a list of results, in order, each once. `default_kind` (`movie` or `tv`) is the kind of a result that does
    not say its own (what `/search/movie` and `/search/tv` give)."""
    titles, seen = [], set()
    for item in results if isinstance(results, list) else []:
        title = parse_result(item, default_kind)
        if title and title['key'] not in seen:
            seen.add(title['key'])
            titles.append(title)
    return titles


def _first_text(values):
    return ', '.join(v for v in values if v) or None


def parse_details(data, kind):
    """What the hover wants of `/movie/{id}` or `/tv/{id}` (asked with `external_ids` and `credits`): {'imdb_id', 'genres' (names), 'runtime' (minutes or None), 'total_seasons', 'total_episodes',
    'tagline', 'director', 'actors' (the first ten), 'language' (the original's code),
    'budget' and 'revenue' (a film's, in dollars: worldwide for the revenue; None when TMDb has 0, which is what it says for
    "not known", and for every show: the keys are always there)}.
    A film has its IMDb id at the top and in `external_ids`; a show's is only in `external_ids`."""
    ext = data.get('external_ids') if isinstance(data.get('external_ids'), dict) else {}
    imdb_id = data.get('imdb_id') or ext.get('imdb_id') or None
    if kind == 'movie':
        runtime = _number(data.get('runtime'), int, None)
    else:
        runs = data.get('episode_run_time')
        runtime = _number(runs[0], int, None) if isinstance(runs, list) and runs else None
    credits_ = data.get('credits') if isinstance(data.get('credits'), dict) else {}
    crew = [c for c in credits_.get('crew') or [] if isinstance(c, dict)]
    cast = [c for c in credits_.get('cast') or [] if isinstance(c, dict)]
    genres = [g['name'] for g in data.get('genres') or [] if isinstance(g, dict) and g.get('name')]
    return {'imdb_id': imdb_id if isinstance(imdb_id, str) and imdb_id else None, 'genres': genres,
            'runtime': runtime or None,
            'total_seasons': _number(data.get('number_of_seasons'), int, None),
            'total_episodes': _number(data.get('number_of_episodes'), int, None),
            'tagline': data.get('tagline') or None,
            'director': _first_text(c.get('name') for c in crew if c.get('job') == 'Director'),
            'actors': _first_text(c.get('name') for c in cast[:10]),
            'language': data.get('original_language') or None,
            'budget': _number(data.get('budget'), int, None) or None, 'revenue': _number(data.get('revenue'), int, None) or None}


def parse_follow(data, kind):
    """What following a title wants of `/movie/{id}` or `/tv/{id}` (asked with `external_ids`): {'imdb_id', 'status'
    (TMDb's word: "Ended", "Returning Series", "Released", ...; '' for none), 'next_air' (the date of the next episode
    of a show, else ''), 'seasons' ([[number, episodes]] of the numbered seasons: season 0 is the specials, 300 of
    them for one show, and does not count)}. A film has no seasons."""
    ext = data.get('external_ids') if isinstance(data.get('external_ids'), dict) else {}
    imdb_id = data.get('imdb_id') or ext.get('imdb_id') or None
    upcoming = data.get('next_episode_to_air') if kind == 'tv' and isinstance(data.get('next_episode_to_air'), dict) else {}
    next_air = upcoming.get('air_date')
    seasons = []
    for season in (data.get('seasons') if kind == 'tv' and isinstance(data.get('seasons'), list) else []):
        number, count = (season.get('season_number'), season.get('episode_count')) if isinstance(season, dict) else (None, None)
        if all(isinstance(n, int) and not isinstance(n, bool) for n in (number, count)) and number >= 1:
            seasons.append([number, count])
    status = data.get('status')
    return {'imdb_id': imdb_id if isinstance(imdb_id, str) and imdb_id else None,
            'status': status if isinstance(status, str) else '',
            'next_air': next_air if isinstance(next_air, str) and _DATE_RE.fullmatch(next_air) else '',
            'seasons': sorted(seasons)}


# ---- the calls the library makes -------------------------------------------

def read_trending(token, pages=TMDB_PAGES):
    """The catalog `trending/all/day`: the titles of its first `pages` pages in TMDb's order (people dropped). All of it
    or an error: a catalog read half is not used, because the places of its titles would not be right."""
    titles, seen = [], set()
    for page in range(1, pages + 1):
        data = tmdb_get(TMDB_V3, '/trending/all/day', token, page=page)
        if not isinstance(data, dict) or not isinstance(data.get('results'), list):
            raise TmdbError('TMDb gave no trending list')
        for title in parse_results(data['results']):
            if title['key'] not in seen:
                seen.add(title['key'])
                titles.append(title)
        total = data.get('total_pages')
        if isinstance(total, int) and page >= total:
            break
    return titles


SEARCH_PATHS = {'all': ('/search/multi', None), 'movie': ('/search/movie', 'movie'), 'series': ('/search/tv', 'tv')}


def read_search(token, text, kind='all'):
    """What TMDb finds for `text` (Find's search box): the titles of the first page (up to 20) in TMDb's order, people dropped.
    `kind` is the switch of Find: `all` asks for films and shows together, `movie` and `series` for one kind, so that a switch on
    Movies gives 20 films and not the films among 20 mixed hits. Raises TmdbError, also for an answer that is no list."""
    path, default_kind = SEARCH_PATHS[kind]
    data = tmdb_get(TMDB_V3, path, token, query=text, include_adult='false', page=1)
    if not isinstance(data, dict) or not isinstance(data.get('results'), list):
        raise TmdbError('TMDb gave no search results')
    return parse_results(data['results'], default_kind)


def read_list(token, list_id, sort_by=None):
    """A TMDb list (public, or the owner's own private one: the Read Access Token reads both): {'name', 'items' (titles
    in the order of `sort_by`, the list's own order if none), 'comments' ({key: the item's comment, None for none})}.
    Raises TmdbError, also when TMDb has no such list."""
    items, comments, seen, name = [], {}, set(), ''
    page, total = 1, 1
    while page <= min(total, MAX_LIST_PAGES):
        data = tmdb_get(TMDB_V4, f'/list/{list_id}', token, sort_by=sort_by or 'original_order.asc', page=page)
        if data is None:
            raise TmdbError(f'TMDb has no list {list_id}')
        if not isinstance(data, dict) or not isinstance(data.get('results'), list):
            raise TmdbError(f'TMDb gave no list {list_id}')
        name = data.get('name') if isinstance(data.get('name'), str) else name
        for title in parse_results(data['results']):
            if title['key'] not in seen:
                seen.add(title['key'])
                items.append(title)
        for key, comment in (data.get('comments') if isinstance(data.get('comments'), dict) else {}).items():
            comments[key] = comment if isinstance(comment, str) else None
        total = data.get('total_pages') if isinstance(data.get('total_pages'), int) else 1
        page += 1
    return {'name': name, 'items': items, 'comments': comments}


def read_details(token, kind, tmdb_id):
    """`parse_details` of a title, or None where TMDb does not know it. One request: the IMDb id and the credits ride along."""
    data = tmdb_get(TMDB_V3, f'/{kind}/{tmdb_id}', token, append_to_response='external_ids,credits')
    if data is None:
        return None
    if not isinstance(data, dict):
        raise TmdbError('TMDb gave no details')
    return parse_details(data, kind)


def read_follow(token, kind, tmdb_id):
    """`parse_follow` of a title, or None where TMDb does not know it. One request, without the credits: it is asked
    for every title that is followed, every day or so."""
    data = tmdb_get(TMDB_V3, f'/{kind}/{tmdb_id}', token, append_to_response='external_ids')
    if data is None:
        return None
    if not isinstance(data, dict):
        raise TmdbError('TMDb gave no details')
    return parse_follow(data, kind)


def read_genres(token):
    """{id: name} of the genres of films and shows together (they share their ids), for the catalogs, which carry ids."""
    names = {}
    for kind in ('movie', 'tv'):
        data = tmdb_get(TMDB_V3, f'/genre/{kind}/list', token)
        if not isinstance(data, dict) or not isinstance(data.get('genres'), list):
            raise TmdbError('TMDb gave no genres')
        for genre in data['genres']:
            if isinstance(genre, dict) and isinstance(genre.get('id'), int) and isinstance(genre.get('name'), str):
                names[genre['id']] = genre['name']
    return names
