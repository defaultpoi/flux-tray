"""Podcasts: the sources of [podcasts], reading them, and what media.db keeps of each (docs/MEDIA-PLAN.md, section 5).

A podcast is an audio or video feed, a YouTube channel or playlist, or `yt-dlp:<url>`. Its episodes come newest first;
the first time one is read only its latest episode waits and the older ones count as watched; an episode that appears
later is new. Nothing here knows GTK, a widget or the old `media.json` (set aside as `media.json.v1`); `ui/podcasts.py` draws it and runs the checks
and the downloads. No TMDb or OMDb lookup is ever made for a podcast.
"""

import html
import json
import os
import re
import urllib.parse

import feedparser

from .mediafiles import AUDIO_EXTENSIONS, USER_AGENT, VIDEO_EXTENSIONS, clean_title, episode_label, feed_episodes, season_episode
from .ytdlp import is_youtube_url, list_ytdlp


# The tables of the podcasts, appended to db.MIGRATIONS where the file is opened (app.py): the order of the tuples
# there is the order the migrations were released in and never changes. Never edit a script that has been released.
PODCAST_MIGRATIONS = (
    """
    CREATE TABLE podcasts (
        url TEXT PRIMARY KEY,
        title TEXT NOT NULL DEFAULT '',
        etag TEXT,
        modified TEXT
    ) WITHOUT ROWID;
    CREATE TABLE podcast_episodes (
        podcast TEXT NOT NULL REFERENCES podcasts (url) ON DELETE CASCADE,
        id TEXT NOT NULL,
        title TEXT NOT NULL,
        date TEXT NOT NULL DEFAULT '',
        pos INTEGER NOT NULL,
        media_url TEXT NOT NULL DEFAULT '',
        ext TEXT NOT NULL DEFAULT '',
        new INTEGER NOT NULL DEFAULT 0,
        gone INTEGER NOT NULL DEFAULT 0,
        played REAL,
        resume REAL,
        video TEXT,
        subs TEXT NOT NULL DEFAULT '[]',
        PRIMARY KEY (podcast, id)
    ) WITHOUT ROWID;
    CREATE INDEX podcast_episodes_order ON podcast_episodes (podcast, gone, pos);
    """,
)

MEDIA_EXTENSIONS = VIDEO_EXTENSIONS + AUDIO_EXTENSIONS
_DATE_RE = re.compile(r'\d{4}-\d{2}-\d{2}')


# ---- reading a source ------------------------------------------------------

def source_kind(source):
    """'feed' for an http(s) address, 'ytdlp' for a YouTube address or a `yt-dlp:` line, None for anything else."""
    if source.lower().startswith('yt-dlp:'):
        return 'ytdlp'
    if urllib.parse.urlparse(source).scheme in ('http', 'https'):
        return 'ytdlp' if is_youtube_url(source) else 'feed'
    return None


def source_target(source):
    """What the reader is given: the source without a `yt-dlp:` prefix."""
    return source[len('yt-dlp:'):] if source.lower().startswith('yt-dlp:') else source


def clean_episodes(episodes):
    """The episodes a reader gave, made safe to store: a string id that is unique, a title, a date as YYYY-MM-DD or
    empty, and a media address. One without an id or an address cannot be downloaded and is dropped."""
    clean, seen = [], set()
    for entry in episodes:
        if not isinstance(entry, dict) or entry.get('id') in (None, ''):
            continue
        ident, url = str(entry['id']), entry.get('url')
        if ident in seen or not isinstance(url, str) or not url:
            continue
        seen.add(ident)
        date = str(entry.get('date') or '')[:10]
        extension = entry.get('ext')
        clean.append({'id': ident, 'title': str(entry.get('title') or ident), 'date': date if _DATE_RE.fullmatch(date) else '',
                      'url': url, 'ext': extension if isinstance(extension, str) and extension.startswith('.') else ''})
    return clean


def newest_first(episodes):
    """By date, the latest first; those with the same date, or none, stay in the order they were given in."""
    return sorted(episodes, key=lambda e: e['date'], reverse=True)


