"""Music: the playlists of [music], reading them, and what media.db keeps of each (docs/MEDIA-PLAN.md, section 6).

A playlist is an address that yt-dlp reads (YouTube and YouTube Music, SoundCloud, Bandcamp, Mixcloud), a radio stream
(an `.m3u` or `.pls` address, or `stream:<url>`), or a folder or `.m3u` or `.pls` file on this computer. Its tracks are
read once when it is added and again when it is opened and older than a day. A song the person saves with the heart is
downloaded as it is and from then on is played from the file; the saved songs are the playlist Saved, written to
`Saved.m3u` in the music folder as well. Nothing here knows GTK or mpv: `ui/music.py` draws it and runs the checks and
the downloads, `audio.py` plays it.
"""

import os
import re
import shutil
import urllib.parse

from .fileutil import write_atomic
from .mediafiles import AUDIO_EXTENSIONS, safe_name
from .ytdlp import list_ytdlp_tracks


# The tables of the music, appended to db.MIGRATIONS where the file is opened (app.py): the order of the tuples there is
# the order the migrations were released in and never changes. Never edit a script that has been released.
MUSIC_MIGRATIONS = (
    """
    CREATE TABLE music_playlists (
        source TEXT PRIMARY KEY,
        title TEXT NOT NULL DEFAULT '',
        read REAL NOT NULL DEFAULT 0
    ) WITHOUT ROWID;
    CREATE TABLE music_tracks (
        playlist TEXT NOT NULL REFERENCES music_playlists (source) ON DELETE CASCADE,
        id TEXT NOT NULL,
        site TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL,
        artist TEXT NOT NULL DEFAULT '',
        duration REAL,
        pos INTEGER NOT NULL,
        url TEXT NOT NULL,
        PRIMARY KEY (playlist, id)
    ) WITHOUT ROWID;
    CREATE INDEX music_tracks_order ON music_tracks (playlist, pos);
    CREATE TABLE music_saved (
        site TEXT NOT NULL,
        id TEXT NOT NULL,
        title TEXT NOT NULL,
        artist TEXT NOT NULL DEFAULT '',
        duration REAL,
        playlist TEXT NOT NULL DEFAULT '',
        url TEXT NOT NULL,
        path TEXT,
        added REAL NOT NULL,
        PRIMARY KEY (site, id)
    ) WITHOUT ROWID;
    """,
)

SAVED = 'saved:'  # the source of the playlist Saved: no [music] line can be this (it is not an address)
SAVED_NAME = 'Saved'
SAVED_M3U = 'Saved.m3u'
MAX_LOCAL_TRACKS = 5000  # a folder with more music than this is read up to here
PLAYLIST_EXTENSIONS = ('.m3u', '.m3u8', '.pls')
STREAM_EXTENSIONS = PLAYLIST_EXTENSIONS + ('.aac', '.mp3', '.ogg', '.opus', '.flac', '.m4a')


# ---- reading a source ------------------------------------------------------

def music_source_kind(source):
    """'ytdlp' for what yt-dlp reads, 'stream' for a radio (`stream:` and an address of a playlist file or an audio file:
    mpv plays it as it is), 'local' for a folder or file on this computer, None for anything else."""
    low = source.lower()
    if low.startswith('stream:'):
        return 'stream'
    if low.startswith('yt-dlp:'):
        return 'ytdlp'
    if low.startswith(('http://', 'https://')):
        path = urllib.parse.urlparse(source).path.lower()
        return 'stream' if path.endswith(STREAM_EXTENSIONS) else 'ytdlp'
    if source.startswith(('/', '~')) or low.startswith('file://'):
        return 'local'
    return None


def music_source_target(source):
    """What the reader and the player are given: the address without a `yt-dlp:` or `stream:` prefix, a path without
    `file://` and with `~` expanded."""
    kind = music_source_kind(source)
    if kind == 'ytdlp' and source.lower().startswith('yt-dlp:'):
        return source[len('yt-dlp:'):]
    if kind == 'stream' and source.lower().startswith('stream:'):
        return source[len('stream:'):]
    if kind == 'local':
        path = urllib.parse.unquote(urllib.parse.urlparse(source).path) if source.lower().startswith('file://') else source
        return os.path.expanduser(path)
    return source


