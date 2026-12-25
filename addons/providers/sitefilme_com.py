#!/usr/bin/env python3
"""
flux-tray media plugin for sitefilme.com
Media source: supports movies only (/online/{id}/) with direct m3u8 + VTT from stf*.vip CDN.
Provides find() to locate titles via site search.

Every film it lists is an HD copy (the owner's word), so a film fsonline.one has no HD copy of is
asked for here: fsonline.one comes first (FIND_PRIORITY), and a film it has a page for but no HD
copy of is then looked for on the providers after it.
"""

import re
import urllib.parse
import urllib.request

import requests
from bs4 import BeautifulSoup

NAME = 'sitefilme_com'
# find(): asked in the order of FIND_PRIORITY (lowest first) and only for what FIND_KINDS names
FIND_PRIORITY = 30  # after fsonline_one's 20: this one is for the films that site has no HD copy of
FIND_KINDS = ('movie',)  # it has films only

BASE_URL = 'https://sitefilme.com'
USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'

_session = requests.Session()
_session.headers.update({'User-Agent': USER_AGENT, 'Referer': BASE_URL})


def find(title, year=None, imdb_id=None, kind='movie'):
    """Return the sitefilme.com URL for a movie title, or None if the site has no such film.

    Uses the site's search function (GET ?s=title) and matches results by
    normalized title and optionally year. This plugin only supports movies.
    A search that cannot be made (the site is down or blocks the request, or answers with an
    error) raises: the app logs it with the plugin's name and asks the next provider.
    """
    if kind != 'movie':
        return None

    wanted_norm = _norm_title(title)
    if not wanted_norm:
        return None

    # Search the site
    resp = _session.get(BASE_URL + '/', params={'s': title}, timeout=15)
    resp.raise_for_status()

    soup = _soup(resp)
    # Find all movie links in search results
    links = soup.find_all('a', href=True)
    movie_links = [a for a in links if '/online/' in a.get('href', '')]

    best_url = None
    for a in movie_links:
        link_url = a['href']
        names, found_year = _result_names(a)
        if wanted_norm in {_norm_title(name) for name in names}:
            if year:
                if found_year == str(year):
                    return link_url
                # If the link has no year, still consider it if it's the only match
                if not found_year:
                    best_url = link_url
            else:
                return link_url

    return best_url


def _names(text):
    """The names a result may go by: all of "A - B - C", then "A - B", then "A" (the English title comes first, the
    Romanian one after a dash, and an English title can have a dash in it)."""
    parts = re.split(r'\s+[-–—]\s+', text.strip())
    return [' - '.join(parts[:i]) for i in range(len(parts), 0, -1)]


def _result_names(a):
    """(the names of a search result link, its year or ''). The card reads, in 2026-12: a star rating ("★ 8.7"), a quality
    ("720p"), "English title - Romanian title (Year)", then "Year · genres"; before, "IMDb8.4English title – Romanian
    title (Year)Year" and the genre. The string with the year in parentheses is taken whole where the card has one
    element for it, and read from the text of the whole link where it has not."""
    for node in a.stripped_strings:
        found = re.fullmatch(r'(.+?)\s*\((\d{4})\)', node)
        if found:
            return _names(found.group(1)), found.group(2)
    text = a.get_text(strip=True)
    found = re.match(r'\W*(?:IMDb)?\s*\d{1,2}\.\d(?:\d{3,4}p)?(.+?)\s*\((\d{4})\)', text)
    if found:
        return _names(found.group(1)), found.group(2)
    return _names(re.sub(r'\s*\d{4}\s*$', '', text)), ''


def _norm_title(text):
    """Normalize title for comparison: lowercase, no punctuation, no diacritics."""
    import unicodedata
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(c for c in text if not unicodedata.combining(c)).lower()
    # Keep only alphanumeric and spaces, replace with single space
    text = re.sub(r'[^a-z0-9\s]+', ' ', text)
    return ' '.join(text.split())


# --- Media source handling -----------------------------------------------------


def _extract_cdn_base(soup: BeautifulSoup, html: str = None) -> str:
    """Extract CDN base URL from page (e.g., https://stf02.vip)."""
    # Look for m3u8 or vtt URLs in page - search in raw HTML first
    text = html if html is not None else soup.get_text()
    # Pattern: https://stf02.vip/138199/138199.m3u8 (in JSON-LD contentUrl)
    m = re.search(r'(https?://stf\d+\.vip)/\d+/\d+\.m3u8', text)
    if m:
        return m.group(1)
    # Pattern: https://stf02.vip/138199/138199.vtt
    m = re.search(r'(https?://stf\d+\.vip)/\d+/\d+\.vtt', text)
    if m:
        return m.group(1)
    # Default fallback
    return 'https://stf04.vip'


def _soup(resp):
    """The page as a soup, read from the bytes: `resp.text` takes a page whose Content-Type has no charset for Latin-1,
    which breaks the `–` of a search result (and every Romanian letter), so a film that is there is not matched.
    BeautifulSoup finds the charset in the page itself and takes UTF-8 where there is none."""
    return BeautifulSoup(resp.content, 'html.parser')


def _get_soup_and_html(url: str):
    resp = _session.get(url, timeout=30)
    resp.raise_for_status()
    return _soup(resp), resp.text


def _extract_video_id(url: str) -> str:
    """Extract video ID from URL like https://sitefilme.com/online/138203/"""
    parsed = urllib.parse.urlparse(url)
    path_parts = parsed.path.strip('/').split('/')
    for i, part in enumerate(path_parts):
        if part == 'online' and i + 1 < len(path_parts):
            return path_parts[i + 1]
    # Fallback: last numeric part
    for part in reversed(path_parts):
        if part.isdigit():
            return part
    raise ValueError(f'Could not extract video ID from URL: {url}')


