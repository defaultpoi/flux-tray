"""The library: the titles TMDb lists (the catalogs, the owner's queue list) and what the owner did with them, kept in
media.db (docs/MEDIA-PLAN.md, sections 2 to 4). No GTK here: the rules are plain functions and the store is one `db.Db`.

A title is `movie:603` or `tv:1399`, a TMDb id under a kind. A catalog is a list of titles in an order: `trending`, or
`list:<id>` (a TMDb list). The queue list is the one TMDb list the owner edits on the TMDb site; its comments carry the
words `track`, `seen` and `from S02E05`. What the owner does in the tray is kept here as a mark (`track` or `seen`),
and the queue list changes a mark only when the list itself changed since it was last read (see `queue_events`).
"""

import json
import re
import time
import unicodedata

from .tmdb import poster_url

# Appended to db.MIGRATIONS where the file is opened (app.py), after the podcasts' and the music's: never edit a script
# that has been released.
LIBRARY_MIGRATIONS = (
    """
    CREATE TABLE lib_titles (
        key TEXT PRIMARY KEY,
        type TEXT NOT NULL,
        tmdb_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        year TEXT NOT NULL DEFAULT '',
        date TEXT NOT NULL DEFAULT '',
        poster TEXT,
        overview TEXT NOT NULL DEFAULT '',
        genre_ids TEXT NOT NULL DEFAULT '[]',
        vote REAL NOT NULL DEFAULT 0,
        votes INTEGER NOT NULL DEFAULT 0,
        imdb_id TEXT,
        details TEXT,
        details_at REAL,
        omdb TEXT,
        omdb_at REAL,
        first_seen REAL NOT NULL
    ) WITHOUT ROWID;
    CREATE UNIQUE INDEX lib_titles_tmdb ON lib_titles (type, tmdb_id);
    CREATE INDEX lib_titles_imdb ON lib_titles (imdb_id);
    CREATE TABLE lib_catalogs (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL DEFAULT '',
        read REAL NOT NULL
    ) WITHOUT ROWID;
    CREATE TABLE lib_entries (
        catalog TEXT NOT NULL REFERENCES lib_catalogs (id) ON DELETE CASCADE,
        key TEXT NOT NULL REFERENCES lib_titles (key) ON DELETE CASCADE,
        pos INTEGER NOT NULL,
        moved INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (catalog, key)
    ) WITHOUT ROWID;
    CREATE INDEX lib_entries_order ON lib_entries (catalog, pos);
    CREATE TABLE lib_marks (
        key TEXT PRIMARY KEY REFERENCES lib_titles (key) ON DELETE CASCADE,
        state TEXT NOT NULL CHECK (state IN ('track', 'seen')),
        start_season INTEGER,
        start_episode INTEGER,
        changed REAL NOT NULL
    ) WITHOUT ROWID;
    CREATE TABLE lib_queue (
        key TEXT PRIMARY KEY,
        state TEXT NOT NULL,
        start_season INTEGER,
        start_episode INTEGER
    ) WITHOUT ROWID;
    """,
)

CATALOG_MAX_AGE = 6 * 3600  # a catalog is read again when it is older than this (seconds)
DETAILS_MAX_AGE = 7 * 86400  # a title's details and OMDb's ratings are asked again, when it is hovered, after this
GENRES_MAX_AGE = 30 * 86400
# TMDb's own words: its terms ask for this wherever its data is shown. (Its logo is not shown.)
TMDB_ATTRIBUTION = 'This product uses the TMDB API but is not endorsed or certified by TMDB.'

_ROW_COLUMNS = 't.key, t.type, t.tmdb_id, t.title, t.year, t.date, t.poster, t.genre_ids, t.vote, t.votes, t.imdb_id, t.omdb'
_FROM_RE = re.compile(r'\bfrom\s+s(\d{1,3})\s*e(\d{1,4})\b', re.IGNORECASE)
_WORD_RE = {word: re.compile(rf'\b{word}\b', re.IGNORECASE) for word in ('track', 'seen')}


# ---- the rules ---------------------------------------------------------------

def alphabetical(title):
    """What a title is sorted by: no capitals, no accents, no marks."""
    folded = unicodedata.normalize('NFKD', title).casefold()
    return ''.join(c for c in folded if not unicodedata.combining(c))


def parse_comment(comment):
    """What the comment of an item of the queue list says: {'state': 'track' or 'seen', 'start': (season, episode) or
    None}. `track` is what an item without a word is; `seen` beats `track` when both are there; `from S02E05` is where a
    show is to be started."""
    text = comment if isinstance(comment, str) else ''
    found = _FROM_RE.search(text)
    return {'state': 'seen' if _WORD_RE['seen'].search(text) else 'track',
            'start': (int(found.group(1)), int(found.group(2))) if found else None}


