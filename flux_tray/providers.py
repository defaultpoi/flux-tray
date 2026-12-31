"""The site providers of the library (docs/MEDIA-PLAN.md, section 3): loading them, finding a tracked title on a site and
reading the episodes the site lists for it. A provider is a plugin of `addons/providers/` (a Python module):
    find(title, year, imdb_id, kind[, tmdb_id]) -> the address of the title on its site, or None
    list_episodes(page)  -> (title, [episode, ...])   required; oldest first
    resolve(episode)     -> {'video': {'url', 'ext'}, 'subs': [{'url', 'ext', 'lang'}]}   optional; or, for a site whose
                            player only a person in a browser window can get through, {'browser': {'page', 'referer',
                            'match', 'ext'}, 'subs': [...]} (`normalize_resolution`)
    download(episode, base, progress, cancelled) -> {'video': path, 'subs': [paths]}   optional
and the optional NAME attribute. See "Media plugins" in the README. Nothing here names a site or knows GTK; what is found is
kept by `library.LibraryStore`.
"""

import importlib.util
import inspect
import os
import re
import sys
import threading
import urllib.parse

from .hls import DEFAULT_EXTENSION, FORMATS, is_hls
from .log import _log
from .mediafiles import season_episode

_NAME_RE = re.compile(r'[a-z][a-z0-9_-]*')
_DATE_RE = re.compile(r'\d{4}-\d{2}-\d{2}')

KINDS = ('movie', 'series')
DEFAULT_FIND_PRIORITY = 100
_URL_RE = re.compile(r'https?://\S+')


def provider_kind(kind):
    """What the plugins call a title's kind: 'movie' or 'series' (TMDb's is 'movie' or 'tv')."""
    return 'movie' if kind == 'movie' else 'series'


def _accepts(function, name):
    """True when `function` can be called with the keyword `name` (a parameter of that name, or `**kwargs`)."""
    try:
        parameters = inspect.signature(function).parameters.values()
    except (TypeError, ValueError):
        return False
    return any((p.name == name and p.kind != p.POSITIONAL_ONLY) or p.kind == p.VAR_KEYWORD for p in parameters)


_find_failing = {}  # provider name -> the kind of failure (exception class name) its `find` is in, as last logged


def find_page(finders, title):
    """(provider name, address) of the first provider in `finders` (drivers with a `find`, see
    `Providers.finders`) that has the title, else None. `title` is {'type' ('movie' or 'tv'), 'title', 'year',
    'imdb_id', 'tmdb_id'}.

    The providers are asked in the order of their FIND_PRIORITY (a number, the lowest first, 100 if the plugin declares
    none; ties by name), and only those whose FIND_KINDS (a tuple of 'movie' and 'series', both if it declares none)
    include what is looked for. The TMDb id goes to a provider whose `find` takes `tmdb_id`, and to no other. A provider
    that fails, or answers with anything but an http(s) address, does not have it: its bug must not stop the others
    from being asked. A failure is logged once, until the provider answers again (`_find_failing`)."""
    kind = provider_kind(title['type'])

    def priority(finder):
        value = getattr(finder.module, 'FIND_PRIORITY', DEFAULT_FIND_PRIORITY)
        return (value if isinstance(value, (int, float)) and not isinstance(value, bool) else DEFAULT_FIND_PRIORITY, finder.name)

    def handles(finder):
        kinds = getattr(finder.module, 'FIND_KINDS', KINDS)
        return kind in kinds if isinstance(kinds, (tuple, list, set, frozenset)) else True

    for finder in sorted((f for f in finders if handles(f)), key=priority):
        arguments = {'title': title['title'], 'year': title.get('year') or None, 'imdb_id': title.get('imdb_id'), 'kind': kind}
        if _accepts(finder.module.find, 'tmdb_id'):
            arguments['tmdb_id'] = title.get('tmdb_id')
        try:
            url = finder.module.find(**arguments)
        except Exception as error:
            # said once for an outage, not once for each title at every check; again when the kind of failure changes
            if _find_failing.get(finder.name) != type(error).__name__:
                _find_failing[finder.name] = type(error).__name__
                _log(f'media plugin {finder.name}: find() failed: {error!r} (not said again until it works)')
            continue
        if _find_failing.pop(finder.name, None):
            _log(f'media plugin {finder.name}: find() works again')
        if isinstance(url, str) and _URL_RE.fullmatch(url):
            return finder.name, url
    return None


