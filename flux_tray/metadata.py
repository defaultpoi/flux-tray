"""Media metadata for the hover preview: TMDb (search, details, credits) with OMDb for
the IMDb rating, kept in metadata_cache.json beside config.conf, and the posters in
posters/. Standard library only.

A lookup that fails (no network, a bad key, a rate limit) is not remembered: only a
service's own "no such title" is, for NEGATIVE_CACHE_TTL_DAYS. The caches are replaced
whole (fileutil.write_atomic), one thread at a time, and re-read only when the file
changed, so the hover path costs a stat call.
"""

import hashlib
import html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .config import _media_setting, omdb_daily_limit, tmdb_key
from .constants import CONFIG_DIR
from .fileutil import write_atomic
from .log import _log


METADATA_CACHE_FILE = Path(CONFIG_DIR) / 'metadata_cache.json'
POSTER_CACHE_DIR = Path(CONFIG_DIR) / 'posters'
OMDB_QUOTA_FILE = Path(CONFIG_DIR) / 'omdb_quota.json'
METADATA_CACHE_TTL_DAYS = 30
POSTER_CACHE_TTL_DAYS = 90
# Only a service's own "not found" is cached, for this many days
NEGATIVE_CACHE_TTL_DAYS = 7
# Most titles looked up per refresh cycle (OMDb's daily limit is what really bounds them)
MAX_API_CALLS_PER_CYCLE = 50
MAX_REPLY_BYTES = 2_000_000
MAX_POSTER_BYTES = 5_000_000

# A browser-like User-Agent, sent with every request this module makes: the poster downloads (image hosts
# refuse programs) and the TMDb and OMDb API calls too. A choice made on purpose; leave it as it is.
METADATA_USER_AGENT = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
OMDB_BASE = 'https://www.omdbapi.com/'
TMDB_BASE = 'https://api.themoviedb.org/3'  # called with a v4 "API Read Access Token" as a Bearer token
TMDB_IMAGE_BASE = 'https://image.tmdb.org/t/p/w300'

# The fields OMDb adds to a TMDb result (TMDb's own director and cast stay)
OMDB_ENRICH_FIELDS = ('imdb_rating', 'imdb_votes', 'metascore', 'ratings', 'director', 'writer',
                      'actors', 'awards', 'dvd_released', 'box_office', 'production', 'website')
DETAIL_FIELDS = ('runtime', 'total_seasons', 'total_episodes', 'director', 'actors', 'status', 'tagline',
                 'homepage', 'production_companies', 'production_countries', 'spoken_languages')

_cache_lock = threading.RLock()
_memo = {}  # file path -> ((mtime_ns, size), parsed JSON), so an unchanged file is not read again
_tmdb_rate_limit_until = 0.0


class LookupFailed(Exception):
    """A service could not be asked, or its reply was unusable: no verdict on the
    title, so nothing is cached as "not found"."""


# --- The caches on disk ---------------------------------------------------------


def _read_store(path):
    """The JSON object in `path` ({} if it is missing or unreadable), parsed again
    only when the file changed. The result is shared: callers must not change it."""
    try:
        st = os.stat(path)
    except OSError:
        return {}
    stamp = (st.st_mtime_ns, st.st_size)
    with _cache_lock:
        hit = _memo.get(str(path))
        if hit and hit[0] == stamp:
            return hit[1]
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        _memo[str(path)] = (stamp, data)
        return data


def _write_store(path, data):
    with _cache_lock:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write_atomic(path, lambda f: json.dump(data, f))
        st = os.stat(path)
        _memo[str(path)] = ((st.st_mtime_ns, st.st_size), data)


_pruned = {'raw': None, 'at': 0.0, 'valid_until': 0.0, 'data': {}}  # the cache without its expired entries, and when that holds


def _load_metadata_cache():
    """The metadata cache without its expired entries. It is the same dict, not a new one, until the file
    changes or an entry expires, so asking for it a thousand times (the popup does, a row at a time)
    costs a stat call, not a pass over every entry. Callers must not change it: _update_metadata_cache
    works on a copy."""
    raw = _read_store(METADATA_CACHE_FILE)
    now = time.time()
    with _cache_lock:
        if _pruned['raw'] is raw and _pruned['at'] <= now < _pruned['valid_until']:
            return _pruned['data']  # (a clock that went back is not trusted either)
        fresh, valid_until = {}, float('inf')
        for k, v in raw.items():
            if not isinstance(v, dict):
                continue
            days = NEGATIVE_CACHE_TTL_DAYS if v.get('negative') else METADATA_CACHE_TTL_DAYS
            expires = v.get('cached_at', 0) + days * 86400
            if now < expires:
                fresh[k] = v
                valid_until = min(valid_until, expires)
        _pruned.update(raw=raw, at=now, valid_until=valid_until, data=fresh)
        return fresh


