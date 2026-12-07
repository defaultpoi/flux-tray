"""state.json: loading with validation and atomic saving."""

import json
import math
import os

from .constants import CONFIG_DIR
from .fileutil import write_atomic
from .log import _log
from .watch import clean_start, clean_watch


STATE_FILE = os.path.join(CONFIG_DIR, 'state.json')
MEDIA_FILE = os.path.join(CONFIG_DIR, 'media.json')  # kept apart: episode lists are long


def _set_aside(path, why):
    """Moves a data file the app cannot use to `path`.corrupt before the empty
    default that replaces it is saved over it, so what was in it can still be
    repaired by hand. One copy is kept: a later corrupt file replaces it."""
    name = os.path.basename(path)
    try:
        os.replace(path, path + '.corrupt')
    except OSError as e:
        _log(f'{name} is {why} and could not be set aside: {e}')
        return
    _log(f'{name} is {why}; moved to {name}.corrupt and started afresh')


OLD_MEDIA_FILES = ('media.json', 'media_cache.json', 'metadata_cache.json')  # what the old media code kept in CONFIG_DIR


def set_aside_old_media_files():
    """The first start with only the library: the files of the old media code are renamed `*.v1`, kept and never read again
    (delete them by hand when you like). A file whose `.v1` is already there is left as it is, so nothing is lost twice.
    `media_discovery_seen` in state.json is not read either, and is left where it is. Returns the names it renamed."""
    renamed = []
    for name in OLD_MEDIA_FILES:
        path = os.path.join(CONFIG_DIR, name)
        if not os.path.exists(path):
            continue
        if os.path.exists(path + '.v1'):
            _log(f'{name} is of the old media code and {name}.v1 is already there: left as it is')
            continue
        try:
            os.rename(path, path + '.v1')
        except OSError as e:
            _log(f'{name} is of the old media code and could not be renamed to {name}.v1: {e}')
            continue
        renamed.append(name)
    if renamed:
        _log(f'the files of the old media code were renamed to *.v1 and are not read any more: {", ".join(renamed)}')
    return renamed


def load_state():
    state = {"seen": {}, "unread": []}
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE) as f:
                loaded = json.load(f)
        except OSError:
            pass  # unreadable right now, which does not make it corrupt: leave it alone
        except ValueError:  # not JSON (JSONDecodeError) or not text (UnicodeDecodeError)
            _set_aside(STATE_FILE, 'not valid JSON')
        else:
            if isinstance(loaded, dict):
                state = loaded
            else:
                _set_aside(STATE_FILE, 'not a JSON object')

    # Validate shape — a corrupted/hand-edited state.json shouldn't crash
    # the app elsewhere; reset just the offending key to a sane default.
    if not isinstance(state.get('seen'), dict):
        state['seen'] = {}
    # Normalize old format (seen was {eid: timestamp}) to new format
    # {eid: {'seen_at': timestamp, 'updated': updated_timestamp_or_None}}
    normalized_seen = {}
    for eid, val in state['seen'].items():
        if isinstance(val, (int, float)):
            normalized_seen[eid] = {'seen_at': val, 'updated': None}
        elif isinstance(val, dict) and 'seen_at' in val:
            normalized_seen[eid] = val
    state['seen'] = normalized_seen
    if not isinstance(state.get('unread'), list):
        state['unread'] = []
    if not isinstance(state.get('available_updates'), list):
        state['available_updates'] = []
    # saved items need an id, a title and a link to be listed and opened
    if isinstance(state.get('read_later'), list):
        state['read_later'] = [e for e in state['read_later']
                               if isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ('id', 'title', 'link'))]
    else:
        state['read_later'] = []
    if isinstance(state.get('orphans'), list):
        state['orphans'] = [name for name in state['orphans'] if isinstance(name, str)]
    else:
        state['orphans'] = []
    if not isinstance(state.get('live_channels'), list):
        state['live_channels'] = []
    if not isinstance(state.get('live_youtube_channels'), list):
        state['live_youtube_channels'] = []
    if not isinstance(state.get('last_checked'), dict):
        state['last_checked'] = {}
    # the track items the person explicitly stopped tracking (removed from Track tab);
    # these are kept so they don't reappear in Discover tab
    # the running countdown's end as a wall-clock timestamp; anything else is dropped
    end = state.get('timer_end')
    if isinstance(end, bool) or not isinstance(end, (int, float)) or not math.isfinite(end):
        state.pop('timer_end', None)

    return state


def _write_json(path, data):
    """Writes `data` to `path` through a temp file of its own, renamed into
    place, so a reader never sees a half-written file and two writers (two
    threads, or a new instance starting while the old one exits) never share
    a temp file. The temp file is removed if anything fails."""
    write_atomic(path, lambda f: json.dump(data, f))


def save_state(state):
    _write_json(STATE_FILE, state)