def episode_rows(episodes):
    """What the library keeps of the episodes a provider listed (`Providers`' providers give them checked, see
    `normalize_episodes`): [{'id', 'name', 'season', 'episode', 'date', 'data'}], each id once. `data` is the whole episode as
    the provider gave it, which is what it is asked to resolve or download later. A season and an episode the provider did
    not give are read from the title ('S01E05' or '1x05') where it carries them."""
    rows, seen = [], set()
    for episode in episodes:
        ident = episode.get('id')
        if not isinstance(ident, str) or not ident or ident in seen:
            continue
        seen.add(ident)
        season, number = episode.get('season'), episode.get('episode')
        if not all(isinstance(n, int) and not isinstance(n, bool) for n in (season, number)):
            season, number = season_episode(episode.get('title'))
        unnamed = '' if season is not None and number is not None else ident  # the number is enough to show
        rows.append({'id': ident, 'name': str(episode.get('title') or unnamed), 'season': season, 'episode': number,
                     'date': episode.get('date') or '', 'data': dict(episode)})
    return rows


# ---- what a plugin returns, checked, and the plugins themselves ---------------------------------

class NoProvider(Exception):
    """No driver handles a source, or an episode's driver is no longer there."""


def normalize_saved(saved):
    """What a driver's download() returned, checked: {'video': a file that exists,
    'subs': [paths]}. Raises ValueError for anything else."""
    video = saved.get('video') if isinstance(saved, dict) else None
    if not isinstance(video, str) or not os.path.isfile(video):
        raise ValueError('the download did not leave the video file where it said')
    subs = saved.get('subs')
    return {'video': video, 'subs': [s for s in subs if isinstance(s, str) and os.path.isfile(s)] if isinstance(subs, list) else []}


def _extension(url, fallback='.mp4'):
    extension = os.path.splitext(urllib.parse.urlparse(url).path)[1].lower()
    return extension if re.fullmatch(r'\.[a-z0-9]{1,5}', extension) else fallback


def _clean_headers(headers):
    """The request headers a driver asked for, as {str: str}; anything else is dropped."""
    if not isinstance(headers, dict):
        return {}
    return {k: v for k, v in headers.items() if isinstance(k, str) and isinstance(v, str) and k and '\n' not in k + v}


def _clean_subs(subs):
    clean = []
    for sub in subs if isinstance(subs, list) else []:
        if isinstance(sub, dict) and isinstance(sub.get('url'), str) and sub['url']:
            ext = sub.get('ext') if isinstance(sub.get('ext'), str) and sub['ext'].startswith('.') else _extension(sub['url'], '.srt')
            lang = sub.get('lang') if isinstance(sub.get('lang'), str) and sub['lang'] else None
            entry = {'url': sub['url'], 'ext': ext, 'lang': lang}
            headers = _clean_headers(sub.get('headers'))
            if headers:
                entry['headers'] = headers
            clean.append(entry)
    return clean


def normalize_files(files):
    """What a driver's resolve() returned, checked: {'video': {'url', 'ext', and
    'headers' if any}, 'subs': [...]}. An HLS video gets .mkv unless it asked for .ts
    or .mp4. Raises ValueError for anything without a video url."""
    video = files.get('video') if isinstance(files, dict) else None
    url = video.get('url') if isinstance(video, dict) else None
    if not isinstance(url, str) or not url:
        raise ValueError("resolve() must return {'video': {'url': ...}, 'subs': [...]}")
    ext = video.get('ext') if isinstance(video.get('ext'), str) and video['ext'].startswith('.') else None
    if is_hls(url):
        ext = ext if ext in FORMATS else DEFAULT_EXTENSION
    else:
        ext = ext or _extension(url)
    clean = {'url': url, 'ext': ext}
    headers = _clean_headers(video.get('headers'))
    if headers:
        clean['headers'] = headers
    return {'video': clean, 'subs': _clean_subs(files.get('subs'))}