def _update_metadata_cache(change):
    """Applies `change(cache)` to the current cache and saves it, with no other
    thread's change in between (a read-change-write by two threads loses one)."""
    with _cache_lock:
        cache = dict(_load_metadata_cache())  # a copy: the one that is shared is read by the popup
        change(cache)
        _write_store(METADATA_CACHE_FILE, cache)


def _make_negative_key(title, year, media_type, imdb_id=None):
    if imdb_id:
        return f'neg:imdb:{imdb_id}'
    clean_title, _ = _parse_title_year(title)
    return f'neg:{clean_title.lower()}:{year or ""}:{media_type}'


def _mark_negative_cache(title, year, media_type, imdb_id=None):
    neg_key = _make_negative_key(title, year, media_type, imdb_id)
    _update_metadata_cache(lambda c: c.__setitem__(neg_key, {'negative': True, 'cached_at': time.time()}))


def _poster_index():
    """The poster index without its expired entries (a new dict)."""
    now = time.time()
    return {k: v for k, v in _read_store(POSTER_CACHE_DIR / 'index.json').items()
            if isinstance(v, dict) and now - v.get('cached_at', 0) < POSTER_CACHE_TTL_DAYS * 86400}


def _update_poster_index(change):
    """Like _update_metadata_cache for the poster index; the files of entries that
    have expired are deleted."""
    with _cache_lock:
        old = _read_store(POSTER_CACHE_DIR / 'index.json')
        index = _poster_index()
        change(index)
        _write_store(POSTER_CACHE_DIR / 'index.json', index)
        for k, v in old.items():
            if k not in index and isinstance(v, dict) and v.get('path'):
                try:
                    os.unlink(v['path'])
                except OSError:
                    pass


def _get_poster_extension(url):
    ext = os.path.splitext(urllib.parse.urlparse(url or '').path)[1]
    return ext if ext in ('.jpg', '.jpeg', '.png', '.webp') else '.jpg'


def _cache_poster_image(poster_url, media_key, imdb_id=None, tmdb_id=None):
    """Downloads a poster into the poster cache (once per TMDb or IMDb id where there
    is one, else per `media_key`). Returns the file's path, or None."""
    if not poster_url or poster_url == 'N/A' or urllib.parse.urlparse(poster_url).scheme not in ('http', 'https'):
        return None
    cache_key = f'tmdb:{tmdb_id}' if tmdb_id else f'imdb:{imdb_id}' if imdb_id else media_key
    have = _poster_index().get(cache_key)
    if have and have.get('path') and os.path.exists(have['path']):
        return have['path']
    try:
        req = urllib.request.Request(poster_url, headers={'User-Agent': METADATA_USER_AGENT})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = resp.read(MAX_POSTER_BYTES + 1)
        if len(data) > MAX_POSTER_BYTES:
            return None
        return _save_poster_data(data, poster_url, cache_key)
    except (OSError, ValueError) as e:
        _log(f'poster not cached: {e}')
        return None


def _save_poster_data(data, poster_url, cache_key):
    """Saves already-downloaded poster data to the cache. Returns the file's path, or None."""
    if len(data) > MAX_POSTER_BYTES:
        return None
    POSTER_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = POSTER_CACHE_DIR / (hashlib.sha1(cache_key.encode()).hexdigest() + _get_poster_extension(poster_url))
    write_atomic(path, lambda f: f.write(data), binary=True)
    entry = {'path': str(path), 'url': poster_url, 'cached_at': time.time()}
    _update_poster_index(lambda index: index.__setitem__(cache_key, entry))
    return str(path)


