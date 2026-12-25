#!/usr/bin/env python3
"""
flux-tray media plugin for fsonline.one
Supports series (/serial/...) and movies (/film/...).
Uses vidmoly/kaembed.net only (no Selenium/filemoon).

The plugin only finds the stream (list_episodes, resolve); the app downloads it
(HLS with ffmpeg, subtitles, progress, resume of nothing it cannot resume).
"""

import json
import re
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup

NAME = 'fsonline_one'
# find(): asked in the order of FIND_PRIORITY (lowest first)
FIND_PRIORITY = 20

BASE_URL = 'https://fsonline.one'
AJAX_ENDPOINT = '/ajax/ajax.php'
USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
# Players whose own page runs a check that only a person in a browser window can pass: when no other server gives a stream and
# one of these has the title, `resolve` asks the app for a window on it (docs/BROWSER-STREAM-PLAN.md). Nothing here solves or skips that check.
BROWSER_HOSTS = ('mfw09.org',)
# The same kind of player under any host name, known by the title of its page: a script app with no stream in it.
BROWSER_PAGE_TITLE = re.compile(r'<title>\s*Byse Frontend\s*</title>', re.IGNORECASE)
STREAM_USER_AGENT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                     '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
SUBTITLE_LANGUAGES = ('ro', 'en')  # in order of preference: the first one on offer is saved (<name>.ro.vtt), the rest are not

_session = requests.Session()
_session.headers.update({'User-Agent': USER_AGENT, 'Referer': BASE_URL})

# --- The sitemap ------------------------------------------------------------

NS = {'sm': 'http://www.sitemaps.org/schemas/sitemap/0.9'}


def _norm_title(text):
    """A title as it is compared: no accents, lower case, words joined by one dash."""
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(c for c in text if not unicodedata.combining(c)).lower()
    return '-'.join(re.findall(r'[a-z0-9]+', text))


def _slug_parts(url):
    """(normalised title, year or None) of a page's address, without the site's suffixes and quality marks."""
    slug = url.rstrip('/').split('/')[-1]
    slug = re.sub(r'-online-subtitrat.*$', '', slug, flags=re.IGNORECASE)
    slug = re.sub(r'-subtitrat.*$', '', slug, flags=re.IGNORECASE)
    for q in ('cam', 'ts', 'tc', 'scr', 'dvdrip', 'webrip', 'bluray', 'hdrip', 'hdtv', 'hd'):
        slug = re.sub(rf'-{q}(-|$)', r'\1', slug, flags=re.IGNORECASE)
    year = re.search(r'[-_](20\d{2}|19\d{2})$', slug)
    return _norm_title(re.sub(r'[-_](20\d{2}|19\d{2})$', '', slug)), (year.group(1) if year else None)


def _sitemap_page(kind, page):
    """The addresses on a page of the sitemap of films or series (read at most once an hour), or
    None if the page cannot be read."""
    cached = _find_pages.get((kind, page))
    if cached and time.time() - cached[0] < FIND_CACHE_SECONDS:
        return cached[1]
    try:
        root = ET.fromstring(_fetch_sitemap(f'{BASE_URL}/sitemap/sitemap.php?type={kind}&page={page}'))
    except (OSError, ValueError, ET.ParseError):
        return None
    urls = [loc.text.strip() for loc in root.findall('sm:url/sm:loc', NS) if loc.text]
    _find_pages[(kind, page)] = (time.time(), urls)
    return urls


MAX_VERIFY = 6  # pages opened to check an IMDb id


def _page_ids(url):
    """The IMDb and TMDb ids a title page declares (window.DFO_COMMUNITY_V5), {} if it declares none,
    None if the page cannot be read."""
    try:
        return _extract_external_ids(_get_soup(url))
    except Exception:
        return None


def _page_is(ids, imdb_id, tmdb_id):
    """True when the ids a page declares are the wanted title's: its IMDb id or its TMDb id is the one wanted. With no id
    wanted, any page is."""
    if not imdb_id and not tmdb_id:
        return True
    return bool(imdb_id and ids.get('imdb_id') == imdb_id) or bool(tmdb_id and ids.get('tmdb_id') == str(tmdb_id))