def queue_snapshot(titles, comments):
    """{key: parse_comment of its comment} for the titles of the queue list."""
    return {t['key']: parse_comment(comments.get(t['key'])) for t in titles}


def queue_events(previous, current):
    """What changed on the queue list since it was last read, as [(key, event, start)] (`previous` and `current` are
    {key: {'state', 'start'}}). Only a change is an event, so what the owner did in the tray holds while the list stays as
    it was. `track` and `seen`: a title that appears, or whose word changed; `start`: its `from` changed; `stop`: it is gone."""
    events = []
    for key, now in current.items():
        before = previous.get(key)
        if before is None or before['state'] != now['state']:
            events.append((key, now['state'], now['start']))
        elif before['start'] != now['start']:
            events.append((key, 'start', now['start']))
    events.extend((key, 'stop', None) for key in previous if key not in current)
    return events


def catalog_due(read, now):
    """True when a catalog read at `read` (None: never) is to be read again."""
    return read is None or now - read >= CATALOG_MAX_AGE or read > now  # (a clock that went back is not trusted)


def moved_places(previous_pos, pos, previous_moved):
    """How many places a title moved in its catalog since the read before, as ▲ (positive) and ▼ (negative) show it, kept
    until it moves again; 0 for one that was not in the catalog then."""
    if previous_pos is None:
        return 0
    return previous_pos - pos if previous_pos != pos else previous_moved


def _loads(text, default):
    try:
        value = json.loads(text) if text else default
    except ValueError:
        return default
    return value if isinstance(value, type(default)) else default


def genre_names(genre_ids, genres):
    """The names of the genres of a title, from its ids ({id: name}); an id that is not known is left out."""
    return [genres[g] for g in genre_ids if g in genres]


def discover_item(row, genres, today):
    """What a row of the Discover or Seen tab needs of a title: the second line `line` (kind, rating or the day it comes
    out, genres), how far it `moved`, and what the hover is asked by."""
    kind = 'movie' if row['type'] == 'movie' else 'series'
    omdb = _loads(row['omdb'], {})
    rating = omdb.get('imdb_rating') or (row['vote'] if row['votes'] else None)
    unreleased = bool(row['date']) and row['date'] > today
    names = genre_names(_loads(row['genre_ids'], []), genres)
    if unreleased:
        shown = f'📅 {row["date"]}'
    else:
        shown = f'⭐ {rating:.1f}' if rating else ''
    line = ' '.join(part for part in (kind, shown, f'🎭 {", ".join(names)}' if names else '') if part)
    return {'title': row['title'], 'type': kind, 'line': line, 'moved': row['moved'] if 'moved' in row.keys() else 0,
            'year': row['year'], 'urls': {}, 'genre': names, 'imdb_id': row['imdb_id'], 'tmdb_id': str(row['tmdb_id']),
            '_cache_key': row['key'], 'date': row['date']}


def hover_meta(row, genres):
    """The dict the hover shows (`ui.media.create_metadata_tooltip`), from a whole row of the title: what the catalog
    said, TMDb's details and OMDb's record. Whatever TMDb has wins; OMDb adds what TMDb does not have."""
    details, omdb = _loads(row['details'], {}), _loads(row['omdb'], {})
    names = details.get('genres') or genre_names(_loads(row['genre_ids'], []), genres)
    runtime = details.get('runtime')
    meta = {
        'title': row['title'], 'year': row['year'] or None, 'imdb_id': row['imdb_id'] or details.get('imdb_id'),
        'tmdb_id': str(row['tmdb_id']), 'type': 'movie' if row['type'] == 'movie' else 'series',
        'poster': poster_url(row['poster']), 'overview': row['overview'] or None, 'released': row['date'] or None,
        'genre': ', '.join(names) or None, 'runtime': f'{runtime} min' if runtime else None,
        'tmdb_rating': row['vote'] if row['votes'] else None, 'tmdb_votes': row['votes'] or None,
        'total_seasons': details.get('total_seasons'), 'total_episodes': details.get('total_episodes'),
        'tagline': details.get('tagline'), 'language': details.get('language'),
        'director': details.get('director') or omdb.get('director'), 'actors': details.get('actors') or omdb.get('actors'),
        'Rated': details.get('rated') or omdb.get('rated'),
    }
    for field in ('imdb_rating', 'imdb_votes', 'metascore', 'ratings', 'writer', 'awards', 'dvd_released', 'box_office',
                  'production', 'website'):
        meta[field] = omdb.get(field)
    return meta


