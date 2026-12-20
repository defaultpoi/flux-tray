"""config.conf: creating it, reading every section, and the single writer."""

import os
import re
import shlex
import threading
import time

from .constants import CONFIG_DIR, CONFIG_FILE, DEFAULT_HIGHLIGHT_WORDS
from .fileutil import write_atomic
from .log import _log, _note
from .textutil import _fold_text
from .windows import parse_schedule


CHECK_INTERVAL = 600  # default per-feed interval (seconds) when none is set in config.conf


PENDING_CHECK_INTERVAL_SECONDS = 12 * 3600  # default: twice a day, for system-wide package updates


TWITCH_CHECK_INTERVAL_SECONDS = 900  # how often to poll Twitch live status


WEATHER_REFRESH_SECONDS = 1800  # default: 30 minutes (weather and alerts share this cycle)


def ensure_config():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    if os.path.exists(CONFIG_FILE):
        return
    with open(CONFIG_FILE, 'w') as f:
        f.write(
            "[feeds]\n"
            "# Format: URL|custom display name|check interval in minutes|mute rules|read-later rules\n"
            "# All fields after the URL are optional but positional — leave a field empty\n"
            "# to skip it while still setting a later one, e.g. URL||5\n"
            "# Mute rules are 'field=value' separated by ;, matched against the item's\n"
            "# fields (category, author, title, summary, ...); a comma lists several\n"
            "# values (category=a,b,c); * and ? are wildcards, case and accents are\n"
            "# ignored. Matching items are marked read, never shown. Read-later rules (the\n"
            "# fifth field) have the same form; matching items go straight to the Read later list.\n"
            "# https://example.com/feed.xml\n"
            "# https://example.com/feed.xml|My Blog\n"
            "# https://example.com/feed.xml|My Blog|5\n"
            "# https://example.com/feed.xml|My Blog|5|category=sports; author=Some Name\n"
            "# https://example.com/feed.xml|My Blog|5||category=long reads\n"
            "\n"
            "[mute]\n"
            "# Items whose title contains any of these phrases (ignoring case and accents,\n"
            "# substring match) are auto-marked as read and never shown as unread.\n"
            "# One phrase per line, or several separated by | on the same line.\n"
            "# Example:\n"
            "# (P)|Fashion week|Another item\n"
            "\n"
            "[twitch]\n"
            "# Twitch channel login names to watch for live status, one per line:\n"
            "#   channel|display name (optional)|quality (optional)|schedule (optional)\n"
            "# Uses Twitch's own internal (unofficial) API — no account/app needed.\n"
            "# Clicking a live channel plays it (streamlink + mpv, one shared maximized window).\n"
            "# interval=<minutes> sets how often to check (default 15, minimum 1).\n"
            "# quality=<streamlink quality> for channels without their own, e.g.\n"
            "# quality=720p60,720p,best (fallbacks, first available wins; default best).\n"
            "# A schedule limits checking to when the channel is expected to stream\n"
            "# (system local time): [days] HH:MM[-HH:MM], several separated by ;\n"
            "# Days: mon..sun, ranges (tue-sun), lists (mon,wed), daily, weekdays,\n"
            "# weekends; no end time means until midnight. Examples:\n"
            "# The display name is what the popup row and the player window call the\n"
            "# channel (default: the channel name). Leave a field empty to skip it:\n"
            "# examplechannel\n"
            "# namedchannel|Some Name\n"
            "# weeklychannel|||wed 18:00-23:00\n"
            "# dailychannel|Daily Show|720p60|tue-sun 13:00-; sat 10:00-12:00\n"
            "\n"
            "[youtube]\n"
            "# Same format as [twitch]; identifiers are @handle or channel/UC... and\n"
            "# case-sensitive. interval=<minutes>: default 15, minimum 5; quality= as above.\n"
            "\n"
            "[updates]\n"
            "# interval=<hours> between package update scans (default 12, minimum 1).\n"
            "# installer= what Install all runs: auto (topgrade if it is installed, else\n"
            "# xbps-install; the default), topgrade or xbps. Scanning always uses\n"
            "# `xbps-install -Mn -u`, because topgrade cannot list pending updates.\n"
            "# steps= topgrade steps to run, e.g. system, flatpak (default: system, which\n"
            "# is xbps-install -Su xbps then -u). `all` runs every step topgrade finds;\n"
            "# a step that needs a sudo password fails instead of asking. Names are the\n"
            "# ones `topgrade --help` lists under --only: lowercase with underscores.\n"
            "# orphans=false hides the row that offers to remove orphaned packages (those\n"
            "# installed as dependencies that nothing needs any more, `xbps-query -O`).\n"
            "\n"
            "[movies]\n"
            "# Series and movies: Find, Track, Seen and Watch read TMDb (they need tmdb_key); the app looks\n"
            "# for the titles you track on the sites of the providers (addons/providers of the checkout),\n"
            "# plays them in mpv, from their site (mode=stream) or from files it downloads (mode=save).\n"
            "# Podcasts are in [podcasts], below.\n"
            "# mode=stream|save stream plays a title from its site and downloads nothing (the default);\n"
            "# save downloads the next unwatched episodes (with subtitles) and plays the files\n"
            "# path=<folder> downloads go to (default ~/videos)\n"
            "# interval=<minutes> between checks (default 60, minimum 10)\n"
            "# ahead=<n> unwatched episodes kept downloaded per title in mode=save and per podcast (default 2;\n"
            "# 0 downloads only when you click)\n"
            "# screen=<width>x<height> the video size to download: the best that fits it, or the\n"
            "# smallest there is when none does (default: the monitor's own size)\n"
            "# ytdlp=<arguments> added to every yt-dlp run, e.g. -S res:720 --cookies-from-browser firefox\n"
            "# tmdb_key=<API Read Access Token> (themoviedb.org): the token Find and Track read TMDb with\n"
            "# omdb_key=<key> (omdbapi.com): the IMDb rating of every title Find lists, asked once a day (and of a hovered one);\n"
            "# Find's trending lists a title in neither Romanian nor English only with 8.0 or more from 10,000 votes (none without a key)\n"
            "# omdb_daily_limit=<n> requests to OMDb a day (default 1000, the free key's); Find says when it is reached\n"
            "# queue=<id of your TMDb list>: the list you edit on themoviedb.org. A title on it\n"
            "# is tracked; a comment on it can say seen, or from S02E05 (where a show is to be started)\n"
            "\n"
            "[catalogs]\n"
            "# What the Find tab lists, one per line, source|display name (optional)|order (optional).\n"
            "#   source: trending (TMDb's trending titles of the day, the default when there is no line here)\n"
            "#           or list:<id> (a public TMDb list, or your own private one)\n"
            "#   order: for a list, one of TMDb's, e.g. vote_average.desc (default: the list's own order)\n"
            "# trending|Trending\n"
            "# list:8721821|My picks|vote_average.desc\n"
            "\n"
            "[podcasts]\n"
            "# Podcasts, audio or video: one per line, url|display name (optional)|options (optional).\n"
            "#   url: an RSS or Atom feed, a YouTube channel or playlist, or yt-dlp:<url> for any other\n"
            "#        site yt-dlp supports. The newest episode that is not watched comes first; the first\n"
            "#        time a podcast is read only its latest episode waits, the older ones count as watched.\n"
            "#   options: keep=<n> unwatched episodes kept downloaded for this podcast in mode=save, and put\n"
            "#        in mpv's list after the one you click in mode=stream (default: ahead= of [movies]; 0 downloads\n"
            "#        only when you click, or plays just the one you click). Files go to path= of [movies].\n"
            "# mode=stream|save stream plays an episode from its address and downloads nothing (the default);\n"
            "# save downloads the next unwatched episodes and plays the files (a YouTube or yt-dlp: podcast is\n"
            "# played from the page of each episode through mpv's yt-dlp, with ytdlp= of [movies] as far as\n"
            "# mpv can be given it)\n"
            "# https://example.com/podcast.xml|Some Podcast\n"
            "# https://www.youtube.com/@SomeChannel|Some Channel|keep=1\n"
            "\n"
            "[music]\n"
            "# Playlists to play: one per line, url|display name (optional)|options (optional).\n"
            "#   url: a YouTube or YouTube Music playlist, a SoundCloud set, a Bandcamp or Mixcloud page\n"
            "#        (anything yt-dlp reads), a radio stream (an .m3u or .pls address, or stream:<url> for a\n"
            "#        plain Icecast address), or a folder or .m3u file on this computer. DRM services\n"
            "#        (Spotify, Apple Music, Tidal) cannot be played.\n"
            "#   options: shuffle and loop, as words (https://example.com/playlist||shuffle loop)\n"
            "# path=<folder> where the songs you save with the heart go (default ~/Music/)\n"
            "# https://www.youtube.com/playlist?list=PLxxxxxxxx|Some Mix|shuffle\n"
            "# ~/Music/albums|My albums\n"
            "\n"
            "[highlight]\n"
            "# News items whose title or categories contain one of these words pulse in\n"
            "# the popup (one per line, or several separated by |; default: breaking).\n"
            "# Case and accents are ignored, whole words only.\n"
            "# breaking|urgent\n"
            "\n"
            "[network]\n"
            "# reset=<command>: shows a \"Reset network\" button on the Offline banner,\n"
            "# e.g. reset=~/.local/bin/reset-network.sh (runs only when you click it).\n"
            "\n"
            "[actions]\n"
            "# Commands the timer's Schedule mode can run, one per line: Label|command\n"
            "# (built-in defaults if this section is empty: Suspend and Power off).\n"
            "Suspend|loginctl suspend\n"
            "Power off|loginctl poweroff\n"
            "\n"
            "[schedule]\n"
            "# Recurring actions, managed from the popup's Timer > Schedule (or here),\n"
            "# one per line: on|off | HH:MM | days | action label from [actions]\n"
            "# days: daily, weekdays, weekends or e.g. mon,wed,fri. Examples:\n"
            "# on|00:30|daily|Suspend\n"
            "# off|07:00|weekdays|Lock screen\n"
            "# Shared settings: warn=<seconds of warning, 0 = none>, snooze=<minutes the\n"
            "# Snooze button postpones>, grace=<seconds: a run missed by more than this,\n"
            "# e.g. while the machine was asleep, is skipped instead of run late>.\n"
            "warn=60\n"
            "snooze=30\n"
            "grace=120\n"
            "\n"
            "[launcher]\n"
            "# Commands for the popup's Launch button, one per line: Label|command\n"
            "# (run through the shell, so ~, quotes and && work). Examples:\n"
            "# Files|thunar ~\n"
            "# Update system|xfce4-terminal -e \"sudo xbps-install -Su\"\n"
            "\n"
            "[weather]\n"
            "# Coordinates for the weather bar: lat|lon (one line, decimal degrees).\n"
            "# Uses Open-Meteo, no account/key needed. The weather bar stays hidden\n"
            "# until this line is set, e.g.:\n"
            "# <latitude>|<longitude>\n"
            "# interval=<minutes> between weather (and alert) refreshes (default 30, minimum 5).\n"
            "#\n"
            "# alerts=true enables MeteoAlarm severe-weather alerts (European\n"
            "# countries covered by MeteoAlarm) for the country/region matching the\n"
            "# coordinates above (reverse-geocoded automatically via OpenStreetMap).\n"
            "# When an alert is active, the matching weather value and the tray badge\n"
            "# pulse in the alert's color.\n"
            "# The app writes country=/region= back into this section once resolved\n"
            "# and never looks them up again; delete both lines to resolve afresh\n"
            "# (e.g. after changing the coordinates).\n"
            "alerts=false\n"
        )


