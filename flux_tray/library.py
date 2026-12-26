"""The library: the titles TMDb lists (the catalogs, the owner's queue list) and what the owner did with them, kept in
media.db (docs/MEDIA-PLAN.md, sections 2 to 4). No GTK here: the rules are plain functions and the store is one `db.Db`.

A title is `movie:603` or `tv:1399`, a TMDb id under a kind. A catalog is a list of titles in an order: `trending`, or
`list:<id>` (a TMDb list). The queue list is the one TMDb list the owner edits on the TMDb site; its comments carry the
words `track`, `seen` and `from S02E05`. What the owner does in the tray is kept here as a mark (`track` or `seen`),
and the queue list changes a mark only when the list itself changed since it was last read (see `queue_events`).
"""

import datetime as _dt
import json
import os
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
    # Following a tracked title (R5): what TMDb says of its seasons, which site has it, and its episodes.
    """
    CREATE TABLE lib_follow (
        key TEXT PRIMARY KEY REFERENCES lib_titles (key) ON DELETE CASCADE,
        status TEXT NOT NULL DEFAULT '',
        next_air TEXT NOT NULL DEFAULT '',
        seasons TEXT NOT NULL DEFAULT '[]',
        asked REAL,
        provider TEXT,
        page TEXT,
        page_title TEXT NOT NULL DEFAULT '',
        looked REAL,
        remove_at REAL
    ) WITHOUT ROWID;
    CREATE TABLE lib_episodes (
        title TEXT NOT NULL REFERENCES lib_titles (key) ON DELETE CASCADE,
        id TEXT NOT NULL,
        name TEXT NOT NULL DEFAULT '',
        season INTEGER,
        episode INTEGER,
        date TEXT NOT NULL DEFAULT '',
        pos INTEGER NOT NULL,
        data TEXT NOT NULL DEFAULT '{}',
        new INTEGER NOT NULL DEFAULT 0,
        skipped INTEGER NOT NULL DEFAULT 0,
        gone INTEGER NOT NULL DEFAULT 0,
        played REAL,
        resume REAL,
        video TEXT,
        subs TEXT NOT NULL DEFAULT '[]',
        PRIMARY KEY (title, id)
    ) WITHOUT ROWID;
    CREATE INDEX lib_episodes_order ON lib_episodes (title, gone, pos);
    """,
    # The original language of a title (TMDb's code): Discover hides the foreign titles of trending that IMDb rates low.
    """
    ALTER TABLE lib_titles ADD COLUMN lang TEXT;
    """,
    # Favourite films (docs/FAVOURITES-PLAN.md, F1): a flag on a film, whichever place it sits in; when it was favourited, and
    # when and how often it was replayed.
    """
    CREATE TABLE lib_favourites (
        key TEXT PRIMARY KEY REFERENCES lib_titles (key) ON DELETE CASCADE,
        added REAL NOT NULL,
        last_played REAL,
        plays INTEGER NOT NULL DEFAULT 0
    ) WITHOUT ROWID;
    """,
    # The grace period is gone (docs/FAVOURITE-SAVE-PLAN.md, S1): a film that was waiting to be removed goes to Seen now, as
    # one watched through does, and its file stays. `lib_follow.remove_at` is not read any more.
    """
    UPDATE lib_marks SET state = 'seen' WHERE state = 'track' AND key IN (SELECT key FROM lib_follow WHERE remove_at IS NOT NULL);
    DELETE FROM lib_episodes WHERE title IN (SELECT key FROM lib_follow WHERE remove_at IS NOT NULL)
        AND title NOT IN (SELECT key FROM lib_favourites);
    DELETE FROM lib_follow WHERE remove_at IS NOT NULL AND key NOT IN (SELECT key FROM lib_favourites);
    """,
    # When a title was last watched, for Seen's order (FAVOURITE-SAVE-PLAN, S4). A tracked title gets what its episodes
    # say; one that is in Seen already has no time.
    """
    ALTER TABLE lib_marks ADD COLUMN watched REAL;
    UPDATE lib_marks SET watched = (SELECT MAX(played) FROM lib_episodes e WHERE e.title = lib_marks.key AND e.played > 0)
        WHERE state = 'track';
    """,
    # A title whose film, or whose newest episodes, a site has without subtitles yet.
    """
    ALTER TABLE lib_follow ADD COLUMN no_subs INTEGER NOT NULL DEFAULT 0;
    """,
)

CATALOG_MAX_AGE = 6 * 3600  # a catalog is read again when it is older than this (seconds)
DETAILS_MAX_AGE = 7 * 86400  # a title's details and OMDb's ratings are asked again, when it is hovered, after this
GENRES_MAX_AGE = 30 * 86400
DAY = 86400
WEEK = 7 * DAY
# The IMDb rating of every title Find lists is asked in the background (the owner chose a day, 2026-12-12), so that the stars of a
# row, a minimum of stars and the sort are IMDb's. A pass asks about at most OMDB_PASS_MAX titles and leaves OMDB_RESERVE of the
# day's requests for the hover.
OMDB_MAX_AGE = DAY
OMDB_PASS_MAX = 100
OMDB_RESERVE = 100
ENDED = ('Ended', 'Canceled')  # TMDb's `status` of a show that will not have another episode
NEAR_BEFORE, NEAR_AFTER = 1, 3  # the days around the air date of the next episode in which a site is asked at every check
NO_COPY_WAIT = 6 * 3600  # a film a site has a page for but no HD copy of yet is asked about again after this
# TMDb's own words: its terms ask for this wherever its data is shown. (Its logo is not shown.)
TMDB_ATTRIBUTION = 'This product uses the TMDB API but is not endorsed or certified by TMDB.'
# What Discover asks of a title in the trending catalog that is not in one of these languages (its original one): IMDb's rating
# and votes, at least; until OMDb has said, it is not listed. The lists the owner names in [catalogs] are not asked this: he
# chose what is in them.
DISCOVER_LANGUAGES = ('ro', 'en')
DISCOVER_MIN_RATING = 8.0
DISCOVER_MIN_VOTES = 10_000
FILTERED_CATALOG = 'trending'
SEARCH_CATALOG = 'search'  # what Find's search box found, one search at a time; not one of the `[catalogs]`, and never rated in the background