def needs_network(source):
    """Whether the playlist is lost with the connection: everything but a folder or file on this computer."""
    return music_source_kind(source) != 'local'


def track_length_text(seconds):
    """'3:05' or '1:02:03'; '' when the length is not known."""
    if not isinstance(seconds, (int, float)) or seconds <= 0:
        return ''
    total = int(round(seconds))
    hours, rest = divmod(total, 3600)
    return f'{hours}:{rest // 60:02d}:{rest % 60:02d}' if hours else f'{rest // 60}:{rest % 60:02d}'


def split_artist_title(title, artist=''):
    """(artist, title): a name that begins with the artist and a dash is cut after it; with no artist given, the part of
    a `Artist - Title` name before the dash is the artist."""
    title = (title or '').strip()
    artist = (artist or '').strip()
    if artist and title.lower().startswith(artist.lower() + ' - '):
        return artist, title[len(artist) + 3:].strip()
    if not artist and ' - ' in title:
        head, _sep, tail = title.partition(' - ')
        if head.strip() and tail.strip():
            return head.strip(), tail.strip()
    return artist, title


# The words of a bracket group at the end of a video's title that say what the video is, not what the song is.
VIDEO_NOISE_WORDS = frozenset({'official', 'video', 'music', 'audio', 'lyrics', 'lyric', 'visualizer', 'visualiser',
                               'hd', 'hq', '4k', '1080p', '720p'})
_TRAILING_GROUP = re.compile(r'\s*[(\[]([^()\[\]]*)[)\]]\s*$')


def clean_song_title(title):
    """The name of a song without what a video's title adds to it: the `(Official Music Video)` or `[Official 4K Video]` at
    its end (a bracket group of nothing but VIDEO_NOISE_WORDS; `(feat. X)`, `(Live)` and `(Remastered 2011)` stay, they say
    which recording it is). A title that would be left empty stays as it is."""
    title = (title or '').strip()
    kept = title
    while True:
        found = _TRAILING_GROUP.search(kept)
        words = re.split(r'[\s,/&+-]+', found.group(1).lower()) if found else []
        if not found or not any(words) or not all(w in VIDEO_NOISE_WORDS for w in words if w):
            break
        kept = kept[:found.start()].rstrip()
    return kept or title


# What follows the dash of `Song - Live at Wembley` or `Song - 2011 Remastered Version`: a note on the recording, not a title.
_VERSION_NOTE = re.compile(r"\b(?:remaster(?:ed)?|live|version|mix|edit|remix|mono|stereo|demo|acoustic|instrumental|unplugged|"
                           r"session|reprise|bonus|deluxe|single|radio)\b", re.I)


def _title_names_its_singer(title):
    """Whether `title` is `Singer - Title`: for a video of a list yt-dlp has no artist and the app takes the channel, which for
    a label, a VEVO channel or a fan is not the singer (`Warner Records Vault` in front of `Metallica - Nothing Else Matters`).
    Not so when what is after the dash is a note on the recording (`Song - Live at Wembley` of the artist `Band`)."""
    head, sep, tail = title.partition(' - ')
    return bool(sep and head.strip() and tail.strip() and not _VERSION_NOTE.search(tail))


def track_label(track):
    """'Artist - Title', or the title alone (see track_names): what the rows, the tooltip, the player's title, `Saved.m3u`
    and the name of a saved file say."""
    artist, title = track_names(track)
    return f'{artist} - {title}' if artist else title


def track_names(track):
    """(artist, title), the artist '' when none is known; the name of the song is cleaned (see clean_song_title) and the channel that is not
    the singer is left out (see _title_names_its_singer; not for a file on this computer, whose artist was read from its name).
    The one place that says what a song is called: the labels and the tags of a saved file come from here."""
    title, artist = clean_song_title(track.get('title')), (track.get('artist') or '').strip()
    if artist and track.get('site') != 'local' and _title_names_its_singer(title):
        artist = ''
    artist, title = split_artist_title(title, artist)
    return artist, title


