"""One persistent mpv fed by streamlink for live streams."""

import atexit
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time as time_module
import webbrowser

from .constants import YOUTUBE_CHECK_TIMEOUT_SECONDS
from .state import STATE_FILE
from .desktop import x_idle_seconds
from .hls import is_hls, is_local_copy
from .links import is_web_url
from .log import _log, _note
from .config import (load_twitch_qualities, load_youtube_qualities, load_twitch_names, load_youtube_names,
                     load_twitch_default_quality, load_youtube_default_quality)


# Emoji, the joiners, selectors and keycap marks that bind them, and nothing that is text in
# any script (the blocks below hold no letters: CJK, Hangul, Arabic, Cyrillic stay)
_EMOJI = re.compile('[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u231A\u231B\u23E9-\u23F3\u23F8-\u23FA'
                    '\u24C2\u25AA\u25AB\u25B6\u25C0\u25FB-\u25FE\u2934\u2935\u200D\u20E3\uFE0E\uFE0F]')


def _strip_emojis(text):
    """The text without its emoji (and the space they leave doubled)."""
    if not text:
        return text
    return re.sub(r'\s{2,}', ' ', _EMOJI.sub('', text)).strip()


# --- Live-stream playback -------------------------------------------------
# One persistent mpv window is shared by every live channel. mpv is started
# idle + maximized with an IPC socket; each click starts `streamlink
# --player-external-http` (serves the stream on a local port, no player of its
# own) and tells the running mpv to `loadfile` that URL, so a new channel
# replaces whatever is playing in the *same* window instead of opening another.
MPV_IPC_SOCKET = os.path.join(
    os.environ.get('XDG_RUNTIME_DIR') or '/tmp', f'flux-tray-mpv-{os.getuid()}.sock')

STREAMLINK_READY_TIMEOUT_SECONDS = 30

MPV_START_TIMEOUT_SECONDS = 10

_player_lock = threading.Lock()  # guards _streamlink_proc

_mpv_lock = threading.Lock()     # serialises "is mpv up? if not, start it"

_streamlink_proc = None

_mpv_proc = None

_playing = None  # (streamlink_proc, site, channel) of the stream mpv is showing

# Live channel cycling: the keys that mpv sends to us while a stream is in its window
LIVE_KEYS_SECTION = 'flux-tray-live'

# For local media (series/movies): (source_url, episode_id) currently playing
_media_playing = None
_media_playing_lock = threading.Lock()


def set_media_playing(source_url, episode_id):
    """Call when starting playback of a media episode."""
    global _media_playing
    with _media_playing_lock:
        _media_playing = (source_url, episode_id)


def clear_media_playing(source_url=None, episode_id=None):
    """Call when media playback ends or is replaced. With the source and the episode, only
    if that episode is still the one marked: playback that went on to another episode, or
    that something else replaced, keeps its own mark."""
    global _media_playing
    with _media_playing_lock:
        if source_url is None or _media_playing == (source_url, episode_id):
            _media_playing = None


def playing_media_episode(source_url):
    """The id of the episode of this media source that mpv is playing, or None."""
    with _media_playing_lock:
        return _media_playing[1] if _media_playing is not None and _media_playing[0] == source_url else None


def is_media_playing(source_url):
    """True if mpv is currently playing an episode from this media source."""
    with _media_playing_lock:
        return _media_playing is not None and _media_playing[0] == source_url


def is_stream_playing(site, channel):
    """True while `channel` on `site` ('Twitch'/'YouTube') is what the shared
    mpv is playing (its streamlink is still running)."""
    with _player_lock:
        playing = _playing
    return bool(playing and playing[1:] == (site, channel) and playing[0].poll() is None)


def _get_currently_live_channels():
    """[(site, channel, quality, display_name)] of the channels the last live check found live
    (read from the state file, which the checks keep), Twitch first."""
    try:
        with open(STATE_FILE, encoding='utf-8') as f:
            state = json.load(f)
    except (OSError, ValueError):
        return []
    if not isinstance(state, dict):
        return []
    channels = []
    for site, key, qualities, names, default in (
            ('Twitch', 'live_channels', load_twitch_qualities, load_twitch_names, load_twitch_default_quality),
            ('YouTube', 'live_youtube_channels', load_youtube_qualities, load_youtube_names, load_youtube_default_quality)):
        entries = [e for e in state.get(key) or [] if isinstance(e, dict) and e.get('channel')]
        if entries:
            quality_of, name_of, default_quality = qualities(), names(), default()
            channels += [(site, e['channel'], quality_of.get(e['channel'], default_quality), name_of.get(e['channel']))
                         for e in entries]
    return channels


def _live_keys_commands(section):
    """The mpv commands that make Left and Right ask us for the previous or next live channel
    while the stream is in its window: an input section of its own, enabled over the
    listener's connection. mpv ties a section to the client that defined it, so the keys go
    back to mpv (seeking again) when that connection closes, also if the app dies; a binding
    made with `keybind` and then set to an empty command would leave them dead for every file
    played afterwards."""
    contents = ('Right script-message flux-tray-next-channel\n'
                'Left script-message flux-tray-prev-channel\n')
    return [['define-section', section, contents, 'force'], ['enable-section', section]]