def read_feed(url, etag=None, modified=None):
    """What a feed says, or None when the server says it has not changed since `etag` or `modified` (the values of
    the last read). {'title', 'episodes' (newest first), 'etag', 'modified'}. Raises ValueError for a feed that could
    not be read, with what the server answered when it refused."""
    parsed = feedparser.parse(url, agent=USER_AGENT, etag=etag or None, modified=modified or None)
    status = getattr(parsed, 'status', None)
    if status == 304:
        return None
    if isinstance(status, int) and status >= 400:
        raise ValueError(f'the server answered {status}')
    if not parsed.entries and (getattr(parsed, 'bozo', False) or not parsed.get('version')):  # not XML, or XML that is no feed
        raise ValueError(f'could not read {url}')
    return {'title': parsed.feed.get('title') or url, 'episodes': newest_first(clean_episodes(feed_episodes(parsed))),
            'etag': parsed.get('etag'), 'modified': parsed.get('modified')}


def read_ytdlp(source, extra_args=()):
    """The same for what yt-dlp lists (it has no way of saying 'unchanged', so every read lists the source again).
    It lists oldest first, so the listing is turned around before the episodes are put by date."""
    title, episodes = list_ytdlp(source_target(source), extra_args)
    return {'title': title or source, 'episodes': newest_first(clean_episodes(reversed(episodes))), 'etag': None, 'modified': None}


def read_podcast(source, extra_args=(), etag=None, modified=None):
    """Reads a source by what it is (see `source_kind`); None when a feed has not changed."""
    kind = source_kind(source)
    if kind == 'feed':
        return read_feed(source, etag, modified)
    if kind == 'ytdlp':
        return read_ytdlp(source, extra_args)
    raise ValueError(f'{source} is not a feed address, a YouTube address or a yt-dlp: line')


# ---- files on disk ---------------------------------------------------------

def downloaded_file(base):
    """The finished media file that an episode of this name already has in its folder (`base` is its path without the
    extension), else None: a download that was made before, by this app or another, is not made again. A partial
    file, a subtitle and an episode whose name only begins the same do not count."""
    directory, stem = os.path.split(base)
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return None
    for name in names:
        rest = name[len(stem) + 1:]
        if name.startswith(stem + '.') and '.' + rest.lower() in MEDIA_EXTENSIONS and os.path.isfile(os.path.join(directory, name)):
            return os.path.join(directory, name)
    return None


# ---- what is kept ----------------------------------------------------------

def _episode_of_row(row):
    """An episode from its row, the shape the file-name and row helpers of media.py read."""
    season, number = season_episode(row['title'])
    return {'id': row['id'], 'title': row['title'], 'date': row['date'], 'url': row['media_url'], 'ext': row['ext'],
            'season': season, 'episode': number, 'new': bool(row['new']), 'played': row['played'], 'resume': row['resume'],
            'video': row['video'], 'subs': json.loads(row['subs'])}


