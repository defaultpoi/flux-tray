"""Music's player: a second mpv with a socket of its own (docs/MEDIA-PLAN.md, section 6).

It runs `--no-video --force-window=no --idle=yes`, is started when a playlist is played and is quit by the caller after it
has been idle for a while. The shared video mpv of playback.py is never touched, so a playlist never takes its maximized
window, and a film or a live stream that starts there pauses the music (`playback.VIDEO_START_HOOKS`; it is not resumed
by itself). A playlist reaches mpv as one `.m3u` file in the runtime folder, with the title of every entry, so that mpv
names what it plays; shuffling is done here, not by mpv, so that the track that was clicked comes first.
"""

import os
import random
import subprocess
import threading
import time

from .fileutil import write_atomic
from .log import _log
from .playback import _mpv_get_properties, _mpv_ipc, _mpv_loadfile_has_index
from .updates import topgrade_env  # the environment for a tool run from the tray: UTF-8, plus ~/.local/bin on PATH (yt-dlp)


_RUNTIME = os.environ.get('XDG_RUNTIME_DIR') or '/tmp'
AUDIO_IPC_SOCKET = os.path.join(_RUNTIME, f'flux-tray-audio-{os.getuid()}.sock')
PLAYLIST_FILE = os.path.join(_RUNTIME, f'flux-tray-music-{os.getuid()}.m3u')
AUDIO_START_TIMEOUT_SECONDS = 10
AUDIO_IDLE_QUIT_SECONDS = 300  # how long the player may sit idle before it is quit
STATUS_PROPERTIES = ['media-title', 'path', 'time-pos', 'duration', 'playlist-pos', 'playlist-count', 'idle-active', 'pause']

_audio_lock = threading.Lock()  # serialises "is mpv up? if not, start it"
_proc = None


def _ipc(commands, timeout=2.0):
    return _mpv_ipc(commands, timeout, socket_path=AUDIO_IPC_SOCKET)


def is_running():
    return _ipc([['get_property', 'pid']], timeout=1.0)


def ensure_player():
    """True if the audio mpv is up, starting one (idle, no window) if not."""
    global _proc
    with _audio_lock:
        if is_running():
            return True
        try:
            os.unlink(AUDIO_IPC_SOCKET)  # a stale socket from a dead mpv
        except OSError:
            pass
        try:
            _proc = subprocess.Popen(['mpv', '--no-video', '--force-window=no', '--idle=yes', '--no-terminal', '--audio-display=no',
                                      f'--input-ipc-server={AUDIO_IPC_SOCKET}'],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, env=topgrade_env())
        except OSError as error:
            _log(f'could not start the audio mpv: {error!r}')
            return False
        deadline = time.monotonic() + AUDIO_START_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if _proc.poll() is not None:
                return False
            if _ipc([['get_property', 'pid']], timeout=0.5):
                return True
            time.sleep(0.1)
        return False


def order_entries(entries, start=None, shuffle=False, rng=random):
    """(entries in the order they will play, the index to start at). With `shuffle` the entry at `start`, if there is one,
    goes first and the others follow in a random order; without it the order stays and `start` is where it begins."""
    entries = list(entries)
    if not entries:
        return [], 0
    if shuffle:
        first = [entries.pop(start)] if isinstance(start, int) and 0 <= start < len(entries) else []
        rng.shuffle(entries)
        return first + entries, 0
    return entries, start if isinstance(start, int) and 0 <= start < len(entries) else 0


def write_playlist(entries, path=None):
    """Writes the entries ((address or path, title) pairs) as an extended .m3u file and returns its path."""
    lines = ['#EXTM3U']
    for url, title in entries:
        lines.append('#EXTINF:-1,' + ' '.join(str(title).split()))
        lines.append(url)
    target = path or PLAYLIST_FILE
    write_atomic(target, lambda f: f.write('\n'.join(lines) + '\n'))
    return target


def play(entries, start=None, shuffle=False, loop=False, rng=random):
    """Plays (address or path, title) entries, replacing what is playing: from the entry at index `start`, in the order they
    are given or shuffled, once through or in a loop. True when the player took it."""
    ordered, index = order_entries(entries, start, shuffle, rng)
    if not ordered:
        return False
    playlist = write_playlist(ordered)
    plain = ['loadfile', playlist, 'replace']
    load = (plain + ([-1] if _mpv_loadfile_has_index() else []) + [f'playlist-start={index}']) if index else plain
    for _attempt in range(2):  # the second try covers mpv quitting right after the probe
        if not ensure_player():
            return False
        if _ipc([['set_property', 'loop-playlist', 'inf' if loop else 'no'], ['set_property', 'pause', False], load]):
            return True
        if load is not plain and _ipc([['set_property', 'loop-playlist', 'inf' if loop else 'no'], ['set_property', 'pause', False], plain]):
            _log(f'mpv did not take playlist-start={index}; playing from the first')
            return True
        time.sleep(0.5)
    return False


def player_status():
    """{'title', 'path', 'position', 'duration', 'index', 'count', 'idle', 'paused'} of the player (None for what mpv cannot
    say now), or None when it is not running."""
    values = _mpv_get_properties(STATUS_PROPERTIES, socket_path=AUDIO_IPC_SOCKET)
    if values is None:
        return None
    return {'title': values.get('media-title'), 'path': values.get('path'), 'position': values.get('time-pos'),
            'duration': values.get('duration'), 'index': values.get('playlist-pos'), 'count': values.get('playlist-count'),
            'idle': bool(values.get('idle-active')), 'paused': bool(values.get('pause'))}


def pause():
    """Pauses what is playing (nothing happens when the player is not running)."""
    return _ipc([['set_property', 'pause', True]], timeout=0.5)


def toggle_pause():
    return _ipc([['cycle', 'pause']])


def quit_player():
    """Ends the audio mpv."""
    return _ipc([['quit']], timeout=1.0)


def idle_expired(idle_since, now):
    """Whether the player has been idle for as long as it may be."""
    return idle_since is not None and now - idle_since >= AUDIO_IDLE_QUIT_SECONDS