_CONFIG_SECTIONS = ('feeds', 'mute', 'twitch', 'weather', 'timer', 'youtube', 'updates', 'launcher', 'actions',
                    'schedule', 'network', 'highlight', 'movies', 'catalogs', 'podcasts', 'music')
_CONFIG_RACY_NS = 2 * 10**9  # a file changed less than this long ago may be changed again within the same timestamp
_config_snapshot_lock = threading.Lock()
_config_snapshot = {'path': None, 'sig': None, 'text': None, 'sections': None, 'trusted': False}


def _parse_config_text(text):
    """Parses the text of config.conf into {section: [lines]} for the known sections,
    each a list of raw non-comment, non-empty lines under that [section]."""
    sections = {name: [] for name in _CONFIG_SECTIONS}
    current = None
    for line in text.split('\n'):  # not splitlines(): U+2028 and the like were never line ends here
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('[') and line.endswith(']'):
            current = line[1:-1].strip().lower()
            continue
        if current in sections:
            sections[current].append(line)
    return sections


def _read_config_sections():
    """{section: [lines]} of config.conf for the known sections (see `_parse_config_text`), empty when
    there is no file. The file is parsed once per change of it: a snapshot is kept, and reused while the
    file's inode, size and times are the same. A file changed within the last two seconds is read again
    each time, because another edit could carry the same timestamp, but it is parsed again only if its text
    differs from the snapshot's. The lists returned are the caller's own."""
    path = CONFIG_FILE
    try:
        st = os.stat(path)
    except OSError:
        return _parse_config_text('')
    sig = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    with _config_snapshot_lock:
        snap = _config_snapshot
        if snap['trusted'] and snap['path'] == path and snap['sig'] == sig:
            return {name: list(lines) for name, lines in snap['sections'].items()}
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            text = f.read()
    except FileNotFoundError:  # gone since the stat
        return _parse_config_text('')
    with _config_snapshot_lock:
        snap = _config_snapshot
        sections = snap['sections'] if snap['path'] == path and snap['text'] == text else _parse_config_text(text)
        snap.update(path=path, sig=sig, text=text, sections=sections,
                    trusted=st.st_mtime_ns < time.time_ns() - _CONFIG_RACY_NS)
        return {name: list(lines) for name, lines in sections.items()}