def _clean_media_entry(entry):
    """One source's stored entry with every field the code reads present and of
    the right type; entries of the wrong shape inside lists are dropped."""
    def strings(value):
        return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []
    def seconds(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    files = entry.get('files')
    last = entry.get('last_watched')
    resume = entry.get('resume')
    return {
        'title': entry['title'] if isinstance(entry.get('title'), str) else '',
        'episodes': [e for e in entry.get('episodes', []) if isinstance(e, dict) and isinstance(e.get('id'), str)]
        if isinstance(entry.get('episodes'), list) else [],
        'known': strings(entry.get('known')),
        'new': strings(entry.get('new')),
        'watched': strings(entry.get('watched')),
        'files': {k: v for k, v in files.items() if isinstance(k, str) and isinstance(v, dict)
                  and isinstance(v.get('video'), str)} if isinstance(files, dict) else {},
        'last_watched': last if isinstance(last, dict) and isinstance(last.get('id'), str) else None,
        # where playback of an unfinished episode stopped, in seconds, by episode id
        'resume': {k: float(v) for k, v in resume.items() if isinstance(k, str) and seconds(v) and v > 0}
        if isinstance(resume, dict) else {},
        # when a watched movie is due to be removed (a time.time() value), None while it is not
        'remove_at': float(entry['remove_at']) if seconds(entry.get('remove_at')) else None,
        'baselined': entry.get('baselined') is True,
        # a source the person added by a click that is a film (the config marks its own with `movie`)
        'movie': entry.get('movie') is True,
        # a series that is no longer followed: nothing more is read or downloaded for it, what was downloaded stays
        'paused': entry.get('paused') is True,
        # the episode a series is to be watched from (see watch.clean_start), and the episodes that it
        # marked as watched (so that moving it earlier gives back those and no others)
        'start': clean_start(entry.get('start')),
        'skipped': strings(entry.get('skipped')),
    }


def new_media_entry():
    return _clean_media_entry({})


def load_media():
    """media.json as {'sources': {url: entry}}; a missing or unreadable file
    starts empty, and a file that is not JSON or not the expected shape is set
    aside as media.json.corrupt first (see _set_aside)."""
    media = {'sources': {}, 'watch': {}}
    try:
        with open(MEDIA_FILE) as f:
            loaded = json.load(f)
    except OSError:
        return media  # the first run has no file; an unreadable one is left alone
    except ValueError:
        _set_aside(MEDIA_FILE, 'not valid JSON')
        return media
    if not isinstance(loaded, dict) or not isinstance(loaded.get('sources', {}), dict):
        _set_aside(MEDIA_FILE, 'not the expected shape')
        return media
    for url, entry in loaded.get('sources', {}).items():
        if isinstance(url, str) and isinstance(entry, dict):
            media['sources'][url] = _clean_media_entry(entry)
    media['watch'] = clean_watch(loaded.get('watch'))
    return media


def save_media(media):
    _write_json(MEDIA_FILE, media)


MAX_UNREAD_ITEMS = 500  # stored unread items; the oldest beyond this are dropped (they stay 'seen')

SEEN_RETENTION_SECONDS = 30 * 24 * 3600  # prune seen-item records older than this


def merge_feed_check(state, now, newly_seen_ids, last_checked, feed_links, new_items, later_items):
    """Applies the result of one round of feed checks to `state`, in place: the ids
    seen (older records are pruned), when each feed was last checked, the feeds' site
    links, the items to read later and the new unread ones (at most MAX_UNREAD_ITEMS,
    the newest first). Items already stored are not added twice. Returns the new
    items and the read-later items that were really added, which may be fewer than
    were given. `seen` records are {'seen_at', 'updated', and 'announced_at' once it has been
    announced as updated} (see items_from_entries)."""
    merged_seen = dict(state.get('seen', {}))
    for eid in newly_seen_ids:
        # The seen dict is already updated in items_from_entries; just ensure new entries have the right structure
        if eid not in merged_seen:
            merged_seen[eid] = {'seen_at': now, 'updated': None}
    cutoff = now - SEEN_RETENTION_SECONDS
    # Prune old entries: keep if seen_at OR updated is within retention period
    # (an entry seen long ago but updated recently must not be pruned, or it
    # will resurface as new on the next check)
    def _is_recent(val):
        seen_at = val.get('seen_at', 0)
        updated = val.get('updated')
        return (isinstance(seen_at, (int, float)) and seen_at >= cutoff) or \
               (isinstance(updated, (int, float)) and updated >= cutoff)

    merged_seen = {eid: val for eid, val in merged_seen.items()
                   if isinstance(val, dict) and _is_recent(val)}

    merged_last_checked = dict(state.get('last_checked', {}))
    merged_last_checked.update(last_checked)

    state['seen'] = merged_seen
    state['last_checked'] = merged_last_checked
    if feed_links:
        links = state.get('feed_links')
        state['feed_links'] = {**(links if isinstance(links, dict) else {}), **feed_links}

    if later_items:
        known = {e['id'] for e in state.get('read_later', [])}
        later_items = [dict(e, saved=now) for e in later_items if e['id'] not in known]
        state['read_later'] = later_items + state.get('read_later', [])
    if new_items:
        existing_ids = {e['id'] for e in state.get('unread', [])}
        # an item already stored is not added twice, unless it is an update of it: that one replaces it
        replaced = {e['id'] for e in new_items if e['id'] in existing_ids and e.get('live')}
        new_items = [e for e in new_items if e['id'] not in existing_ids or e['id'] in replaced]
        if new_items:
            kept = [e for e in state.get('unread', []) if e['id'] not in replaced]
            state['unread'] = (new_items + kept)[:MAX_UNREAD_ITEMS]
    return new_items, later_items