def _clean_tracks(tracks):
    """The tracks a reader gave, made safe to store: a string id that is unique, a title, a number or nothing for the length,
    and an address to play."""
    clean, seen = [], set()
    for entry in tracks:
        if not isinstance(entry, dict) or entry.get('id') in (None, ''):
            continue
        ident, url = str(entry['id']), entry.get('url')
        if ident in seen or not isinstance(url, str) or not url:
            continue
        seen.add(ident)
        duration = entry.get('duration')
        clean.append({'id': ident, 'site': str(entry.get('site') or ''), 'title': str(entry.get('title') or ident),
                      'artist': str(entry.get('artist') or ''),
                      'duration': float(duration) if isinstance(duration, (int, float)) and duration > 0 else None, 'url': url})
    return clean


def _audio_file(name):
    return os.path.splitext(name)[1].lower() in AUDIO_EXTENSIONS


def _local_track(path, title=None, artist='', duration=None):
    stem = os.path.splitext(os.path.basename(path))[0]
    artist, title = split_artist_title(title or stem, artist)
    return {'id': path, 'site': 'local', 'title': title or stem, 'artist': artist, 'duration': duration, 'url': path}


def read_folder(path):
    """The audio files in a folder and the folders in it, by path; names that begin with a dot are left out. A file's
    artist and title come from its name (`Artist - Title.mp3`)."""
    found = []
    for directory, subdirectories, names in os.walk(path):
        subdirectories[:] = sorted(d for d in subdirectories if not d.startswith('.'))
        found.extend(os.path.join(directory, n) for n in sorted(names) if not n.startswith('.') and _audio_file(n))
        if len(found) >= MAX_LOCAL_TRACKS:
            break
    return [_local_track(p) for p in found[:MAX_LOCAL_TRACKS]]


def _entry_path(entry, base):
    """The path or address an entry of a playlist file names, relative paths taken from the file's own folder."""
    entry = entry.strip()
    if entry.lower().startswith('file://'):
        return urllib.parse.unquote(urllib.parse.urlparse(entry).path)
    if urllib.parse.urlparse(entry).scheme in ('http', 'https'):
        return entry
    return os.path.normpath(os.path.join(base, os.path.expanduser(entry)))


def read_m3u(text, base):
    """The entries of an .m3u or .m3u8 text: `#EXTINF:<seconds>,<title>` gives the title and the length of the entry
    that follows it."""
    tracks, title, duration = [], None, None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith('#EXTINF:'):
            length, _sep, title = line[len('#EXTINF:'):].partition(',')
            title = title.strip() or None
            try:
                duration = float(length.split()[0])
            except (ValueError, IndexError):
                duration = None
            continue
        if line.startswith('#'):
            continue
        path = _entry_path(line, base)
        tracks.append(_local_track(path, title, duration=duration if duration and duration > 0 else None))
        title, duration = None, None
    return tracks


def read_pls(text, base):
    """The entries of a .pls text (`File1=`, `Title1=`, `Length1=`), in the order of their numbers."""
    fields = {}
    for line in text.splitlines():
        key, sep, value = line.strip().partition('=')
        match = re.fullmatch(r'(file|title|length)(\d+)', key.strip().lower())
        if sep and match:
            fields.setdefault(int(match.group(2)), {})[match.group(1)] = value.strip()
    tracks = []
    for number in sorted(fields):
        entry = fields[number]
        if not entry.get('file'):
            continue
        try:
            length = float(entry.get('length', ''))
        except ValueError:
            length = None
        tracks.append(_local_track(_entry_path(entry['file'], base), entry.get('title') or None, duration=length if length and length > 0 else None))
    return tracks