def load_feeds():
    """Returns list of (url, custom_name, interval_seconds)."""
    feeds = []
    for line in _read_config_sections()['feeds']:
        parts = [p.strip() for p in line.split('|')]
        url = parts[0]
        custom_name = parts[1] if len(parts) > 1 and parts[1] else None
        interval_seconds = CHECK_INTERVAL
        if len(parts) > 2 and parts[2]:
            try:
                interval_seconds = max(1, int(parts[2])) * 60
            except ValueError:
                pass
        feeds.append((url, custom_name, interval_seconds))
    return feeds


def load_highlight_words():
    """Words (folded) from [highlight] -- one per line or '|'-separated -- that
    make a news item pulse; 'breaking' if the section has none."""
    words = []
    for line in _read_config_sections()['highlight']:
        for word in line.split('|'):
            word = _fold_text(word)
            if word:
                words.append(word)
    return tuple(words) or DEFAULT_HIGHLIGHT_WORDS


def load_mute_filters():
    """Returns the phrases folded to lowercase without accents; a title is muted
    if it contains any of them (see is_muted)."""
    phrases = []
    for line in _read_config_sections()['mute']:
        for phrase in line.split('|'):
            phrase = _fold_text(phrase)
            if phrase:
                phrases.append(phrase)
    return phrases


def _load_live_entries(section, fold_case):
    """Parses the channel lines of [twitch] / [youtube]:
    'channel|display name|quality|schedule', the last three optional (each may
    be left empty). Returns [(channel, name_or_None, quality_or_None,
    schedule_text_or_None)], de-duplicated case-insensitively (first line wins)
    in config order. Twitch logins are lowercased (fold_case); YouTube
    identifiers keep the casing as typed."""
    entries, seen = [], set()
    for line in _read_config_sections()[section]:
        if '=' in line:
            continue  # a setting (e.g. interval=10), not a channel
        parts = [p.strip() for p in line.split('|', 3)]
        channel = parts[0].lower() if fold_case else parts[0]
        if not channel or channel.lower() in seen:
            continue
        seen.add(channel.lower())
        name = parts[1] if len(parts) > 1 and parts[1] else None
        quality = parts[2] if len(parts) > 2 and parts[2] else None
        schedule = parts[3] if len(parts) > 3 and parts[3] else None
        entries.append((channel, name, quality, schedule))
    return entries


def _entry_schedules(entries):
    """{channel: windows} for the entries that have a valid schedule; an
    invalid one is reported (FLUX_TRAY_DEBUG) and ignored, i.e. that channel is
    then checked all the time rather than never."""
    schedules = {}
    for channel, _name, _quality, text in entries:
        if not text:
            continue
        try:
            schedules[channel] = parse_schedule(text)
        except ValueError as e:
            _log(f'ignoring schedule for {channel!r}: {e}')
    return schedules


