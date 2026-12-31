"""The names and files of media: how an episode is titled and numbered, what a feed's entries give, where an episode's files
go on disk (and which of them are partial downloads), and downloading one episode. No GTK, no store."""

import os
import re
import urllib.error
import urllib.parse
import urllib.request


from .hls import DownloadCancelled, download_hls, is_hls


USER_AGENT = 'flux-tray (+https://github.com/defaultpoi/flux-tray)'
HTTP_TIMEOUT_SECONDS = 30
VIDEO_EXTENSIONS = ('.mp4', '.m4v', '.mkv', '.webm', '.avi', '.mov', '.mpg', '.mpeg', '.ogv')
AUDIO_EXTENSIONS = ('.mp3', '.m4a', '.ogg', '.opus', '.flac', '.wav')
SUBTITLE_EXTENSIONS = ('.srt', '.vtt', '.ass')


# ---- sources ---------------------------------------------------------------

# ---- titles, numbering, order ---------------------------------------------

_EPISODE_RE = re.compile(r'\bS(\d{1,2})\s?E(\d{1,3})\b|\b(\d{1,2})x(\d{2,3})\b', re.IGNORECASE)


def season_episode(title):
    """(season, episode) read from 'S01E05' or '1x05' in a title, else (None, None)."""
    match = _EPISODE_RE.search(title or '')
    if not match:
        return None, None
    season, episode = (match.group(1), match.group(2)) if match.group(1) else (match.group(3), match.group(4))
    return int(season), int(episode)


def clean_title(title, names=()):
    """The episode's own title: archive.org and many feeds put the series name in
    front and the number in the middle ('Show S01E05 Pilot'), which the row and the
    file name already carry. Falls back to the full title when nothing is left."""
    text = title or ''
    for name in sorted((n for n in names if n), key=len, reverse=True):  # 'Show' must not cut 'Show (site)' to '(site)'
        if text.lower().startswith(name.lower()):
            text = text[len(name):]
            break
    text = _EPISODE_RE.sub('', text, count=1)
    text = re.sub(r'\s{2,}', ' ', text)
    text = re.sub(r'\s*[\-\u2013\u2014:\u00b7|]\s*[\-\u2013\u2014:\u00b7|]+\s*', ' - ', text)  # what the number leaves between two separators
    text = re.sub(r'^[\s\-\u2013\u2014:\u00b7.,|]+|[\s\-\u2013\u2014:\u00b7.,|]+$', '', text)
    return text or (title or '')


def episode_label(episode, total_episodes=None):
    """'S01E05' when the title carried a number, else the date, else ''.
    If total_episodes is provided, shows 'S01E05/8' format for series."""
    if episode.get('season') is not None and episode.get('episode') is not None:
        base = f"S{episode['season']:02d}E{episode['episode']:02d}"
        if total_episodes is not None:
            return f"{base}/{total_episodes}"
        return base
    return episode.get('date') or ''


# ---- reading a source ------------------------------------------------------

_MIME_EXTENSIONS = {'audio/mpeg': '.mp3', 'audio/mp3': '.mp3', 'audio/mp4': '.m4a', 'audio/x-m4a': '.m4a',
                    'audio/ogg': '.ogg', 'audio/opus': '.opus', 'video/mp4': '.mp4', 'video/webm': '.webm',
                    'video/x-matroska': '.mkv', 'video/quicktime': '.mov'}


def _enclosure_extension(href, mime):
    extension = os.path.splitext(urllib.parse.urlparse(href).path)[1].lower()
    if extension in VIDEO_EXTENSIONS + AUDIO_EXTENSIONS:
        return extension
    return _MIME_EXTENSIONS.get((mime or '').lower(), '.mp4' if (mime or '').startswith('video') else '.mp3')


def feed_episodes(parsed):
    """The episodes of a feed that feedparser has read: its entries with an audio or video enclosure."""
    episodes = []
    for entry in parsed.entries:
        enclosure = next((e for e in entry.get('enclosures', [])
                          if (e.get('type') or '').startswith(('audio', 'video'))
                          or os.path.splitext(urllib.parse.urlparse(e.get('href', '')).path)[1].lower()
                          in VIDEO_EXTENSIONS + AUDIO_EXTENSIONS), None)
        if not enclosure or not enclosure.get('href'):
            continue
        published = entry.get('published_parsed') or entry.get('updated_parsed')
        date = f'{published[0]:04d}-{published[1]:02d}-{published[2]:02d}' if published else ''
        episodes.append({'id': entry.get('id') or enclosure['href'], 'title': entry.get('title') or enclosure['href'],
                         'date': date, 'kind': 'feed', 'ref': enclosure['href'], 'url': enclosure['href'],
                         'ext': _enclosure_extension(enclosure['href'], enclosure.get('type')), 'subs': []})
    return episodes


def resolve_files(episode):
    """{'video': {'url','ext'}, 'subs': [{'url','ext','lang'}]} for an episode that has its address (a feed's, or what a
    provider listed); ValueError for one that has none and no provider to ask."""
    if not episode.get('url'):
        raise ValueError('this episode has no address and its provider cannot resolve one')
    return {'video': {'url': episode['url'], 'ext': episode.get('ext') or '.mp4'}, 'subs': episode.get('subs') or []}


# ---- files on disk ---------------------------------------------------------