def _cycle_live_channel(direction):
    """Plays the next (direction 1) or previous (-1) live channel after the one playing, in
    the order of the list; the first or the last when the one playing is not in it. False
    when there is no other live channel."""
    live_channels = _get_currently_live_channels()
    with _player_lock:
        playing = _playing
    here = next((i for i, (site, channel, _q, _n) in enumerate(live_channels)
                 if playing and site == playing[1] and channel == playing[2]), None)
    if here is None:
        index = 0 if direction > 0 else len(live_channels) - 1
    else:
        index = (here + direction) % len(live_channels)
    if not live_channels or index == here:
        return False
    site, channel, quality, name = live_channels[index]
    if site == 'Twitch':
        open_twitch_stream(channel, quality=quality, title=None, name=name)
    else:
        open_youtube_stream(channel, quality=quality, title=None, name=name)
    return True


def live_marker_markup(color, playing):
    """The colored bullet in front of a live row; a play triangle (forced to
    its text form, not the emoji one) while that stream is playing."""
    symbol = '\u25b6\ufe0e' if playing else '\u25cf'
    return f'<span foreground="{color}"><b>{symbol}</b></span>'


def stream_window_title(site, channel, title=None):
    """mpv window title: site, user and stream title separated by bullets."""
    return ' \u00b7 '.join(p for p in (site, channel, title) if p)


