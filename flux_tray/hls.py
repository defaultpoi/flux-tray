"""Downloading HLS (.m3u8) streams with ffmpeg.

Many sites serve a video as an HLS playlist. The best version is picked from a
master playlist, the length is taken from the playlist itself (ffprobe fails on
some servers), and ffmpeg copies the streams without re-encoding into a file
that appears under its final name only when it is complete.
"""

import contextlib
import hashlib
import http.client
import http.server
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from collections import deque

from .links import is_web_url
from .network import request_failed
from .updates import topgrade_env  # the environment for a tool run from the tray: UTF-8, plus ~/.local/bin on PATH


class DownloadCancelled(Exception):
    pass


PLAYLIST_TIMEOUT_SECONDS = 30
PLAYLIST_MAX_BYTES = 5_000_000
STALL_SECONDS = 120  # without a byte of output for this long the stream is given up on
POLL_SECONDS = 0.5  # how often a running download looks at cancelled() and the stall clock
DEFAULT_USER_AGENT = 'Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0'
FORMATS = {'.ts': 'mpegts', '.mkv': 'matroska', '.mp4': 'mp4'}  # what ffmpeg writes, by the extension asked for
DEFAULT_EXTENSION = '.mkv'  # seeks properly and takes any codec; .ts is fine too

_ATTRIBUTE_RE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')
_EXTINF_RE = re.compile(r'^#EXTINF:([\d.]+)', re.MULTILINE)
_PROGRESS_LINE_RE = re.compile(r'^[a-z_0-9]+=')


def is_hls(url):
    return urllib.parse.urlparse(url).path.lower().endswith(('.m3u8', '.m3u'))


def parse_master(text, base_url):
    """[{'url', 'bandwidth', 'width', 'height'}] for the variants of a master playlist (width and
    height 0 where it does not say); empty for a media playlist."""
    lines = text.splitlines()
    variants = []
    for number, line in enumerate(lines):
        if not line.startswith('#EXT-X-STREAM-INF:'):
            continue
        attributes = dict(_ATTRIBUTE_RE.findall(line.split(':', 1)[1]))
        uri = next((l.strip() for l in lines[number + 1:] if l.strip() and not l.startswith('#')), None)
        if not uri:
            continue
        size = re.match(r'(\d+)x(\d+)', attributes.get('RESOLUTION', ''))
        variants.append({'url': urllib.parse.urljoin(base_url, uri),
                         'bandwidth': int(attributes['BANDWIDTH']) if attributes.get('BANDWIDTH', '').isdigit() else 0,
                         'width': int(size.group(1)) if size else 0, 'height': int(size.group(2)) if size else 0})
    return variants


FIT_TOLERANCE = 1.15  # a variant up to this much larger than the screen still counts as fitting it


def pick_variant(variants, screen=None):
    """The variant to download. Without a screen (width, height), or when the variants do
    not say how large they are, the one with the most bandwidth. Otherwise the best one
    that fits the screen, measured as a player shows it, scaled to fit: 1440x720 fits
    1366x768, 1920x1080 does not, and a little more than the screen is fine (see
    FIT_TOLERANCE). When none fits, the smallest of them, so that a stream whose only
    version is larger than the screen is still downloaded."""
    def best(group):
        return max(group, key=lambda v: (v['bandwidth'], v['height']))
    sized = [v for v in variants if v['width'] and v['height']]
    if not screen or not sized:
        return best(variants)

    def oversize(v):  # how many times larger than the screen it is in the direction that limits it
        return max(v['width'] / screen[0], v['height'] / screen[1])
    fitting = [v for v in sized if oversize(v) <= FIT_TOLERANCE]
    return best(fitting) if fitting else min(sized, key=lambda v: (oversize(v), -v['bandwidth']))


def variant_to_play(url, headers=None, screen=None):
    """The address a player is given for a stream. A master playlist is read (with `headers`, the way the site wants to be
    asked) and the version that suits `screen` is taken, see `pick_variant`: a player's own choice would be the highest.
    Any other address, and a media playlist, comes back as it is. Raises what the request raises (ValueError for an address
    that is not http or https)."""
    if not is_hls(url):
        return url
    variants = parse_master(_fetch_text(url, dict(headers or {})), url)
    return pick_variant(variants, screen)['url'] if variants else url