def load_twitch_channels():
    """Lowercase Twitch login names to watch, in config order."""
    return [e[0] for e in _load_live_entries('twitch', True)]


DEFAULT_STREAM_QUALITY = 'best'


def _load_live_default_quality(section):
    """The section's 'quality=<streamlink quality>' line: what channels
    without their own quality use (a comma-separated fallback list such as
    720p60,720p,best works); 'best' if there is none."""
    for line in _read_config_sections()[section]:
        key, sep, val = line.partition('=')
        if sep and key.strip().lower() == 'quality' and val.split('#', 1)[0].strip():
            return val.split('#', 1)[0].strip()
    return DEFAULT_STREAM_QUALITY


def load_twitch_default_quality():
    return _load_live_default_quality('twitch')


def load_youtube_default_quality():
    return _load_live_default_quality('youtube')


def load_twitch_qualities():
    """{channel: quality} for lines with a quality; callers default the rest
    to 'best'."""
    return {c: q for c, _n, q, _s in _load_live_entries('twitch', True) if q}


def load_twitch_names():
    """{channel: display name} for lines with one; the rest show the channel name."""
    return {c: n for c, n, _q, _s in _load_live_entries('twitch', True) if n}


def load_twitch_schedules():
    return _entry_schedules(_load_live_entries('twitch', True))


def load_youtube_channels():
    """YouTube channel identifiers to watch, as typed (case-sensitive), e.g.
    '@somehandle' or 'channel/UCxxxxxxxxxxxxxxxxxxxxxx'."""
    return [e[0] for e in _load_live_entries('youtube', False)]


def load_youtube_qualities():
    return {c: q for c, _n, q, _s in _load_live_entries('youtube', False) if q}


def load_youtube_names():
    return {c: n for c, n, _q, _s in _load_live_entries('youtube', False) if n}


def load_youtube_schedules():
    return _entry_schedules(_load_live_entries('youtube', False))


MIN_TWITCH_CHECK_MINUTES = 1


MIN_YOUTUBE_CHECK_MINUTES = 5  # each channel costs a full streamlink run


MIN_UPDATES_CHECK_HOURS = 1


MIN_WEATHER_REFRESH_MINUTES = 5


def _load_commands(section):
    """The `label|command` lines of a section as (label, command) pairs. A line
    without a bar is both; a line with an empty command is skipped."""
    entries = []
    for line in _read_config_sections()[section]:
        label, sep, command = line.partition('|')
        label, command = label.strip(), command.strip()
        if not sep:
            command = label
        if command:
            entries.append((label or command, command))
    return entries


def load_launcher_entries():
    """[(label, command)] from the [launcher] section, config order. A line is
    'Label|command' (the command may itself contain '|'); a line without '|'
    is used as both label and command."""
    return _load_commands('launcher')


def _load_interval(section, default_seconds, minimum, unit_seconds):
    """Seconds from an 'interval=<n>' line in the given section, n counted in
    units of `unit_seconds`. Missing or unparsable -> default; values below
    `minimum` are raised to it (each check hits the network)."""
    for line in _read_config_sections()[section]:
        key, sep, val = line.partition('=')
        if sep and key.strip().lower() == 'interval':
            try:
                return max(minimum, int(val.split('#', 1)[0].strip())) * unit_seconds
            except ValueError:
                return default_seconds
    return default_seconds


def load_twitch_check_interval():
    return _load_interval('twitch', TWITCH_CHECK_INTERVAL_SECONDS, MIN_TWITCH_CHECK_MINUTES, 60)


def load_youtube_check_interval():
    return _load_interval('youtube', YOUTUBE_CHECK_INTERVAL_SECONDS, MIN_YOUTUBE_CHECK_MINUTES, 60)


def load_weather_refresh_interval():
    """Seconds between weather (and alert) refreshes: 'interval=<minutes>' in [weather]."""
    return _load_interval('weather', WEATHER_REFRESH_SECONDS, MIN_WEATHER_REFRESH_MINUTES, 60)


def load_updates_check_interval():
    """Seconds between package update scans: 'interval=<hours>' in [updates]."""
    return _load_interval('updates', PENDING_CHECK_INTERVAL_SECONDS, MIN_UPDATES_CHECK_HOURS, 3600)


UPDATES_INSTALLERS = ('auto', 'topgrade', 'xbps')
DEFAULT_TOPGRADE_STEPS = ('system',)
TOPGRADE_STEP_RE = re.compile(r'^[a-z0-9_]+$')


def load_updates_installer():
    """(installer, steps) from [updates]. `installer=` is what Install all runs:
    auto (topgrade when it is installed, else xbps-install; the default),
    topgrade or xbps. `steps=` lists the topgrade steps to run, separated by
    commas, '|' or spaces: names that are not plain lowercase identifiers are
    dropped, nothing usable gives ('system',), and 'all' gives None, meaning
    every step topgrade knows (no --only)."""
    installer, steps = 'auto', DEFAULT_TOPGRADE_STEPS
    for line in _read_config_sections()['updates']:
        key, sep, val = line.partition('=')
        if not sep:
            continue
        key, val = key.strip().lower(), val.split('#', 1)[0].strip().lower()
        if key == 'installer':
            installer = val if val in UPDATES_INSTALLERS else 'auto'
        elif key == 'steps':
            names = [n for n in re.split(r'[,|\s]+', val) if n]
            if 'all' in names:
                steps = None
            else:
                steps = tuple(dict.fromkeys(n for n in names if TOPGRADE_STEP_RE.match(n))) or DEFAULT_TOPGRADE_STEPS
    return installer, steps