def _mpv_ipc(commands, timeout=2.0, socket_path=None):
    """Sends mpv JSON-IPC commands (each a list, e.g. ['loadfile', url,
    'replace']) and waits for one reply per command. True only if mpv is
    reachable and every command answered 'success'. `socket_path` is the socket
    of another mpv (the audio one, see audio.py); the shared video mpv by default."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(socket_path or MPV_IPC_SOCKET)
        for command in commands:
            sock.sendall((json.dumps({'command': command}) + '\n').encode())
        pending = len(commands)
        ok = True
        buf = b''
        while pending > 0:
            chunk = sock.recv(4096)
            if not chunk:
                return False
            buf += chunk
            *lines, buf = buf.split(b'\n')
            for line in lines:
                try:
                    reply = json.loads(line)
                except ValueError:
                    continue
                if 'error' in reply:  # events have no 'error' key
                    pending -= 1
                    if reply['error'] != 'success':
                        ok = False
        return ok
    except OSError:
        return False
    finally:
        sock.close()


def _ensure_mpv():
    """True if an mpv with our IPC socket is running, starting one (idle,
    maximized) if not. --idle=once: it sits empty until the first stream,
    and quits when that playback ends, so the next click starts a fresh one."""
    global _mpv_proc
    with _mpv_lock:
        if _mpv_ipc([['get_property', 'pid']]):
            return True
        try:
            os.unlink(MPV_IPC_SOCKET)  # stale socket from a dead mpv
        except OSError:
            pass
        try:
            _mpv_proc = subprocess.Popen(
                ['mpv', '--idle=once', '--force-window=yes',
                 '--window-maximized=yes', f'--input-ipc-server={MPV_IPC_SOCKET}'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            return False
        deadline = time_module.monotonic() + MPV_START_TIMEOUT_SECONDS
        while time_module.monotonic() < deadline:
            if _mpv_proc.poll() is not None:
                return False
            if _mpv_ipc([['get_property', 'pid']], timeout=0.5):
                return True
            time_module.sleep(0.2)
        return False


VIDEO_START_HOOKS = []  # called, with no arguments, before anything is played in the shared video mpv (the music pauses)


def _load_in_mpv(stream_url, title, start=None, stop_at_end=False, extra_options=(), endings=None):
    """Plays stream_url in the shared mpv window (replacing what's there), from
    `start` seconds in if given. With `stop_at_end`, mpv does not go on to the next file of its playlist when this one
    ends but stays on its last frame (`keep-open=always`, for this file alone). If mpv does not take the options (a form
    of the command it does not know), the file is played from the beginning, and goes on at its end, rather than not at all.
    `extra_options` ('name=value', each value escaped, see `mpv_stream_options`) are options mpv must take for the file to
    play at all (the headers of a stream): when it does not, nothing is played and nothing of them is logged."""
    for hook in VIDEO_START_HOOKS:
        try:
            hook()
        except Exception as error:  # a hook is never a reason not to play
            _log(f'a hook before playing failed: {error!r}')
    plain = ['loadfile', stream_url, 'replace']
    load = plain
    options = ([f'start={start:.1f}'] if start else []) + (['keep-open=always'] if stop_at_end else []) + list(extra_options)
    if options:
        load = plain + [-1, ','.join(options)]
    for _attempt in range(2):  # 2nd try covers mpv quitting right after the probe
        if not _ensure_mpv():
            return False
        if endings:
            endings.connect()
        if _mpv_ipc([['set_property', 'force-media-title', title], load]):
            return True
        if load is not plain and not extra_options and _mpv_ipc([['set_property', 'force-media-title', title], plain]):
            _log(f'mpv did not take {",".join(options)}; playing {"from the beginning" if start else "without it"}')
            return True
        time_module.sleep(0.5)
    return False


def _mpv_option_value(text):
    """A value for loadfile's options, which are a comma separated list: mpv reads a value that starts with `%n%` as the next
    n bytes, whatever they hold (commas, colons, percent signs)."""
    return f'%{len(text.encode())}%{text}'


def mpv_stream_options(headers=None, subs=(), ytdl=None, ytdl_path=None):
    """The options that make mpv ask for a stream the way its provider says, as `loadfile` takes them (see `_load_in_mpv`):
    the Referer and the User-Agent as mpv's own options (a `Referer` among `http-header-fields` was dropped by mpv 0.37), any
    other header with `http-header-fields-append`, one each, and each subtitle address with `sub-files-append`. Every value
    is escaped (`_mpv_option_value`), because an address and a User-Agent hold the commas and colons these lists are cut at.
    mpv's yt-dlp hook is turned off for the file: it would ask the address again without the headers. A subtitle that is not
    an http(s) address is left out (mpv would read it as a file). With `ytdl`, a list of (long option, value) for yt-dlp, the hook
    is on instead and is given them as `ytdl-raw-options` (every value escaped as above: a value holds commas), and `ytdl_path`,
    when there is one, is the yt-dlp it runs (`ytdl_hook-ytdl_path` as an option of the file), so that it is the one the app
    found, in a user bin directory too: this is for a page that yt-dlp reads, which has no headers of its own to give."""
    options = ['ytdl=no' if ytdl is None else 'ytdl=yes']
    if ytdl:
        raw = ','.join(f'{name}={_mpv_option_value(value)}' if value else f'{name}=' for name, value in ytdl)
        options.append(f'ytdl-raw-options={_mpv_option_value(raw)}')
    if ytdl is not None and ytdl_path:
        options.append(f'script-opts-append={_mpv_option_value("ytdl_hook-ytdl_path=" + ytdl_path)}')
    for name, value in (headers or {}).items():
        lowered = name.lower()
        if lowered in ('referer', 'referrer'):
            options.append(f'referrer={_mpv_option_value(value)}')
        elif lowered == 'user-agent':
            options.append(f'user-agent={_mpv_option_value(value)}')
        else:
            options.append(f'http-header-fields-append={_mpv_option_value(f"{name}: {value}")}')
    for sub in subs:
        if is_web_url(sub.get('url')):
            options.append(f'sub-files-append={_mpv_option_value(sub["url"])}')
    return options


# What FFmpeg is told for the pieces of a stream: ask again, from the byte it stopped at, when the connection is cut.
# Without it the rest of that piece is skipped, 10 to 20 seconds of the film.
STREAM_RETRY = ('reconnect=1', 'reconnect_streamed=1', 'reconnect_on_network_error=1', 'reconnect_delay_max=5')


def _only_as_a_stream(url, ytdl):
    """For an HLS address mpv asks itself (no `ytdl`): the options that keep it one entry and whole. When ffmpeg cannot
    load the first segment, mpv otherwise reads the playlist as a list of files and runs through every segment as an entry.
    See STREAM_RETRY for a piece that is cut. A local copy of a playlist is a file to mpv, which then reads about a second
    ahead: it is told to keep the buffer it has for the network."""
    if ytdl is not None or not (is_hls(url) or is_local_copy(url)):
        return []
    # one value: of two options of an entry that have the same name, mpv keeps the last
    retry = f'demuxer-lavf-o={_mpv_option_value(",".join(STREAM_RETRY))}'
    return ['demuxer=lavf', retry] + (['cache=yes'] if is_local_copy(url) else [])


ENTRIES_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'entries.lua')


def mpv_load_script():
    """Loads `entries.lua` into the running shared mpv, once: with it an entry of the playlist can be listed by name before
    its address is known. False when mpv is not reachable or was built without Lua."""
    for attempt in range(20):
        values = _mpv_get_properties(['user-data/flux'])
        if values is None:
            return False
        if values.get('user-data/flux'):
            return True
        if attempt == 0 and not _mpv_ipc([['load-script', ENTRIES_SCRIPT]]):
            return False
        time_module.sleep(0.05)
    return False


def mpv_entry_data(url, title, headers=None, subs=(), stop_at_end=True, start=None):
    """What `entries.lua` plays a listed entry from: the address and the options `play_stream` would give it."""
    options = {'force-media-title': title, **({'keep-open': 'always'} if stop_at_end else {}),
               **({'start': f'{start:.1f}'} if start else {})}
    for item in mpv_stream_options(headers, subs) + _only_as_a_stream(url, None):
        name, value = item.split('=', 1)
        value = re.sub(r'^%\d+%', '', value)
        if name.endswith('-append'):
            options.setdefault(name[:-len('-append')], []).append(value)
        else:
            options[name] = value
    if is_local_copy(url):
        # mpv lets a file that was named in a list reach no network; this one is the app's own copy of a site's playlist
        lavf = dict(pair.split('=', 1) for pair in options.get('demuxer-lavf-o', '').split(',') if pair)
        options['demuxer-lavf-o'] = {**lavf, 'protocol_whitelist': 'file,crypto,data,http,https,tcp,tls,httpproxy'}
    return {'url': url, 'options': options}


def mpv_give_entry(address, data):
    """Says to `entries.lua` what the listed entry `address` plays ({'url', 'options'}), or why it cannot ({'why'})."""
    return _mpv_ipc([['script-message', 'flux-entry', address, json.dumps(data)]])


def mpv_add_entries(entries):
    """Appends [(address, title)] to the shared mpv's playlist, each listed under its title (`loadlist`: a title given to
    `loadfile` is not shown in the list). True when mpv took them."""
    text = '#EXTM3U\n' + ''.join(f'#EXTINF:-1,{" ".join(title.split())}\n{address}\n' for address, title in entries)
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', suffix='.m3u') as listing:
            listing.write(text)
            listing.flush()
            return _mpv_ipc([['loadlist', listing.name, 'append']])
    except OSError:
        return False


def mpv_play_entry(address, title):
    """Replaces the playlist with this one entry and plays it. It is appended, played and the rest cleared, in that order:
    after `loadlist replace`, the end of what was playing leaves mpv on nothing."""
    if not mpv_add_entries([(address, title)]):
        return False
    names = [entry['filename'] for entry in mpv_playlist() or ()]
    return (address in names and _mpv_ipc([['playlist-play-index', len(names) - 1 - names[::-1].index(address)]])
            and _mpv_ipc([['playlist-clear']]))


def _play_listed(address, title, data, endings):
    """As `_load_in_mpv`, for an entry listed by name (`mpv_load_script` has said this mpv can)."""
    for hook in VIDEO_START_HOOKS:
        try:
            hook()
        except Exception as error:
            _log(f'a hook before playing failed: {error!r}')
    if endings:
        endings.connect()
    return mpv_give_entry(address, data) and mpv_play_entry(address, title)


def play_stream(url, title, headers=None, subs=(), stop_at_end=True, start=None, on_finished=None, on_stopped=None, sleep_seconds=0,
                follow=None, ytdl=None, ytdl_path=None, listed_as=None):
    """Plays a stream from its address in the shared mpv window, under `title`, asking the way `headers` says and with the
    subtitles in `subs` ([{'url', ...}], the first is shown). Nothing is saved: the stream is read as it plays. From the
    start, or from `start` seconds in. With `stop_at_end` mpv stays on the last frame when it ends instead of going on to the
    next file. With on_finished, a thread reports how far playback got, as it does for a file (see `_watch_local_playback`,
    which also says what on_stopped and sleep_seconds do): it follows the stream by its address, the `path` mpv gives it. With
    follow, the entry mpv goes on to by itself or by *next* (an entry appended with `mpv_append_stream`) is watched too when
    follow(address) claims it, as for a file.
    True when mpv took it; False when mpv is not installed or would not start, or the address is not http(s): the headers
    would have no meaning for another player, so there is no fallback to the desktop's default one."""
    if not shutil.which('mpv') or not (is_web_url(url) or is_local_copy(url)):
        return False
    endings = _MpvEndings() if on_finished else None
    if listed_as and _ensure_mpv() and mpv_load_script():  # the entry is listed by name, and the watcher knows it by that address
        taken = _play_listed(listed_as, title, mpv_entry_data(url, title, headers, subs, stop_at_end, start), endings)
        url = listed_as
    else:
        taken = _load_in_mpv(url, title, stop_at_end=stop_at_end, **({'endings': endings} if endings else {}),
                             extra_options=mpv_stream_options(headers, subs, ytdl, ytdl_path) + _only_as_a_stream(url, ytdl),
                             **({'start': start} if start else {}))
    if not taken:
        if endings:
            endings.close()
        return False
    _retire_stream()  # a live stream that was in the window has nothing left to serve
    if on_finished:
        threading.Thread(target=_watch_local_playback, args=(url, on_finished),
                         kwargs={'on_stopped': on_stopped, 'sleep_seconds': sleep_seconds, **({'stop_at_end': True} if stop_at_end else {}),
                                 **({'follow': follow} if follow else {}), 'endings': endings},
                         daemon=True).start()
    return True