def read_local(path):
    """(title, tracks) of a folder, a playlist file or one audio file. Raises ValueError for what is not there."""
    if os.path.isdir(path):
        return os.path.basename(path.rstrip('/')) or path, read_folder(path)
    if not os.path.isfile(path):
        raise ValueError(f'{path} is not there')
    extension = os.path.splitext(path)[1].lower()
    if extension in PLAYLIST_EXTENSIONS:
        with open(path, encoding='utf-8', errors='replace') as handle:
            text = handle.read()
        reader = read_pls if extension == '.pls' else read_m3u
        return os.path.splitext(os.path.basename(path))[0], reader(text, os.path.dirname(path))
    if _audio_file(path):
        return os.path.splitext(os.path.basename(path))[0], [_local_track(path)]
    raise ValueError(f'{path} is not a folder, a playlist file or a song')


def read_playlist(source, extra_args=()):
    """{'title', 'tracks'} of a source, by what it is (see `music_source_kind`). A radio is one track that mpv plays as it is.
    Raises ValueError for a source that could not be read, with the reason."""
    kind = music_source_kind(source)
    target = music_source_target(source)
    if kind == 'ytdlp':
        title, tracks = list_ytdlp_tracks(target, extra_args)
    elif kind == 'stream':
        title, tracks = target, [{'id': target, 'site': 'stream', 'title': target, 'artist': '', 'duration': None, 'url': target}]
    elif kind == 'local':
        title, tracks = read_local(target)
    else:
        raise ValueError(f'{source} is not an address, a folder or a file')
    return {'title': title or source, 'tracks': _clean_tracks(tracks)}


# ---- what is kept ----------------------------------------------------------

class MusicStore:
    """The playlists and the saved songs in a `db.Db` that has `MUSIC_MIGRATIONS`. Every method is one short transaction
    (or one statement), so it is safe from any thread."""

    def __init__(self, db):
        self.db = db

    # -- the playlists

    def info(self, source):
        """{'title', 'read' (when, as time.time() gave it)} of a playlist that was read at least once, else None."""
        row = self.db.one('SELECT title, read FROM music_playlists WHERE source = ?', (source,))
        return dict(row) if row else None

    def merge(self, source, title, tracks, when):
        """Replaces what is kept of a playlist with a new reading of it."""
        tracks = _clean_tracks(tracks)
        with self.db.transaction():
            self.db.run('INSERT INTO music_playlists (source, title, read) VALUES (?, ?, ?) ON CONFLICT (source) DO UPDATE SET '
                        'title = excluded.title, read = excluded.read', (source, title or '', when))
            self.db.run('DELETE FROM music_tracks WHERE playlist = ?', (source,))
            self.db.many('INSERT INTO music_tracks (playlist, id, site, title, artist, duration, pos, url) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                         [(source, t['id'], t['site'], t['title'], t['artist'], t['duration'], position, t['url'])
                          for position, t in enumerate(tracks)])

    def keep_only(self, sources):
        """Forgets the playlists that are not in `sources` any more (the files and the saved songs stay where they are)."""
        wanted = set(sources)
        for row in self.db.all('SELECT source FROM music_playlists'):
            if row['source'] not in wanted:
                self.db.run('DELETE FROM music_playlists WHERE source = ?', (row['source'],))

    def tracks(self, source):
        """The tracks of a playlist in their order; the playlist Saved gives the saved songs that have a file."""
        if source == SAVED:
            return [{**track, 'url': track['path']} for track in self.saved()]
        rows = self.db.all('SELECT id, site, title, artist, duration, url FROM music_tracks WHERE playlist = ? ORDER BY pos', (source,))
        return [dict(r) for r in rows]

    def track(self, source, track_id):
        return next((t for t in self.tracks(source) if t['id'] == track_id), None)

    def track_count(self, source):
        if source == SAVED:
            return self.db.value('SELECT COUNT(*) FROM music_saved WHERE path IS NOT NULL', default=0)
        return self.db.value('SELECT COUNT(*) FROM music_tracks WHERE playlist = ?', (source,), default=0)

    # -- the saved songs

    def save(self, track, playlist_title, when):
        """Puts a song on the list of those to keep (its file comes later). True when it was not there yet: one song once,
        a song being the pair of its site and its id."""
        return self.db.run('INSERT OR IGNORE INTO music_saved (site, id, title, artist, duration, playlist, url, added) '
                           'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                           (track['site'], track['id'], track['title'], track['artist'], track['duration'], playlist_title or '',
                            track['url'], when)) > 0

    def set_saved_file(self, site, track_id, path):
        self.db.run('UPDATE music_saved SET path = ? WHERE site = ? AND id = ?', (path, site, track_id))

    def set_saved_playlist(self, site, track_id, title):
        """The playlist a saved song is filed under: the folder its file goes to, now and when it is downloaded again."""
        self.db.run('UPDATE music_saved SET playlist = ? WHERE site = ? AND id = ?', (title, site, track_id))

    def saved_song(self, site, track_id):
        row = self.db.one('SELECT * FROM music_saved WHERE site = ? AND id = ?', (site, track_id))
        return dict(row) if row else None

    def saved(self):
        """The saved songs that have a file, in the order they were saved: tracks (with their `path`)."""
        rows = self.db.all('SELECT * FROM music_saved WHERE path IS NOT NULL ORDER BY added, site, id')
        return [dict(r) for r in rows]

    def waiting(self):
        """The saved songs whose file is not there yet (not downloaded, or the download failed)."""
        return [dict(r) for r in self.db.all('SELECT * FROM music_saved WHERE path IS NULL ORDER BY added, site, id')]

    def saved_keys(self):
        """{(site, id)} of every song on the list, whether its file is there or not."""
        return {(r['site'], r['id']) for r in self.db.all('SELECT site, id FROM music_saved')}

    def saved_paths(self):
        """{(site, id): path} of the saved songs that have a file."""
        return {(r['site'], r['id']): r['path'] for r in self.db.all('SELECT site, id, path FROM music_saved WHERE path IS NOT NULL')}

    def unsave(self, site, track_id):
        """Takes a song off the list; returns the path of its file (the caller sends it to the Trash), or None."""
        with self.db.transaction():
            path = self.db.value('SELECT path FROM music_saved WHERE site = ? AND id = ?', (site, track_id))
            self.db.run('DELETE FROM music_saved WHERE site = ? AND id = ?', (site, track_id))
        return path

    def taken_paths(self):
        return {r[0] for r in self.db.all('SELECT path FROM music_saved WHERE path IS NOT NULL')}