def load_orphan_nudge():
    """[updates] orphans= switch for the orphaned-packages row; on unless it is
    0, false, no or off."""
    for line in _read_config_sections()['updates']:
        key, sep, val = line.partition('=')
        if sep and key.strip().lower() == 'orphans':
            return val.split('#', 1)[0].strip().lower() not in ('0', 'false', 'no', 'off')
    return True


DEFAULT_TIMER_MAX_MINUTES = 120


DEFAULT_TIMER_STEP_SECONDS = 60


# ---- timer "Schedule" mode: a recurring action (suspend, power off, ...) --------
DEFAULT_ACTIONS = [('Suspend', 'loginctl suspend'), ('Power off', 'loginctl poweroff')]


def load_network_reset_command():
    """The command behind the Offline banner's "Reset network" button
    ('reset=' in [network]); '' if none is configured (then there is no button)."""
    for line in _read_config_sections()['network']:
        key, sep, val = line.partition('=')
        if sep and key.strip().lower() == 'reset':
            return val.strip()
    return ''


def load_actions():
    """[(label, command)] from [actions] (same 'Label|command' lines as the
    launcher), or the built-in Suspend / Power off if the section is empty."""
    return _load_commands('actions') or list(DEFAULT_ACTIONS)


def load_timer_settings():
    """Returns {'max_seconds', 'step_seconds'} from config.conf's [timer]
    section: 'max=<minutes>' and 'step=<seconds>' key=value lines, in any
    order/combination. Missing or unparsable values fall back to the
    built-in defaults (120 minutes, 60 second steps)."""
    max_minutes = DEFAULT_TIMER_MAX_MINUTES
    step_seconds = DEFAULT_TIMER_STEP_SECONDS
    for line in _read_config_sections()['timer']:
        if '=' not in line:
            continue
        key, _, val = line.partition('=')
        key = key.strip().lower()
        val = val.split('#', 1)[0].strip()  # allow a trailing '#comment'
        if key == 'max':
            try:
                parsed = int(val)
                if parsed > 0:
                    max_minutes = parsed
            except ValueError:
                pass
        elif key == 'step':
            try:
                parsed = int(val)
                if parsed > 0:
                    step_seconds = parsed
            except ValueError:
                pass
    return {'max_seconds': max_minutes * 60, 'step_seconds': step_seconds}


def load_weather_settings():
    """Returns {'lat', 'lon', 'alerts_enabled', 'country', 'region'} from
    config.conf's [weather] section. lat/lon are None until a coordinates line
    is configured. The coordinates line has no '=' ('lat|lon'); everything else
    is a 'key=value' line. 'country' and 'region' are written back by the app
    itself (see _update_weather_region_cache) the first time alerts are
    enabled and the location has been resolved from the coordinates; they are
    never looked up again until the user deletes them."""
    lat = lon = None
    alerts_enabled = False
    country = None
    region = None
    for line in _read_config_sections()['weather']:
        if '=' in line:
            key, _, val = line.partition('=')
            key = key.strip().lower()
            val = val.strip()
            if key == 'alerts':
                alerts_enabled = val.lower() in ('1', 'true', 'yes', 'on')
            elif key == 'country':
                country = val or None
            elif key == 'region':
                region = val or None
        else:
            parts = [p.strip() for p in line.split('|')]
            if len(parts) >= 2:
                try:
                    lat, lon = float(parts[0]), float(parts[1])
                except ValueError:
                    pass
    return {
        'lat': lat, 'lon': lon, 'alerts_enabled': alerts_enabled,
        'country': country, 'region': region,
    }


_config_edit_lock = threading.RLock()  # one edit of config.conf at a time: read, change, replace


def _edit_config_section(name, transform):
    """Rewrites config.conf in place: `transform` receives the lines of the
    [name] section (without the header; the section is created at the end of
    the file if it's missing) and returns the replacement lines. Every other
    line -- including comments and other sections -- is left untouched.
    Edits from different threads (a weather write, a Mute click) take turns, so
    none overwrites the other's change, and each writes through a temp file of
    its own. Best-effort: failures are swallowed (callers just redo the work later)."""
    with _config_edit_lock:
        try:
            with open(CONFIG_FILE, encoding='utf-8', errors='replace') as f:
                lines = f.readlines()
        except OSError:
            lines = []

        def is_section(line, wanted=None):
            stripped = line.strip()
            if not (stripped.startswith('[') and stripped.endswith(']')):
                return False
            return wanted is None or stripped[1:-1].strip().lower() == wanted

        start = next((i for i, l in enumerate(lines) if is_section(l, name)), None)
        if start is None:
            if lines and not lines[-1].endswith('\n'):
                lines.append('\n')
            lines.append(f'[{name}]\n')
            start = len(lines) - 1
        end = next((i for i in range(start + 1, len(lines)) if is_section(lines[i])), len(lines))
        lines[start + 1:end] = transform(lines[start + 1:end])

        try:
            write_atomic(CONFIG_FILE, lambda f: f.writelines(lines))
        except OSError:
            pass


_LINE_END_RE = re.compile(rb'(\r\n|\r|\n)')  # what the reader takes for the end of a line (universal newlines)


def _header_name(line):
    """The lower-cased name in a section header line (`[ Media ]` is 'media'), None for any other line: the rule of
    the parser and of `_edit_config_section`."""
    stripped = line.strip()
    if stripped.startswith('[') and stripped.endswith(']'):
        return stripped[1:-1].strip().lower()
    return None


