"""Catches the address of the stream that a real browser window asks for (docs/BROWSER-STREAM-PLAN.md, section 4, point 2).

A site's player may run a check of its own that only a person in a browser can pass. `catch_stream` opens the player's page
in a visible Chromium window, driven by Playwright, where the owner presses play and does whatever the page asks of a
person. It only listens to what the whole window asks for (the pop-ups of the player's ads too), ends at the first
successful answer to a request whose address matches the provider's pattern, and closes the window at once, because
the address is signed and expires.

What it never does (section 2 of the plan): read the player's script, the encrypted answers or the captcha; solve, replay,
forge or skip a check of the site; hide from the site that a program opens the window (Playwright's own flags are kept).
It prints and logs no address: the one it caught is only returned. No GTK. Playwright is imported when a window is asked
for, so the app needs it for this feature alone; Chromium is Playwright's own or, when that is not installed, the
system's.
"""

import os
import re
import shutil
import threading
import time

from .constants import BROWSER_PROFILE_DIR
from .log import _note

DEFAULT_TIMEOUT = 300  # seconds the owner has to press play, from the moment the window shows the page
POLL = 0.15  # seconds between looks at the cancel flag and the clock while the window is open
PAGE_TIMEOUT = 30  # seconds the player's page has to start answering
SYSTEM_BROWSERS = ('chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable')
SENT_HEADERS = (('user-agent', 'User-Agent'), ('referer', 'Referer'), ('origin', 'Origin'))  # what the app sends too

NO_PLAYWRIGHT = ('Playwright is not installed, so the browser window cannot open: run `pip install playwright` in the '
                 'environment flux-tray runs in, and install Chromium with `playwright install chromium` or your '
                 "system's `chromium` package.")
NO_BROWSER = "There is no Chromium to open the window with: run `playwright install chromium` or install your system's `chromium` package."
CLOSED = 'The browser window was closed before the stream appeared.'
CANCELLED = 'The download was cancelled while the browser waited for the stream.'
BUSY = 'Another browser window is already open.'

_window = threading.Lock()  # one window at a time


SHORT_ONLY = 'The player sent only a short clip, no video. Right-click the row to open it in your browser.'


def _how_long(seconds):
    seconds = int(round(seconds))
    if seconds >= 60 and seconds % 60 == 0:
        minutes = seconds // 60
        return f'{minutes} minute' + ('' if minutes == 1 else 's')
    return f'{seconds} s'


def _first_line(error, limit=160):
    """The first line of a Playwright error, which names what went wrong, cut short (the later lines hold the
    call log, with addresses in it)."""
    return (str(error).strip().splitlines() or [error.__class__.__name__])[0][:limit]


def _sent_headers(request):
    """The User-Agent, Referer and Origin the window sent for `request`, as far as it sent them."""
    try:
        raw = request.all_headers()
    except Exception:  # the window may be going away: what Playwright had without asking is enough
        raw = request.headers
    return {name: raw[key] for key, name in SENT_HEADERS if raw.get(key)}


def _launch(playwright, profile, headless):
    """A persistent context of Playwright's Chromium, or of the system's when Playwright's is not installed."""
    from playwright.sync_api import Error as PlaywrightError
    options = {'headless': headless, 'no_viewport': True}  # no_viewport: a window the owner can size like any other
    try:
        return playwright.chromium.launch_persistent_context(profile, **options)
    except PlaywrightError as error:
        if "Executable doesn't exist" not in str(error):
            raise
    for name in SYSTEM_BROWSERS:
        path = shutil.which(name)
        if path:
            return playwright.chromium.launch_persistent_context(profile, executable_path=path, **options)
    raise ValueError(NO_BROWSER)


def _take_the_window(is_cancelled, deadline):
    while not _window.acquire(timeout=POLL):
        if is_cancelled():
            raise ValueError(CANCELLED)
        if time.monotonic() >= deadline:
            raise ValueError(BUSY)


