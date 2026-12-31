"""What the Watch and Track tabs say of a followed title (docs/MEDIA-PLAN.md, section 3), as plain functions: no GTK, no
files, no network. The data comes from `library.LibraryStore`; `ui/following.py` and `ui/library.py` draw it.
"""

import html

from .library import ENDED, start_label
from .mediafiles import clean_title, episode_label


def site_name(provider):
    """What a provider is shown as: the plugin `fsonline_one` is the site fsonline.one."""
    return (provider or '').replace('_', '.')


def is_listed_in_watch(counts, downloading):
    """True when the Watch tab lists a tracked title that a site has episodes for: it has one to watch, or one is being
    downloaded. A show whose episodes are all watched comes back when a new one appears or a download starts."""
    unwatched, _news, listed = counts
    return bool(listed) and (unwatched > 0 or downloading)


STREAM_STAGES = {  # what a row of Watch says (stats, marker colour, hint) while a click's stream is being got
    'looking': ('Looking…', 'busy', 'Asking the site for it'),
    'starting': ('opening browser', 'busy', 'Opening the browser window'),
    'waiting': ('press play', 'busy', 'Waiting for the browser: press play in its window'),
}


def stream_words(stream, playing):
    """(stats, marker colour key, hint) of a row of Watch that has nothing on disk or on the way. `stream` is what the last click on it is at:
    None, or (stage, sentence): one of the stages of `STREAM_STAGES` while the site is asked, or 'failed' with the one sentence
    that says why not."""
    stage = stream[0] if stream else None
    if stage in STREAM_STAGES:
        return STREAM_STAGES[stage]
    if stage == 'failed':
        return 'failed', 'failed', f"Could not play it from the site: {stream[1] or 'unknown error'} (click to try again)"
    if playing:
        return 'playing', 'playing', 'Playing in mpv'
    return '', 'ready', 'Click to play from the site'


def download_words(state):
    """(stats, marker colour key, hint) of a row whose file is being downloaded or failed to be, or None. `state` is the
    job's entry in the downloads."""
    kind = (state or {}).get('state')
    if kind == 'downloading' and state.get('browser') == 'starting':  # a window is being opened for the owner (see browsercatch.py)
        return 'opening browser', 'busy', 'Opening the browser window'
    if kind == 'downloading' and state.get('browser'):
        return 'press play', 'busy', 'Waiting for the browser: press play in its window'
    if kind == 'downloading':
        return f"{state.get('percent', 0)}%", 'busy', 'Downloading (a click plays it from the site)'
    if kind == 'queued':
        return 'queued', 'busy', 'Waiting to download (a click plays it from the site)'
    if kind == 'failed':
        again = 'not tried again by itself; a click plays it from the site' if state.get('by_hand') else 'retried at the next check; a click plays it from the site'
        return 'failed', 'failed', f"Download failed: {state.get('error') or 'unknown error'} ({again})"
    return None


def watch_row_view(name, episode, counts, state, ready, playing, error, last, total_episodes=None, names=(), stream=None, film=False):
    """What a title's row in Watch shows: (name, next episode text, stats text, tooltip, marker colour key).

    `episode` is the next one to watch (None when there is none), `counts` is (to watch, new, listed), `state` its entry in
    the downloads ('queued', 'downloading' with a percent or, while a browser window is wanted, `browser` ('starting' or 'waiting'), or 'failed' with an error, and `by_hand` when only a click tries it again; None when nothing is going on), `ready`
    whether its file is on disk, `playing` whether mpv is on this title, `error` why the last look at the site failed, `last`
    the episode watched last. `names` are the other names the site gives the title, to cut from the front of an episode's title. A `film` is named once, by
    `name`: what a site calls it may carry a translation.
    `stream` is what the last click that asked the site is at (see `stream_words`); it goes before what the download says.
    With no click, no download and no file the row says nothing: the green marker and the hover say a click plays it."""
    unwatched, news, listed = counts
    last_text = ' '.join(p for p in (episode_label(last, total_episodes),
                                     clean_title(last.get('title'), (name, *names)) or last['id']) if p) if last else ''
    last_line = f'Last watched: {last_text}' if last else ''
    error_line = f'Last check failed: {error}' if error else ''
    if episode is None:
        text = 'all watched' if listed else 'no episodes yet'
        stats = f'{news} new' if news else ''
        return name, text, stats, '\n'.join(html.escape(p, quote=False) for p in (last_line, error_line) if p), 'idle'
    label = episode_label(episode, total_episodes)
    shown = clean_title(episode.get('title'), (name, *names))
    text = '' if film else ' '.join(p for p in (label, '' if shown.lower() == name.lower() else shown) if p)
    download = download_words(state)
    if stream:
        stats, color, hint = stream_words(stream, playing)
    elif download:
        stats, color, hint = download
    elif ready and not playing:
        stats, color, hint = 'ready', 'ready', 'Click to play'
    else:
        stats, color, hint = stream_words(None, playing)
    if news:
        stats = f'{stats} - {news} new' if stats else f'{news} new'
    parts = [html.escape(p, quote=False) for p in (text, hint, f'{unwatched} unwatched', last_line, error_line) if p]
    return name, text, stats, '\n'.join(parts), color


def track_line(row, listed, today_, error=None):
    """The line under a tracked title in Track: why nothing is there yet, or where it is followed. `row` is an entry of
    `LibraryStore.following`, `listed` how many episodes a site lists for it, `error` why the last look failed."""
    if error:
        return f'Last check failed: {error}'
    start = start_label(row['start'])
    if row['date'] and row['date'] > today_:
        return f'Out {row["date"]}' + (f' - from {start}' if start else '')
    if not row['page']:
        return 'Looking for a site…' + (f' (from {start})' if start else '')
    parts = [f'On {site_name(row["provider"])}']
    if row['type'] == 'movie':
        parts.append('ready' if listed else 'no subs yet' if row.get('no_subs') else 'no HD copy yet')
    else:
        if start:
            parts.append(f'from {start}')
        if row['status'] in ENDED:
            parts.append('ended' if row['status'] == 'Ended' else 'cancelled')
        elif row['next_air'] and row['next_air'] >= today_:
            parts.append(f'next episode {row["next_air"]}')
        if row.get('no_subs'):
            parts.append('no subs yet')
    return ' - '.join(parts)