def find(title, year=None, imdb_id=None, kind='movie', tmdb_id=None):
    """The address on this site of a title, or None if the site has none. It raises OSError where it found none and a
    page of the sitemap could not be read (the site is down or blocks the request): the app logs that with the name of
    the plugin and asks the next provider; a title found on the pages that could be read is returned all the same.
    A guessed address that cannot be read is not a failure: it is the site saying there is no such page."""
    unreadable = []
    found = _find(title, year, imdb_id, kind, tmdb_id, unreadable)
    if found is None and unreadable:
        raise OSError(f'a page of the {kind} sitemap cannot be read (page {unreadable[0]})')
    return found


def _find(title, year, imdb_id, kind, tmdb_id, unreadable):
    """`find`, with the numbers of the sitemap pages that could not be read added to `unreadable`. Pages are named
    <title>-<year>-online-subtitrat, so that address is tried first (one request): a page that is
    there is the title's if it declares its IMDb id (a page that declares none, such as an error
    page that answers 200, is not it). Failing that, the sitemap pages, newest first, are searched
    for an address that names the title, to a year either way (the site's year and IMDb's can
    differ); with an IMDb id, every page of that name is checked against it, whatever its year,
    and one that says it is another title's is not the one."""
    wanted = _norm_title(title)
    if not wanted:
        return None
    kind_name, prefix = ('movies', 'film') if kind == 'movie' else ('series', 'serial')
    if year and re.fullmatch(r'(?:19|20)\d{2}', str(year)):
        guess = f'{BASE_URL}/{prefix}/{wanted}-{year}-online-subtitrat/'
        ids = _page_ids(guess)
        if ids and _page_is(ids, imdb_id, tmdb_id):
            return guess
    exact, near, other = [], [], []
    for page in range(1, MAX_FIND_PAGES + 1):
        urls = _sitemap_page(kind_name, page)
        if urls is None:
            unreadable.append(page)
        if not urls:
            break
        for url in urls:
            if f'/{prefix}/' not in url:
                continue
            base, slug_year = _slug_parts(url)
            if slug_year and f'{base}-{slug_year}' == wanted:
                base, slug_year = wanted, None  # the last word of the title looks like a year
            if base != wanted:
                continue
            if not year or not slug_year or slug_year == str(year):
                exact.append(url)
            elif abs(int(slug_year) - int(year)) <= 1:
                near.append(url)
            else:
                other.append(url)
    if not imdb_id and not tmdb_id:
        return (exact + near or [None])[0]
    weak = []
    for url in (exact + near + other)[:MAX_VERIFY]:
        ids = _page_ids(url) or {}
        if _page_is(ids, imdb_id, tmdb_id):
            return url  # the page says it is this title
        if not ids.get('imdb_id') and not (tmdb_id and ids.get('tmdb_id')) and url not in other:
            weak.append(url)  # it says nothing: right if there is nothing better
    return weak[0] if weak else None


# find(): where a title is on this site. The sitemap lists the pages newest first; a title that is
# being looked for is a recent one, so a few pages are enough, and each is read once an hour.
MAX_FIND_PAGES = 12
FIND_CACHE_SECONDS = 3600
_find_pages = {}  # (type, page) -> (when it was read, [urls])


def _fetch_sitemap(url):
    req = urllib.request.Request(url, headers={
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'application/xml,application/xhtml+xml,text/html;q=0.9,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.5',
        'Referer': 'https://fsonline.one/',
    })
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.read().decode('utf-8')


# --- Media source handling ---------------------------------------------------

def _get_soup(url: str) -> BeautifulSoup:
    resp = _session.get(url, timeout=30)
    resp.raise_for_status()
    return BeautifulSoup(resp.text, 'html.parser')