# ---- files on disk ---------------------------------------------------------

def saved_basepath(root, playlist_title, track, taken=()):
    """Where a saved song goes, without the extension: `<root>/<playlist>/Artist - Title`, with ' (2)' after a name that
    another saved song's file already has (`taken` are their paths, with or without the extension)."""
    directory = os.path.join(os.path.expanduser(root), safe_name(playlist_title or SAVED_NAME))
    stem = safe_name(track_label(track))
    used = {os.path.splitext(p)[0] for p in taken}
    base, number = os.path.join(directory, stem), 2
    while base in used:
        base = os.path.join(directory, f'{stem} ({number})')
        number += 1
    return base


def write_saved_m3u(root, songs):
    """Rewrites `Saved.m3u` in the music folder with the saved songs whose file is there, paths relative to the folder
    when they are inside it, so that another player can use it. Returns the path of the file."""
    root = os.path.expanduser(root)
    lines = ['#EXTM3U']
    for song in songs:
        path = song.get('path')
        if not path or not os.path.isfile(path):
            continue
        shown = os.path.relpath(path, root) if os.path.commonpath([os.path.realpath(path), os.path.realpath(root)]) == os.path.realpath(root) else path
        seconds = int(song['duration']) if song.get('duration') else -1
        lines.append(f'#EXTINF:{seconds},{track_label(song)}')
        lines.append(shown)
    os.makedirs(root, exist_ok=True)
    target = os.path.join(root, SAVED_M3U)
    write_atomic(target, lambda f: f.write('\n'.join(lines) + '\n'))
    return target


