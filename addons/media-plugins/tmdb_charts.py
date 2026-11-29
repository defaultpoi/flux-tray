"""TMDb chart media plugin for flux-tray: what is trending this week or popular on TMDb, as sources
of the discovery list (`discovery=tmdb-charts:trending-movie movie, tmdb-charts:trending-tv series`).

It needs the `tmdb_key` of [media] (TMDb's API Read Access Token). Each title is given with the IMDb id TMDb
has for it, so that a film that IMDb's charts list too is one row, and with its TMDb poster.
"""

from flux_tray.config import tmdb_key
from flux_tray.metadata import tmdb_chart, tmdb_imdb_id

NAME = 'tmdb-charts'
ORDER = 'newest'

# chart -> (TMDb's list, the kind of title it lists)
_CHARTS = {
    'trending-movie': ('/trending/movie/week', 'movie'),
    'trending-tv': ('/trending/tv/week', 'tv'),
    'popular-movie': ('/movie/popular', 'movie'),
    'popular-tv': ('/tv/popular', 'tv'),
}
_CHART_TITLES = {
    'trending-movie': 'TMDb Trending Movies',
    'trending-tv': 'TMDb Trending TV Shows',
    'popular-movie': 'TMDb Popular Movies',
    'popular-tv': 'TMDb Popular TV Shows',
}
_PAGE = {'movie': 'https://www.themoviedb.org/movie/', 'tv': 'https://www.themoviedb.org/tv/'}

_imdb_ids = {}  # (kind, TMDb id) -> IMDb id or '' (TMDb has none): kept while the app runs, so a check asks only for new titles


def _chart_name(source):
    return source.split(':', 1)[1] if source.startswith(NAME + ':') else source


def matches(source):
    """True for `tmdb-charts:<chart>` with a chart this plugin knows."""
    return source.startswith(NAME + ':') and _chart_name(source) in _CHARTS


def list_episodes(source):
    """Return (title, episodes) for a TMDb chart: `trending-movie`, `trending-tv`, `popular-movie` or `popular-tv`
    (the app takes the plugin's name off the line before it calls this; the full form is accepted too).

    Episodes are dicts, in the order of the chart:
      - id: the IMDb id (`tt...`) where TMDb has one, else the title's TMDb page
      - title, year, url (the title's TMDb page), image (its TMDb poster, if it has one), ref (the chart)
    Raises ValueError for a chart that is not known or no `tmdb_key`, and LookupFailed (what TMDb said, no key
    in it) when TMDb cannot be asked: the chart is then left as it was.
    """
    name = _chart_name(source)
    if name not in _CHARTS:
        raise ValueError(f'unknown TMDb chart: {name} (one of {", ".join(_CHARTS)})')
    key = tmdb_key()
    if not key:
        raise ValueError('tmdb_key is not set in [media]')
    path, kind = _CHARTS[name]
    episodes = []
    for entry in tmdb_chart(path, key):
        ident = (kind, entry['tmdb_id'])
        if ident not in _imdb_ids:
            _imdb_ids[ident] = tmdb_imdb_id(entry['tmdb_id'], kind, key)
        page = _PAGE[kind] + entry['tmdb_id']
        episodes.append({'id': _imdb_ids[ident] or page, 'title': entry['title'], 'date': '', 'url': page,
                         'year': entry['year'], 'image': entry['poster'], 'ref': name})
    return _CHART_TITLES[name], episodes