def mpv_append_stream(url, title, headers=None, subs=(), stop_at_end=True, ytdl=None, ytdl_path=None):
    """Appends a stream to the shared mpv's playlist via IPC, to be asked for the way `headers` says and with the subtitles in
    `subs`, as `play_stream` plays one (docs/STREAM-PLAN.md, M3). Everything that is the entry's own is an option of that
    entry, as for `mpv_append_playlist`: its title, mpv staying on its last frame when it ends (`stop_at_end`, which the
    watcher then quits mpv from) and the options of `mpv_stream_options`. There is no fallback to a plainer form: without
    the headers the stream would not play. True when mpv took it; False when mpv is not reachable (one is never started
    for this: there is nothing to append to) or the address is not http(s)."""
    if not (is_web_url(url) or is_local_copy(url)):
        return False
    options = [f'force-media-title={_mpv_option_value(title)}'] + (['keep-open=always'] if stop_at_end else []) + mpv_stream_options(headers, subs, ytdl, ytdl_path) + _only_as_a_stream(url, ytdl)
    return _mpv_ipc([['loadfile', url, 'append-play', -1, ','.join(options)]])


def mpv_playlist():
    """The shared mpv's playlist as it is now, in order: [{'filename', 'current'}], `filename` being what each entry was loaded
    from (the address of a stream) and `current` the entry mpv is on. (mpv's own `title` of an entry is not given: it is empty
    for an entry that was appended with a title option; that title is what mpv shows once the entry plays.) None when mpv is
    not reachable."""
    values = _mpv_get_properties(['playlist'])
    entries = values.get('playlist') if values else None
    if not isinstance(entries, list):
        return None
    return [{'filename': entry.get('filename'), 'current': bool(entry.get('current'))} for entry in entries if isinstance(entry, dict)]


def mpv_remove_entry(address):
    """Takes the entry that has this address out of the shared mpv's playlist (`playlist-remove` of its index). Not the entry mpv
    is on, which would end what plays: it stays. True when it was removed, False when there is no such entry, it is the
    current one, or mpv is not reachable. Indexes do not move when mpv goes to another entry, only when entries are added or
    removed, so a caller that is the only one to do that need not fear that a *next* pressed meanwhile changes what is removed."""
    entries = mpv_playlist()
    for index, entry in enumerate(entries or ()):
        if entry['filename'] == address:
            return False if entry['current'] else _mpv_ipc([['playlist-remove', index]])
    return False