def saved_song_folders(store, sources):
    """{(site, id): the name the folder of a saved song has now}, for `sources` as config.load_music_sources() gives them: the
    name given after the address, else the title the playlist has. A song that is in several playlists goes to the one whose
    title it was saved under, else to the first. A song that is in none (the playlist is not in [music] any more) has no entry."""
    homes = {}
    for source, configured, *_ in sources:
        title = (store.info(source) or {}).get('title') or ''
        for track in store.tracks(source):
            homes.setdefault((track['site'], track['id']), []).append((configured or title or source, title))
    folders = {}
    for song in store.saved() + store.waiting():
        options = homes.get((song['site'], song['id']))
        if options:
            folders[(song['site'], song['id'])] = next((name for name, title in options if song['playlist'] in (title, name)), options[0][0])
    return folders


def plan_saved_renames(root, songs, folders):
    """[(song, old path, new path)]: where the files of the saved `songs` would be if each had been saved now, under the clean
    name of the song (see track_label) in the folder of `folders` (see saved_song_folders), or in the folder it is in when
    `folders` has none for it. A file that is there under that name already, and a song whose file is not there, are left out;
    a name that another saved song or a file has gets ' (2)'."""
    taken = [song['path'] for song in songs if song.get('path')]
    plan = []
    for song in songs:
        old = song.get('path')
        if not old or not os.path.isfile(old):
            continue
        folder = folders.get((song['site'], song['id'])) or os.path.basename(os.path.dirname(old))
        others, ext, extra = [p for p in taken if p != old], os.path.splitext(old)[1], []
        while True:
            new = saved_basepath(root, folder, song, others + extra) + ext
            if new == old or not os.path.exists(new):
                break
            extra.append(new)
        if new != old:
            taken[taken.index(old)] = new
            plan.append((song, old, new))
    return plan


def rename_saved_songs(store, root, sources, apply=False):
    """Gives the saved songs the file name and the folder they would get if they were saved now: the clean name of
    the song, in the folder named after its playlist as it is named now. Returns [(old path, new path)]. With `apply` False
    nothing is touched; with it True the files are moved, `media.db` is told, the folders that were emptied are removed
    and `Saved.m3u` is written again. A song that is waiting for its file is filed under the new folder too."""
    folders = saved_song_folders(store, sources)
    plan = plan_saved_renames(root, store.saved(), folders)
    if apply:
        for song, old, new in plan:
            os.makedirs(os.path.dirname(new), exist_ok=True)
            shutil.move(old, new)
            store.set_saved_file(song['site'], song['id'], new)
        for song in store.saved() + store.waiting():
            folder = folders.get((song['site'], song['id']))
            if folder and folder != song['playlist']:
                store.set_saved_playlist(song['site'], song['id'], folder)
        for directory in {os.path.dirname(old) for _song, old, _new in plan}:
            try:
                os.rmdir(directory)  # only when nothing is left in it
            except OSError:
                pass
        write_saved_m3u(root, store.saved())
    return [(old, new) for _song, old, new in plan]


def downloaded_song(base):
    """The finished audio file that a saved song already has at `base` (its path without the extension), else None: a
    download that was made before is not made again. A partial file does not count."""
    directory, stem = os.path.split(base)
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return None
    for name in names:
        if name.startswith(stem + '.') and os.path.splitext(name)[1].lower() in AUDIO_EXTENSIONS + ('.webm', '.mka', '.aac') \
                and os.path.isfile(os.path.join(directory, name)):
            return os.path.join(directory, name)
    return None


def playable(track, saved_paths):
    """What to play for a track: the file of the song when it is saved and the file is there, else its address."""
    path = saved_paths.get((track.get('site'), track.get('id')))
    return path if path and os.path.isfile(path) else track['url']


# ---- what a row says -------------------------------------------------------