def _extract_token(soup: BeautifulSoup) -> str:
    """Extract data-token from page."""
    for sel in ('#main-wrapper[data-token]', '.watch_block[data-token]'):
        el = soup.select_one(sel)
        if el and el.get('data-token'):
            return el['data-token']
    for el in soup.find_all(attrs={'data-token': True}):
        token = el.get('data-token')
        if token and len(token) > 50:
            return token
    raise ValueError('Could not extract data-token')


def _get_servers(token: str, content_type: str) -> list:
    """Get server embed URLs from AJAX endpoint."""
    field = 'players' if content_type == 'movie' else 'players_show'
    resp = _session.post(
        urllib.parse.urljoin(BASE_URL, AJAX_ENDPOINT),
        data={field: token},
        timeout=30,
    )
    resp.raise_for_status()
    servers = resp.json()
    if isinstance(servers, dict) and servers.get('error'):
        raise ValueError(f"Server error: {servers['error']}")
    return servers if isinstance(servers, list) else ([servers] if servers else [])


def _servers_to_try(servers: list) -> list:
    """The servers that have a link: those this plugin knows how to read (vidmoly, kaembed) first, then
    the others, each group in the site's order. A title may be on one of them only."""
    def known(server):
        return 'vidmoly' in server['link'] or 'kaembed' in server['link']
    return sorted((s for s in servers if isinstance(s, dict) and s.get('link')), key=lambda s: not known(s))


def _why_it_failed(error: Exception) -> str:
    """'has no such video (HTTP 404)' for a server that answers 404, 'HTTP 500' for another answer of the site, else the
    kind of error: nothing of the address."""
    code = getattr(getattr(error, 'response', None), 'status_code', None)
    if code == 404:
        return 'has no such video (HTTP 404)'
    return f'HTTP {code}' if code else type(error).__name__


def _needs_a_browser(embed_url: str) -> bool:
    """True for a player of BROWSER_HOSTS (or a subdomain of one), whose page can only be played in a browser window."""
    host = (urllib.parse.urlparse(embed_url).hostname or '').lower()
    return any(host == name or host.endswith('.' + name) for name in BROWSER_HOSTS)


def _start_of(url: str, headers: dict, size: int) -> bytes:
    """The first bytes at an address, at most `size`; raises what the request raises."""
    with _session.get(url, headers=headers, timeout=15, stream=True) as resp:
        resp.raise_for_status()
        start = b''
        for chunk in resp.iter_content(4096):
            start += chunk
            if len(start) >= size:
                break
        return start[:size]


def _why_the_video_fails(url: str, headers: dict) -> str | None:
    """None when the stream's first piece can be had, else what is wrong with it. A server can name a playlist whose pieces
    it refuses or no longer has. Only that much is looked at: a piece that is there but is not a video is not noticed."""
    try:
        for _depth in range(2):  # a master playlist names playlists, and the first of them is looked into
            text = _start_of(url, headers, 1_000_000).decode('utf-8', 'replace')
            entry = next((line.strip() for line in text.splitlines() if line.strip() and not line.startswith('#')), None)
            if not text.lstrip().startswith('#EXTM3U') or not entry:
                return 'its playlist has no video'
            url = urllib.parse.urljoin(url, entry)
            if '#EXT-X-STREAM-INF' not in text:
                break
        start = _start_of(url, headers, 512)
    except Exception as error:
        return f'its video: {_why_it_failed(error)}'
    return None if start and not start.lstrip().startswith(b'<') else 'its video is empty or a web page'


def _extract_subtitle_url(server: dict) -> str | None:
    """Extract subtitle API URL from server link."""
    link = server.get('link', '')
    if not link:
        return None
    parsed = urllib.parse.urlparse(link)
    query = urllib.parse.parse_qs(parsed.query)
    for param in ('sub.info', 'subget', 'sub'):
        if param in query:
            return query[param][0]
    return None


def _fetch_subtitles(sub_api_url: str) -> list:
    """One subtitle: in the first language of SUBTITLE_LANGUAGES that is on offer (Romanian, else English), tagged with it.
    A language later in the list is not looked at once an earlier one is found; none on offer gives []."""
    resp = _session.get(sub_api_url, timeout=30)
    resp.raise_for_status()
    offered = resp.json()
    for lang in SUBTITLE_LANGUAGES:
        for s in offered if isinstance(offered, list) else []:
            if s.get('file') and s.get('label', '').lower().startswith(lang):
                return [{'url': s['file'], 'lang': lang, 'ext': '.vtt'}]
    return []