def get_cached_poster(title, media_type='movie', imdb_id=None, tmdb_id=None):
    """The cached poster's file path for a title (by TMDb id, IMDb id, then title and
    year), or None. Only what is cached: it never goes to the network."""
    index = _poster_index()
    clean_title, year = _parse_title_year(title)
    for key in (f'tmdb:{tmdb_id}' if tmdb_id else None, f'imdb:{imdb_id}' if imdb_id else None,
                _make_key(clean_title, year, media_type)):
        path = index.get(key, {}).get('path') if key else None
        if path and os.path.exists(path):
            return path
    return None


# --- OMDb's daily limit -------------------------------------------------------------


def _omdb_day():
    """The day the limit is counted by: UTC's (OMDb does not say whose day its own is)."""
    return time.strftime('%Y-%m-%d', time.gmtime())


def _omdb_used_today():
    data = _read_store(OMDB_QUOTA_FILE)
    used = data.get('used')
    return used if data.get('day') == _omdb_day() and isinstance(used, int) else 0


def omdb_requests_left():
    """How many more requests today's limit lets OMDb be asked."""
    with _cache_lock:
        return max(0, omdb_daily_limit() - _omdb_used_today())


def _omdb_spend():
    """Counts a request against today's limit and saves the count (so a restart does not
    forget it). False, with nothing counted, when the limit has been reached."""
    with _cache_lock:
        used = _omdb_used_today()
        if used >= omdb_daily_limit():
            return False
        _write_store(OMDB_QUOTA_FILE, {'day': _omdb_day(), 'used': used + 1})
        return True


def _omdb_used_up():
    """OMDb says the limit has been reached, whatever the count was: no more today."""
    with _cache_lock:
        _write_store(OMDB_QUOTA_FILE, {'day': _omdb_day(), 'used': max(omdb_daily_limit(), _omdb_used_today())})


# --- Titles ------------------------------------------------------------------------


def _make_key(title, year, media_type):
    """Cache key from title, year, and type (movie/series)."""
    return f'{media_type}:{title.lower()}:{year or "unknown"}'


def _parse_title_year(title):
    """Extract year from title like 'Movie Name (2023)' or 'Show Name 2023'.
    Also decodes HTML entities (e.g., &#8211; -> –)."""
    title = html.unescape(title.strip())
    # Match (YYYY) at end
    match = re.search(r'\(?(19\d{2}|20\d{2})\)?$', title)
    if match:
        return title[:match.start()].strip(), match.group(1)
    # Match YYYY at end (space separated)
    match = re.search(r'\s+(19\d{2}|20\d{2})$', title)
    if match:
        return title[:match.start()].strip(), match.group(1)
    return title, None


def _extract_year_from_url(url):
    """Extract year from URL slug like '/film/sentient-2026-online-subtitrat/'. """
    if not url:
        return None
    match = re.search(r'[-_](20\d{2}|19\d{2})[-_/.]', url)
    if match:
        return match.group(1)
    match = re.search(r'[-_](20\d{2}|19\d{2})$', url.rstrip('/'))
    return match.group(1) if match else None


# --- The services ------------------------------------------------------------------


def _get_json(url, headers):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10) as resp:
        return json.loads(resp.read(MAX_REPLY_BYTES).decode('utf-8'))


def _tmdb_get(path, api_key, **params):
    """TMDb's JSON for `path`, or None where it has nothing (404). Raises LookupFailed
    if it cannot be asked: no network, a bad key, a rate limit (waited out, as its
    Retry-After says, before another request goes)."""
    global _tmdb_rate_limit_until
    if time.time() < _tmdb_rate_limit_until:
        raise LookupFailed('TMDb is rate limiting')
    url = TMDB_BASE + path + ('?' + urllib.parse.urlencode(params) if params else '')
    try:
        return _get_json(url, {'User-Agent': METADATA_USER_AGENT, 'Authorization': f'Bearer {api_key}',
                               'Accept': 'application/json'})
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        if e.code == 429:
            try:
                wait = int(e.headers.get('Retry-After'))
            except (TypeError, ValueError):
                wait = 10
            _tmdb_rate_limit_until = time.time() + wait
        raise LookupFailed(f'TMDb: HTTP {e.code}') from e
    except (OSError, ValueError) as e:
        raise LookupFailed(f'TMDb: {e}') from e