BROWSER_MATCH = r'\.m3u8'  # what the stream's address looks like, when a provider does not say


def _browser_request(browser):
    """What a provider's 'browser' asked for, checked: {'page', 'match', and 'referer' and 'ext' if any}. A page that is not an
    http(s) address, or a `match` that is not a regular expression, raises ValueError: neither can be mended without
    guessing what the provider meant. An unusable `referer` is dropped, like a header, and so is an `ext` that does not
    start with a dot: it is the extension the video is to be saved with, as a video's own `ext` is (`normalize_files`)."""
    if not isinstance(browser, dict):
        raise ValueError("resolve()'s 'browser' must be {'page': an http(s) address, ...}")
    page = browser.get('page')
    if not isinstance(page, str) or not _URL_RE.fullmatch(page):
        raise ValueError("resolve()'s 'browser' needs a 'page' that is an http(s) address")
    match = browser.get('match')
    if match is None:
        match = BROWSER_MATCH
    try:
        if not isinstance(match, str) or not match:
            raise TypeError
        re.compile(match)
    except (TypeError, re.error):
        raise ValueError("resolve()'s 'browser' has a 'match' that is not a regular expression") from None
    request = {'page': page, 'match': match}
    referer = browser.get('referer')
    if isinstance(referer, str) and _URL_RE.fullmatch(referer):
        request['referer'] = referer
    ext = browser.get('ext')
    if isinstance(ext, str) and ext.startswith('.'):
        request['ext'] = ext
    return request


def normalize_resolution(result):
    """What a driver's resolve() returned, checked: ('files', what `normalize_files` gives) for a video the app can
    download, or ('browser', {'page', 'match', 'subs', and 'referer' and 'ext' if any}) for a provider that asks for a browser
    window on its player, in which the owner presses play (docs/BROWSER-STREAM-PLAN.md). When both a 'video' and a
    'browser' are given the video is used: what it already has needs no window. Raises ValueError for anything with
    neither."""
    if isinstance(result, dict) and result.get('video') is not None:
        return 'files', normalize_files(result)
    if isinstance(result, dict) and result.get('browser') is not None:
        request = _browser_request(result['browser'])
        request['subs'] = _clean_subs(result.get('subs'))
        return 'browser', request
    raise ValueError("resolve() must return {'video': {'url': ...}, 'subs': [...]} or {'browser': {'page': ...}, 'subs': [...]}")


def normalize_episodes(driver_name, result):
    """(title, episodes) from whatever a driver's list_episodes returned, with every
    episode checked: a string id that is unique in the source, a title, a date as
    YYYY-MM-DD or empty, a media url with an extension and subtitles when given.
    Episodes that cannot be used are dropped; a result of the wrong shape raises."""
    try:
        title, episodes = result
        episodes = list(episodes)
    except (TypeError, ValueError):
        raise ValueError(f'{driver_name}: list_episodes must return (title, [episodes])') from None
    clean, seen = [], set()
    for entry in episodes:
        if not isinstance(entry, dict) or entry.get('id') in (None, ''):
            continue
        ident = str(entry['id'])
        if ident in seen:
            continue
        seen.add(ident)
        episode = dict(entry)
        episode['id'] = ident
        numbered = all(isinstance(entry.get(k), int) for k in ('season', 'episode'))
        episode['title'] = str(entry.get('title') or ('' if numbered else ident))
        date = str(entry.get('date') or '')[:10]
        episode['date'] = date if _DATE_RE.fullmatch(date) else ''
        episode['driver'] = driver_name
        url = entry.get('url')
        if isinstance(url, str) and url:
            ext = entry.get('ext') if isinstance(entry.get('ext'), str) and entry['ext'].startswith('.') else _extension(url)
            episode['ext'] = ext
        else:
            episode.pop('url', None)
            episode.pop('ext', None)
        episode['subs'] = _clean_subs(entry.get('subs'))
        for key in ('season', 'episode'):  # whole numbers, or left for the title to say
            if not isinstance(entry.get(key), int) or isinstance(entry.get(key), bool):
                episode.pop(key, None)
        clean.append(episode)
    return str(title or ''), clean