def mpv_move_entry(address, before):
    """Puts the entry that has `address` in the shared mpv's playlist just before the one that has `before`
    (`playlist-move`). True when it was moved. What plays is not touched."""
    names = [entry['filename'] for entry in mpv_playlist() or ()]
    if address not in names or before not in names:
        return False
    return _mpv_ipc([['playlist-move', names.index(address), names.index(before)]])


def mpv_append_playlist(path, title, stop_at_end=False):
    """Appends a file to the shared mpv's playlist via IPC, under its own title.
    Used for series: when a new episode is downloaded or when starting a series,
    append subsequent episodes so 'next' in mpv works. The title is an option of that file
    alone: `force-media-title` as a property is global, and setting it here renamed the
    episode that was playing, and every one after it, to the title of the last one appended.
    With `stop_at_end`, mpv stays on the last frame when that file ends instead of going on to the next.
    If mpv does not take the options the file is appended with the title mpv gives it."""
    options = f'force-media-title={_mpv_option_value(title)}' + (',keep-open=always' if stop_at_end else '')
    titled = ['loadfile', path, 'append-play', -1, options]
    return _mpv_ipc([titled]) or _mpv_ipc([['loadfile', path, 'append-play']])


def _mpv_get_properties(names, timeout=2.0, socket_path=None):
    """{name: value} for mpv properties over the IPC socket; a property mpv cannot
    give right now (nothing loaded yet) is None. None when mpv is not reachable.
    `socket_path` is the socket of another mpv (see `_mpv_ipc`)."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(socket_path or MPV_IPC_SOCKET)
        for number, name in enumerate(names, 1):
            sock.sendall((json.dumps({'command': ['get_property', name], 'request_id': number}) + '\n').encode())
        values, buf = {}, b''
        while len(values) < len(names):
            chunk = sock.recv(4096)
            if not chunk:
                return None
            buf += chunk
            *lines, buf = buf.split(b'\n')
            for line in lines:
                try:
                    reply = json.loads(line)
                except ValueError:
                    continue
                if 'request_id' in reply and 'error' in reply:  # events have neither
                    values[names[reply['request_id'] - 1]] = reply.get('data') if reply['error'] == 'success' else None
        return values
    except (OSError, IndexError, TypeError):
        return None
    finally:
        sock.close()


class _MpvEndings:
    """A connection of its own to mpv that collects the entries it could not load: `end-file` events whose reason is
    error, which no property says afterwards. Opened before the `loadfile`, so that a failure at once is not missed."""

    def __init__(self):
        self.failed = set()  # playlist entry ids
        self._sock, self._buffer = None, b''

    def connect(self):
        self.close()
        try:
            self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self._sock.connect(MPV_IPC_SOCKET)
            self._sock.setblocking(False)
        except OSError:
            self.close()

    def read(self):
        """Takes in what mpv has said since the last call, without waiting (what it said before it quit too)."""
        while self._sock:
            try:
                chunk = self._sock.recv(4096)
            except BlockingIOError:
                return
            except OSError:
                chunk = b''
            if not chunk:
                self.close()
                return
            *lines, self._buffer = (self._buffer + chunk).split(b'\n')
            for line in lines:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get('event') == 'end-file' and event.get('reason') == 'error':
                    self.failed.add(event.get('playlist_entry_id'))

    def close(self):
        if self._sock:
            self._sock.close()
            self._sock = None


WATCH_POLL_SECONDS = 2.0
WATCH_LOAD_TIMEOUT_SECONDS = 30.0
WATCHED_PERCENT = 90.0
WATCHED_REMAINING_SECONDS = 20.0


WATCH_MAX_MISSES = 5  # polls in a row mpv may leave unanswered (waking from sleep) before it counts as gone
WATCH_MIN_PLAYED_FRACTION = 0.5  # of a file that must have been played, not skipped to, to count as watched
WATCH_MAX_PLAY_SPEED = 3  # a step between two polls of up to this many times real time is playing, not a seek
RESUME_MIN_SECONDS = 20  # an unfinished file is resumed only if it got further than this
RESUME_REWIND_SECONDS = 5  # and from this far before where it stopped, which is known only to a poll
SLEEP_PROMPT = 'Still watching? Press any key to carry on'


def counts_as_watched(percent, remaining, played_fraction=None):
    """Whether a playback that got as far as `percent` of the file, with `remaining`
    seconds left at its furthest point, was watched: through to the credits, or the
    last few seconds of anything that was at least half played. Polling is coarse,
    so the very end of a short file is often never seen. With `played_fraction`, how
    much of the file was actually played rather than skipped over, at least half of
    it must have been: seeking to the end to find one's place is not watching."""
    if percent is None:
        return False
    if played_fraction is not None and played_fraction < WATCH_MIN_PLAYED_FRACTION:
        return False
    return percent >= WATCHED_PERCENT or (percent >= 50 and remaining is not None and remaining <= WATCHED_REMAINING_SECONDS)


