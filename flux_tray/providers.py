"""The site providers of the library (docs/MEDIA-PLAN.md, section 3): finding a tracked title on a site and reading the
episodes the site lists for it. A provider is a plugin of `addons/media-plugins/` (see `mediasources.py`, which loads
them): `find(title, year, imdb_id, kind[, tmdb_id])` gives the address of the title on its site, `list_episodes(page)` its
episodes, `resolve(episode)` or `download(episode, base, progress, cancelled)` the files. Nothing here names a site, knows
GTK or the old `media.json`; what is found is kept by `library.LibraryStore`.
"""

import inspect
import re

from .log import _log
from .mediafiles import season_episode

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


def find_page(finders, title):
    """(provider name, address) of the first provider in `finders` (drivers with a `find`, see
    `MediaSources.finders`) that has the title, else None. `title` is {'type' ('movie' or 'tv'), 'title', 'year',
    'imdb_id', 'tmdb_id'}.

    The providers are asked in the order of their FIND_PRIORITY (a number, the lowest first, 100 if the plugin declares
    none; ties by name), and only those whose FIND_KINDS (a tuple of 'movie' and 'series', both if it declares none)
    include what is looked for. The TMDb id goes to a provider whose `find` takes `tmdb_id`, and to no other. A provider
    that fails, or answers with anything but an http(s) address, does not have it: its bug must not stop the others
    from being asked."""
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
            _log(f'media plugin {finder.name}: find() failed: {error!r}')
            continue
        if isinstance(url, str) and _URL_RE.fullmatch(url):
            return finder.name, url
    return None


def episode_rows(episodes):
    """What the library keeps of the episodes a provider listed (`MediaSources`' drivers give them checked, see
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
        rows.append({'id': ident, 'name': str(episode.get('title') or ident), 'season': season, 'episode': number,
                     'date': episode.get('date') or '', 'data': dict(episode)})
    return rows