def _omdb_get(api_key, **params):
    """OMDb's reply for these parameters, or None where it has no such title. Raises
    LookupFailed if it cannot be asked (an unusable or used-up key answers 200 with an
    Error text, which is not a "not found"). The key is in the address OMDb is
    asked, so no address is ever logged."""
    if not _omdb_spend():
        raise LookupFailed('OMDb: the daily limit is reached')
    try:
        data = _get_json(OMDB_BASE + '?' + urllib.parse.urlencode({'apikey': api_key, **params}),
                         {'User-Agent': METADATA_USER_AGENT})
    except (OSError, ValueError) as e:
        raise LookupFailed(f'OMDb: {type(e).__name__}') from e
    if not isinstance(data, dict):
        raise LookupFailed('OMDb: unexpected reply')
    if data.get('Response') != 'True':
        error = str(data.get('Error', ''))
        if 'not found' in error.lower() or 'incorrect imdb id' in error.lower():
            return None  # OMDb's way of saying it has nothing under that title or id
        if 'limit' in error.lower():
            _omdb_used_up()
        raise LookupFailed(f'OMDb: {error or "no reply"}')
    return data


def _omdb_record(data, media_type):
    """OMDb's reply as a metadata dict ("N/A" and anything unusable become None)."""
    def text(key):
        v = data.get(key)
        return None if v in (None, '', 'N/A') else v

    def number(key, cast):
        try:
            return cast(text(key))
        except (TypeError, ValueError):
            return None

    return {
        'imdb_id': text('imdbID'), 'tmdb_id': None,
        'title': text('Title'), 'year': text('Year'), 'type': text('Type'),
        'imdb_rating': number('imdbRating', float), 'imdb_votes': text('imdbVotes'),
        'metascore': number('Metascore', int), 'ratings': data.get('Ratings') or [],
        'genre': text('Genre'), 'runtime': text('Runtime'), 'released': text('Released'),
        'overview': text('Plot'), 'language': text('Language'), 'country': text('Country'),
        'awards': text('Awards'), 'director': text('Director'), 'writer': text('Writer'),
        'actors': text('Actors'), 'poster': text('Poster'),
        'dvd_released': text('DVD'), 'box_office': text('BoxOffice'),
        'production': text('Production'), 'website': text('Website'),
        'total_seasons': number('totalSeasons', int),
        'source': 'omdb', 'media_type': media_type,
    }


def search_omdb(title, year=None, media_type='movie', api_key=None):
    """OMDb's best match for a title as a metadata dict, or None. Raises LookupFailed."""
    if not api_key:
        return None
    params = {'t': title, 'type': 'movie' if media_type == 'movie' else 'series', 'plot': 'full'}
    if year:
        params['y'] = year
    data = _omdb_get(api_key, **params)
    return _omdb_record(data, media_type) if data else None


def search_omdb_by_id(imdb_id, media_type='movie', api_key=None):
    """OMDb's record for an IMDb id (exact), or None. Raises LookupFailed."""
    if not api_key or not imdb_id:
        return None
    data = _omdb_get(api_key, i=imdb_id if imdb_id.startswith('tt') else 'tt' + imdb_id, plot='full')
    return _omdb_record(data, media_type) if data else None


def search_tmdb(title, year=None, media_type='movie', api_key=None):
    """TMDb's best match for a title as a metadata dict, or None. Raises LookupFailed."""
    if not api_key:
        return None
    params = {'query': title}
    if year:
        params['year'] = year
    data = _tmdb_get('/search/' + ('movie' if media_type == 'movie' else 'tv'), api_key, **params)
    results = (data or {}).get('results') or []
    if not results:
        return None
    r = results[0]
    return {
        'imdb_id': None,  # from the details
        'tmdb_id': str(r.get('id')),
        'title': r.get('title') or r.get('name'),
        'year': (r.get('release_date') or r.get('first_air_date') or '')[:4],
        'type': r.get('media_type', media_type),
        'imdb_rating': None, 'imdb_votes': None, 'metascore': None,
        'tmdb_rating': r.get('vote_average'), 'tmdb_votes': r.get('vote_count'),
        'popularity': r.get('popularity'), 'ratings': [],
        'genre': None, 'runtime': None,  # from the details
        'released': r.get('release_date') or r.get('first_air_date'),
        'overview': r.get('overview'), 'language': r.get('original_language'),
        'country': None, 'awards': None, 'director': None, 'writer': None, 'actors': None,
        'poster': f"{TMDB_IMAGE_BASE}{r['poster_path']}" if r.get('poster_path') else None,
        'total_seasons': r.get('number_of_seasons'), 'total_episodes': r.get('number_of_episodes'),
        'source': 'tmdb', 'media_type': media_type,
    }