def _watch_one_file(path, on_finished, poll=WATCH_POLL_SECONDS, total_seconds=None,
                    on_stopped=None, sleep_seconds=0, idle_seconds=None, stop_at_end=False, endings=None):
    """Follows `path` in the shared mpv until it is replaced or mpv quits, then calls
    on_finished(furthest_percent, least_seconds_remaining) (None where never seen),
    after on_stopped({'position', 'played', 'duration'}) in seconds: where it stopped,
    how much of the file was played (steps of normal playback, not seeks; None if
    mpv gave no times) and the length. With total_seconds, how far it got is measured
    against that, since the length mpv reports for a file that is still being
    downloaded is only an estimate.

    mpv not answering is not taken as it having quit until it has failed
    WATCH_MAX_MISSES polls in a row: a laptop waking from sleep does not answer
    straight away, and giving up then would lose the rest of the file.

    With sleep_seconds, playback is paused (with a question on screen) once that long
    has passed without a key or mouse input, and carries on at the next one, so a film
    that nobody is watching does not run to its end. idle_seconds() tells the time since
    the last input (None when unknown).

    With stop_at_end, the file was loaded to stay on its last frame (see _load_in_mpv): when it gets there mpv is
    quit, as it is when a single file ends, so playback never rolls into the next file by itself.

    on_stopped's dict also has 'went_on_to': the path of the file that took its place in mpv (somebody pressed next or
    previous, or played something else), None when mpv quit or the file never loaded.

    With endings (a _MpvEndings connected before the file was loaded), a file mpv could not load is told from one that was
    replaced: on_stopped's dict has 'failed': True, and the file mpv went on to is returned as for any other, although this
    one never played.

    Returns the path of the file that took its place in mpv, None when mpv quit or
    the file never loaded."""
    percent = remaining = None
    loaded = False
    started = time_module.monotonic()
    misses = 0
    position = played = None
    duration = total_seconds
    paused_by_us = False
    idle_seconds = idle_seconds or x_idle_seconds
    max_step = poll * WATCH_MAX_PLAY_SPEED + 1
    taken_by = None
    entry_ids, failed, waited = set(), False, False  # the playlist entries that hold this file, and whether mpv gave up on it
    between = 0  # polls in a row that found mpv on no file, after this one had loaded
    while True:
        values = _mpv_get_properties(['path', 'percent-pos', 'time-remaining', 'time-pos', 'duration', 'pause']
                                     + (['eof-reached'] if stop_at_end else []) + (['playlist'] if endings else []))
        if endings:
            entry_ids |= {e.get('id') for e in (values or {}).get('playlist') or () if e.get('filename') == path}
            endings.read()  # after the properties: a failure they show the result of has been told by now
            # (with no look at the list before mpv quit, any failure is this file's)
            failed = failed or (position is None and bool(endings.failed & entry_ids if entry_ids else endings.failed))
        if failed:
            other = (values or {}).get('path')
            if other and other != path:
                taken_by = other
            elif values is not None and not waited:
                waited = True  # between two entries mpv has no path for a moment
                time_module.sleep(poll)
                continue
            break
        if values is None:
            misses += 1
            if misses >= WATCH_MAX_MISSES:
                break  # mpv is gone: it quits when the file ends
            time_module.sleep(poll)
            continue
        misses = 0
        if loaded and not values.get('path') and between < WATCH_MAX_MISSES:
            between += 1  # between two entries mpv is on no file for a moment: the next one is not there to be seen yet
            time_module.sleep(min(poll, 0.2))
            continue
        between = 0
        if values.get('path') == path:
            loaded = True
            here, left = values.get('percent-pos'), values.get('time-remaining')
            at = values.get('time-pos')
            if isinstance(at, (int, float)):
                if position is not None and 0 < at - position <= max_step:
                    played += at - position
                elif played is None:
                    played = 0.0
                position = at
            if not total_seconds and isinstance(values.get('duration'), (int, float)) and values['duration'] > 0:
                duration = values['duration']
            if total_seconds:
                here = min(100.0, at * 100.0 / total_seconds) if isinstance(at, (int, float)) else None
                left = max(0.0, total_seconds - at) if isinstance(at, (int, float)) else None
            if isinstance(here, (int, float)) and (percent is None or here > percent):
                percent = here
            if isinstance(left, (int, float)) and (remaining is None or left < remaining):
                remaining = left

            if sleep_seconds:
                idle = idle_seconds()
                if idle is not None and idle >= sleep_seconds and not paused_by_us and not values.get('pause'):
                    paused_by_us = bool(_mpv_ipc([['set_property', 'pause', True], ['show-text', SLEEP_PROMPT, 10000]]))
                elif idle is not None and idle < sleep_seconds and paused_by_us:
                    _mpv_ipc([['set_property', 'pause', False]])
                    paused_by_us = False
            if stop_at_end and values.get('eof-reached') is True:
                _mpv_ipc([['quit']])  # it has reached its end, and stays there: ends like a file played on its own
                break
        elif loaded or time_module.monotonic() - started > WATCH_LOAD_TIMEOUT_SECONDS:
            if loaded:
                taken_by = values.get('path')  # another file took its place (or it never loaded)
            break
        time_module.sleep(poll)
    if on_stopped:
        on_stopped({'position': position, 'played': played, 'duration': duration, 'went_on_to': taken_by,
                    **({'failed': True} if failed else {})})
    on_finished(percent, remaining)
    return taken_by


def _watch_local_playback(path, on_finished, poll=WATCH_POLL_SECONDS, total_seconds=None,
                          on_stopped=None, sleep_seconds=0, idle_seconds=None, follow=None, stop_at_end=False, endings=None):
    """Follows `path` in the shared mpv (see _watch_one_file, which says what on_finished,
    on_stopped, total_seconds and sleep_seconds do), and goes on with the next file when
    mpv moves to one by itself, as it does through a playlist: `follow(path)` is asked
    about the file that took the place of the one just finished and returns None (not
    ours: the watch ends) or {'on_finished': ..., 'on_stopped': ..., 'total_seconds': ...}
    for watching that file in the same way. mpv quitting ends the watch."""
    while True:
        taken_by = _watch_one_file(path, on_finished, poll=poll, total_seconds=total_seconds, on_stopped=on_stopped,
                                   sleep_seconds=sleep_seconds, idle_seconds=idle_seconds, stop_at_end=stop_at_end, endings=endings)
        claimed = follow(taken_by) if follow and taken_by else None
        if not claimed:
            if endings:
                endings.close()
            return
        path, on_finished = taken_by, claimed['on_finished']
        on_stopped, total_seconds = claimed.get('on_stopped'), claimed.get('total_seconds')


