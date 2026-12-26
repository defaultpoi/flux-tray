"""browsercatch.catch_stream (docs/BROWSER-STREAM-PLAN.md, S2): the address of the stream a real browser window asks for.

The window is a real headless Chromium driven by Playwright, opened on pages of a server on this computer; a test presses
play for the person with `_on_open`. They skip when Playwright or its browser is missing (CI has neither), like the tests
that need mpv. What is only about a missing Playwright or browser is tested with a stand-in for it and always runs.
"""
import contextlib
import http.server
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from facade import rt  # noqa: F401  (puts the package on the path)

import flux_tray.browsercatch as bc

LISTING = b'#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:10,\nseg-1.ts\n#EXT-X-ENDLIST\n'


def _page(script, headers=None):
    body = ('<html><body><button id="play">play</button><script>'
            'document.getElementById("play").onclick = () => { %s };</script></body></html>' % script)
    return body.encode(), headers or {}


class PlayerSite(http.server.ThreadingHTTPServer):
    """A server that plays the part of a site: player pages, a decoy API and playlists, and a record of what was asked."""
    daemon_threads = True

    def __init__(self):
        super().__init__(('127.0.0.1', 0), PlayerHandler)
        self.port = self.server_address[1]
        self.asked = []  # (path, referer, cookie)
        self.lock = threading.Lock()
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def base(self):
        return f'http://127.0.0.1:{self.port}'

    def pages(self):
        return {
            '/player': _page("fetch('/api/embed/details'); fetch('/hls/film/index-v1-a1.m3u8?t=1&e=10800');"),
            '/player-cross': _page("fetch('http://localhost:%d/hls/cross/index.m3u8');" % self.port),
            '/player-popup': _page("window.open('/popup');"),
            '/popup': (b'<html><body><script>fetch("/hls/popup/index.m3u8");</script></body></html>', {}),
            '/player-dead': _page("fetch('/hls/dead/index.m3u8').then(() => fetch('/hls/live/index.m3u8'));"),
            '/player-both': _page("fetch('/hls/a/index.m3u8'); fetch('/dash/a/manifest.mpd');"),
            '/player-never': _page(''),
            '/player-cookie': _page("fetch('/hls/cookie/index.m3u8');", {'Set-Cookie': 'seen=1; Max-Age=3600; Path=/'}),
        }

    def asked_for(self, path):
        with self.lock:
            return [entry for entry in self.asked if entry[0].split('?')[0] == path]


class PlayerHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        site = self.server
        with site.lock:
            site.asked.append((self.path, self.headers.get('Referer'), self.headers.get('Cookie')))
        path = self.path.split('?')[0]
        if path in site.pages():
            body, headers = site.pages()[path]
            kind, status = 'text/html', 200
        elif path.startswith('/hls/dead/'):
            body, headers, kind, status = b'gone', {}, 'text/plain', 404
        elif path.startswith('/hls/'):
            body, headers, kind, status = LISTING, {}, 'application/vnd.apple.mpegurl', 200
        else:
            body, headers, kind, status = b'{}', {}, 'application/json', 200
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Access-Control-Allow-Origin', '*')
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _chromium_available():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            profile = tempfile.mkdtemp()
            try:
                playwright.chromium.launch_persistent_context(profile, headless=True).close()
            finally:
                shutil.rmtree(profile, ignore_errors=True)
        return True
    except Exception:
        return False


_CHROMIUM = None


def chromium_available():
    global _CHROMIUM
    if _CHROMIUM is None:
        _CHROMIUM = _chromium_available()
    return _CHROMIUM


def processes_using(path):
    """The ids of the processes whose command line has `path` (the browser that was given it as its profile)."""
    found = []
    for entry in os.listdir('/proc'):
        if entry.isdigit():
            try:
                with open(f'/proc/{entry}/cmdline', 'rb') as f:
                    if path.encode() in f.read():
                        found.append(entry)
            except OSError:
                pass
    return found