def get_tmdb_details(tmdb_id, media_type='movie', api_key=None):
    """What a TMDb id adds to a search hit: genres, runtime, seasons, status, tagline,
    companies, countries, languages, the director and the first ten of the cast, and
    its IMDb id, in one request (credits and external ids ride along). None if TMDb
    has nothing under the id. Raises LookupFailed."""
    if not api_key or not tmdb_id:
        return None
    tmdb_type = 'movie' if media_type == 'movie' else 'tv'
    data = _tmdb_get(f'/{tmdb_type}/{tmdb_id}', api_key, append_to_response='credits,external_ids')
    if not isinstance(data, dict):
        return None
    if media_type == 'movie':
        runtime = data.get('runtime')
        imdb_id = data.get('imdb_id') or (data.get('external_ids') or {}).get('imdb_id')
    else:
        runtime = (data.get('episode_run_time') or [None])[0]
        imdb_id = (data.get('external_ids') or {}).get('imdb_id')
    credits_ = data.get('credits') or {}
    directors = [c['name'] for c in credits_.get('crew', []) if c.get('job') == 'Director' and c.get('name')]
    actors = [c['name'] for c in credits_.get('cast', [])[:10] if c.get('name')]
    return {
        'imdb_id': imdb_id or None,
        'genres': [g['name'] for g in data.get('genres', []) if g.get('name')],
        'runtime': f'{runtime} min' if runtime else None,
        'total_seasons': data.get('number_of_seasons'), 'total_episodes': data.get('number_of_episodes'),
        'status': data.get('status'), 'tagline': data.get('tagline'), 'homepage': data.get('homepage'),
        'production_companies': [c['name'] for c in data.get('production_companies', []) if c.get('name')],
        'production_countries': [c['name'] for c in data.get('production_countries', []) if c.get('name')],
        'spoken_languages': [x['english_name'] for x in data.get('spoken_languages', []) if x.get('english_name')],
        'director': ', '.join(directors) or None,
        'actors': ', '.join(actors) or None,
    }


def tmdb_chart(path, api_key):
    """The titles of one of TMDb's lists (`/trending/movie/week`, `/movie/popular`, ...) in its order, a
    page of them: [{'tmdb_id', 'title', 'year', 'poster'}] (`year` '' and `poster` None where TMDb has none).
    Raises LookupFailed if TMDb cannot be asked or does not answer with a list."""
    data = _tmdb_get(path, api_key)
    results = data.get('results') if isinstance(data, dict) else None
    if not isinstance(results, list):
        raise LookupFailed(f'TMDb: no list at {path}')
    titles = []
    for r in results:
        title = r.get('title') or r.get('name') if isinstance(r, dict) else None
        if not title or r.get('id') is None:
            continue
        titles.append({'tmdb_id': str(r['id']), 'title': title,
                       'year': (r.get('release_date') or r.get('first_air_date') or '')[:4],
                       'poster': f"{TMDB_IMAGE_BASE}{r['poster_path']}" if r.get('poster_path') else None})
    return titles


def tmdb_imdb_id(tmdb_id, media_type, api_key):
    """The IMDb id TMDb has for a title ('' if it has none or does not know the title). Raises LookupFailed."""
    data = _tmdb_get(f"/{'movie' if media_type == 'movie' else 'tv'}/{tmdb_id}/external_ids", api_key)
    return (data.get('imdb_id') if isinstance(data, dict) else None) or ''


# --- Looking a title up --------------------------------------------------------------