def rename_media_section():
    """The first start after `[media]` became `[movies]`: the header line of the owner's own file is renamed, once, and
    nothing else in it changes (its comments that still say `[media]` too, its line ends, its bytes). Done under the
    lock of the one writer and through its atomic write; the file as it was is first kept as `config.conf.v1`, unless
    that is already there (it is never written over; the header is renamed all the same, as the old name is not read).
    Every `[media]` header is renamed, so a file that had the section twice still reads as one. A file with both
    sections is left alone: `[movies]` is read, `[media]` is not, and the log says so. Returns 'renamed', 'both',
    'failed' (nothing was changed and the log says why) or None (no file, or no `[media]` in it)."""
    with _config_edit_lock:
        try:
            with open(CONFIG_FILE, 'rb') as f:
                original = f.read()
        except OSError:
            return None
        parts = _LINE_END_RE.split(original)  # lines and their ends, alternating
        names = [_header_name(part.decode('utf-8', errors='replace')) for part in parts[::2]]
        if 'media' not in names:
            return None
        if 'movies' in names:
            _log('config.conf has both [media] and [movies]: it is left as it is, [movies] is read and [media] is not')
            return 'both'
        for i, name in enumerate(names):
            if name == 'media':
                line = parts[2 * i].decode('utf-8', errors='replace')  # a header: no byte that replace would change
                at = line.index(line.strip())
                parts[2 * i] = (line[:at] + '[movies]' + line[at + len(line.strip()):]).encode('utf-8')
        backup = CONFIG_FILE + '.v1'
        kept = os.path.lexists(backup)
        try:
            if not kept:
                write_atomic(backup, lambda f: f.write(original), binary=True)
            write_atomic(CONFIG_FILE, lambda f: f.write(b''.join(parts)), binary=True)
        except OSError as e:
            _log(f'[media] of config.conf could not be renamed to [movies] ({type(e).__name__}); the file is as it was, '
                 'and as [media] is not read, none of its settings are in use')
            return 'failed'
        _note('[media] of config.conf was renamed to [movies]; ' + (
            'config.conf.v1 was already there and is left as it is' if kept else 'the file as it was is config.conf.v1'))
        return 'renamed'


def _edit_weather_section(transform):
    _edit_config_section('weather', transform)


_RESOLVED_LOCATION_KEYS = ('country=', 'region=')


def _update_weather_region_cache(region, country):
    """Stores the reverse-geocoded country=/region= in [weather]; they are
    only ever looked up again after the user deletes them."""
    def transform(section):
        kept = [l for l in section if not l.strip().lower().startswith(_RESOLVED_LOCATION_KEYS)]
        return kept + [f'country={country}\n', f'region={region}\n']
    _edit_weather_section(transform)


def _disable_weather_alerts():
    """Writes alerts=false into [weather] (and drops the cached location),
    used when the coordinates resolve to a country MeteoAlarm doesn't cover."""
    def transform(section):
        kept = [l for l in section
                if not l.strip().lower().startswith(_RESOLVED_LOCATION_KEYS)
                and not l.strip().lower().startswith('alerts=')]
        return kept + ['alerts=false\n']
    _edit_weather_section(transform)


YOUTUBE_CHECK_INTERVAL_SECONDS = 900  # how often to poll YouTube live status


DEFAULT_MEDIA_PATH = '~/videos'
DEFAULT_MEDIA_CHECK_MINUTES = 60
MIN_MEDIA_CHECK_MINUTES = 10
DEFAULT_MEDIA_AHEAD = 2
MAX_MEDIA_AHEAD = 20
DEFAULT_MEDIA_GRACE_HOURS = 24
DEFAULT_MEDIA_MODE = 'stream'
MEDIA_MODES = ('stream', 'save')
MAX_MEDIA_BEHIND = 1000
MIN_MEDIA_SLEEP_MINUTES = 5
_MEDIA_SETTINGS = ('path', 'interval', 'ahead', 'behind', 'grace', 'sleep', 'ytdlp', 'screen', 'omdb_key', 'tmdb_key',
                   'omdb_daily_limit', 'discovery', 'discovery_types', 'engine', 'queue', 'mode')
_MEDIA_SOURCE_RE = re.compile(r'[A-Za-z][A-Za-z0-9+.\-_]*:\S')  # https://..., yt-dlp:https://..., mysite:show-1


def _media_setting(name):
    for line in _read_config_sections()['movies']:
        key, sep, val = line.partition('=')
        if sep and key.strip().lower() == name:
            return val.split('#', 1)[0].strip()
    return None


_unusable_media_modes = set()  # the values of `mode=` that the log has named already, so that each is named once


def media_mode():
    """How the films and series of Watch are played (`mode=` of [movies]): 'stream' (from their site, nothing downloaded; the
    default) or 'save' (downloaded, played from the files). A value that is neither word is 'stream', and the log says so once
    for each such value. The file is read when this is asked, so an edit of it needs no restart."""
    value = _media_setting('mode')
    if value is None:
        return DEFAULT_MEDIA_MODE
    word = value.lower()
    if word in MEDIA_MODES:
        return word
    if word not in _unusable_media_modes:
        _unusable_media_modes.add(word)
        _log(f'config.conf: mode={word[:40]} in [movies] is neither stream nor save; {DEFAULT_MEDIA_MODE} is used')
    return DEFAULT_MEDIA_MODE


_unusable_podcast_modes = set()  # the values of `mode=` in [podcasts] that the log has named already