_ROW_COLUMNS = 't.key, t.type, t.tmdb_id, t.title, t.year, t.date, t.poster, t.genre_ids, t.vote, t.votes, t.imdb_id, t.omdb, t.lang'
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


def rating_due(at, now):
    """True when the IMDb rating asked at `at` (None: never) is to be asked again by the background pass: after a day."""
    return at is None or now - at >= OMDB_MAX_AGE or at > now


def omdb_reserve(limit):
    """How many of a day's `limit` requests the background pass leaves for the hover: OMDB_RESERVE, or a tenth of a smaller limit."""
    return min(OMDB_RESERVE, limit // 10)


def omdb_limit_notice(left, limit, waiting):
    """What Find says when the day's requests to OMDb are used: `left` of the `limit` are left and `waiting` titles were not asked
    for by the last pass because of it. None while there is no reason, and with a limit of 0 (the owner asked for no requests)."""
    if limit <= 0:
        return None
    if left <= 0:
        return "OMDb's limit for today is reached: IMDb ratings are asked again after midnight UTC."
    if waiting and left <= omdb_reserve(limit):
        return (f"OMDb's limit for today is nearly used: the IMDb ratings of {waiting} "
                f"title{'' if waiting == 1 else 's'} are asked again after midnight UTC.")
    return None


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


def is_foreign(language):
    """True for a title whose original language (TMDb's code) is known and is neither Romanian nor English."""
    return bool(language) and language.lower() not in DISCOVER_LANGUAGES


def parse_votes(text):
    """The number in OMDb's `imdbVotes` ('1,234,567'), None for anything that is not one."""
    if isinstance(text, int) and not isinstance(text, bool):
        return text
    digits = text.replace(',', '') if isinstance(text, str) else ''
    return int(digits) if digits.isdigit() else None


def hidden_in_discover(row):
    """True for a title of the trending catalog that Discover does not list: one in neither Romanian nor English unless its
    IMDb record says at least 8.0 from at least 10,000 votes. So a title OMDb has not answered for yet is not listed (the
    owner chose hidden until known, 2026-12-11, and with no `omdb_key` that is every such title), and neither is one OMDb
    has no rating for or does not know. A title with no known language is listed. `row` has `lang` and `omdb` (the record
    as text, None for never asked)."""
    if not is_foreign(row['lang']):
        return False
    omdb = _loads(row['omdb'], {})
    rating, votes = omdb.get('imdb_rating'), parse_votes(omdb.get('imdb_votes'))
    return not (isinstance(rating, (int, float)) and rating >= DISCOVER_MIN_RATING
                and votes is not None and votes >= DISCOVER_MIN_VOTES)


def discover_item(row, genres, today):
    """What a row of the Discover or Seen tab needs of a title: the second line `line` (the day it comes out or the rating,
    then the genres; the kind is the tag in front of it), the `stars` that line shows (None while it shows none), how far
    it `moved`, and what the hover is asked by."""
    kind = 'movie' if row['type'] == 'movie' else 'series'
    omdb = _loads(row['omdb'], {})
    rating = omdb.get('imdb_rating') or (row['vote'] if row['votes'] else None)
    unreleased = bool(row['date']) and row['date'] > today
    names = genre_names(_loads(row['genre_ids'], []), genres)
    stars = None if unreleased or not rating else float(f'{rating:.1f}')  # as the row shows it: 6.96 is 7.0
    if unreleased:
        shown = f'📅 {row["date"]}'
    else:
        shown = f'⭐ {rating:.1f}' if rating else ''
    line = ' '.join(part for part in (shown, f'🎭 {", ".join(names)}' if names else '') if part)
    return {'title': row['title'], 'type': kind, 'line': line, 'stars': stars, 'moved': row['moved'] if 'moved' in row.keys() else 0,
            'year': row['year'], 'urls': {}, 'genre': names, 'imdb_id': row['imdb_id'], 'tmdb_id': str(row['tmdb_id']),
            '_cache_key': row['key'], 'date': row['date']}


FIND_KINDS = (('all', 'All'), ('movie', 'Movies'), ('series', 'Series'))
SEEN_VIEWS = (('all', 'All'), ('favourites', '\u2665'))  # the switch above Seen: every title, or the favourite films
SEEN_SORTS = (('az', 'A\u2013Z'), ('watched', 'Last watched'))  # the order of Seen's All
FIND_STARS = (6, 7, 7.5, 8)  # the minimums of stars the Find filter offers
FIND_SORTS = (('chart', 'Chart order'), ('stars', 'Stars ↓'))  # the order of Find's list: the catalog's own, or the most stars first


def is_kind(kind, library_type):
    """True when a title of `library_type` (`movie`; `tv` or `series` for a show) is of `kind` (`all`, `movie` or `series`): the
    switch of Find and of Track."""
    return kind == 'all' or (kind == 'movie') == (library_type == 'movie')


class FindFilter:
    """What the Find tab is narrowed to: a kind (`all`, `movie` or `series`), one genre by its name and a minimum of stars.
    The app keeps one, so a popup that is built again keeps it; it is not kept on disk. It also has the order of the list
    (`sort`: `chart`, the catalog's own, or `stars`), which narrows nothing, and the search box's `query`, which `active` does
    not count: the kind, the genre and the stars narrow what the search found too."""

    def __init__(self):
        self.kind, self.genre, self.stars, self.sort = 'all', None, None, 'chart'
        self.query = ''  # what TMDb was asked for: while it is set Find lists what TMDb found, not the catalogs
        self.typed = ''  # what the search box says (it is searched with Enter), kept so that a popup built again says it still

    @property
    def active(self):
        return self.kind != 'all' or bool(self.genre) or self.stars is not None

    def matches(self, item):
        """True when a title of `discover_item` is listed. A minimum of stars hides a title that shows none (not out yet, not
        rated)."""
        if self.kind != 'all' and item['type'] != self.kind:
            return False
        if self.genre and self.genre not in filter_genres(item['genre']):
            return False
        return self.stars is None or (item['stars'] is not None and item['stars'] >= self.stars)

    def ordered(self, items):
        """`items` of `discover_item` in the order of `sort`: as they come (the chart's), or the most stars first with the ones that
        show none last; titles with the same stars keep the chart's order."""
        if self.sort != 'stars':
            return list(items)
        return sorted(items, key=lambda item: -(item['stars'] or 0))  # a title with no stars is 0: stars are never 0 when shown

    def clear_extras(self):
        """Back to any genre and any stars; the kind is the switch's own."""
        self.genre = self.stars = None

    def label(self):
        """What the Filter button says: `Filter`, or the genre and the minimum of stars that are set (`Drama · ⭐7+`)."""
        parts = [self.genre] if self.genre else []
        if self.stars is not None:
            parts.append(f'⭐{self.stars:g}+')
        return ' · '.join(parts) or 'Filter'


def search_notice(query, found, left_out):
    """The line Find says of a search, or None: nothing was found, or what was found is in Track or Seen already (`found` is
    what Find lists before the filter, `left_out` what `search_left_out` says)."""
    if not left_out:
        return None if found else f'TMDb has no title for \u201c{query}\u201d.'
    if not found:
        return 'The only title found is already in Track or Seen.' if left_out == 1 else f'All {left_out} titles found are already in Track or Seen.'
    return f'{left_out} more {"is" if left_out == 1 else "are"} already in Track or Seen.'


# TMDb names a show's genres in pairs that a film has as two: the filter counts each pair as both
GENRE_PARTS = {'Action & Adventure': ('Action', 'Adventure'), 'Sci-Fi & Fantasy': ('Science Fiction', 'Fantasy')}


def filter_genres(names):
    """The genres a title of these genre names is found under in Find's filter."""
    return {part for name in names for part in GENRE_PARTS.get(name, (name,))}


def find_genres(items, kind):
    """The genre names of the titles of `kind` (`all` for every one) among `items` of `discover_item`, in alphabetical order,
    accents and capitals not counted."""
    names = {name for item in items if kind == 'all' or item['type'] == kind for name in filter_genres(item['genre'])}
    return sorted(names, key=lambda name: unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode().lower())


def ago(seconds):
    """How long ago, in a few words: `today`, `yesterday`, `5 days ago`, `3 weeks ago`, `4 months ago`, `2 years ago`. A clock
    that went back is today."""
    days = int(max(0, seconds) // DAY)
    if days < 1:
        return 'today'
    if days == 1:
        return 'yesterday'
    if days < 14:
        return f'{days} days ago'
    if days < 63:
        return f'{days // 7} weeks ago'
    if days < 730:
        return f'{days // 30} months ago'
    return f'{days // 365} years ago'


def favourite_line(plays, last_played, added, now):
    """What a favourite's row in Seen says of its replays: how often and when last, or that it was never replayed and since
    when it is a favourite."""
    if not plays or last_played is None:
        return f'never played, added {ago(now - added)}'
    times = 'once' if plays == 1 else f'{plays} times'
    return f'played {times}, last {ago(now - last_played)}'


def money(amount):
    """`$63,000,000` for a positive amount of dollars; None for 0, nothing or what is not a number."""
    return f'${amount:,}' if isinstance(amount, int) and not isinstance(amount, bool) and amount > 0 else None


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
        'budget': money(details.get('budget')),
        'box_office': money(details.get('revenue')) or omdb.get('box_office'),  # TMDb's is worldwide, OMDb's is the US's
    }
    for field in ('imdb_rating', 'imdb_votes', 'metascore', 'ratings', 'writer', 'awards', 'production', 'website'):
        meta[field] = omdb.get(field)
    return meta


def details_due(at, now):
    """True when what was asked at `at` (None: never) is to be asked again."""
    return at is None or now - at >= DETAILS_MAX_AGE or at > now


def details_stale(row, now):
    """`details_due` for a whole row of a title, and also True for details read before they held a budget and a revenue
    (`tmdb.parse_details` always has the keys, so they are asked again once)."""
    return details_due(row['details_at'], now) or 'budget' not in _loads(row['details'], {})


# ---- following a title: when to ask, where to start ---------------------------

def _days_between(later, earlier):
    return (_dt.date.fromisoformat(later) - _dt.date.fromisoformat(earlier)).days


def is_released(date, today_):
    """False for a title that comes out after `today_` (a date or ''): a site is not asked for it before its day."""
    return not date or date <= today_


def follow_due(asked, status, kind, now):
    """True when TMDb is to be asked again for what following a title wants of it (`tmdb.parse_follow`): never asked, a
    day ago for a show, a week ago for a film and for a show that has ended."""
    if asked is None or asked > now:  # (a clock that went back is not trusted)
        return True
    return now - asked >= (WEEK if kind == 'movie' or status in ENDED else DAY)


def look_wait(status, next_air, today_, interval, no_copy=False):
    """Seconds to wait before a site is asked again for the episodes of a show it has: at every check (`interval` apart)
    from the day before the next air date to three days after it, a week for a show that has ended, a day otherwise.
    `no_copy`, for a film the site has a page for and lists no copy of, or a title whose subtitles are waited for, makes it NO_COPY_WAIT (a week if TMDb says it
    was cancelled): the copy is what is waited for, and a day is long to wait for it."""
    if status in ENDED:
        return WEEK
    if no_copy:
        return NO_COPY_WAIT
    if next_air and -NEAR_AFTER <= _days_between(next_air, today_) <= NEAR_BEFORE:
        return interval
    return DAY


def look_due(follow, today_, now, interval, listed=None):
    """True when a site is to be asked for a tracked title: where it is not found yet, at every check; where it is, by
    `look_wait`. `follow` is the title's `lib_follow` row as a dict (None before it has one), `listed` how many episodes
    a site lists for it (a film with none is one the site has no HD copy of yet; a show's specials are not
    counted; None when not known). A show that has ended and lacks episodes TMDb counts, or subtitles, is asked for like
    a running one: TMDb can call it ended before its last episode is out."""
    follow = follow or {}
    looked = follow.get('looked')
    if looked is None or looked > now:
        return True
    if not follow.get('page'):
        return now - looked >= interval
    no_copy = bool(follow.get('no_subs')) or follow.get('type') == 'movie' and listed == 0
    status = follow.get('status') or ''
    if status in ENDED and follow.get('type') != 'movie':
        total = sum(count for _season, count in follow.get('seasons') or ())
        if follow.get('no_subs') or listed is not None and listed < total:
            status = ''
    return now - looked >= look_wait(status, follow.get('next_air') or '', today_, interval, no_copy)


def is_before(season, episode, start):
    """True when an episode that is numbered comes before `start` (season, episode). One that is not numbered cannot be
    placed, so it is never before."""
    if not all(isinstance(n, int) and not isinstance(n, bool) for n in (season, episode)):
        return False
    return (season, episode) < tuple(start)


def check_start(start, seasons):
    """'' when `start` (season, episode) can be where a show is started, else why it cannot, in words. `seasons` is what
    TMDb said of the numbered seasons, [[number, episodes]]; before it is known ([]) there is nothing to check against.
    Season 0 is the specials and is not a place to start."""
    season, episode = start
    if season < 1:
        return 'Season 0 is the specials: start from season 1 or later.'
    if episode < 1:
        return 'Episodes are numbered from 1.'
    counts = {number: count for number, count in seasons}
    if not counts:
        return ''
    if season not in counts:
        return f'The show has {len(counts)} season{"" if len(counts) == 1 else "s"}, not {season}.'
    if episode > counts[season]:
        return f'Season {season} has {counts[season]} episode{"" if counts[season] == 1 else "s"}, not {episode}.'
    return ''


def start_label(start):
    """'S03E05' for a start (season, episode); '' for none."""
    return f'S{start[0]:02d}E{start[1]:02d}' if start else ''


def watch_order(episodes):
    """The watching order: season and episode where they are numbered, then date; those that cannot be told apart stay as
    the site listed them (oldest first)."""
    return sorted(episodes, key=lambda e: (e['season'] or 0, e['episode'] or 0, e['date'] or ''))


def preview_episode(episodes, series):
    """The episode that *watch now* plays of a title that is not tracked (docs/FAVOURITES-PLAN.md, F3), from the rows of
    `providers.episode_rows`, or None when there is none. A film plays the first the site lists, as tracking does. A show
    plays its first episode whatever order the site lists them in: the lowest season, then the lowest episode, those that
    are numbered before any that is not (these keep the site's order), and a season 0 (specials) left out."""
    if not series:
        return watch_order(episodes)[0] if episodes else None
    regular = [e for e in episodes if e['season'] != 0]
    return min(regular, key=lambda e: (e['season'] is None, e['season'] or 0, e['episode'] is None, e['episode'] or 0), default=None)


# ---- what is kept --------------------------------------------------------------

class LibraryStore:
    """The library in a `db.Db` that has `LIBRARY_MIGRATIONS`. Every method is one short transaction (or one statement),
    so it is safe from any thread, and none asks the network."""

    def __init__(self, db):
        self.db = db

    # -- titles

    def upsert_titles(self, titles, when):
        """Files titles (as `tmdb.parse_result` gives them); what is kept of one already here (its details, its OMDb
        record, its IMDb id, its language where a later reading has none) stays."""
        self.db.many(
            'INSERT INTO lib_titles (key, type, tmdb_id, title, year, date, poster, overview, genre_ids, vote, votes, lang, '
            'first_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (key) DO UPDATE SET title = excluded.title, '
            'year = excluded.year, date = excluded.date, poster = excluded.poster, overview = excluded.overview, '
            'genre_ids = excluded.genre_ids, vote = excluded.vote, votes = excluded.votes, lang = COALESCE(excluded.lang, lang)',
            [(t['key'], t['type'], t['tmdb_id'], t['title'], t['year'], t['date'], t['poster'], t['overview'],
              json.dumps(t['genre_ids']), t['vote'], t['votes'], t.get('language'), when) for t in titles])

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
        """Forgets the catalogs that are not in `ids` any more (the titles stay: they may be marked). The last search is kept."""
        wanted = set(ids) | {SEARCH_CATALOG}
        for row in self.db.all('SELECT id FROM lib_catalogs'):
            if row['id'] not in wanted:
                self.db.run('DELETE FROM lib_catalogs WHERE id = ?', (row['id'],))

    def discover(self, catalogs):
        """The titles of the catalogs (ids, in order) that the owner has done nothing with, each once, the catalogs in the
        order given and each in its own order: rows with `moved`. Of the trending catalog, not the titles that
        `hidden_in_discover` says (one of those that is in a list that is named too is listed there)."""
        found, seen = [], set()
        for catalog in catalogs:
            rows = self.db.all(
                f'SELECT {_ROW_COLUMNS}, e.moved FROM lib_entries e JOIN lib_titles t ON t.key = e.key '
                'WHERE e.catalog = ? AND NOT EXISTS (SELECT 1 FROM lib_marks m WHERE m.key = e.key) ORDER BY e.pos', (catalog,))
            for row in rows:
                if row['key'] not in seen and not (catalog == FILTERED_CATALOG and hidden_in_discover(row)):
                    seen.add(row['key'])
                    found.append(row)
        return found

    def search_left_out(self):
        """How many titles of the last search `discover` does not list, because they are in Track or in Seen."""
        return self.db.value('SELECT COUNT(*) FROM lib_entries e WHERE e.catalog = ? AND EXISTS '
                             '(SELECT 1 FROM lib_marks m WHERE m.key = e.key)', (SEARCH_CATALOG,), default=0)

    def discover_count(self, catalogs):
        """How many titles `discover` lists, without making the rows of the lists (a list may have a thousand)."""
        if not catalogs:
            return 0
        unmarked = 'NOT EXISTS (SELECT 1 FROM lib_marks m WHERE m.key = e.key)'
        plain = [c for c in catalogs if c != FILTERED_CATALOG]
        marks = ','.join('?' * len(plain))
        count = 0
        if plain:
            count = self.db.value(f'SELECT COUNT(DISTINCT e.key) FROM lib_entries e WHERE e.catalog IN ({marks}) AND {unmarked}',
                                  tuple(plain), default=0)
        if FILTERED_CATALOG in catalogs:  # its few titles are judged one by one, those that a list has already are not counted twice
            elsewhere = f'AND NOT EXISTS (SELECT 1 FROM lib_entries p WHERE p.key = e.key AND p.catalog IN ({marks}))' if plain else ''
            rows = self.db.all('SELECT t.lang, t.omdb FROM lib_entries e JOIN lib_titles t ON t.key = e.key '
                               f'WHERE e.catalog = ? AND {unmarked} {elsewhere}', (FILTERED_CATALOG, *plain))
            count += sum(1 for row in rows if not hidden_in_discover(row))
        return count

    def to_rate(self, now):
        """The titles of the catalogs Find lists (not marked, and not only found by the search box: a search spends OMDb's requests
        on a hover alone) whose IMDb rating is to be asked: none kept, or one a day old. First
        the ones of trending that are in neither Romanian nor English and have no answer, which Discover hides until it has one;
        then the oldest answer first, a title in a catalog's earlier place before a later one. Dicts with `key`, `type`,
        `tmdb_id`, `imdb_id`, `title`, `lang`, `omdb_at`."""
        rows = self.db.all(
            'SELECT t.key, t.type, t.tmdb_id, t.imdb_id, t.title, t.lang, t.omdb_at, MIN(e.pos) AS pos, '
            'MAX(e.catalog = ?) AS trending FROM lib_entries e JOIN lib_titles t ON t.key = e.key '
            'WHERE e.catalog != ? AND NOT EXISTS (SELECT 1 FROM lib_marks m WHERE m.key = e.key) GROUP BY t.key',
            (FILTERED_CATALOG, SEARCH_CATALOG))
        # (a title TMDb has no IMDb id for was answered with nothing: asked again in a week, not a day, for it costs TMDb's details too)
        due = [r for r in rows if (details_due if r['imdb_id'] is None and r['omdb_at'] is not None else rating_due)(r['omdb_at'], now)]
        due.sort(key=lambda r: (not (r['trending'] and is_foreign(r['lang']) and r['omdb_at'] is None), r['omdb_at'] or 0, r['pos'], r['key']))
        return [{name: r[name] for name in ('key', 'type', 'tmdb_id', 'imdb_id', 'title', 'lang', 'omdb_at')} for r in due]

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

    def marked(self, state, last_watched=False):
        """The titles marked `state`: `track` the one marked last first, `seen` in alphabetical order, or with
        `last_watched` the one watched last first and then those with no such time, alphabetically. Rows with `start`."""
        rows = self.db.all(f'SELECT {_ROW_COLUMNS}, m.start_season, m.start_episode, m.changed, m.watched FROM lib_marks m '
                           'JOIN lib_titles t ON t.key = m.key WHERE m.state = ? ORDER BY m.changed DESC, t.key', (state,))
        if state == 'seen':
            rows = sorted(rows, key=lambda r: (alphabetical(r['title']), r['year'], r['key']))
        if last_watched:  # (a stable sort: equal times and no time keep the order they had)
            rows = sorted(rows, key=lambda r: (r['watched'] is None, -(r['watched'] or 0)))
        return rows

    def marked_count(self, state):
        return self.db.value('SELECT COUNT(*) FROM lib_marks WHERE state = ?', (state,), default=0)

    # -- favourites

    def set_favourite(self, key, when):
        """Makes a film or a show a favourite. False for a title that is not here. One that is already a favourite keeps its
        date and its plays."""
        if self.db.value('SELECT 1 FROM lib_titles WHERE key = ?', (key,)) is None:
            return False
        self.db.run('INSERT INTO lib_favourites (key, added) VALUES (?, ?) ON CONFLICT (key) DO NOTHING', (key, when))
        return True

    def clear_favourite(self, key):
        """Takes the heart off. True when the title was a favourite. Nothing else is touched."""
        return self.db.run('DELETE FROM lib_favourites WHERE key = ?', (key,)) > 0

    def is_favourite(self, key):
        return self.db.value('SELECT 1 FROM lib_favourites WHERE key = ?', (key,)) is not None

    def favourite_keys(self):
        return {row[0] for row in self.db.all('SELECT key FROM lib_favourites')}

    def untracked_show_favourites(self):
        """The favourite shows that are not tracked any more. A show's heart is only on its rows of Watch and Track."""
        rows = self.db.all("SELECT f.key FROM lib_favourites f JOIN lib_titles t ON t.key = f.key LEFT JOIN lib_marks m "
                           "ON m.key = f.key WHERE t.type = 'tv' AND m.state IS NOT 'track'")
        return [r['key'] for r in rows]

    def favourites(self, state=None):
        """The favourite films (those marked `state` when it is given), the one replayed least recently first; one never
        replayed counts from the day it was favourited. Rows with `added`, `last_played`, `plays` and the mark's `state`."""
        sql = (f'SELECT {_ROW_COLUMNS}, f.added, f.last_played, f.plays, m.state FROM lib_favourites f '
               "JOIN lib_titles t ON t.key = f.key LEFT JOIN lib_marks m ON m.key = f.key WHERE t.type = 'movie'")
        rows = self.db.all(sql + (' AND m.state = ?' if state else ''), (state,) if state else ())
        return sorted(rows, key=lambda r: (r['added'] if r['last_played'] is None else r['last_played'],
                                           alphabetical(r['title']), r['key']))

    def note_play(self, key, when):
        """A favourite was played (a replay started): when, and one more time. False for a title that is not a favourite."""
        with self.db.transaction():
            if not self.db.run('UPDATE lib_favourites SET last_played = ?, plays = plays + 1 WHERE key = ?', (when, key)):
                return False
            self.db.run('UPDATE lib_marks SET watched = ? WHERE key = ?', (when, key))
        return True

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

    # -- following a tracked title

    def following(self):
        """The titles marked `track`, the one marked last first, each with what is kept of following it (None for what was
        never asked) and where it is to be started: [dict]."""
        rows = self.db.all(
            'SELECT t.key, t.type, t.tmdb_id, t.title, t.year, t.date, t.imdb_id, m.start_season, m.start_episode, '
            'f.status, f.next_air, f.seasons, f.asked, f.provider, f.page, f.page_title, f.looked, f.no_subs, '
            '(f.key IS NOT NULL) AS has_follow FROM lib_marks m JOIN lib_titles t ON t.key = m.key '
            "LEFT JOIN lib_follow f ON f.key = t.key WHERE m.state = 'track' ORDER BY m.changed DESC, t.key")
        found = []
        for row in rows:
            item = dict(row)
            item['start'] = _start_of(row)
            item['seasons'] = _loads(row['seasons'], [])
            item['has_follow'] = bool(row['has_follow'])
            found.append(item)
        return found

    def follow(self, key):
        """The `following` entry of one title, or None when it is not tracked."""
        return next((f for f in self.following() if f['key'] == key), None)

    def set_follow(self, key, info, when):
        """Keeps what TMDb said of a title (`tmdb.parse_follow`) and the IMDb id in it."""
        self.db.run('INSERT INTO lib_follow (key) VALUES (?) ON CONFLICT (key) DO NOTHING', (key,))
        self.db.run('UPDATE lib_follow SET status = ?, next_air = ?, seasons = ?, asked = ? WHERE key = ?',
                    (info['status'], info['next_air'], json.dumps(info['seasons']), when, key))
        if info.get('imdb_id'):
            self.db.run('UPDATE lib_titles SET imdb_id = ? WHERE key = ? AND imdb_id IS NULL', (info['imdb_id'], key))

    def set_page(self, key, provider, page, page_title, when):
        """Keeps which site has the title and where; a title found again later at another place is a new page."""
        self.db.run('INSERT INTO lib_follow (key) VALUES (?) ON CONFLICT (key) DO NOTHING', (key,))
        self.db.run('UPDATE lib_follow SET provider = ?, page = ?, page_title = ?, looked = ? WHERE key = ?',
                    (provider, page, page_title or '', when, key))

    def with_subtitles(self, key, episodes):
        """`episodes` (`providers.episode_rows`) without those the site has no subtitles for, and whether any was left out.
        A title that is Romanian needs none, and an episode whose file is here stays."""
        if self.db.value('SELECT lang FROM lib_titles WHERE key = ?', (key,)) == 'ro':
            return episodes, False
        here = {r['id'] for r in self.db.all('SELECT id, video FROM lib_episodes WHERE title = ?', (key,))
                if r['video'] and os.path.exists(r['video'])}
        kept = [e for e in episodes if not e['data'].get('no_subs') or e['id'] in here]
        return kept, len(kept) < len(episodes)

    def set_no_subs(self, key, waiting):
        """Notes that subtitles are waited for (`with_subtitles`)."""
        self.db.run('UPDATE lib_follow SET no_subs = ? WHERE key = ?', (int(waiting), key))

    def set_looked(self, key, when):
        """A site was asked about the title at `when` (and had nothing new, or nothing at all)."""
        self.db.run('INSERT INTO lib_follow (key) VALUES (?) ON CONFLICT (key) DO NOTHING', (key,))
        self.db.run('UPDATE lib_follow SET looked = ? WHERE key = ?', (when, key))

    def clear_page(self, key):
        """The site does not have the page any more: it is not kept (the episodes stay, until the title is found again)."""
        self.db.run("UPDATE lib_follow SET provider = NULL, page = NULL, page_title = '', looked = NULL WHERE key = ?", (key,))

    def page_title(self, key):
        """What the site calls the title ('' before one has it)."""
        return self.db.value('SELECT page_title FROM lib_follow WHERE key = ?', (key,), default='') or ''

    def forget(self, key):
        """What is kept of following a title and of its episodes (its files stay where they are, the caller sees to them)."""
        with self.db.transaction():
            self.db.run('DELETE FROM lib_episodes WHERE title = ?', (key,))
            self.db.run('DELETE FROM lib_follow WHERE key = ?', (key,))

    def set_start(self, key, start):
        """Where a tracked show is to be started (None: from the beginning), and the episodes before it are skipped.
        False for a title that is not tracked."""
        marked = self.mark_of(key)
        if marked is None or marked['state'] != 'track':
            return False
        season, episode = start or (None, None)
        self.db.run('UPDATE lib_marks SET start_season = ?, start_episode = ? WHERE key = ?', (season, episode, key))
        self.sync_start(key)
        return True

    def sync_start(self, key):
        """Brings the episodes that are skipped in line with where the title is started: those numbered before it are
        skipped (not downloaded, not counted, not news), those that an earlier start had skipped and this one does not
        are given back. A watched one stays watched. Returns how many changed."""
        marked = self.mark_of(key)
        start = marked['start'] if marked and marked['state'] == 'track' else None
        changes = []
        for row in self.db.all('SELECT id, season, episode, skipped FROM lib_episodes WHERE title = ?', (key,)):
            wanted = 1 if start and is_before(row['season'], row['episode'], start) else 0
            if wanted != row['skipped']:
                changes.append((wanted, key, row['id']))
        self.db.many('UPDATE lib_episodes SET skipped = ?, new = 0 WHERE title = ? AND id = ?', changes)
        return len(changes)

    # -- the episodes of a title

    def merge_episodes(self, key, episodes, start=None):
        """Folds what a site lists (`providers.episode_rows`) into the episodes of a title and returns those that are new,
        in watching order. The first reading only sets what there is: a series starts at its first episode, and nothing is
        new. An episode before `start` is skipped, and is no news. One the site does not list any more is kept, out of
        sight, so that it is not new if it comes back."""
        ordered = watch_order(episodes)
        with self.db.transaction():
            known = {row['id'] for row in self.db.all('SELECT id FROM lib_episodes WHERE title = ?', (key,))}
            first, new, listed = not known, [], set()
            for position, episode in enumerate(ordered):
                listed.add(episode['id'])
                skipped = 1 if start and is_before(episode['season'], episode['episode'], start) else 0
                fields = (episode['name'], episode['season'], episode['episode'], episode['date'], position,
                          json.dumps(episode['data'], default=str))
                if episode['id'] in known:
                    self.db.run('UPDATE lib_episodes SET name = ?, season = ?, episode = ?, date = ?, pos = ?, data = ?, '
                                'gone = 0, skipped = ? WHERE title = ? AND id = ?', fields + (skipped, key, episode['id']))
                    continue
                is_new = 0 if first or skipped else 1
                self.db.run('INSERT INTO lib_episodes (name, season, episode, date, pos, data, skipped, new, title, id) '
                            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', fields + (skipped, is_new, key, episode['id']))
                if is_new:
                    new.append(episode)
            for gone in known - listed:
                self.db.run('UPDATE lib_episodes SET gone = 1 WHERE title = ? AND id = ?', (key, gone))
        return new

    def episodes(self, key):
        """The episodes a site lists for the title, in watching order."""
        return [_lib_episode(r) for r in
                self.db.all('SELECT * FROM lib_episodes WHERE title = ? AND gone = 0 ORDER BY pos', (key,))]

    def episode(self, key, episode_id):
        row = self.db.one('SELECT * FROM lib_episodes WHERE title = ? AND id = ?', (key, episode_id))
        return _lib_episode(row) if row else None

    def next_unwatched(self, key, count=1, from_episode=None):
        """The next `count` episodes to watch: not watched, not skipped, in watching order. With `from_episode` (an episode
        id of the title), those before it are left out: they are behind whoever is on it. An id the title does not have
        changes nothing."""
        at = self.db.value('SELECT pos FROM lib_episodes WHERE title = ? AND id = ?', (key, from_episode), default=0) if from_episode else 0
        rows = self.db.all('SELECT * FROM lib_episodes WHERE title = ? AND gone = 0 AND played IS NULL AND skipped = 0 '
                           'AND pos >= ? ORDER BY pos LIMIT ?', (key, at, count))
        return [_lib_episode(r) for r in rows]

    def counts(self, key):
        """(episodes to watch, those of them that are new, episodes listed)."""
        row = self.db.one('SELECT COALESCE(SUM(played IS NULL AND skipped = 0), 0), '
                          'COALESCE(SUM(played IS NULL AND skipped = 0 AND new), 0), COUNT(*) '
                          'FROM lib_episodes WHERE title = ? AND gone = 0', (key,))
        return row[0], row[1], row[2]

    def last_watched(self, key):
        """The episode that was watched last, or None."""
        row = self.db.one('SELECT * FROM lib_episodes WHERE title = ? AND played > 0 ORDER BY played DESC LIMIT 1', (key,))
        return _lib_episode(row) if row else None

    def mark_watched(self, key, episode_id, when, viewed=True):
        """An episode is watched. `viewed=False`: it is only kept as such, nobody watched it now (no `watched` time)."""
        with self.db.transaction():
            self.db.run('UPDATE lib_episodes SET played = ?, new = 0, resume = NULL WHERE title = ? AND id = ?',
                        (when, key, episode_id))
            if viewed:
                self.db.run('UPDATE lib_marks SET watched = ? WHERE key = ?', (when, key))

    def mark_unwatched(self, key, episode_id):
        """Puts a watched episode back. True when it was watched. The title was last watched when the latest of the
        other episodes was."""
        with self.db.transaction():
            if not self.db.run('UPDATE lib_episodes SET played = NULL WHERE title = ? AND id = ? AND played IS NOT NULL',
                               (key, episode_id)):
                return False
            self.db.run('UPDATE lib_marks SET watched = (SELECT MAX(played) FROM lib_episodes WHERE title = ? AND played > 0) '
                        'WHERE key = ?', (key, key))
        return True

    def set_resume(self, key, episode_id, seconds):
        """Where playback of an episode stopped; None forgets it."""
        self.db.run('UPDATE lib_episodes SET resume = ? WHERE title = ? AND id = ?', (seconds, key, episode_id))

    def set_file(self, key, episode_id, video, subs=()):
        self.db.run('UPDATE lib_episodes SET video = ?, subs = ? WHERE title = ? AND id = ?',
                    (video, json.dumps(list(subs)), key, episode_id))

    def clear_files(self, key, episode_ids):
        """Forgets where the files of these episodes were (they were moved to the Trash)."""
        self.db.many('UPDATE lib_episodes SET video = NULL, subs = ? WHERE title = ? AND id = ?',
                     [('[]', key, i) for i in episode_ids])

    def taken_paths(self, key, except_id=None):
        """The files other episodes of a title use, so that a name is not used twice."""
        return {row[0] for row in self.db.all('SELECT video FROM lib_episodes WHERE title = ? AND video IS NOT NULL AND id != ?',
                                               (key, except_id or ''))}

    def files_watched(self, key):
        """[(episode id, {'video', 'subs'})] of the watched episodes that have files, the one watched first first."""
        rows = self.db.all('SELECT id, video, subs FROM lib_episodes WHERE title = ? AND played IS NOT NULL '
                           'AND video IS NOT NULL ORDER BY played, pos DESC', (key,))
        return [(r['id'], {'video': r['video'], 'subs': _loads(r['subs'], [])}) for r in rows]

    def files_of(self, key):
        """[(episode id, {'video', 'subs'})] of every episode that has files."""
        rows = self.db.all('SELECT id, video, subs FROM lib_episodes WHERE title = ? AND video IS NOT NULL', (key,))
        return [(r['id'], {'video': r['video'], 'subs': _loads(r['subs'], [])}) for r in rows]

    def watch_counts(self):
        """{title key: (episodes to watch, those of them that are new, episodes listed)} for every title that has episodes."""
        rows = self.db.all('SELECT title, COALESCE(SUM(played IS NULL AND skipped = 0), 0), '
                           'COALESCE(SUM(played IS NULL AND skipped = 0 AND new), 0), COUNT(*) '
                           'FROM lib_episodes WHERE gone = 0 GROUP BY title')
        return {row[0]: (row[1], row[2], row[3]) for row in rows}

    def track_count(self):
        """How many titles the Track tab lists: those tracked, but for a film that a site has (it is in Watch)."""
        return self.db.value("SELECT COUNT(*) FROM lib_marks m JOIN lib_titles t ON t.key = m.key WHERE m.state = 'track' "
                             "AND NOT (t.type = 'movie' AND EXISTS (SELECT 1 FROM lib_episodes e WHERE e.title = t.key AND e.gone = 0))",
                             default=0)

    def total_episodes(self, key):
        """How many episodes TMDb says a show has (None before its details were asked, and for a film)."""
        row = self.db.one('SELECT details FROM lib_titles WHERE key = ?', (key,))
        total = _loads(row['details'], {}).get('total_episodes') if row else None
        return total if isinstance(total, int) and not isinstance(total, bool) and total > 0 else None

    def watch_keys(self):
        """The tracked titles that a site lists episodes for, the one marked last first: what the Watch tab may show."""
        rows = self.db.all("SELECT t.key FROM lib_marks m JOIN lib_titles t ON t.key = m.key WHERE m.state = 'track' "
                           'AND EXISTS (SELECT 1 FROM lib_episodes e WHERE e.title = t.key AND e.gone = 0) '
                           'ORDER BY m.changed DESC, t.key')
        return [r['key'] for r in rows]


def _lib_episode(row):
    """An episode from its row, in the shape the file-name and row helpers of media.py read: what the site gave, with
    what is kept of it over it."""
    episode = _loads(row['data'], {})
    episode.update({'id': row['id'], 'title': row['name'], 'season': row['season'], 'episode': row['episode'],
                    'date': row['date'], 'new': bool(row['new']), 'skipped': bool(row['skipped']), 'played': row['played'],
                    'resume': row['resume'], 'video': row['video'], 'subs_files': _loads(row['subs'], [])})
    return episode


def _start_of(row):
    """(season, episode) from a row with start_season and start_episode, or None."""
    if row['start_season'] is None or row['start_episode'] is None:
        return None
    return (row['start_season'], row['start_episode'])


def today():
    return time.strftime('%Y-%m-%d')
