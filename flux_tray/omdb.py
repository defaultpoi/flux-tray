"""OMDb for the library: the IMDb rating and what TMDb does not have, asked once per title by its IMDb id (docs/MEDIA-PLAN.md,
sections 3 and 8). Standard library only, and no GTK.

The key is in the address OMDb is asked, so no address is ever logged and an error says what kind of failure it was, not
where. The daily limit (the free key's 1000) is counted in the db, so a restart does not forget it, and OMDb saying the
limit is reached ends the day whatever the count was.
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .tmdb import API_USER_AGENT

OMDB_URL = 'https://www.omdbapi.com/'
MAX_OMDB_REPLY = 200_000  # bytes: one title is a few kilobytes
OMDB_TIMEOUT = 10  # seconds
# What OMDb adds to a title (TMDb's own director and cast stay; the rest of what OMDb says, TMDb says better).
OMDB_FIELDS = ('imdb_rating', 'imdb_votes', 'metascore', 'ratings', 'rated', 'director', 'writer', 'actors', 'awards',
               'dvd_released', 'box_office', 'production', 'website')


class OmdbError(Exception):
    """OMDb could not be asked, or its reply was unusable: no verdict on the title (a key it refuses or a used-up limit
    answers 200 with an Error text, which is not a "not found")."""


class OmdbTitleError(OmdbError):
    """OMDb could not get this one title ("Error getting data.", which it says of a very new IMDb id): no verdict on
    it, nothing to keep, but nothing wrong with OMDb or the key, so asking about another title may well work."""


class OmdbQuota:
    """The requests made to OMDb today, kept in the db (`db.Db.get` and `put`) under one key. The day is UTC's: OMDb
    does not say whose its own is."""

    KEY = 'omdb_quota'

    def __init__(self, db, limit):
        self.db = db
        self.limit = limit  # a function: the limit in config.conf as it is now

    @staticmethod
    def _day():
        return time.strftime('%Y-%m-%d', time.gmtime())

    def _used(self):
        data = self.db.get(self.KEY) or {}
        used = data.get('used')
        return used if data.get('day') == self._day() and isinstance(used, int) else 0

    def left(self):
        return max(0, self.limit() - self._used())

    def spend(self):
        """Counts a request against today's limit. False, with nothing counted, when the limit is reached."""
        used = self._used()
        if used >= self.limit():
            return False
        self.db.put(self.KEY, {'day': self._day(), 'used': used + 1})
        return True

    def used_up(self):
        """OMDb says the limit is reached, whatever the count was: no more today."""
        self.db.put(self.KEY, {'day': self._day(), 'used': max(self.limit(), self._used())})


def omdb_record(data):
    """OMDb's reply as {field: value} for the OMDB_FIELDS ("N/A" and anything unusable are left out)."""
    def text(key):
        value = data.get(key)
        return None if value in (None, '', 'N/A') else value

    def number(key, cast):
        try:
            return cast(text(key))
        except (TypeError, ValueError):
            return None

    ratings = [r for r in data.get('Ratings') or [] if isinstance(r, dict) and r.get('Source') and r.get('Value')]
    record = {'imdb_rating': number('imdbRating', float), 'imdb_votes': text('imdbVotes'),
              'metascore': number('Metascore', int), 'ratings': ratings, 'rated': text('Rated'),
              'director': text('Director'), 'writer': text('Writer'), 'actors': text('Actors'), 'awards': text('Awards'),
              'dvd_released': text('DVD'), 'box_office': text('BoxOffice'), 'production': text('Production'),
              'website': text('Website')}
    return {k: v for k, v in record.items() if v not in (None, [])}


def read_omdb(key, imdb_id, quota):
    """The OMDB_FIELDS of a title by its IMDb id: a dict, empty where OMDb has no such title (that is an answer, to be
    kept), or raises OmdbError (nothing to keep). One request, counted in `quota`."""
    if not quota.spend():
        raise OmdbError('OMDb: the daily limit is reached')
    url = OMDB_URL + '?' + urllib.parse.urlencode({'apikey': key, 'i': imdb_id})
    try:
        request = urllib.request.Request(url, headers={'User-Agent': API_USER_AGENT})
        with urllib.request.urlopen(request, timeout=OMDB_TIMEOUT) as response:
            body = response.read(MAX_OMDB_REPLY + 1)
        if len(body) > MAX_OMDB_REPLY:
            raise OmdbError('OMDb: reply too large')
        data = json.loads(body.decode('utf-8'))
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        raise OmdbError(f'OMDb: HTTP {code}') from None
    except (OSError, ValueError) as error:
        raise OmdbError(f'OMDb: {type(error).__name__}') from error
    if not isinstance(data, dict):
        raise OmdbError('OMDb: unexpected reply')
    if data.get('Response') != 'True':
        error = str(data.get('Error', ''))
        if 'not found' in error.lower() or 'incorrect imdb id' in error.lower():
            return {}
        if 'limit' in error.lower():
            quota.used_up()
        if 'error getting data' in error.lower():
            raise OmdbTitleError(f'OMDb: {error}')
        raise OmdbError(f'OMDb: {error or "no reply"}')
    return omdb_record(data)