def podcast_mode():
    """How the podcasts are played (`mode=` of [podcasts]): 'stream' (from the address of the episode, nothing downloaded; the
    default) or 'save' (downloaded, played from the files). A value that is neither word is 'stream', and the log says so once
    for each such value. The file is read when this is asked, so an edit of it needs no restart. The line is not a podcast:
    a source line needs an address with a scheme (`_MEDIA_SOURCE_RE`), which `mode=stream` has not."""
    value = None
    for line in _read_config_sections()['podcasts']:
        key, sep, val = line.partition('=')
        if sep and key.strip().lower() == 'mode':
            value = val.split('#', 1)[0].strip()
    if value is None:
        return DEFAULT_MEDIA_MODE
    word = value.lower()
    if word in MEDIA_MODES:
        return word
    if word not in _unusable_podcast_modes:
        _unusable_podcast_modes.add(word)
        _log(f'config.conf: mode={word[:40]} in [podcasts] is neither stream nor save; {DEFAULT_MEDIA_MODE} is used')
    return DEFAULT_MEDIA_MODE


def load_media_settings():
    """{'path', 'interval' (seconds), 'ahead' (episodes downloaded ahead), 'behind'
    (watched episodes whose files are kept, None for all of them), 'grace' (seconds
    a watched movie waits before it is removed), 'sleep' (seconds without any key or
    mouse input after which playback is paused, 0 for never), 'ytdlp' (extra yt-dlp
    arguments, a list), 'screen' ((width, height) or None for the monitor's own),
    'omdb_key', 'tmdb_key' (None if there is none), 'omdb_daily_limit', 'mode' ('stream' or 'save', see `media_mode`)}
    from [movies], defaults for anything missing or unusable."""
    path = _media_setting('path') or DEFAULT_MEDIA_PATH
    try:
        minutes = max(MIN_MEDIA_CHECK_MINUTES, int(_media_setting('interval')))
    except (TypeError, ValueError):
        minutes = DEFAULT_MEDIA_CHECK_MINUTES
    try:
        ahead = min(MAX_MEDIA_AHEAD, max(0, int(_media_setting('ahead'))))
    except (TypeError, ValueError):
        ahead = DEFAULT_MEDIA_AHEAD
    try:
        behind = min(MAX_MEDIA_BEHIND, max(0, int(_media_setting('behind'))))
    except (TypeError, ValueError):
        behind = None
    try:
        grace_hours = max(0.0, float(_media_setting('grace')))
    except (TypeError, ValueError):
        grace_hours = DEFAULT_MEDIA_GRACE_HOURS
    try:
        sleep_minutes = int(_media_setting('sleep'))
        sleep_minutes = max(MIN_MEDIA_SLEEP_MINUTES, sleep_minutes) if sleep_minutes > 0 else 0
    except (TypeError, ValueError):
        sleep_minutes = 0
    try:
        ytdlp = shlex.split(_media_setting('ytdlp') or '')
    except ValueError:  # an unclosed quote
        ytdlp = []
    size = re.fullmatch(r'(\d{3,5})\s*x\s*(\d{3,5})', (_media_setting('screen') or '').lower())
    screen = (int(size.group(1)), int(size.group(2))) if size else None
    return {'path': os.path.expanduser(path), 'interval': minutes * 60, 'ahead': ahead, 'behind': behind,
            'grace': int(grace_hours * 3600), 'sleep': sleep_minutes * 60, 'ytdlp': ytdlp, 'screen': screen,
            'omdb_key': _media_setting('omdb_key'), 'tmdb_key': tmdb_key(),
            'omdb_daily_limit': omdb_daily_limit(), 'mode': media_mode()}


DEFAULT_OMDB_DAILY_LIMIT = 1000  # what a free OMDb key may ask a day


def omdb_daily_limit():
    """How many requests a day OMDb may be asked (`omdb_daily_limit=`; 1000, a free key's, if unset or unusable)."""
    try:
        return max(0, int(_media_setting('omdb_daily_limit')))
    except (TypeError, ValueError):
        return DEFAULT_OMDB_DAILY_LIMIT


def tmdb_key():
    """The TMDb token (API Read Access Token) of [movies], or None: a key in the file is a key in use.
    (An older `tmdb=on` or `tmdb=off` line is not read any more.)"""
    return _media_setting('tmdb_key') or None


LEFTOVER_MEDIA_SETTINGS = ('engine', 'discovery', 'discovery_types')  # settings of the old media code: nothing reads them


def leftover_media_settings():
    """[name] of the settings of the old media code (`engine=`, `discovery=`, `discovery_types=`) that [movies] still has,
    in config order: nothing reads them any more."""
    found = []
    for line in _read_config_sections()['movies']:
        key, sep, _val = line.partition('=')
        name = key.strip().lower()
        if sep and name in LEFTOVER_MEDIA_SETTINGS and name not in found:
            found.append(name)
    return found


def leftover_media_sources():
    """[(source, display name or None)] of the source lines [movies] still has (podcasts, series and films of the old media
    code), in config order: nothing reads them any more."""
    return load_media_sources()


def queue_list_id():
    """The id of the TMDb list in `queue=` of [movies] (a plain number, or the address of the list), or None."""
    found = re.fullmatch(r'(?:https?://(?:www\.)?themoviedb\.org/list/)?(\d+)(?:[-/?#].*)?', (_media_setting('queue') or '').strip())
    return int(found.group(1)) if found else None


_CATALOG_RE = re.compile(r'(trending|list:\d+)', re.IGNORECASE)
_CATALOG_ORDER_RE = re.compile(r'[a-z_]+\.(?:asc|desc)')
DEFAULT_CATALOGS = [('trending', 'Trending', None)]