def press_play(page):
    page.click('#play')


class RealWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not chromium_available():
            raise unittest.SkipTest('Playwright and its Chromium are needed for a real window')
        cls.site = PlayerSite()

    @classmethod
    def tearDownClass(cls):
        cls.site.shutdown()
        cls.site.server_close()

    def setUp(self):
        self.profile = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.profile, ignore_errors=True)
        self.site.asked.clear()
        self.logged = []
        patcher = mock.patch.object(bc, '_log', self.logged.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def request(self, path, **fields):
        return {'page': self.site.base + path, **fields}

    def catch(self, path, on_open=press_play, **options):
        options.setdefault('timeout', 30)  # (so that a regression fails in 30 s and does not wait out the 5 minutes)
        request = self.request(path, **{k: options.pop(k) for k in ('match', 'referer') if k in options})
        return bc.catch_stream(request, profile=self.profile, _headless=True, _on_open=on_open, **options)

    def assertWindowGone(self):
        for _ in range(40):  # the browser's last process may take a moment to leave
            if not processes_using(self.profile):
                return
            time.sleep(0.1)
        self.fail(f'a browser is still running on the profile: {processes_using(self.profile)}')


class TestCatchingTheStream(RealWindow):
    def test_it_returns_the_address_the_page_asked_for_after_the_click(self):
        caught = self.catch('/player', match=r'\.m3u8')
        self.assertEqual(caught['url'], self.site.base + '/hls/film/index-v1-a1.m3u8?t=1&e=10800')

    def test_nothing_is_asked_for_before_the_click_and_what_does_not_match_does_not_end_it(self):
        def look_then_press(page):
            time.sleep(0.5)
            self.assertEqual(self.site.asked_for('/hls/film/index-v1-a1.m3u8'), [])
            press_play(page)
        caught = self.catch('/player', on_open=look_then_press)
        self.assertTrue(caught['url'].endswith('index-v1-a1.m3u8?t=1&e=10800'))
        self.assertEqual(len(self.site.asked_for('/api/embed/details')), 1)  # the decoy was asked first, and did not end it

    def test_the_headers_are_the_ones_the_window_sent_for_that_request(self):
        caught = self.catch('/player', referer='https://film.example.com/x/')
        self.assertIn('Chrome', caught['headers']['User-Agent'])
        self.assertEqual(caught['headers']['Referer'], self.site.base + '/player')  # the player's own address, not the film page's
        self.assertNotIn('Origin', caught['headers'])  # a same-origin GET carries none
        self.assertEqual(sorted(caught['headers']), ['Referer', 'User-Agent'])

    def test_a_request_to_another_origin_carries_the_origin_too(self):
        caught = self.catch('/player-cross')
        self.assertTrue(caught['url'].startswith(f'http://localhost:{self.site.port}/hls/cross/'))
        self.assertEqual(caught['headers']['Origin'], self.site.base)
        self.assertEqual(caught['headers']['Referer'], self.site.base + '/')  # the browser sends the origin only across origins

    def test_the_page_is_opened_with_the_referer_given(self):
        self.catch('/player', referer='https://film.example.com/x/')
        self.assertEqual(self.site.asked_for('/player')[0][1], 'https://film.example.com/x/')

    def test_the_provider_decides_what_a_stream_looks_like(self):
        self.assertTrue(self.catch('/player-both')['url'].endswith('/hls/a/index.m3u8'))
        self.assertTrue(self.catch('/player-both', match=r'\.mpd$')['url'].endswith('/dash/a/manifest.mpd'))

    def test_an_answer_that_failed_is_not_the_stream(self):
        caught = self.catch('/player-dead')
        self.assertTrue(caught['url'].endswith('/hls/live/index.m3u8'))
        self.assertEqual(len(self.site.asked_for('/hls/dead/index.m3u8')), 1)  # it was asked for, and answered 404

    def test_a_stream_asked_for_by_a_popup_of_the_page_is_caught(self):
        self.assertTrue(self.catch('/player-popup')['url'].endswith('/hls/popup/index.m3u8'))

    def test_the_window_is_gone_when_it_returns(self):
        self.catch('/player')
        self.assertWindowGone()

    def test_the_profile_is_kept_between_two_windows(self):
        self.catch('/player-cookie')
        self.assertIsNone(self.site.asked_for('/player-cookie')[0][2])  # the first time the site has no cookie of its own
        self.site.asked.clear()
        self.catch('/player-cookie')
        self.assertEqual(self.site.asked_for('/player-cookie')[0][2], 'seen=1')  # the second time the browser remembers the device

    def test_the_stages_are_told_in_order(self):
        stages = []
        self.catch('/player', state=stages.append)
        self.assertEqual(stages, ['starting', 'waiting'])

    def test_no_address_is_logged_or_printed(self):
        out, err = sys.stdout, sys.stderr
        with contextlib.redirect_stdout(tempfile.TemporaryFile('w+')) as printed, contextlib.redirect_stderr(tempfile.TemporaryFile('w+')) as complained:
            self.catch('/player', referer='https://film.example.com/x/')
            self.assertTrue(self.logged)  # it does say what it did
            for stream in (printed, complained):
                stream.seek(0)
                self.logged.append(stream.read())
        self.assertEqual((sys.stdout, sys.stderr), (out, err))
        for line in self.logged:
            for part in (str(self.site.port), 'index-v1', 'film.example.com', 'hls'):
                self.assertNotIn(part, line)


class TestWhyNoStreamCame(RealWindow):
    def test_the_window_is_closed_before_a_stream_appears(self):
        with self.assertRaises(ValueError) as caught:
            self.catch('/player-never', on_open=lambda page: page.close())
        self.assertEqual(str(caught.exception), bc.CLOSED)
        self.assertWindowGone()

    def test_nothing_appears_in_time(self):
        started = time.monotonic()
        with self.assertRaises(ValueError) as caught:
            self.catch('/player-never', on_open=lambda page: None, timeout=1)
        self.assertEqual(str(caught.exception), 'Nothing played within 1 s, so the browser window was closed.')
        self.assertLess(time.monotonic() - started, 15)
        self.assertWindowGone()

    def test_the_download_is_cancelled_while_the_window_waits(self):
        looks = []

        def cancelled():
            looks.append(1)
            return len(looks) > 5

        started = time.monotonic()
        with self.assertRaises(ValueError) as caught:
            self.catch('/player-never', on_open=lambda page: None, cancelled=cancelled, timeout=20)
        self.assertEqual(str(caught.exception), bc.CANCELLED)
        self.assertLess(time.monotonic() - started, 15)  # it did not wait out its time
        self.assertWindowGone()

    def test_the_page_cannot_be_opened(self):
        with socket.socket() as spare:
            spare.bind(('127.0.0.1', 0))
            closed_port = spare.getsockname()[1]
        with self.assertRaises(ValueError) as caught:
            bc.catch_stream({'page': f'http://127.0.0.1:{closed_port}/player'}, profile=self.profile, _headless=True)
        self.assertEqual(str(caught.exception), "The player's page could not be opened (net::ERR_CONNECTION_REFUSED).")
        self.assertNotIn(str(closed_port), str(caught.exception))
        self.assertWindowGone()

    def test_a_profile_folder_that_cannot_be_made_is_said_in_a_sentence(self):
        blocker = os.path.join(self.profile, 'a-file')
        with open(blocker, 'w') as f:
            f.write('x')
        with self.assertRaises(ValueError) as caught:
            bc.catch_stream({'page': self.site.base + '/player'}, profile=os.path.join(blocker, 'profile'), _headless=True)
        self.assertEqual(str(caught.exception), "The browser's profile folder cannot be made (Not a directory).")


class FakeError(Exception):
    pass


class FakeTimeout(FakeError):
    pass


class FakeBrowser:
    """A stand-in for Playwright's `sync_playwright`: launching fails without an executable, as with no Chromium installed."""

    def __init__(self, has_own_browser=False):
        self.has_own_browser, self.launches, self.answer = has_own_browser, [], None
        self.listeners, self.closed = {}, False
        self.pages = [self]
        self.chromium = self

    def __call__(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def launch_persistent_context(self, profile, **options):
        self.launches.append(options)
        if not self.has_own_browser and 'executable_path' not in options:
            raise FakeError("BrowserType.launch_persistent_context: Executable doesn't exist at /nowhere\n  call log: ...")
        return self

    def on(self, event, callback):
        self.listeners[event] = callback

    def goto(self, url, **options):
        response = types.SimpleNamespace(status=200, url='https://cdn.example.com/hls/x/index.m3u8?t=1',
                                         request=types.SimpleNamespace(all_headers=lambda: {'user-agent': 'UA'}, headers={}))
        self.listeners['response'](response)

    def wait_for_event(self, event, timeout=None):
        raise FakeTimeout('timeout')

    def close(self):
        self.closed = True


class TestWithoutPlaywrightOrABrowser(unittest.TestCase):
    def setUp(self):
        self.profile = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.profile, ignore_errors=True)

    def playwright_is(self, fake):
        module = types.ModuleType('playwright.sync_api')
        module.Error, module.TimeoutError, module.sync_playwright = FakeError, FakeTimeout, fake
        patcher = mock.patch.dict(sys.modules, {'playwright': types.ModuleType('playwright'), 'playwright.sync_api': module})
        patcher.start()
        self.addCleanup(patcher.stop)

    def catch(self, **options):
        return bc.catch_stream({'page': 'https://player.example.com/embed/x', 'match': r'\.m3u8'}, profile=self.profile, **options)

    def test_a_stream_to_be_skipped_is_passed_over_and_the_window_waits_on(self):
        fake = FakeBrowser(has_own_browser=True)
        self.playwright_is(fake)
        with self.assertRaisesRegex(ValueError, 'only a short clip'):
            self.catch(skip=lambda url, headers: True, timeout=0.2)
        first = fake.goto

        def still_then_video(url, **options):
            first(url, **options)
            fake.listeners['response'](types.SimpleNamespace(status=200, url='https://cdn.example.com/hls/video.m3u8',
                                                            request=types.SimpleNamespace(all_headers=lambda: {}, headers={})))
        fake.goto = still_then_video
        caught = self.catch(skip=lambda url, headers: 'index' in url)
        self.assertEqual(caught['url'], 'https://cdn.example.com/hls/video.m3u8')

    def test_no_playwright_says_how_to_install_it(self):
        with mock.patch.dict(sys.modules, {'playwright': None, 'playwright.sync_api': None}):
            with self.assertRaises(ValueError) as caught:
                self.catch()
        self.assertEqual(str(caught.exception), bc.NO_PLAYWRIGHT)
        self.assertIn('pip install playwright', str(caught.exception))
        self.assertIn('playwright install chromium', str(caught.exception))

    def test_no_browser_says_how_to_install_one(self):
        self.playwright_is(FakeBrowser())
        with mock.patch.object(bc.shutil, 'which', return_value=None):
            with self.assertRaises(ValueError) as caught:
                self.catch()
        self.assertEqual(str(caught.exception), bc.NO_BROWSER)
        self.assertIn('playwright install chromium', str(caught.exception))

    def test_the_systems_chromium_is_used_when_playwrights_is_not_installed(self):
        fake = FakeBrowser()
        self.playwright_is(fake)
        with mock.patch.object(bc.shutil, 'which', side_effect=lambda name: '/usr/bin/chromium' if name == 'chromium' else None):
            caught = self.catch()
        self.assertEqual(caught['url'], 'https://cdn.example.com/hls/x/index.m3u8?t=1')
        self.assertEqual(caught['headers'], {'User-Agent': 'UA'})
        self.assertNotIn('executable_path', fake.launches[0])  # Playwright's own was tried first
        self.assertEqual(fake.launches[1]['executable_path'], '/usr/bin/chromium')
        self.assertTrue(fake.closed)

    def test_playwrights_own_chromium_is_preferred(self):
        fake = FakeBrowser(has_own_browser=True)
        self.playwright_is(fake)
        with mock.patch.object(bc.shutil, 'which', return_value='/usr/bin/chromium'):
            self.catch()
        self.assertEqual(len(fake.launches), 1)
        self.assertNotIn('executable_path', fake.launches[0])  # the system's is only the second choice
        self.assertFalse(fake.launches[0]['headless'])  # the owner sees the window
        self.assertTrue(fake.launches[0]['no_viewport'])

    def test_another_error_of_the_browser_is_one_sentence_and_the_window_is_closed(self):
        fake = FakeBrowser(has_own_browser=True)
        fake.goto = lambda url, **options: (_ for _ in ()).throw(FakeError('Page.goto: net::ERR_NAME_NOT_RESOLVED at https://player.example.com/embed/x\n  call log: ...'))
        self.playwright_is(fake)
        with self.assertRaises(ValueError) as caught:
            self.catch()
        self.assertEqual(str(caught.exception), "The player's page could not be opened (net::ERR_NAME_NOT_RESOLVED).")
        self.assertNotIn('example.com', str(caught.exception))
        self.assertTrue(fake.closed)

    def test_a_browser_that_will_not_start_says_its_first_line_only(self):
        fake = FakeBrowser(has_own_browser=True)
        fake.launch_persistent_context = lambda profile, **options: (_ for _ in ()).throw(
            FakeError('BrowserType.launch_persistent_context: Missing X server or $DISPLAY\n  call log:\n  - launching https://x.example.com/'))
        self.playwright_is(fake)
        with self.assertRaises(ValueError) as caught:
            self.catch()
        self.assertEqual(str(caught.exception), 'The browser could not start: BrowserType.launch_persistent_context: Missing X server or $DISPLAY')

    def test_a_download_cancelled_before_it_began_opens_nothing(self):
        def never(*args):
            raise AssertionError('Playwright must not be started')
        self.playwright_is(never)
        with self.assertRaises(ValueError) as caught:
            self.catch(cancelled=lambda: True)
        self.assertEqual(str(caught.exception), bc.CANCELLED)

    def test_only_one_window_is_open_at_a_time(self):
        self.playwright_is(FakeBrowser(has_own_browser=True))
        self.assertTrue(bc._window.acquire(timeout=1))
        try:
            started = time.monotonic()
            with self.assertRaises(ValueError) as caught:
                self.catch(timeout=0.4)
            self.assertEqual(str(caught.exception), bc.BUSY)
            self.assertLess(time.monotonic() - started, 5)
            with self.assertRaises(ValueError) as caught:  # a download cancelled while it waits for its turn stops waiting
                self.catch(cancelled=lambda: True, timeout=60)
            self.assertEqual(str(caught.exception), bc.CANCELLED)
        finally:
            bc._window.release()
        self.assertEqual(self.catch()['headers'], {'User-Agent': 'UA'})  # and the next one gets the window

    def test_the_profile_is_made_for_the_owner_alone(self):
        self.playwright_is(FakeBrowser(has_own_browser=True))
        profile = os.path.join(self.profile, 'cache', 'browser')
        bc.catch_stream({'page': 'https://player.example.com/embed/x'}, profile=profile)
        self.assertEqual(os.stat(profile).st_mode & 0o777, 0o700)

    def test_the_default_profile_is_under_the_cache_folder(self):
        self.assertEqual(rt.BROWSER_PROFILE_DIR, os.path.expanduser('~/.cache/flux-tray/browser'))


if __name__ == '__main__':
    unittest.main()