PLAYLIST_COPIES = os.path.join(os.environ.get('XDG_RUNTIME_DIR') or '/tmp', f'flux-tray-streams-{os.getuid()}')
COPY_KEPT_SECONDS = 24 * 3600
_URI_RE = re.compile(r'URI="([^"]*)"')


def local_copy(url, headers=None):
    """What mpv is given for a finished media playlist: a file holding it as this program was answered, every address in
    it written out whole. A site can answer mpv with a playlist whose addresses it then refuses. Anything else (no HLS, a
    master or live playlist, one that cannot be had or kept) comes back as `url`, for mpv to ask itself."""
    if not is_hls(url):
        return url
    try:
        text = _fetch_text(url, dict(headers or {}))
        if not text.startswith('#EXTM3U') or '#EXT-X-ENDLIST' not in text or parse_master(text, url):
            return url
        whole = _whole_addresses(text, url)
        if whole is None:
            return url
        os.makedirs(PLAYLIST_COPIES, mode=0o700, exist_ok=True)
        if os.lstat(PLAYLIST_COPIES).st_uid != os.getuid():
            return url
        for old in os.scandir(PLAYLIST_COPIES):
            if time.time() - old.stat().st_mtime > COPY_KEPT_SECONDS:
                os.remove(old.path)
        path = os.path.join(PLAYLIST_COPIES, hashlib.sha256(url.encode()).hexdigest()[:24] + '.m3u8')
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as out:
            out.write(whole)
    except (OSError, ValueError):
        request_failed()
        return url
    return path


def _whole_addresses(text, base_url):
    """The media playlist `text` with every address in it written out whole; None when a segment is not at an http(s) one."""
    lines = []
    for line in text.splitlines():
        if line.startswith('#'):
            line = _URI_RE.sub(lambda m: f'URI="{urllib.parse.urljoin(base_url, m.group(1))}"', line)
        elif line.strip():
            line = urllib.parse.urljoin(base_url, line.strip())
            if not is_web_url(line):  # a playlist of this computer must not name its files
                return None
        lines.append(line)
    return '\n'.join(lines) + '\n'


PIECE_TRIES, PIECE_WAIT_SECONDS = 4, 1.0


def _fetch_piece(url, headers):
    """The bytes of one piece of a stream, whole. A connection that is cut is asked again, from the byte it stopped at
    where the server can do that. OSError when it cannot be had whole."""
    data = bytearray()
    for attempt in range(PIECE_TRIES):
        if attempt:
            time.sleep(PIECE_WAIT_SECONDS * attempt)
        wanted = {'Range': f'bytes={len(data)}-'} if data else {}
        request = urllib.request.Request(url, headers={'User-Agent': DEFAULT_USER_AGENT, **headers, **wanted})
        try:
            with urllib.request.urlopen(request, timeout=PLAYLIST_TIMEOUT_SECONDS) as response:
                if response.status != 206:  # the whole piece again
                    data.clear()
                length = response.headers.get('Content-Length')
                received = 0
                while chunk := response.read(65536):
                    data += chunk
                    received += len(chunk)
            if length is None or received >= int(length):  # read(n) does not say that a connection ended early
                return bytes(data)
        except (OSError, http.client.HTTPException, ValueError):
            pass
    raise OSError('a piece of the stream was cut off')