def track_status(row, today_):
    """The line under a tracked title: where it is to be started (`From S02E05`), when it comes out if it has not, else
    that it is tracked. (Nothing is looked for yet: that is the watch list's, which is not the library's yet.)"""
    start = _start_of(row)
    if start:
        return f'From S{start[0]:02d}E{start[1]:02d}'
    if row['date'] and row['date'] > today_:
        return f'Out {row["date"]}'
    return 'Tracked'


def details_due(at, now):
    """True when what was asked at `at` (None: never) is to be asked again."""
    return at is None or now - at >= DETAILS_MAX_AGE or at > now


# ---- what is kept --------------------------------------------------------------

class LibraryStore:
    """The library in a `db.Db` that has `LIBRARY_MIGRATIONS`. Every method is one short transaction (or one statement),
    so it is safe from any thread, and none asks the network."""

    def __init__(self, db):
        self.db = db

    # -- titles

    def upsert_titles(self, titles, when):
        """Files titles (as `tmdb.parse_result` gives them); what is kept of one already here (its details, its OMDb
        record, its IMDb id) stays."""
        self.db.many(
            'INSERT INTO lib_titles (key, type, tmdb_id, title, year, date, poster, overview, genre_ids, vote, votes, first_seen) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (key) DO UPDATE SET title = excluded.title, '
            'year = excluded.year, date = excluded.date, poster = excluded.poster, overview = excluded.overview, '
            'genre_ids = excluded.genre_ids, vote = excluded.vote, votes = excluded.votes',
            [(t['key'], t['type'], t['tmdb_id'], t['title'], t['year'], t['date'], t['poster'], t['overview'],
              json.dumps(t['genre_ids']), t['vote'], t['votes'], when) for t in titles])

    def title(self, key):
        """The whole row of a title (with its details and OMDb record, as text), or None."""
        row = self.db.one('SELECT * FROM lib_titles WHERE key = ?', (key,))
        return dict(row) if row else None

    def set_details(self, key, details, when):
        """Keeps what TMDb said of a title (`tmdb.parse_details`), and the IMDb id in it."""
        self.db.run('UPDATE lib_titles SET details = ?, details_at = ?, imdb_id = COALESCE(?, imdb_id) WHERE key = ?',
                    (json.dumps(details), when, details.get('imdb_id'), key))

    def set_omdb(self, key, record, when):
        """Keeps what OMDb said of a title ({} where it has nothing: that is an answer too)."""
        self.db.run('UPDATE lib_titles SET omdb = ?, omdb_at = ? WHERE key = ?', (json.dumps(record), when, key))

    # -- the catalogs

    def catalog_read(self, catalog):
        """When a catalog was last read (time.time()), or None."""
        return self.db.value('SELECT read FROM lib_catalogs WHERE id = ?', (catalog,))

    def replace_catalog(self, catalog, name, titles, when, trend=True):
        """Replaces what is kept of a catalog with a new reading of it (all of it: a catalog that was not read whole is
        not given here). A title that was in the catalog before gets how far it moved (`moved_places`; none for a list,
        which does not move)."""
        with self.db.transaction():
            before = {r['key']: (r['pos'], r['moved']) for r in
                      self.db.all('SELECT key, pos, moved FROM lib_entries WHERE catalog = ?', (catalog,))}
            self.upsert_titles(titles, when)
            self.db.run('INSERT INTO lib_catalogs (id, name, read) VALUES (?, ?, ?) ON CONFLICT (id) DO UPDATE SET '
                        'name = excluded.name, read = excluded.read', (catalog, name or '', when))
            self.db.run('DELETE FROM lib_entries WHERE catalog = ?', (catalog,))
            entries = []
            for pos, title in enumerate(titles):
                old_pos, old_moved = before.get(title['key'], (None, 0))
                entries.append((catalog, title['key'], pos, moved_places(old_pos, pos, old_moved) if trend else 0))
            self.db.many('INSERT INTO lib_entries (catalog, key, pos, moved) VALUES (?, ?, ?, ?)', entries)

    def keep_catalogs(self, ids):
        """Forgets the catalogs that are not in `ids` any more (the titles stay: they may be marked)."""
        wanted = set(ids)
        for row in self.db.all('SELECT id FROM lib_catalogs'):
            if row['id'] not in wanted:
                self.db.run('DELETE FROM lib_catalogs WHERE id = ?', (row['id'],))

    def discover(self, catalogs):
        """The titles of the catalogs (ids, in order) that the owner has done nothing with, each once, the catalogs in the
        order given and each in its own order: rows with `moved`."""
        found, seen = [], set()
        for catalog in catalogs:
            rows = self.db.all(
                f'SELECT {_ROW_COLUMNS}, e.moved FROM lib_entries e JOIN lib_titles t ON t.key = e.key '
                'WHERE e.catalog = ? AND NOT EXISTS (SELECT 1 FROM lib_marks m WHERE m.key = e.key) ORDER BY e.pos', (catalog,))
            for row in rows:
                if row['key'] not in seen:
                    seen.add(row['key'])
                    found.append(row)
        return found

    def discover_count(self, catalogs):
        if not catalogs:
            return 0
        marks = ','.join('?' * len(catalogs))
        return self.db.value(f'SELECT COUNT(DISTINCT e.key) FROM lib_entries e WHERE e.catalog IN ({marks}) '
                             'AND NOT EXISTS (SELECT 1 FROM lib_marks m WHERE m.key = e.key)', tuple(catalogs), default=0)

    # -- what the owner did

    def mark(self, key, state, when, start=None):
        """Marks a title `track` or `seen` (and, for a show that is tracked, where to start). False for a title that is not
        here."""
        if self.db.value('SELECT 1 FROM lib_titles WHERE key = ?', (key,)) is None:
            return False
        season, episode = start if start and state == 'track' else (None, None)
        self.db.run('INSERT INTO lib_marks (key, state, start_season, start_episode, changed) VALUES (?, ?, ?, ?, ?) '
                    'ON CONFLICT (key) DO UPDATE SET state = excluded.state, start_season = excluded.start_season, '
                    'start_episode = excluded.start_episode, changed = excluded.changed', (key, state, season, episode, when))
        return True

    def mark_of(self, key):
        """{'state', 'start'} of a marked title, else None."""
        row = self.db.one('SELECT state, start_season, start_episode FROM lib_marks WHERE key = ?', (key,))
        return None if row is None else {'state': row['state'], 'start': _start_of(row)}

    def marked(self, state):
        """The titles marked `state`: `track` the one marked last first, `seen` in alphabetical order. Rows with `start`."""
        rows = self.db.all(f'SELECT {_ROW_COLUMNS}, m.start_season, m.start_episode, m.changed FROM lib_marks m '
                           'JOIN lib_titles t ON t.key = m.key WHERE m.state = ? ORDER BY m.changed DESC, t.key', (state,))
        if state == 'seen':
            rows = sorted(rows, key=lambda r: (alphabetical(r['title']), r['year'], r['key']))
        return rows

    def marked_count(self, state):
        return self.db.value('SELECT COUNT(*) FROM lib_marks WHERE state = ?', (state,), default=0)

    # -- the queue list

    def apply_queue(self, titles, snapshot, when):
        """Takes a new reading of the queue list (its titles, and `queue_snapshot` of them): files the titles, turns what
        changed since the reading before into marks, and keeps this reading as the one to compare the next with. Returns
        the events, [(key, event, start)]."""
        with self.db.transaction():
            self.upsert_titles(titles, when)
            previous = {r['key']: {'state': r['state'], 'start': _start_of(r)} for r in self.db.all('SELECT * FROM lib_queue')}
            events = queue_events(previous, snapshot)
            for key, event, start in events:
                if event in ('track', 'seen'):
                    self.mark(key, event, when, start)
                    continue
                now = self.mark_of(key)
                if now is None or now['state'] != 'track':
                    continue  # a title the owner stopped tracking in the tray keeps what he did
                if event == 'stop':
                    self.mark(key, 'seen', when)
                else:
                    self.mark(key, 'track', when, start)
            self.db.run('DELETE FROM lib_queue')
            self.db.many('INSERT INTO lib_queue (key, state, start_season, start_episode) VALUES (?, ?, ?, ?)',
                         [(key, v['state'], *(v['start'] or (None, None))) for key, v in snapshot.items()])
        return events

    # -- the genres

    def genres(self):
        """{id: name} as it was last read, {} before that."""
        names = self.db.get('lib_genres') or {}
        return {int(k): v for k, v in names.items()}

    def genres_read(self):
        return self.db.get('lib_genres_read')

    def set_genres(self, names, when):
        self.db.put('lib_genres', {str(k): v for k, v in names.items()})
        self.db.put('lib_genres_read', when)


def _start_of(row):
    """(season, episode) from a row with start_season and start_episode, or None."""
    if row['start_season'] is None or row['start_episode'] is None:
        return None
    return (row['start_season'], row['start_episode'])


def today():
    return time.strftime('%Y-%m-%d')
