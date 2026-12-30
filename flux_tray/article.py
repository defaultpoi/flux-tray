"""What the window beside the popup shows of a news item: the text and picture its feed sends, and the article of its
page. No GTK.

The feed's part is taken from every item and kept in memory only. The page is downloaded when a row is pinned, and
trafilatura reads the article out of it in a process of its own: loaded, it and its libraries held some 45 MB
(119 saved pages, 2026-12-29), which the process gives back when it ends."""

import functools
import html.parser
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import zlib

from .constants import VENV_PYTHON
from .links import is_web_url
from .log import _log
from .network import request_failed
from .rules import entry_id


ARTICLE_USER_AGENT = 'Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0'
ARTICLE_TIMEOUT_SECONDS = 15  # for the download, and again for the extraction
ARTICLE_MAX_PAGE_BYTES = 3_000_000
PAGE_PICTURE_MAX_BYTES = 500_000  # a page names its picture in its head; the download stops where that ends
ITEM_TEXT_MAX_CHARS = 30_000
MIN_ARTICLE_CHARS = 200  # a page that gives less is a notice (cookies, a paywall), not the article
FEED_IS_THE_ARTICLE_HOSTS = ('github.com', 'reddit.com')  # the feed has the text; their pages add the site's own words
SMALL_PICTURE_PX = 100  # a picture the feed says is smaller is an avatar or a tracking pixel
DROPPED_DIV_CLASSES = ('donate__instructions',)  # blocks a site puts in its articles: G4media's appeal for donations
DROPPED_DIV_IDS = ('bd-support',)  # Biziday's appeal for support
PHOTO_CREDIT_HOSTS = ('biziday.ro',)  # whose "Foto: …" line is left out of an article

NO_EXTRACTOR = 'Full text needs trafilatura: see "News window" in the README.'
UNREADABLE_PAGE = 'The article could not be read out of the page.'

_BLOCK_TAGS = frozenset(('address', 'article', 'blockquote', 'br', 'div', 'figcaption', 'figure', 'h1', 'h2', 'h3',
                         'h4', 'h5', 'h6', 'li', 'ol', 'p', 'pre', 'section', 'table', 'tr', 'ul'))

_PHOTO_CREDIT = re.compile(r'^Foto\s*:.{0,150}$', re.MULTILINE | re.IGNORECASE)  # a longer line is a paragraph

_DROPPED_XPATHS = ([f'//div[contains(concat(" ", normalize-space(@class), " "), " {name} ")]' for name in DROPPED_DIV_CLASSES]
                   + [f'//div[@id="{name}"]' for name in DROPPED_DIV_IDS])

# Run by another Python process, so that nothing it loads stays in the app. 3 says trafilatura is not installed.
_EXTRACT = f"""
import sys
try:
    import trafilatura
except ImportError:
    sys.exit(3)
text = trafilatura.extract(sys.stdin.buffer.read(), include_comments=False, prune_xpath={_DROPPED_XPATHS!r}) or ''
sys.stdout.buffer.write(text.encode('utf-8', 'replace'))
"""


class ArticleError(Exception):
    """Why a page gave no article, as a sentence for the window."""


def _is_dropped_div(attrs):
    return attrs.get('id') in DROPPED_DIV_IDS or not set((attrs.get('class') or '').split()).isdisjoint(DROPPED_DIV_CLASSES)


def _is_on(link, hosts):
    """Whether `link` is on one of `hosts` or under it."""
    name = urllib.parse.urlsplit(link or '').hostname or ''
    return any(name == host or name.endswith('.' + host) for host in hosts)


def without_photo_credit(text, link):
    """`text` without its "Foto: …" lines, for an article of PHOTO_CREDIT_HOSTS."""
    if not _is_on(link, PHOTO_CREDIT_HOSTS):
        return text
    return re.sub(r'\n{3,}', '\n\n', _PHOTO_CREDIT.sub('', text)).strip()


class _FeedHtml(html.parser.HTMLParser):
    """The words of a feed's HTML, a line per block, and the pictures it names."""

    def __init__(self):
        super().__init__()
        self.parts, self.pictures = [], []
        self._hidden = self._preformatted = 0
        self._dropped = 0  # how many divs deep inside a dropped one

    def handle_starttag(self, tag, attrs):
        if self._dropped or (tag == 'div' and _is_dropped_div(dict(attrs))):
            self._dropped += tag == 'div'
            return
        if tag in ('script', 'style'):
            self._hidden += 1
        elif tag == 'img':
            self.pictures.append(dict(attrs))
        elif tag == 'pre':
            self._preformatted += 1
        if tag in _BLOCK_TAGS:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if self._dropped:
            self._dropped -= tag == 'div'
            return
        if tag in ('script', 'style'):
            self._hidden = max(0, self._hidden - 1)
        elif tag == 'pre':
            self._preformatted = max(0, self._preformatted - 1)
        if tag in _BLOCK_TAGS and tag != 'br':
            self.parts.append('\n')

    def handle_data(self, data):
        if not (self._hidden or self._dropped):
            self.parts.append(data if self._preformatted else re.sub(r'\s+', ' ', data))

    def text(self):
        lines = (line.strip() for line in ''.join(self.parts).split('\n'))
        return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


def _is_small_picture(picture):
    for side in ('width', 'height'):
        size = str(picture.get(side) or '').strip()
        if size.isdigit() and int(size) < SMALL_PICTURE_PX:
            return True
    return False


class _PageHead(html.parser.HTMLParser):
    """What a page says of itself in its <meta> and <link> tags."""

    def __init__(self):
        super().__init__()
        self.named = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'meta':
            self.named.setdefault(str(attrs.get('property') or attrs.get('name')).lower(), attrs.get('content'))
        elif tag == 'link' and attrs.get('rel') == 'image_src':
            self.named.setdefault('image_src', attrs.get('href'))