class _Served:
    """The playlist `text` at an address of this computer, until the block ends. ffmpeg is given this and not a file: it
    sends the headers it is told on to the pieces only when the playlist itself came over HTTP. The pieces are served
    from here too (`_fetch_piece`): ffmpeg leaves out the rest of a piece whose connection is cut and reports success.
    `lost` holds the pieces that could not be had."""

    def __init__(self, text, headers):
        token = secrets.token_urlsafe(16)
        path = f'/{token}.m3u8'
        pieces, lines = {}, []
        ranges = '#EXT-X-BYTERANGE' in text  # parts of one big file: left to ffmpeg
        for line in text.splitlines():
            if line.strip() and not line.startswith('#') and not ranges:
                name = f'/{token}-{len(pieces)}{os.path.splitext(urllib.parse.urlsplit(line).path)[1]}'
                pieces[name], line = line, name
            lines.append(line)
        body = ('\n'.join(lines) + '\n').encode()
        self.lost = lost = set()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == path:
                    data, kind = body, 'application/vnd.apple.mpegurl'
                elif self.path in pieces:
                    try:
                        data, kind = _fetch_piece(pieces[self.path], headers), 'application/octet-stream'
                    except OSError:
                        lost.add(self.path)
                        self.send_error(502)
                        return
                    lost.discard(self.path)
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                with contextlib.suppress(ConnectionError):  # ffmpeg was stopped
                    self.wfile.write(data)

            def log_message(self, *_args):
                pass

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.address = f'http://127.0.0.1:{self.server.server_port}{path}'

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
        return self

    def __exit__(self, *_error):
        self.server.shutdown()
        self.server.server_close()


def is_local_copy(address):
    """Whether `address` is a file `local_copy` wrote."""
    return os.path.dirname(address) == PLAYLIST_COPIES


def playlist_seconds(text):
    """The length in seconds of a media playlist, from its segments; 0 when it has none."""
    return sum(float(m) for m in _EXTINF_RE.findall(text))


PLACEHOLDER_SECONDS = 120  # what a player sends in place of a video is shorter than this


def stream_seconds(url, headers=None, screen=None):
    """The length of the stream at `url`, of the version `screen` would get; 0 when it cannot be told."""
    try:
        return playlist_seconds(_fetch_text(variant_to_play(url, headers, screen), dict(headers or {})))
    except Exception:  # whatever is wrong with it, playing it will say
        request_failed()
        return 0


def _fetch_text(url, headers):
    if not is_web_url(url):  # urllib would also read file: and ftp: addresses, and a master playlist may name any
        raise ValueError('only http and https playlists are downloaded')
    request = urllib.request.Request(url, headers={'User-Agent': DEFAULT_USER_AGENT, **headers})
    with urllib.request.urlopen(request, timeout=PLAYLIST_TIMEOUT_SECONDS) as response:
        return response.read(PLAYLIST_MAX_BYTES).decode('utf-8', 'replace')


def _ffmpeg_headers(headers):
    """The -user_agent and -headers arguments that make ffmpeg ask the way the plugin says."""
    arguments = []
    agent = next((v for k, v in headers.items() if k.lower() == 'user-agent'), DEFAULT_USER_AGENT)
    arguments += ['-user_agent', agent]
    others = ''.join(f'{k}: {v}\r\n' for k, v in headers.items() if k.lower() != 'user-agent')
    if others:
        arguments += ['-headers', others]
    return arguments


def _ffmpeg_error_text(lines):
    """Why ffmpeg failed, from the lines it printed: the last one that is not a progress line."""
    useful = [l for l in lines if l and not _PROGRESS_LINE_RE.match(l)]
    return (useful[-1] if useful else 'ffmpeg failed')[:300]