class _NeedsBrowser(Exception):
    """A player's page that is known to give its stream to a browser only (BROWSER_PAGE_TITLE)."""


def _extract_vidmoly_m3u8(embed_url: str) -> str | None:
    """Extract m3u8 from vidmoly/kaembed.net embed page (regex, no Selenium)."""
    resp = _session.get(embed_url, timeout=30)
    resp.raise_for_status()
    html = resp.text

    m = re.search(r"player\.setup\(\s*\{[^}]*sources\s*:\s*\[\s*\{\s*file\s*:\s*['\"]([^'\"]+\.m3u8[^'\"]*)['\"]", html, re.DOTALL)
    if m:
        return m.group(1)

    for m in re.findall(r"file\s*:\s*['\"](https?://[^'\"]+\.m3u8[^'\"]*)['\"]", html):
        if 'master.m3u8' in m or 'playlist.m3u8' in m:
            return m

    m = re.search(r"(https?://[^'\"]*vmpx\.online[^'\"]*\.m3u8[^'\"]*)", html)
    if m:
        return m.group(1)

    if BROWSER_PAGE_TITLE.search(html):
        raise _NeedsBrowser
    return None


def _clean_title(soup: BeautifulSoup, fallback: str, suffixes: tuple) -> str:
    el = soup.select_one("h1.heading-name a, h1.heading-name, meta[property='og:title']")
    if el:
        title = el.get('content', '').strip() if el.name == 'meta' else el.get_text(strip=True)
    else:
        title = fallback
    title = re.sub(r'\s*[-|]\s*F?Sonline.*$', '', title, flags=re.IGNORECASE)
    for suffix in suffixes:
        title = re.sub(rf'\s*{suffix}.*$', '', title, flags=re.IGNORECASE)
    return title.strip()


def _extract_external_ids(soup: BeautifulSoup) -> dict:
    """Extract IMDb/TMDb IDs from window.DFO_COMMUNITY_V5 JavaScript variable."""
    ids = {}
    for script in soup.find_all('script'):
        if not script.string:
            continue
        text = script.string
        if 'DFO_COMMUNITY_V5' in text:
            # Extract the JSON object: window.DFO_COMMUNITY_V5={...}
            match = re.search(r'window\.DFO_COMMUNITY_V5\s*=\s*(\{.*?\});?\s*$', text, re.MULTILINE | re.DOTALL)
            if match:
                try:
                    data = json.loads(match.group(1))
                    context = data.get('context', {})
                    if context.get('imdbid'):
                        ids['imdb_id'] = context['imdbid']
                    if context.get('tmdbid'):
                        ids['tmdb_id'] = str(context['tmdbid'])
                except Exception:
                    pass
            break
    return ids


def _subtitles_of(servers: list) -> list | None:
    """The one subtitle of the first server that offers one (`_fetch_subtitles`), [] when no server does, None when that
    could not be found out."""
    unknown = not servers
    for server in servers:
        sub_api = _extract_subtitle_url(server)
        if not sub_api:
            continue
        try:
            found = _fetch_subtitles(sub_api)
        except Exception:
            unknown = True
            continue
        if found:
            return found
    return None if unknown else []


def _has_no_subtitles(url: str, soup: BeautifulSoup | None = None) -> bool:
    """True only when the page of a film or an episode was read and none of its servers offers a subtitle."""
    try:
        soup = soup or _get_soup(url)
        servers = _get_servers(_extract_token(soup), 'movie' if '/film/' in url else 'episode')
        return _subtitles_of(_servers_to_try(servers)) == []
    except Exception:
        return False


NEWEST_ASKED = 12  # episodes, from the newest back, that are asked for subtitles until one has them