def safe_name(text, limit=90):
    """A file or folder name made of `text`: no path separators or characters
    that trip up filesystems, no leading dots."""
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]', ' ', text or '')
    text = re.sub(r'\s+', ' ', text).strip(' .')
    return text[:limit].rstrip(' .') or 'untitled'


def episode_basename(source_title, episode, names=()):
    """'Show - S01E05 - Title' (the label is the date when there is no number, and what an episode has none of is left out:
    {} gives the source's name alone); `names` are other names the source goes by, to cut from the front of the title."""
    title = clean_title(episode.get('title'), (source_title, *names))
    parts = [safe_name(source_title), episode_label(episode), safe_name(title) if title else '']
    return ' - '.join(p for p in parts if p)


def episode_basepath(root, source_title, episode, taken=(), names=()):
    """Where an episode's files go, without the extension: in a folder named after
    the source. A name another episode's files already use (`taken` are their paths,
    with or without extension) gets ' (2)'."""
    directory = os.path.join(os.path.expanduser(root), safe_name(source_title))
    stem = episode_basename(source_title, episode, names)
    used = {os.path.splitext(p)[0] for p in taken}
    base, number = os.path.join(directory, stem), 2
    while base in used:
        base = os.path.join(directory, f'{stem} ({number})')
        number += 1
    return base


PARTIAL_SUFFIXES = ('.part', '.ytdl')


def videos_in(root, source_title):
    """The finished videos in a source's folder."""
    directory = os.path.join(os.path.expanduser(root), safe_name(source_title))
    try:
        names = os.listdir(directory)
    except OSError:
        return set()
    return {os.path.join(directory, name) for name in names if os.path.splitext(name)[1].lower() in VIDEO_EXTENSIONS}


def partial_files(base):
    """What an unfinished download of the episode at `base` (no extension) leaves in its folder: `base.<ext>.part`,
    yt-dlp's `.ytdl` and `.part-Frag<n>` pieces, a subtitle's `.part`. Only names that go on with a dot after `base`, so
    another episode whose name begins the same (`... - Title (2)`) is not touched, and nothing that is finished."""
    directory, stem = os.path.split(base)
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    return sorted(os.path.join(directory, name) for name in names
                  if name.startswith(stem + '.') and (name.endswith(PARTIAL_SUFFIXES) or '.part-Frag' in name))


def episode_paths(root, source_title, episode, files, taken=(), names=()):
    """Where an episode's files go: {'video': path, 'subs': [path...]}."""
    base = episode_basepath(root, source_title, episode, taken, names)
    directory = os.path.dirname(base)
    video = base + files['video']['ext']
    base = os.path.basename(base)
    subs, used = [], set()
    for sub in files['subs']:
        lang = sub.get('lang') or ''
        name = f"{base}.{lang}{sub['ext']}" if lang else f"{base}{sub['ext']}"
        while name in used:
            name = f"{base}.{len(used)}{sub['ext']}"
        used.add(name)
        subs.append(os.path.join(directory, name))
    return {'video': video, 'subs': subs}


def download_file(url, dest, progress=None, cancelled=None, block_size=1 << 18, headers=None):
    """Downloads url to dest through dest + '.part', carrying on from a partial
    file when the server allows. `headers` are sent with the request (a Referer, a
    cookie). progress(done, total_or_None) after each block. Raises on failure,
    keeping the partial file for the next try."""
    part = dest + '.part'
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    start = os.path.getsize(part) if os.path.exists(part) else 0
    headers = {'User-Agent': USER_AGENT, **(headers or {})}
    if start:
        headers['Range'] = f'bytes={start}-'
    try:
        response = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=HTTP_TIMEOUT_SECONDS)
    except urllib.error.HTTPError as error:
        if error.code == 416 and start:  # the partial file is all of it
            os.replace(part, dest)
            return dest
        raise
    with response:
        resumed = bool(start) and response.status == 206
        if not resumed:
            start = 0
        length = response.headers.get('Content-Length')
        total = start + int(length) if length and length.isdigit() else None
        done = start
        with open(part, 'ab' if resumed else 'wb') as f:
            while True:
                if cancelled and cancelled():
                    raise DownloadCancelled()
                block = response.read(block_size)
                if not block:
                    break
                f.write(block)
                done += len(block)
                if progress:
                    progress(done, total)
        if total is not None and done < total:
            raise OSError('the connection closed before the end of the file')
    os.replace(part, dest)
    return dest


def download_episode(paths, files, progress=None, cancelled=None, screen=None):
    """Downloads an episode's subtitles (a failing one is skipped) and then its
    video to `paths`; an HLS (.m3u8) video is fetched with ffmpeg, anything else
    as a file (of the versions it offers, the one that suits `screen`, the size of the
    screen in pixels). Each file is asked for with its own `headers`, if it has any.
    Returns {'video': path, 'subs': [the subtitle paths saved]}."""
    saved = []
    for sub, path in zip(files['subs'], paths['subs']):
        try:
            download_file(sub['url'], path, cancelled=cancelled, headers=sub.get('headers'))
            saved.append(path)
        except DownloadCancelled:
            raise
        except (OSError, ValueError):
            pass  # an episode without its subtitles is better than none
    video = files['video']
    if is_hls(video['url']):
        download_hls(video['url'], paths['video'], headers=video.get('headers'), progress=progress, cancelled=cancelled, screen=screen)
    else:
        download_file(video['url'], paths['video'], progress=progress, cancelled=cancelled, headers=video.get('headers'))
    return {'video': paths['video'], 'subs': saved}