def _run_ffmpeg(ffmpeg, url, dest, extension, headers, env, total, progress, cancelled, stall_seconds, lost=()):
    """The ffmpeg run of `download_hls`: copies the stream at `url` into dest + '.part' and renames it when it is whole."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + '.part'
    command = [ffmpeg, '-nostdin', '-y', '-loglevel', 'error', *_ffmpeg_headers(headers), '-i', url,
               '-map', '0:v:0?', '-map', '0:a?', '-c', 'copy']
    if extension == '.mp4':
        command += ['-bsf:a', 'aac_adtstoasc']
    command += ['-f', FORMATS[extension], '-progress', 'pipe:1', '-nostats', part]
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env, encoding='utf-8')

    state = {'seconds': 0.0, 'size': 0}
    tail = deque(maxlen=20)

    def read():  # ffmpeg writes about a dozen lines per update and stops when nobody reads them
        for line in proc.stdout:
            line = line.strip()
            key, _, value = line.partition('=')
            if key in ('out_time_us', 'out_time_ms') and value.lstrip('-').isdigit():  # both are microseconds
                state['seconds'] = max(state['seconds'], int(value) / 1_000_000)
            elif key == 'total_size' and value.isdigit():
                state['size'] = int(value)
            else:
                tail.append(line)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        last_change, last_seen = time.monotonic(), (0.0, 0)
        reported = None
        while True:
            try:
                proc.wait(timeout=POLL_SECONDS)
                break
            except subprocess.TimeoutExpired:
                pass
            if cancelled and cancelled():
                raise DownloadCancelled()
            seen = (state['seconds'], state['size'])
            if seen != last_seen:
                last_seen, last_change = seen, time.monotonic()
            elif time.monotonic() - last_change > stall_seconds:
                raise ValueError('the stream stopped delivering data')
            if progress and int(seen[0]) != reported:
                reported = int(seen[0])
                progress(reported, int(total) if total else None)
        reader.join(timeout=5)
        if lost:
            raise ValueError('a part of the stream could not be downloaded')
        if proc.returncode != 0:
            raise ValueError(_ffmpeg_error_text(list(tail)))
        if not os.path.exists(part) or os.path.getsize(part) == 0:
            raise ValueError('ffmpeg finished without saving anything')
        os.replace(part, dest)
    except BaseException:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        if os.path.exists(part):
            os.remove(part)
        raise
    finally:
        reader.join(timeout=5)  # the pipe ends when ffmpeg does, and that ends the reader
        if not reader.is_alive():
            proc.stdout.close()  # not while the reader is still blocked in it: that close would wait for the read


def download_hls(url, dest, headers=None, progress=None, cancelled=None, stall_seconds=None, screen=None):
    """Downloads the HLS stream at `url` to `dest` (.mkv, .ts or .mp4) and returns dest.
    `headers` are sent with every request (a Referer, a User-Agent). Of the versions a master
    playlist offers, the one that suits `screen` (width, height) is taken, see pick_variant. progress(seconds,
    total_seconds_or_None) is called as it goes. Raises ValueError for a stream that is
    not finished (live), or when ffmpeg fails or stalls, DownloadCancelled when
    cancelled() turns true. The file is written as dest + '.part' and renamed at the end;
    a failed download leaves nothing, since an HLS download cannot be carried on."""
    headers = dict(headers or {})
    stall_seconds = STALL_SECONDS if stall_seconds is None else stall_seconds
    extension = os.path.splitext(dest)[1].lower()
    if extension not in FORMATS:
        raise ValueError(f'cannot save a stream as {extension or "a file without an extension"}')
    env = topgrade_env()
    ffmpeg = shutil.which('ffmpeg', path=env.get('PATH'))
    if not ffmpeg:
        raise ValueError('ffmpeg is not installed (sudo xbps-install ffmpeg)')

    text = _fetch_text(url, headers)
    variants = parse_master(text, url)
    if variants:
        url = pick_variant(variants, screen)['url']
        text = _fetch_text(url, headers)
    if '#EXT-X-ENDLIST' not in text:
        raise ValueError('this stream is live or not finished yet')
    total = playlist_seconds(text) or None
    if cancelled and cancelled():  # asked to stop while the playlists were being read
        raise DownloadCancelled()

    whole = _whole_addresses(text, url)  # ffmpeg is given what this program was answered, see local_copy
    with _Served(whole, headers) if whole else contextlib.nullcontext() as served:
        address = served.address if served else url
        if whole:  # a proxy of the environment must not be asked for an address of this computer
            env['no_proxy'] = ','.join(p for p in (env.get('no_proxy'), '127.0.0.1') if p)
        _run_ffmpeg(ffmpeg, address, dest, extension, headers, env, total, progress, cancelled, stall_seconds,
                    served.lost if served else ())
    if progress and total:
        progress(int(total), int(total))
    return dest