def _extract_quality(soup: BeautifulSoup) -> str | None:
    """Extract quality from btn-quality button on the page.
    Returns 'HD', 'CAM', 'TS', 'CAM-TS-V2', etc. or None if not found."""
    btn = soup.select_one('button.btn-quality, .btn-quality')
    if btn:
        text = btn.get_text(strip=True).upper()
        return text
    return None


def _is_hd_quality(quality: str | None) -> bool:
    """Check if quality is HD (acceptable)."""
    if not quality:
        return True  # Default to accepting if unknown
    quality = quality.upper()
    # Only accept HD quality
    return quality == 'HD'


def _get_series_title(soup: BeautifulSoup) -> str:
    return _clean_title(soup, 'Unknown Series', ('Serial Online Subtitrat', 'Online Subtitrat'))


def _get_movie_title(soup: BeautifulSoup) -> str:
    return _clean_title(soup, 'Unknown Movie', ('Film Online Subtitrat', 'Online Subtitrat'))


def list_episodes(source: str):
    """Return (title, episodes) for a series or movie URL, oldest first.
    For movies, only returns HD quality versions; non-HD (CAM, TS, etc.) are skipped."""
    soup = _get_soup(source)

    # Extract external IDs from page (IMDb, TMDb)
    external_ids = _extract_external_ids(soup)

    if '/film/' in source:
        # Check quality for movies
        quality = _extract_quality(soup)
        if not _is_hd_quality(quality):
            # Return empty list to indicate this movie should be skipped
            title = _get_movie_title(soup)
            return title, []

        title = _get_movie_title(soup)
        episode = {'id': source, 'title': title, 'ref': source}
        episode.update(external_ids)
        if _has_no_subtitles(source, soup):
            episode['no_subs'] = True  # the app leaves it out of Watch until there are some
        return title, [episode]

    title = _get_series_title(soup)
    episodes = {}
    for link in soup.find_all('a', href=True):
        href = link['href']
        m = re.search(r'/s(\d+)-e(\d+)/?$', href)
        if '/episod/' in href and m:
            full_url = urllib.parse.urljoin(BASE_URL, href)
            season, episode = int(m.group(1)), int(m.group(2))
            name = re.sub(r'^\s*Episod\s+\d+\s*:?\s*', '', link.get_text(strip=True), flags=re.IGNORECASE)
            ep_data = {
                'id': full_url,
                'title': name or f'Episod {episode}',
                'season': season,
                'episode': episode,
                'ref': full_url,
            }
            ep_data.update(external_ids)  # Add series-level IDs to each episode
            episodes.setdefault(full_url, ep_data)
    ordered = sorted(episodes.values(), key=lambda e: (e['season'], e['episode']))
    for episode in ordered[::-1][:NEWEST_ASKED]:  # subtitles come in the order of the episodes: the newest are without
        if not _has_no_subtitles(episode['ref']):
            break
        episode['no_subs'] = True
    return title, ordered


# --- What the servers answered, when none gave a stream ----------------------

REPORT_BODY = 6000  # characters of one answer that are kept
REPORT_HINTS = re.compile(r'm3u8|\.mp4|sources?\s*:|file\s*:|<iframe|<script[^>]+src=|eval\(function|fetch\(|/api/', re.IGNORECASE)


def _report_answer(url: str, headers: dict, session) -> str:
    """One request and what came back: the status, where it ended, a few headers, the lines that may name the stream and the
    start of the answer."""
    try:
        resp = session.get(url, headers=headers, timeout=15, stream=True)
        with resp:
            body = b''
            for chunk in resp.iter_content(8192):
                body += chunk
                if len(body) >= 500_000:
                    break
    except Exception as error:
        return f'no answer: {type(error).__name__}: {error}'
    text = body.decode('utf-8', 'replace')
    lines = [f'status: {resp.status_code}', f'ended at: {resp.url}']
    if resp.history:
        lines.append('redirects: ' + ', '.join(str(step.status_code) for step in resp.history))
    lines += [f'{name}: {resp.headers[name]}' for name in ('server', 'content-type', 'set-cookie', 'cf-mitigated') if name in resp.headers]
    lines.append(f'length: {len(text)}')
    hints = [line.strip()[:300] for line in text.splitlines() if REPORT_HINTS.search(line)]
    lines += ['--- lines that may name the stream ---', *hints[:25], '--- start of the answer ---', text[:REPORT_BODY]]
    return '\n'.join(lines)


