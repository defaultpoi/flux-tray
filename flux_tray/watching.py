"""What the Watch and Track tabs say of a followed title (docs/MEDIA-PLAN.md, section 3), as plain functions: no GTK, no
files, no network. The data comes from `library.LibraryStore`; `ui/following.py` and `ui/library.py` draw it.
"""

import html

from .library import ENDED, start_label
from .mediafiles import clean_title, episode_label


def site_name(provider):
    """What a provider is shown as: the plugin `fsonline_one` is the site fsonline.one."""
    return (provider or '').replace('_', '.')


def is_listed_in_watch(counts, removal_pending, downloading):
    """True when the Watch tab lists a tracked title that a site has episodes for: it has one to watch, or one is being
    downloaded, or it is a film that is to be removed (so that *I didn't finish it* can be reached). A show whose episodes
    are all watched comes back when a new one appears or a download starts."""
    unwatched, _news, listed = counts
    return bool(listed) and (unwatched > 0 or downloading or removal_pending)


STREAM_STAGES = {  # what a row of Watch says (stats, marker colour, hint) while a click's stream is being got
    'looking': ('Looking…', 'busy', 'Asking the site for it'),
    'starting': ('opening browser', 'busy', 'Opening the browser window'),
    'waiting': ('press play', 'busy', 'Waiting for the browser: press play in its window'),
}


def stream_words(stream, playing):
    """(stats, marker colour key, hint) of a row of Watch in mode=stream. `stream` is what the last click on it is at:
    None, or (stage, sentence): one of the stages of `STREAM_STAGES` while the site is asked, or 'failed' with the one sentence
    that says why not."""
    stage = stream[0] if stream else None
    if stage in STREAM_STAGES:
        return STREAM_STAGES[stage]
    if stage == 'failed':
        return 'failed', 'failed', f"Could not play it from the site: {stream[1] or 'unknown error'} (click to try again)"
    if playing:
        return 'playing', 'playing', 'Playing in mpv'
    return 'stream', 'ready', 'Click to play from the site'


def watch_row_view(name, episode, counts, state, ready, playing, error, removal, last, total_episodes=None, names=(),
                   mode='save', stream=None):
    """What a title's row in Watch shows: (name, next episode text, stats text, tooltip, marker colour key).

    `episode` is the next one to watch (None when there is none), `counts` is (to watch, new, listed), `state` its entry in
    the downloads ('queued', 'downloading' with a percent or, while a browser window is wanted, `browser` ('starting' or 'waiting'), or 'failed' with an error, and `by_hand` when only a click tries it again; None when nothing is going on), `ready`
    whether its file is on disk, `playing` whether mpv is on this title, `error` why the last look at the site failed, `removal`
    how long a film that was watched through has left before it is removed ('' for a film that is not), `last` the episode
    watched last. `names` are the other names the site gives the title, to cut from the front of an episode's title.
    With `mode` 'stream' nothing is downloaded, so none of `state` and `ready` is told: the row says `stream` (what a click
    does: plays it from the site) or, from `stream` (see `stream_words`), what the last click is at."""
    unwatched, news, listed = counts
    last_text = ' '.join(p for p in (episode_label(last, total_episodes),
                                     clean_title(last.get('title'), (name, *names)) or last['id']) if p) if last else ''
    last_line = f'Last watched: {last_text}' if last else ''
    error_line = f'Last check failed: {error}' if error else ''
    if episode is None:
        text = 'all watched' if listed else 'no episodes yet'
        stats, removal_line = (f'{news} new' if news else ''), ''
        if removal and listed:
            stats = f'removed in {removal}'
            removal_line = f'Removed with its file in {removal}. Right-click it and choose "I didn\'t finish it" to keep it.'
        return name, text, stats, '\n'.join(html.escape(p, quote=False) for p in (removal_line, last_line, error_line) if p), 'idle'
    label = episode_label(episode, total_episodes)
    shown = clean_title(episode.get('title'), (name, *names))
    text = ' '.join(p for p in (label, '' if shown.lower() == name.lower() else shown) if p)  # a film is its name only
    kind = (state or {}).get('state')
    if mode == 'stream':
        stats, color, hint = stream_words(stream, playing)
    elif kind == 'downloading' and state.get('browser') == 'starting':  # a window is being opened for the owner (see browsercatch.py)
        stats, color, hint = 'opening browser', 'busy', 'Opening the browser window'
    elif kind == 'downloading' and state.get('browser'):
        stats, color, hint = 'press play', 'busy', 'Waiting for the browser: press play in its window'
    elif kind == 'downloading':
        stats, color = f"{state.get('percent', 0)}%", 'busy'
        hint = 'Click to watch while it downloads' if state.get('part') else 'Downloading'
    elif kind == 'queued':
        stats, color, hint = 'queued', 'busy', 'Waiting to download'
    elif kind == 'failed':
        stats, color = 'failed', 'failed'
        again = 'click to try again' if state.get('by_hand') else 'retried at the next check; click to retry now'
        hint = f"Download failed: {state.get('error') or 'unknown error'} ({again})"
    elif playing:
        stats, color, hint = 'playing', 'playing', 'Playing in mpv'
    elif ready:
        stats, color, hint = 'ready', 'ready', 'Click to play'
    else:
        stats, color, hint = 'not downloaded', 'idle', 'Click to download'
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
        parts.append('no HD copy yet' if not listed else 'ready')
    else:
        if start:
            parts.append(f'from {start}')
        if row['status'] in ENDED:
            parts.append('ended' if row['status'] == 'Ended' else 'cancelled')
        elif row['next_air'] and row['next_air'] >= today_:
            parts.append(f'next episode {row["next_air"]}')
    return ' - '.join(parts)