def _lookup(title, year, media_type, omdb_key, tmdb_key, imdb_id=None):
    """The metadata of a title from the services, or None if they have none. An IMDb id
    is asked of OMDb first: one exact request, and nothing else is needed. Raises
    LookupFailed when no service could be asked and none had an answer."""
    result = None
    failure = None
    omdb_said_none = False
    if imdb_id and omdb_key:
        try:
            result = search_omdb_by_id(imdb_id, media_type, omdb_key)
            omdb_said_none = result is None
        except LookupFailed as e:
            failure = e
        if result:
            return result
    if tmdb_key:
        try:
            result = search_tmdb(title, year, media_type, tmdb_key)
            if result:
                details = get_tmdb_details(result['tmdb_id'], media_type, tmdb_key)
                if details:
                    if details.get('genres'):
                        result['genre'] = ', '.join(details['genres'])
                    if details.get('imdb_id'):
                        result['imdb_id'] = details['imdb_id']
                    for field in DETAIL_FIELDS:
                        if details.get(field):
                            result[field] = details[field]
        except LookupFailed as e:
            failure = e
    if result is None and omdb_key and not omdb_said_none and not (imdb_id and failure):
        try:
            result = search_omdb(title, year, media_type, omdb_key)
        except LookupFailed as e:
            failure = failure or e
    elif result and omdb_key and result.get('imdb_id'):
        try:
            extra = search_omdb_by_id(result['imdb_id'], media_type, omdb_key)
        except LookupFailed as e:
            _log(f'OMDb enrichment skipped: {e}')
            extra = None
        for field in OMDB_ENRICH_FIELDS:
            if extra and extra.get(field) and not (field in ('director', 'actors') and result.get(field)):
                result[field] = extra[field]
    if result is None and failure:
        raise failure
    return result


def get_metadata(title, year=None, media_type='movie', omdb_key=None, tmdb_key=None, imdb_id=None):
    """Metadata for a title: from the cache, else from the services (see _lookup; TMDb's
    search and details, OMDb for the IMDb rating and more, or alone). The poster is
    fetched too. None if there is none, with a service's own "no such title" remembered
    for NEGATIVE_CACHE_TTL_DAYS; a lookup that could not be made (the OMDb daily limit
    included) is not remembered, nor is a missing key."""
    clean_title, parsed_year = _parse_title_year(title)
    year = year or parsed_year
    key = _make_key(clean_title, year, media_type)
    cached = _load_metadata_cache()
    for known in (f'imdb:{imdb_id}' if imdb_id else None, key):
        if known and known in cached:
            return cached[known]
    if not (omdb_key or tmdb_key) or _make_negative_key(clean_title, year, media_type, imdb_id) in cached:
        return None
    try:
        result = _lookup(clean_title, year, media_type, omdb_key, tmdb_key, imdb_id)
    except LookupFailed as e:
        _log(f'metadata lookup of {clean_title!r} failed: {e}')
        return None
    if result is None:
        _mark_negative_cache(clean_title, year, media_type, imdb_id)
        return None
    result['cached_at'] = time.time()
    found_imdb, tmdb_id = result.get('imdb_id'), result.get('tmdb_id')
    if result.get('poster'):
        _cache_poster_image(result['poster'], key, imdb_id=found_imdb, tmdb_id=tmdb_id)
    # the title's own key needs a year: without one two films of a name would share it
    title_key = _make_key(clean_title, year or (result.get('year') or '')[:4] or None, media_type)

    def remember(cache):
        if not (imdb_id and title_key.endswith(':unknown')):
            cache[title_key] = result
        if found_imdb:
            cache[f'imdb:{found_imdb}'] = result
        if tmdb_id:
            cache[f'tmdb:{tmdb_id}'] = result
    _update_metadata_cache(remember)
    return result


def refresh_metadata_cache(titles, media_types=None, omdb_key=None, tmdb_key=None, imdb_ids=None):
    """Looks up the titles that have no cached answer (a thread's job: it asks the
    network). `titles` is a list of strings, `media_types` a list of the same length or
    one type ('movie' or 'series'), `imdb_ids` a list of the same length (None or '' for
    a title without one). Titles with an IMDb id are tried first (one exact request each),
    then those with a year, and at most MAX_API_CALLS_PER_CYCLE are. A TMDb rate limit
    ends the cycle, and so does OMDb's daily limit when OMDb is all there is. Returns how
    many titles got metadata."""
    omdb_key = omdb_key if omdb_key is not None else load_omdb_api_key()
    tmdb_key = tmdb_key if tmdb_key is not None else load_tmdb_api_key()
    if not omdb_key and not tmdb_key:
        return 0
    if media_types is None:
        media_types = ['movie'] * len(titles)
    elif isinstance(media_types, str):
        media_types = [media_types] * len(titles)
    imdb_ids = list(imdb_ids) if imdb_ids else [None] * len(titles)
    items = []
    for title, mtype, imdb_id in zip(titles, media_types, imdb_ids):
        clean_title, year = _parse_title_year(title)
        items.append((bool(imdb_id), year is not None, clean_title, year, mtype, imdb_id or None))
    items.sort(key=lambda item: (not item[0], not item[1]))  # stable: an id first, then a year
    found = tried = 0
    for _has_id, _has_year, clean_title, year, mtype, imdb_id in items:
        if tried >= MAX_API_CALLS_PER_CYCLE or time.time() < _tmdb_rate_limit_until:
            break
        if not tmdb_key and omdb_requests_left() <= 0:
            break
        cache = _load_metadata_cache()
        if (_make_key(clean_title, year, mtype) in cache or (imdb_id and f'imdb:{imdb_id}' in cache)
                or _make_negative_key(clean_title, year, mtype, imdb_id) in cache):
            continue
        tried += 1
        if get_metadata(clean_title, year, mtype, omdb_key, tmdb_key, imdb_id):
            found += 1
    return found