class PodcastStore:
    """The podcasts in a `db.Db` that has `PODCAST_MIGRATIONS`. Every method is one short transaction (or one
    statement), so it is safe from any thread."""

    def __init__(self, db):
        self.db = db

    # -- the podcasts

    def urls(self):
        return [row[0] for row in self.db.all('SELECT url FROM podcasts')]

    def info(self, url):
        """{'title', 'etag', 'modified'} of a podcast that was read at least once, else None."""
        row = self.db.one('SELECT title, etag, modified FROM podcasts WHERE url = ?', (url,))
        return dict(row) if row else None

    def forget(self, url):
        """The podcast and its episodes (the files stay where they are)."""
        self.db.run('DELETE FROM podcasts WHERE url = ?', (url,))

    def merge(self, url, title, episodes, etag=None, modified=None):
        """Folds a read into the store and returns the episodes that are new, in the order given (newest first). The
        first read of a podcast only sets the baseline: its latest episode waits and the older ones are marked watched,
        and nothing is new. An episode that is not in the read any more is kept, out of sight, so that it is not new
        if it comes back."""
        ordered = newest_first(episodes)
        with self.db.transaction():
            first = self.info(url) is None
            self.db.run('INSERT INTO podcasts (url, title, etag, modified) VALUES (?, ?, ?, ?) ON CONFLICT (url) DO UPDATE SET '
                        'title = excluded.title, etag = excluded.etag, modified = excluded.modified',
                        (url, title or '', etag, modified))
            known = {row['id'] for row in self.db.all('SELECT id FROM podcast_episodes WHERE podcast = ?', (url,))}
            new, listed = [], set()
            for position, episode in enumerate(ordered):
                listed.add(episode['id'])
                fields = (episode['title'], episode['date'], position, episode['url'], episode['ext'])
                if episode['id'] in known:
                    self.db.run('UPDATE podcast_episodes SET title = ?, date = ?, pos = ?, media_url = ?, ext = ?, gone = 0 '
                                'WHERE podcast = ? AND id = ?', fields + (url, episode['id']))
                    continue
                self.db.run('INSERT INTO podcast_episodes (title, date, pos, media_url, ext, podcast, id, new, played) '
                            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                            fields + (url, episode['id'], 0 if first else 1, 0.0 if first and position else None))
                if not first:
                    new.append(episode)
            for gone in known - listed:
                self.db.run('UPDATE podcast_episodes SET gone = 1 WHERE podcast = ? AND id = ?', (url, gone))
        return new

    # -- the episodes

    def episodes(self, url):
        """The episodes in the source, newest first."""
        return [_episode_of_row(r) for r in self.db.all('SELECT * FROM podcast_episodes WHERE podcast = ? AND gone = 0 ORDER BY pos', (url,))]

    def episode(self, url, episode_id):
        row = self.db.one('SELECT * FROM podcast_episodes WHERE podcast = ? AND id = ?', (url, episode_id))
        return _episode_of_row(row) if row else None

    def next_unwatched(self, url, count=1):
        """The next `count` episodes not watched yet: the newest first."""
        rows = self.db.all('SELECT * FROM podcast_episodes WHERE podcast = ? AND gone = 0 AND played IS NULL ORDER BY pos LIMIT ?',
                           (url, count))
        return [_episode_of_row(r) for r in rows]

    def counts(self, url):
        """(episodes not watched, those of them that are new, episodes listed)."""
        row = self.db.one('SELECT COALESCE(SUM(played IS NULL), 0), COALESCE(SUM(played IS NULL AND new), 0), COUNT(*) '
                          'FROM podcast_episodes WHERE podcast = ? AND gone = 0', (url,))
        return row[0], row[1], row[2]

    def last_watched(self, url):
        """The episode that was watched last (not one that only counted as watched at the baseline), or None."""
        row = self.db.one('SELECT * FROM podcast_episodes WHERE podcast = ? AND played > 0 ORDER BY played DESC LIMIT 1', (url,))
        return _episode_of_row(row) if row else None

    def mark_watched(self, url, episode_id, when):
        self.db.run('UPDATE podcast_episodes SET played = ?, new = 0, resume = NULL WHERE podcast = ? AND id = ?',
                    (when, url, episode_id))

    def mark_skipped(self, url, episode_id, when):
        """Skips an episode that is not watched: it is not played, is not new any more and never comes back, as if it had been
        watched, but it is not the one 'watched last' and `last_skipped` finds it. It is kept in `played` as the negative of the
        time (the episodes that count as watched at the baseline keep 0.0), so the table needs no migration. True when it was
        skipped, False for one that was watched already (it is left as it was) or that is not there."""
        return self.db.run('UPDATE podcast_episodes SET played = ?, new = 0, resume = NULL WHERE podcast = ? AND id = ? AND played IS NULL',
                           (-max(when, 1.0), url, episode_id)) > 0

    def last_skipped(self, url):
        """The episode that was skipped last (one the source still lists), or None."""
        row = self.db.one('SELECT * FROM podcast_episodes WHERE podcast = ? AND gone = 0 AND played < 0 ORDER BY played LIMIT 1', (url,))
        return _episode_of_row(row) if row else None

    def mark_unwatched(self, url, episode_id):
        """Puts a watched or skipped episode back. True when it was either."""
        return self.db.run('UPDATE podcast_episodes SET played = NULL WHERE podcast = ? AND id = ? AND played IS NOT NULL',
                           (url, episode_id)) > 0

    def set_resume(self, url, episode_id, seconds):
        """Where playback of an episode stopped; None forgets it."""
        self.db.run('UPDATE podcast_episodes SET resume = ? WHERE podcast = ? AND id = ?', (seconds, url, episode_id))

    # -- the files

    def set_file(self, url, episode_id, video, subs=()):
        self.db.run('UPDATE podcast_episodes SET video = ?, subs = ? WHERE podcast = ? AND id = ?',
                    (video, json.dumps(list(subs)), url, episode_id))

    def clear_files(self, url, episode_ids):
        """Forgets where the files of these episodes were (they were moved to the Trash)."""
        self.db.many('UPDATE podcast_episodes SET video = NULL, subs = ? WHERE podcast = ? AND id = ?',
                     [('[]', url, i) for i in episode_ids])

    def taken_paths(self, url, except_id=None):
        """The files other episodes of a podcast use, so that a name is not used twice."""
        return {row[0] for row in self.db.all('SELECT video FROM podcast_episodes WHERE podcast = ? AND video IS NOT NULL AND id != ?',
                                               (url, except_id or ''))}

    def files_watched(self, url):
        """[(episode id, {'video', 'subs'})] of the watched episodes that have files, the one watched first first (the skipped ones
        come before the others)."""
        rows = self.db.all('SELECT id, video, subs FROM podcast_episodes WHERE podcast = ? AND played IS NOT NULL '
                           'AND video IS NOT NULL ORDER BY played, pos DESC', (url,))
        return [(r['id'], {'video': r['video'], 'subs': json.loads(r['subs'])}) for r in rows]

    def files_of(self, url):
        """[(episode id, {'video', 'subs'})] of every episode that has files."""
        rows = self.db.all('SELECT id, video, subs FROM podcast_episodes WHERE podcast = ? AND video IS NOT NULL', (url,))
        return [(r['id'], {'video': r['video'], 'subs': json.loads(r['subs'])}) for r in rows]