def resume_point(position, watched):
    """Where to carry on from next time, in seconds, or None: nowhere for a file that
    was watched through or that got hardly anywhere, otherwise a few seconds before
    where it stopped."""
    if watched or not isinstance(position, (int, float)) or position < RESUME_MIN_SECONDS:
        return None
    return max(0.0, position - RESUME_REWIND_SECONDS)


def play_media_file(path, title, on_finished=None, total_seconds=None, start=None, on_stopped=None, sleep_seconds=0, follow=None,
                    stop_at_end=False):
    """Plays a local file in the shared mpv window (replacing a stream or another
    file in it, the way one stream replaces another); subtitles saved next to it with
    the same name load on their own. True when it was handed to a player. With
    `start`, from that many seconds in. With on_finished, a thread reports how far
    playback got (see _watch_local_playback, which also says what on_stopped and
    sleep_seconds do; total_seconds is the length of a file that is still being
    downloaded). With follow, the file mpv goes on to by itself (the next of a
    playlist) is watched too when follow(path) claims it. With stop_at_end, mpv does not roll on into the next file of
    its playlist when a file ends: it is quit there (pressing next still goes on). Without mpv the file goes to the
    desktop's default player, untracked."""
    if not shutil.which('mpv'):
        try:
            subprocess.Popen(['xdg-open', path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except OSError:
            return False
    if not _load_in_mpv(path, title, start=start, **({'stop_at_end': True} if stop_at_end else {})):
        return False
    _retire_stream()  # a stream that was in the window has nothing left to serve
    if on_finished:
        threading.Thread(target=_watch_local_playback, args=(path, on_finished),
                         kwargs={'total_seconds': total_seconds, 'on_stopped': on_stopped, 'sleep_seconds': sleep_seconds,
                                 'follow': follow, **({'stop_at_end': True} if stop_at_end else {})},
                         daemon=True).start()
    return True


def _retire_stream():
    """Called once a file has replaced a stream in the shared mpv: the stream's streamlink
    is stopped (as when the next stream replaces it) and no row shows it as playing."""
    global _playing
    with _player_lock:
        _playing = None
    _stop_mpv_event_listener()
    _stop_streamlink()


def _stop_streamlink():
    global _streamlink_proc
    with _player_lock:
        proc, _streamlink_proc = _streamlink_proc, None
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
        except OSError:
            pass


# --- MPV event listener for live channel cycling ---
_listener = None  # (thread, stop event) of the running listener
_listener_lock = threading.Lock()
_listener_count = 0


def _send_mpv_commands(sock, commands):
    for command in commands:
        sock.sendall(json.dumps({'command': command}).encode() + b'\n')


def _mpv_event_listener(stop, section):
    """A thread that holds its own connection to mpv while a stream is in its window: it puts
    the live-channel keys in (see _live_keys_commands), then waits for the client-message
    events that Left and Right send and cycles the channel. Ends when `stop` is set (the
    keys are taken out first), and keeps trying to connect while mpv is not up."""
    while not stop.is_set():
        sock = None
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(0.25)
            sock.connect(MPV_IPC_SOCKET)
            _send_mpv_commands(sock, _live_keys_commands(section))
            buf = b''
            while not stop.is_set():
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                buf += chunk
                *lines, buf = buf.split(b'\n')
                for line in lines:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if event.get('event') == 'client-message':
                        args = event.get('args') or []
                        if args[:1] == ['flux-tray-next-channel']:
                            _cycle_live_channel(1)
                        elif args[:1] == ['flux-tray-prev-channel']:
                            _cycle_live_channel(-1)
            if stop.is_set():
                _send_mpv_commands(sock, [['disable-section', section]])
        except OSError:
            pass  # mpv is not running (yet), or went away
        finally:
            if sock:
                try:
                    sock.close()
                except OSError:
                    pass
        stop.wait(0.5)


def _ensure_mpv_event_listener():
    """Starts the listener unless one is running. Every listener has its own stop flag and
    its own section name, so one that is still ending cannot take the keys from the next."""
    global _listener, _listener_count
    with _listener_lock:
        if _listener and _listener[0].is_alive() and not _listener[1].is_set():
            return
        _listener_count += 1
        stop = threading.Event()
        thread = threading.Thread(target=_mpv_event_listener, args=(stop, f'{LIVE_KEYS_SECTION}-{_listener_count}'),
                                  daemon=True)
        _listener = (thread, stop)
        thread.start()


def _stop_mpv_event_listener():
    """Ends the listener: the keys go back to mpv."""
    with _listener_lock:
        if _listener:
            _listener[1].set()


def _stop_streamlink_on_exit():
    """Stop streamlink on exit, but only if no live stream is currently playing.
    If a live stream is playing, leave mpv and streamlink running so the user
    can continue watching after the app exits."""
    with _player_lock:
        playing = _playing
    # If a live stream is playing (streamlink proc is alive), don't stop it
    if playing is not None and playing[0] is not None and playing[0].poll() is None:
        _note('Live stream playing on exit: leaving mpv and streamlink running')
        return
    _stop_mpv_event_listener()
    _stop_streamlink()


atexit.register(_stop_streamlink_on_exit)


def _is_current_streamlink(proc):
    with _player_lock:
        return _streamlink_proc is proc


def _free_local_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]
    finally:
        s.close()


def _apply_stream_title(proc, url, site, channel, name=None):
    """Refines the window title with the author's display name and stream title
    from `streamlink --json` (external-http mode has no {author}/{title}
    substitution of its own): '<site> \u00b7 <author> \u00b7 <title>'. A display
    name from the config is used instead of the author. Emojis from stream titles
    (e.g., \U0001f534) are stripped."""
    try:
        result = subprocess.run(['streamlink', '--json', url],
                                capture_output=True, text=True,
                                timeout=YOUTUBE_CHECK_TIMEOUT_SECONDS, encoding='utf-8')
        meta = json.loads(result.stdout).get('metadata') or {}
    except Exception:
        return
    title = stream_window_title(site, name or meta.get('author') or channel, _strip_emojis(meta.get('title')))
    if meta and _is_current_streamlink(proc):
        _mpv_ipc([['set_property', 'force-media-title', title]])


def _stop_streamlink_when_mpv_exits(proc):
    """The external-http server would otherwise serve forever after the mpv
    window is closed; stop it once mpv has been gone for two checks."""
    misses = 0
    while proc.poll() is None:
        time_module.sleep(3)
        if _mpv_ipc([['get_property', 'pid']], timeout=1):
            misses = 0
            continue
        misses += 1
        if misses >= 2:
            try:
                proc.terminate()
            except OSError:
                pass
            return


def _play_in_shared_mpv(url, quality, site, channel, fallback_url, title=None, name=None):
    """Worker thread: serve the stream via streamlink, load it into the
    shared mpv. Falls back to the browser if anything fails (unless a newer
    click has superseded this one).

    The previous stream's streamlink is deliberately left running until mpv
    has been told to load the new one: killing it first would end the file
    mpv is playing, and with --idle=once mpv quits when playback ends -- the
    window would close and reopen instead of being reused."""
    port = _free_local_port()
    try:
        proc = subprocess.Popen(
            ['streamlink', '--player-external-http',
             '--player-external-http-interface', '127.0.0.1',
             '--player-external-http-port', str(port), url, quality],
            # streamlink logs to stdout in some versions and stderr in others;
            # read both through one pipe
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors='replace', encoding='utf-8')
    except Exception as e:
        _log(f'could not start streamlink: {e}')
        webbrowser.open(fallback_url)
        return
    global _streamlink_proc
    with _player_lock:
        previous, _streamlink_proc = _streamlink_proc, proc
    # streamlink logs this line once its local server is listening; mpv can
    # connect from then on (it fetches the actual stream on first request).
    watchdog = threading.Timer(STREAMLINK_READY_TIMEOUT_SECONDS, proc.kill)
    watchdog.start()
    ready = False
    recent = []  # last few log lines, for the failure message
    try:
        for line in proc.stdout:
            recent = (recent + [line.strip()])[-4:]
            if 'access with one of' in line:
                ready = True
                break
    finally:
        watchdog.cancel()
    loaded = ready and _load_in_mpv(f'http://127.0.0.1:{port}/',
                                    stream_window_title(site, name or channel, title))
    if not loaded:
        superseded = not _is_current_streamlink(proc)
        if not superseded:
            with _player_lock:  # the previous stream (if still alive) stays current
                _streamlink_proc = previous if previous is not None and previous.poll() is None else None
            if not ready:
                _log('streamlink never reported its local server; last output: ' + ' | '.join(recent))
            else:
                _log('streamlink is serving, but mpv could not be started or controlled')
        try:
            proc.terminate()
        except OSError:
            pass
        if not superseded:
            webbrowser.open(fallback_url)
        return
    global _playing
    with _player_lock:
        _playing = (proc, site, channel)
    if previous is not None and previous.poll() is None:
        try:
            previous.terminate()  # mpv has already switched over to the new stream
        except OSError:
            pass

    _ensure_mpv_event_listener()  # Left and Right now cycle the live channels

    threading.Thread(target=_apply_stream_title, args=(proc, url, site, channel, name), daemon=True).start()
    threading.Thread(target=_stop_streamlink_when_mpv_exits, args=(proc,), daemon=True).start()
    for _line in proc.stdout:  # drain so streamlink never blocks on a full pipe
        pass


def _open_live_stream(url, quality, site, channel, fallback_url, title=None, name=None):
    if shutil.which('streamlink') and shutil.which('mpv'):
        try:
            threading.Thread(
                target=_play_in_shared_mpv,
                args=(url, quality, site, channel, fallback_url, title, name),
                daemon=True).start()
            return
        except Exception:
            pass
    webbrowser.open(fallback_url)


def open_twitch_stream(channel, quality='best', site='Twitch', title=None, name=None):
    """Plays the stream in the shared, maximized mpv window (see above) if
    streamlink and mpv are installed; falls back to opening the channel in
    the browser otherwise, or if starting playback fails."""
    _open_live_stream(f'twitch.tv/{channel}', quality, site, channel,
                      f'https://twitch.tv/{channel}', title, name)


def open_youtube_stream(channel, quality='best', title=None, name=None):
    """Same as open_twitch_stream (shared mpv window); falls back to the
    channel's page in the browser."""
    _open_live_stream(f'https://www.youtube.com/{channel}/live', quality,
                      'YouTube', channel, f'https://www.youtube.com/{channel}', title, name)
