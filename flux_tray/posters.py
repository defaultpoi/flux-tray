"""The poster cache: the posters the hover shows, kept in posters/ beside config.conf, with an index (index.json) that
says which title a file is of and when it was cached. A poster is found by its TMDb id, its IMDb id, or its title and
year. Posters are replaced whole (fileutil.write_atomic), one thread at a time, and the index is re-read only when its
file changed. Standard library only.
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

from .constants import CONFIG_DIR
from .fileutil import write_atomic
from .log import _log


POSTER_CACHE_DIR = Path(CONFIG_DIR) / 'posters'
POSTER_CACHE_TTL_DAYS = 90
MAX_POSTER_BYTES = 5_000_000

# A browser-like User-Agent, sent with every poster download (image hosts refuse programs). A choice made on purpose;
# leave it as it is.
POSTER_USER_AGENT = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'

_cache_lock = threading.RLock()
_memo = {}  # file path -> ((mtime_ns, size), parsed JSON), so an unchanged file is not read again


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
        req = urllib.request.Request(poster_url, headers={'User-Agent': POSTER_USER_AGENT})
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