# ---- what a row says -------------------------------------------------------

def podcast_row_view(name, title, episode, unwatched, news, last=None, downloaded=False, status=None, error=None,
                     listed=True, is_playing=False, streaming=False, play_error=None):
    """What a podcast's row shows: (name, next episode text, stats text, tooltip markup, marker colour key).
    `episode` is the next episode to watch (None when there is none), `unwatched` and `news` count the episodes not
    watched and the new ones among them, `last` the episode watched last, `downloaded` whether the next one is on disk,
    `status` its entry in the downloads ('queued', 'downloading' with a percent, 'failed' with an error), `error` why the
    last check failed, `listed` whether the podcast has any episode, `streaming` whether it is played from its address
    (mode=stream): its next episode is then ready without being on disk, `play_error` why the last click
    could not play it."""
    last_line = f"Last watched: {last.get('title') or last['id']}" if last else ''
    error_line = f'Last check failed: {error}' if error else ''
    if not listed and error:
        return name, 'cannot be read', '', '\n'.join((error, 'Click to try again')), 'failed'
    if episode is None:
        text, stats = ('all watched' if listed else 'no episodes yet'), (f'{news} new' if news else '')
        return name, text, stats, '\n'.join(p for p in (last_line, error_line) if p), 'idle'
    text = ' '.join(p for p in (episode_label(episode), clean_title(episode.get('title'), (name, title))) if p)
    state = (status or {}).get('state')
    if state == 'downloading':
        stats, color, hint = f"{status.get('percent', 0)}%", 'busy', 'Downloading'
    elif state == 'queued':
        stats, color, hint = 'queued', 'busy', 'Waiting to download'
    elif state == 'failed':
        stats, color, hint = 'failed', 'failed', f"Download failed: {status.get('error') or 'unknown error'} (retried at the next check; click to retry now)"
    elif play_error:
        stats, color, hint = 'failed', 'failed', f'Could not play it: {play_error} (click to try again)'
    elif is_playing:
        stats, color, hint = 'playing', 'playing', 'Playing in mpv'
    elif downloaded:
        stats, color, hint = 'ready', 'ready', 'Click to play'
    elif streaming:
        stats, color, hint = 'ready', 'ready', 'Click to play from its address'
    else:
        stats, color, hint = 'not downloaded', 'idle', 'Click to download'
    if news:
        stats = f'{stats} - {news} new' if stats else f'{news} new'
    parts = [html.escape(p, quote=False) for p in (text, hint, f'{unwatched} unwatched', last_line, error_line) if p]
    return name, text, stats, '\n'.join(parts), color