def _get_title(soup: BeautifulSoup) -> str:
    el = soup.select_one("meta[property='og:title'], h1, title")
    if el:
        if el.name == 'meta':
            title = el.get('content', '').strip()
        else:
            title = el.get_text(strip=True)
        # Clean up title
        title = re.sub(r'\s*[-–]\s*(Film Online|SiteFilme).*$', '', title, flags=re.IGNORECASE)
        # Format: "English Title - Romanian Title (Year)" -> "English Title"
        # Also handle duplicated: "Title - Title (Year)" -> "Title"
        title = _clean_sitefilme_title(title)
        return title.strip()
    return 'Unknown Movie'


def _clean_sitefilme_title(title: str) -> str:
    """Extract English title from 'English - Romanian (Year)' or deduplicate.
    Only splits when second part looks Romanian (diacritics/words)."""
    if ' - ' not in title:
        # No dash: could be English-only or Romanian-only, keep as-is
        title = re.sub(r'\s*\(\d{4}\)\s*$', '', title)
        return title.strip()

    parts = [p.strip() for p in title.split(' - ')]

    # Deduplication: "Title - Title (Year)" -> "Title"
    if len(parts) >= 2 and parts[0].lower() == parts[1].lower():
        title = parts[0]
    # Split only if second part looks Romanian (diacritics or common words)
    elif len(parts) >= 2 and _looks_romanian(parts[1]):
        title = parts[0]  # English title
    else:
        # English title with dash (e.g., "Mission: Impossible - Dead Reckoning")
        title = re.sub(r'\s*\(\d{4}\)\s*$', '', title)

    return title.strip()


def _looks_romanian(text: str) -> bool:
    """Check if text contains Romanian diacritics or common Romanian words."""
    # Romanian diacritics
    if re.search(r'[ăâîșțĂÂÎȘȚ]', text):
        return True
    # Common Romanian words in titles
    romanian_words = {'cu', 'și', 'si', 'de', 'la', 'în', 'in', 'din', 'pentru', 'un', 'o', 'pe', 'sub', 'fără', 'fara', 'preț', 'pret'}
    words = set(re.findall(r'\b\w+\b', text.lower()))
    return bool(words & romanian_words)


def _is_missing(address, page):
    """True only when the server says there is nothing at `address`."""
    try:
        with _session.get(address, headers={'User-Agent': USER_AGENT, 'Referer': page}, timeout=30, stream=True) as resp:
            return resp.status_code == 404
    except Exception:
        return False


def list_episodes(source: str):
    """Return (title, episodes) for a movie URL: one episode, whose stream is only
    looked up when it is downloaded."""
    soup, html = _get_soup_and_html(source)
    title = _get_title(soup)
    episode = {'id': source, 'title': title, 'ref': source}
    _stream, subtitle = _media_addresses(html)
    if subtitle and _is_missing(subtitle, source):
        episode['no_subs'] = True  # the app leaves it out of Watch until there are some
    return title, [episode]


def _media_addresses(html):
    """(stream, subtitle) addresses a film page writes, None for what it does not. It writes them twice, in its JSON-LD
    (`contentUrl`) and in the player's settings (`window.SFP={"hls": ..., "vtt": ...}`). The host has changed before
    (stf02.vip, then filmm.link), so they are read from the page and not built; a subtitle address the page leaves out
    is the stream's with `.vtt` for its end."""
    text = html.replace('\\/', '/')
    hls = (re.search(r'"hls"\s*:\s*"(https?://[^"\s]+)"', text)
           or re.search(r'(https?://[^\s"\'<>\\]+?\.m3u8[^\s"\'<>\\]*)', text))
    vtt = (re.search(r'"vtt"\s*:\s*"(https?://[^"\s]+)"', text)
           or re.search(r'(https?://[^\s"\'<>\\]+?\.vtt[^\s"\'<>\\]*)', text))
    hls = hls.group(1) if hls else None
    vtt = vtt.group(1) if vtt else None
    if hls and not vtt:
        vtt = re.sub(r'\.m3u8(?=\?|$)', '.vtt', hls) if re.search(r'\.m3u8(?=\?|$)', hls) else None
    return hls, vtt


def resolve(episode: dict):
    """The stream and subtitles of the movie, looked up when it is downloaded. The addresses are the ones the page
    writes (`_media_addresses`); one that it does not write is built from the video id and the CDN host the page names
    (stf<n>.vip, else stf04.vip). The subtitle address may not exist: the app skips a subtitle that cannot be downloaded."""
    page = episode.get('ref') or episode['url']  # episodes stored by the earlier version have the page in 'url'
    video_id = _extract_video_id(page)
    soup, html = _get_soup_and_html(page)
    headers = {'User-Agent': USER_AGENT, 'Referer': page}
    stream, subtitle = _media_addresses(html)
    if not stream:
        cdn_base = _extract_cdn_base(soup, html)
        stream = f'{cdn_base}/{video_id}/{video_id}.m3u8'
        subtitle = subtitle or f'{cdn_base}/{video_id}/{video_id}.vtt'
    return {
        'video': {'url': stream, 'ext': '.ts', 'headers': headers},
        'subs': [{'url': subtitle, 'lang': 'ro', 'ext': '.vtt', 'headers': headers}] if subtitle else [],
    }