def load_catalog_sources():
    """[(id, display name, order or None)] from [catalogs]: `trending` or `list:<id>`, each once (first line wins). The
    order is what TMDb's `sort_by` takes, for a list. Without a usable line it is the trending catalog alone."""
    sources, seen = [], set()
    for line in _read_config_sections()['catalogs']:
        parts = [p.strip() for p in line.split('|')]
        if not _CATALOG_RE.fullmatch(parts[0]) or parts[0].lower() in seen:
            continue
        seen.add(parts[0].lower())
        order = parts[2].lower() if len(parts) > 2 and _CATALOG_ORDER_RE.fullmatch(parts[2].lower()) else None
        sources.append((parts[0].lower(), parts[1] if len(parts) > 1 and parts[1] else parts[0], order))
    return sources or list(DEFAULT_CATALOGS)


def _media_source_line(line):
    """(source, display name or None) when a line of [movies] names a source (nothing reads those any more; see
    leftover_media_sources), None for a setting or anything else. A source is an http(s) URL or a `name:...` line."""
    key, sep, _val = line.partition('=')
    if sep and key.strip().lower() in _MEDIA_SETTINGS:
        return None
    parts = [p.strip() for p in line.split('|', 2)]
    url = parts[0]
    if not _MEDIA_SOURCE_RE.match(url):
        return None
    name = parts[1] if len(parts) > 1 and parts[1] else None
    return url, name


def load_media_sources():
    """[(source, display name or None)] from [movies], de-duplicated (first line wins). The settings and anything that does
    not name a source are not."""
    sources, seen = [], set()
    for line in _read_config_sections()['movies']:
        parsed = _media_source_line(line)
        if parsed is None or parsed[0] in seen:
            continue
        seen.add(parsed[0])
        sources.append(parsed)
    return sources


DEFAULT_MUSIC_PATH = '~/Music/'
# A playlist is an address (http, https, `yt-dlp:`, `stream:`) or a local folder or file (`/`, `~`, `file://`).
_MUSIC_SOURCE_RE = re.compile(r'(?:https?://|yt-dlp:|stream:|file://|[/~])\S', re.IGNORECASE)


def _music_source_line(line):
    """(source, display name or None, shuffle, loop) when a line of [music] names a playlist, None for anything else
    (a `path=` setting included). The columns are `url | name | shuffle | loop`: the options are the words `shuffle`
    and `loop` in any column from the third on, separated by bars, spaces or commas."""
    parts = [p.strip() for p in line.split('|')]
    source = parts[0]
    if not _MUSIC_SOURCE_RE.match(source):
        return None
    words = {w.lower() for w in re.split(r'[\s,]+', ' '.join(parts[2:])) if w}
    return source, (parts[1] if len(parts) > 1 and parts[1] else None), 'shuffle' in words, 'loop' in words


def load_music_sources():
    """[(source, display name or None, shuffle, loop)] from [music], de-duplicated (first line wins)."""
    sources, seen = [], set()
    for line in _read_config_sections()['music']:
        parsed = _music_source_line(line)
        if parsed is None or parsed[0] in seen:
            continue
        seen.add(parsed[0])
        sources.append(parsed)
    return sources


def load_music_settings():
    """{'path'} from [music]: the folder the saved songs go to (`path=`, default ~/Music/), with `~` expanded."""
    path = DEFAULT_MUSIC_PATH
    for line in _read_config_sections()['music']:
        key, sep, value = line.partition('=')
        if sep and key.strip().lower() == 'path':
            path = value.split('#', 1)[0].strip() or DEFAULT_MUSIC_PATH
    return {'path': os.path.expanduser(path)}


DEFAULT_PODCAST_KEEP = None  # a podcast without keep= follows ahead= of [movies]
MAX_PODCAST_KEEP = MAX_MEDIA_AHEAD


def _podcast_source_line(line):
    """(source, display name or None, keep or None) when a line of [podcasts] names a podcast, None for anything
    else. The options (the third column, words separated by spaces or commas) are `keep=<n>`: how many unwatched
    episodes stay downloaded; anything else in it is ignored, as is a keep that is not a whole number."""
    parts = [p.strip() for p in line.split('|', 2)]
    url = parts[0]
    if not _MEDIA_SOURCE_RE.match(url):
        return None
    name = parts[1] if len(parts) > 1 and parts[1] else None
    keep = DEFAULT_PODCAST_KEEP
    for word in re.split(r'[\s,]+', parts[2] if len(parts) > 2 else ''):
        key, sep, value = word.partition('=')
        if sep and key.lower() == 'keep' and value.isdigit():
            keep = min(MAX_PODCAST_KEEP, int(value))
    return url, name, keep


def load_podcast_sources():
    """[(source, display name or None, keep or None)] from [podcasts], de-duplicated (first line wins)."""
    sources, seen = [], set()
    for line in _read_config_sections()['podcasts']:
        parsed = _podcast_source_line(line)
        if parsed is None or parsed[0] in seen:
            continue
        seen.add(parsed[0])
        sources.append(parsed)
    return sources


def remove_podcast_sources(urls):
    """Takes every line of the given podcasts out of [podcasts]; the comments, the blank lines and the other
    podcasts stay as they were."""
    wanted = set(urls)
    if not wanted & {url for url, _name, _keep in load_podcast_sources()}:
        return  # nothing to take out; do not touch the file (or add an empty [podcasts])

    def transform(lines):
        def is_wanted(line):
            parsed = None if line.lstrip().startswith('#') else _podcast_source_line(line.strip())
            return parsed is not None and parsed[0] in wanted
        return [line for line in lines if not is_wanted(line)]

    _edit_config_section('podcasts', transform)