def catch_stream(request, cancelled=None, state=None, timeout=DEFAULT_TIMEOUT, *, skip=None, profile=None, _headless=False, _on_open=None):
    """Opens `request['page']` (with `request.get('referer')`) in a browser window and returns {'url', 'headers'} for the
    first stream the window gets: the address of the first successful (2xx) answer to a request whose address matches
    `request['match']` (a regular expression, searched for in the address; `\\.m3u8` is the provider contract's default and
    is filled in by `providers.normalize_resolution`), with the `User-Agent`, `Referer` and `Origin` that request carried.
    The window is closed before this returns, whatever the way out.

    `cancelled()` is looked at while the window is open, `state(stage)` is told 'starting' (the browser is being
    started) and then 'waiting' (the page is open and a person is to press play), and the owner has `timeout` seconds from
    then. `skip(url, headers)` is asked about each stream seen: one it is true for is passed over and the window stays
    (a player that loads a short still before anybody presses play). The browser keeps its profile in `profile` (`BROWSER_PROFILE_DIR`), so that the site may remember the device
    from one film to the next. Raises ValueError with one plain sentence, naming no address, when: Playwright or a
    browser is missing (and how to install it), the page cannot be opened, the profile folder cannot be made, the window is closed before a stream
    appears, nothing appears in time, the download is cancelled, or another window is already open. Only one window
    is open at a time. (`_headless` and `_on_open(page)` are for the tests, which press play for the person.)"""
    is_cancelled = cancelled or (lambda: False)
    tell = state or (lambda stage: None)
    _take_the_window(is_cancelled, time.monotonic() + timeout)
    try:
        if is_cancelled():
            raise ValueError(CANCELLED)
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise ValueError(NO_PLAYWRIGHT) from None
        return _catch(sync_playwright, request, is_cancelled, tell, timeout, profile or BROWSER_PROFILE_DIR, _headless, _on_open, skip)
    finally:
        _window.release()


def _catch(sync_playwright, request, is_cancelled, tell, timeout, profile, headless, on_open, skip):
    from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout
    pattern = re.compile(request.get('match') or r'\.m3u8')
    caught, page_closed, seen, skipped = {}, [], [], []

    def on_response(response):
        try:
            if 200 <= response.status < 300 and pattern.search(response.url):
                seen.append((response.url, _sent_headers(response.request)))
        except Exception:  # an answer that cannot be read is not the stream; the next one may be
            pass

    try:
        os.makedirs(profile, mode=0o700, exist_ok=True)
    except OSError as error:
        raise ValueError(f"The browser's profile folder cannot be made ({error.strerror or error.__class__.__name__}).") from None
    tell('starting')
    try:
        with sync_playwright() as playwright:
            context = _launch(playwright, profile, headless)
            try:
                _note('browser window: opened')
                context.on('response', on_response)
                page = context.pages[0] if context.pages else context.new_page()
                page.on('close', lambda *_: page_closed.append(True))
                try:
                    page.goto(request['page'], referer=request.get('referer'), wait_until='commit', timeout=PAGE_TIMEOUT * 1000)
                except PlaywrightTimeout:
                    raise ValueError(f'The player\'s page did not answer within {_how_long(PAGE_TIMEOUT)}.') from None
                except PlaywrightError as error:
                    if page_closed:
                        raise ValueError(CLOSED) from None
                    code = re.search(r'net::ERR_[A-Z_]+', str(error))
                    raise ValueError(f"The player's page could not be opened ({code.group(0) if code else 'the browser said no'}).") from None
                tell('waiting')
                if on_open:
                    on_open(page)
                deadline = time.monotonic() + timeout
                while not caught:
                    if seen:  # looked at here, not in the event's handler: `skip` may take a moment
                        url, headers = seen.pop(0)
                        if skip and skip(url, headers):
                            skipped.append(url)
                            _note('browser window: a short clip was passed over')
                        else:
                            caught['url'], caught['headers'] = url, headers
                        continue
                    if page_closed:
                        raise ValueError(SHORT_ONLY if skipped else CLOSED)
                    if is_cancelled():
                        raise ValueError(CANCELLED)
                    if time.monotonic() >= deadline:
                        if skipped:
                            raise ValueError(SHORT_ONLY)
                        raise ValueError(f'Nothing played within {_how_long(timeout)}, so the browser window was closed.')
                    try:
                        context.wait_for_event('close', timeout=POLL * 1000)  # lets Playwright deliver what the window did
                        page_closed.append(True)  # the whole browser is gone
                    except PlaywrightTimeout:
                        pass
                _note('browser window: stream address caught')
                return {'url': caught['url'], 'headers': caught['headers']}
            finally:
                try:
                    context.close()
                except Exception:
                    pass
                _note('browser window: closed')
    except ValueError:
        raise
    except PlaywrightError as error:
        raise ValueError(f'The browser could not start: {_first_line(error)}') from None