def playlist_row_view(name, title, count, kind, saved=False, playing=False, error=None, read=True, online=True):
    """What a playlist's row shows: (name, stats text, tooltip, marker colour key). `title` is what the source calls it,
    `count` the tracks it has, `kind` what the source is (see `music_source_kind`), `read` whether it was read at least once,
    `error` why the last reading failed."""
    shown = name or title or ''
    if error and not read:
        return shown, 'cannot be read', f'{error}\nClick to try again', 'failed'
    if not read:
        return shown, 'reading', 'Reading the playlist', 'busy'
    stats = 'radio' if kind == 'stream' else f'{count} song' + ('' if count == 1 else 's')
    tips = []
    if playing:
        tips.append('Playing')
    if kind != 'local' and not online and not saved:
        tips.append('Offline: only Saved can be played')
    if error:
        tips.append(f'Last reading failed: {error}')
    return shown, stats, '\n'.join(tips), 'playing' if playing else 'idle'


def track_row_view(track, saved=None, status=None, playing=False, can_save=True):
    """What a track's row shows: (label, length text, heart text, tooltip, marker colour key). `saved` is None when the song
    is not on the list, 'waiting' when it is and its file is not there, 'ready' when it is there; `status` is its entry
    in the downloads ('queued', 'downloading' with a percent, 'failed' with an error)."""
    label, length = track_label(track), track_length_text(track.get('duration'))
    state = (status or {}).get('state')
    if not can_save:
        heart, hint = '', ''
    elif saved == 'ready':
        heart, hint = '\u2665', 'Saved: click the heart to remove it (the file goes to the Trash)'
    elif saved == 'waiting' and state == 'downloading':
        heart, hint = f"{status.get('percent', 0)}%", 'Saving'
    elif saved == 'waiting' and state == 'failed':
        heart, hint = '\u2665!', f"Saving failed: {status.get('error') or 'unknown error'} (click the heart to try again)"
    elif saved == 'waiting':
        heart, hint = '\u2665\u2026', 'Waiting to be saved'
    else:
        heart, hint = '\u2661', 'Click the heart to save this song'
    return label, length, heart, hint, 'playing' if playing else 'idle'


def track_can_be_saved(track):
    """Whether a song has a heart: a file on this computer and a radio are not saved."""
    return track.get('site') not in ('local', 'stream', '')


def find_playing_track(tracks, saved_paths, path):
    """The track of `tracks` that the player has at `path` (the file of the song when it is saved, else its address), or None."""
    if not path:
        return None
    return next((t for t in tracks if path in (t['url'], playable(t, saved_paths))), None)


def tray_heart_line(saved, status=None):
    """The last line of the tray's tooltip: what a right click does to the song that plays, or how its saving goes. `saved`
    and `status` are those of track_row_view."""
    state = (status or {}).get('state')
    if saved == 'ready':
        return '\u2665 saved'
    if saved == 'waiting' and state == 'downloading':
        return f"\u2665\u2026 saving {status.get('percent', 0)}%"
    if saved == 'waiting' and state == 'failed':
        return '\u2665! saving failed, right-click to try again'
    if saved == 'waiting':
        return '\u2665\u2026 waiting to be saved'
    return '\u2661 right-click to save'


def playing_tip(track, source_name, now, saved=None, status=None, can_save=True):
    """The lines the tray icon's tooltip begins with while a song plays or is paused: `\u266a Artist - Title`, then the
    playlist, the place in it and the length, then the heart line. `now` is audio.player_status(); `track` is None for what
    is not one of the playlist's songs (a radio), and the player's own title is used then. '' when there is no name."""
    label = track_label(track) if track else (now.get('title') or '').strip()
    if not label:
        return ''
    where = [source_name] if source_name and source_name != label else []
    index, count = now.get('index'), now.get('count')
    if isinstance(index, int) and isinstance(count, int) and count > 1 and 0 <= index < count:
        where.append(f'{index + 1} of {count}')
    length = track_length_text((track or {}).get('duration') or now.get('duration'))
    if length:
        where.append(length)
    if now.get('paused'):
        where.append('paused')
    lines = [f'\u266a {label}']
    if where:
        lines.append(' \u00b7 '.join(where))
    if track and can_save:
        lines.append(tray_heart_line(saved, status))
    return '\n'.join(lines)