class NoStream(ValueError):
    """No server gave a stream. `report()` asks each of them again and says what came back, for whoever has to find out why
    (the app writes it to a file). It makes requests, so it is only for after the failure has been said."""

    def __init__(self, message: str, page: str, servers: list):
        super().__init__(message)
        self.page, self.servers = page, servers

    def report(self) -> str:
        parts = [str(self), f'title page: {self.page}']
        browser = {'User-Agent': STREAM_USER_AGENT, 'Accept': 'text/html,application/xhtml+xml,*/*;q=0.8',
                   'Accept-Language': 'en-US,en;q=0.5'}
        for server in self.servers:
            link = server['link']
            parts.append(f'\n===== server: {json.dumps(server, ensure_ascii=False)[:600]}')
            for how, headers, session in (
                    ('as the app asks', {}, _session),
                    ('as a browser, from the site', {**browser, 'Referer': BASE_URL + '/', 'Sec-Fetch-Dest': 'iframe'}, requests),
                    ('as a browser, from the title page', {**browser, 'Referer': self.page, 'Sec-Fetch-Dest': 'iframe'}, requests)):
                parts.append(f'\n## {how}\n{_report_answer(link, headers, session)}')
        return '\n'.join(parts) + '\n'


def resolve(episode: dict):
    """The stream and subtitles of an episode, looked up when it is downloaded: the first server that gives a stream whose first piece can be had wins.
    When none does, but a server of BROWSER_HOSTS lists the title and its page has no stream to read, or a server's page
    is titled as BROWSER_PAGE_TITLE says, the answer is a
    request for a browser window on that player instead, {'browser': {'page': the player, 'referer': the title's page, 'ext': '.ts'},
    'subs': [...]}, in which the owner presses play (providers.normalize_resolution, docs/BROWSER-STREAM-PLAN.md)."""
    url = episode.get('ref') or episode['url']
    soup = _get_soup(url)

    token = _extract_token(soup)
    servers = _get_servers(token, 'movie' if '/film/' in url else 'episode')
    candidates = _servers_to_try(servers)
    if not candidates:
        raise ValueError('No vidmoly server found')

    failed = []  # what each server said, for the message when none has the stream (hosts only, no addresses)
    browser = None  # the first server whose player needs a browser window: the last resort
    for server in candidates:
        embed_url = server['link']
        host = urllib.parse.urlparse(embed_url).netloc or 'a server'
        try:
            m3u8 = _extract_vidmoly_m3u8(embed_url)
        except _NeedsBrowser:
            failed.append(f'{host}: no stream in its page')
            browser = browser or server
            continue
        except Exception as error:  # down, or without this title: another server may have it
            failed.append(f'{host}: {_why_it_failed(error)}')
            continue
        if not m3u8:
            failed.append(f'{host}: no stream in its page')
            if browser is None and _needs_a_browser(embed_url):
                browser = server
            continue
        headers = {'Referer': embed_url, 'User-Agent': STREAM_USER_AGENT}
        trouble = _why_the_video_fails(m3u8, headers)
        if trouble:
            failed.append(f'{host}: {trouble}')
            continue
        return {
            'video': {'url': m3u8, 'ext': '.ts', 'headers': headers},
            # the server that plays first; where it has no subtitle, another may
            'subs': _subtitles_of([server] + [other for other in candidates if other is not server]) or [],
        }
    if browser:
        sub_api = _extract_subtitle_url(browser)
        return {'browser': {'page': browser['link'], 'referer': url, 'ext': '.ts'},  # '.ts', as for the streams it reads itself
                'subs': _fetch_subtitles(sub_api) if sub_api else []}
    raise NoStream('No server gave a stream (' + '; '.join(failed) + ')', url, candidates)