# --- What the hover shows ---------------------------------------------------------------


def format_metadata_for_tooltip(meta):
    """Format metadata dict into a tooltip string with markup.
    All user-provided text values are escaped for safe markup insertion."""
    if not meta:
        return None

    def esc(s):
        return html.escape(str(s))

    lines = []
    if meta.get('title'):
        year = f" ({esc(meta['year'])})" if meta.get('year') else ''
        lines.append(f'<b><span size="larger">{esc(meta["title"])}{year}</span></b>')
    # Ratings
    if meta.get('imdb_rating') is not None:
        lines.append(f'⭐ IMDb: {meta["imdb_rating"]:.1f}/10')
    if meta.get('tmdb_rating') is not None:
        lines.append(f'⭐ TMDb: {meta["tmdb_rating"]:.1f}/10')
    if meta.get('metascore') is not None:
        lines.append(f'🎯 Metascore: {meta["metascore"]}/100')
    if meta.get('popularity') is not None:
        lines.append(f'📈 Popularity: {meta["popularity"]:.0f}')
    # Details
    if meta.get('genre'):
        lines.append(f'🎭 {esc(meta["genre"])}')
    if meta.get('runtime'):
        lines.append(f'⏱ {esc(meta["runtime"])}')
    if meta.get('released'):
        lines.append(f'📅 Released: {esc(meta["released"])}')
    if meta.get('language'):
        lines.append(f'🌐 Language: {esc(meta["language"])}')
    if meta.get('country'):
        lines.append(f'🌍 Country: {esc(meta["country"])}')
    if meta.get('director'):
        lines.append(f'🎬 Director: {esc(meta["director"])}')
    if meta.get('actors'):
        actors = esc(meta['actors'][:100] + ('…' if len(meta['actors']) > 100 else ''))
        lines.append(f'👥 Cast: {actors}')
    if meta.get('total_seasons'):
        lines.append(f'📺 Seasons: {meta["total_seasons"]}')
    if meta.get('total_episodes'):
        lines.append(f'📺 Episodes: {meta["total_episodes"]}')
    if meta.get('status'):
        lines.append(f'📌 Status: {esc(meta["status"])}')
    if meta.get('tagline'):
        tagline = esc(meta['tagline'][:100] + ('…' if len(meta['tagline']) > 100 else ''))
        lines.append(f'💬 "{tagline}"')
    if meta.get('overview'):
        overview = esc(meta['overview'][:300] + ('…' if len(meta['overview']) > 300 else ''))
        lines.append(f'\n{overview}')

    return '\n'.join(lines) if lines else None


def get_cached_metadata(title, media_type='movie', url=None, imdb_id=None, tmdb_id=None):
    """The cached metadata dict for a title (by IMDb id, TMDb id, then title and year,
    the year from the url if the title has none), or None. Only what is cached: it
    never goes to the network."""
    cache = _load_metadata_cache()
    for key in (f'imdb:{imdb_id}' if imdb_id else None, f'tmdb:{tmdb_id}' if tmdb_id else None):
        if key in cache:
            return cache[key]
    clean_title, year = _parse_title_year(title)
    if year is None and url:
        year = _extract_year_from_url(url)
    return cache.get(_make_key(clean_title, year, media_type))


def load_omdb_api_key():
    """omdb_key from [media] of config.conf, or None."""
    return _media_setting('omdb_key')


def load_tmdb_api_key():
    """tmdb_key (an API Read Access Token) from [media] of config.conf, or None."""
    return tmdb_key()