class Provider:
    """A plugin module or built-in namespace with its name, order and optional parts."""

    def __init__(self, name, module):
        self.name = name
        self.module = module
        self.resolve = getattr(module, 'resolve', None)
        self.download = getattr(module, 'download', None)

    def list_episodes(self, source):
        return normalize_episodes(self.name, self.module.list_episodes(source))


class Providers:
    """The providers in force: the plugins found in the plugin folders."""

    def __init__(self, plugin_dir):
        """`plugin_dir` is a folder or a list of folders. When two have a file of one name, the later
        one's is the plugin: the built-in plugins first, then the person's own, who can so replace one."""
        self.plugin_dirs = [plugin_dir] if isinstance(plugin_dir, (str, os.PathLike)) else list(plugin_dir)
        self.plugin_dir = self.plugin_dirs[0]
        self.errors = {}  # plugin file -> why it could not be loaded
        self._plugins = {}  # file name -> (mtime, Driver or None)
        self._lock = threading.Lock()

    # ---- the plugin folder ---------------------------------------------------

    def refresh(self):
        """Loads new plugin files and reloads changed ones; forgets removed ones."""
        with self._lock:
            found = {}  # file name -> path; a later folder's file of the same name replaces an earlier one's
            for folder in self.plugin_dirs:
                try:
                    for name in sorted(os.listdir(folder)):
                        path = os.path.join(folder, name)
                        if name.endswith('.py') and not name.startswith(('_', '.')) and os.path.isfile(path):
                            found[name] = path
                except OSError:
                    continue
            for gone in set(self._plugins) - set(found):
                del self._plugins[gone]
                self.errors.pop(gone, None)
            for name in sorted(found):
                path = found[name]
                try:
                    stamp = (path, os.stat(path).st_mtime_ns)
                except OSError:
                    continue
                if name in self._plugins and self._plugins[name][0] == stamp:
                    continue
                driver = self._load(name, path)
                self._plugins[name] = (stamp, driver)

    def _load(self, name, path):
        stem = name[:-3]
        module_name = 'flux_tray_media_plugin_' + re.sub(r'\W', '_', stem)
        sys.modules.pop(module_name, None)
        try:
            spec = importlib.util.spec_from_file_location(module_name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)
            if not callable(getattr(module, 'list_episodes', None)):
                raise ValueError('it has no list_episodes(source) function')
            for optional in ('resolve', 'download', 'find'):
                if hasattr(module, optional) and not callable(getattr(module, optional)):
                    raise ValueError(f'{optional} is not a function')
            declared = getattr(module, 'NAME', None)
            driver_name = declared if isinstance(declared, str) and _NAME_RE.fullmatch(declared) else stem.lower()
            if not _NAME_RE.fullmatch(driver_name):
                raise ValueError(f'{driver_name!r} cannot be used as a name: start with a letter, then letters, digits, - or _')
        except Exception as error:
            sys.modules.pop(module_name, None)
            self.errors[name] = f'{type(error).__name__}: {error}'
            _log(f'media plugin {name} not loaded: {self.errors[name]}')
            return None
        self.errors.pop(name, None)
        return Provider(driver_name, module)

    # ---- choosing a driver ---------------------------------------------------

    def providers(self):
        plugins = [driver for _stamp, driver in (self._plugins[n] for n in sorted(self._plugins)) if driver]
        return plugins

    def by_name(self, name):
        return next((d for d in self.providers() if d.name == name), None)

    def finders(self):
        """Plugins that implement find(title, year, imdb_id, kind): the address of a title on
        their site, or None (see find_page)."""
        return [driver for driver in self.providers() if callable(getattr(driver.module, 'find', None))]

    def problems(self):
        """Why plugins failed to load, for an error message; '' when all loaded."""
        if not self.errors:
            return ''
        return ' (plugins not loaded: ' + '; '.join(f'{n}: {e}' for n, e in sorted(self.errors.items())) + ')'

    def provider_of(self, episode):
        """The provider an episode was listed by. Raises NoProvider when it is gone, e.g. a removed plugin."""
        name = episode.get('driver')
        driver = self.by_name(name)
        if driver is None:
            raise NoProvider(f'the {name} source plugin is not loaded' + self.problems())
        return driver