def picture_in_page(page, link):
    """The picture the HTML `page` at `link` names for itself (what a link preview shows), absolute, else ''."""
    head = _PageHead()
    head.feed(page.split(b'</head>', 1)[0].decode('utf-8', 'replace'))
    for name in ('og:image', 'og:image:secure_url', 'og:image:url', 'twitter:image', 'twitter:image:src', 'image_src'):
        if head.named.get(name):
            address = urllib.parse.urljoin(link, head.named[name])
            if is_web_url(address):
                return address
    return ''


def entry_preview(entry):
    """(text, picture address) of a feed entry, '' for what it has none of: the longer of its content and summary as
    plain text, and the first picture it names that is not declared small."""
    pictures = [{'url': entry.get('image')}]  # g1line
    pictures += list(entry.get('media_content') or []) + list(entry.get('media_thumbnail') or [])
    pictures += [e for e in entry.get('enclosures') or [] if str(e.get('type') or '').startswith('image/')]
    markups = [content.get('value') for content in entry.get('content') or []] + [entry.get('summary')]
    text = ''
    for markup in markups:
        if not isinstance(markup, str):
            continue
        reader = _FeedHtml()
        reader.feed(markup)
        reader.close()
        pictures += reader.pictures
        text = max(text, without_photo_credit(reader.text(), entry.get('link')), key=len)
    for picture in pictures:
        address = picture.get('url') or picture.get('href') or picture.get('src')
        kind = str(picture.get('type') or picture.get('medium') or '')
        if is_web_url(address) and not kind.startswith(('video', 'audio')) and not _is_small_picture(picture):
            return text[:ITEM_TEXT_MAX_CHARS], address
    return text[:ITEM_TEXT_MAX_CHARS], ''


def entry_previews(entries, feed_url):
    """({item id: text}, {item id: picture address}) of the entries of one read of a feed."""
    texts, pictures = {}, {}
    for entry in entries:
        text, picture = entry_preview(entry)
        if text:
            texts[entry_id(entry, feed_url)] = text
        if picture:
            pictures[entry_id(entry, feed_url)] = picture
    return texts, pictures


def wants_article_page(link):
    """Whether the page behind `link` is worth downloading for its article: not a front page, and not a site whose
    feed already is the text."""
    if not is_web_url(link):
        return False
    if _is_on(link, FEED_IS_THE_ARTICLE_HOSTS):
        return False
    parts = urllib.parse.urlsplit(link)
    return bool(parts.query) or parts.path.rstrip('/') not in ('', '/index.php', '/index.html')


def download_bytes(url, limit, until=None):
    """At most `limit` bytes of what is at `url`, and nothing more once `until` has come. Raises ArticleError; a failed
    request starts a connection check."""
    if not is_web_url(url):
        raise ArticleError('Not a web address.')
    if not url.isascii():  # urllib takes only ASCII
        url = urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%")
    try:
        request = urllib.request.Request(url, headers={'User-Agent': ARTICLE_USER_AGENT})
        with urllib.request.urlopen(request, timeout=ARTICLE_TIMEOUT_SECONDS) as response:
            body = b''
            while len(body) < limit and not (until and until in body):
                piece = response.read(min(16384, limit - len(body)))
                if not piece:
                    break
                body += piece
            if (response.headers.get('Content-Encoding') or '').lower() == 'gzip':  # sent unasked by some servers
                body = zlib.decompressobj(31).decompress(body, limit)
    except Exception as error:
        request_failed()
        what = type(error).__name__
        if isinstance(error, urllib.error.HTTPError):
            what = f'HTTP {error.code}'
            error.close()  # it holds the answer open
        raise ArticleError(f'The page could not be loaded: {what}.') from error
    return body


def extract_article(page):
    """The article in the HTML `page`, a blank line between its paragraphs, '' if trafilatura finds none."""
    python = VENV_PYTHON if os.access(VENV_PYTHON, os.X_OK) else sys.executable
    try:
        done = subprocess.run([python, '-P', '-c', _EXTRACT], input=page, capture_output=True,
                              timeout=ARTICLE_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as error:
        _log(f'reading an article: {type(error).__name__}')
        raise ArticleError(UNREADABLE_PAGE) from error
    if done.returncode == 3:
        raise ArticleError(NO_EXTRACTOR)
    if done.returncode:
        last = (done.stderr.decode('utf-8', 'replace').strip().splitlines() or [''])[-1]
        _log(f'reading an article: exit {done.returncode}: {last[:200]}')
        raise ArticleError(UNREADABLE_PAGE)
    lines = done.stdout.decode('utf-8', 'replace').split('\n')
    return '\n\n'.join(line.strip() for line in lines if line.strip())[:ITEM_TEXT_MAX_CHARS]


@functools.lru_cache(maxsize=200)
def page_picture(link):
    """The picture the page at `link` names, '' if none can be had; that is kept too, so a page is asked once."""
    try:
        return picture_in_page(download_bytes(link, PAGE_PICTURE_MAX_BYTES, until=b'</head>'), link)
    except ArticleError:
        return ''


def fetch_article(link):
    return without_photo_credit(extract_article(download_bytes(link, ARTICLE_MAX_PAGE_BYTES)), link)


def without_headline(article, title):
    """`article` without a first line that only says the item's title again (a page's own heading)."""
    first, _, rest = article.partition('\n\n')
    return rest if rest and len(first) >= 15 and first.casefold() in title.casefold() else article


def better_article(feed_text, article):
    """`article` when the page gave more than the feed did, else ''."""
    return article if len(article) > max(len(feed_text), MIN_ARTICLE_CHARS) else ''
