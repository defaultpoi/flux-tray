"""Tests for fsonline.one plugin sitemap-based new episode/movie detection."""

import importlib.util
import os
import sys
import time
import types
import unittest
from unittest import mock

HAVE_PLUGIN_DEPENDENCIES = all(importlib.util.find_spec(name) for name in ('requests', 'bs4'))


@unittest.skipUnless(HAVE_PLUGIN_DEPENDENCIES, 'the site plugins need requests and beautifulsoup4 (CI installs them)')
class TestFsonlineSitemapFunctions(unittest.TestCase):
    """Test the fsonline_one plugin's fetch_new_episodes and fetch_new_movies functions."""

    def setUp(self):
        # Import the plugin module from addons/providers
        plugin_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'addons', 'providers')
        if plugin_path not in sys.path:
            sys.path.insert(0, plugin_path)
        import fsonline_one
        self.plugin = fsonline_one
        # Clear the sitemap cache before each test
        self.plugin._sitemap_cache.clear()

    def _patch_sitemap(self, return_value):
        """Context manager to patch _sitemap_page_with_lastmod in the plugin module."""
        return mock.patch('fsonline_one._sitemap_page_with_lastmod', return_value=return_value)

    def test_fetch_new_episodes_empty_cache(self):
        """When sitemap returns no items, returns empty set."""
        with self._patch_sitemap(None):
            result = self.plugin.fetch_new_episodes(time.time(), {'some-title'})
            self.assertEqual(result, set())

    def test_fetch_new_episodes_no_matching_titles(self):
        """When sitemap has items but none match watch_titles, returns empty set."""
        # Mock sitemap to return items with lastmod in the future (newer than since_timestamp)
        future_time = time.time() + 3600
        mock_items = [
            ('https://fsonline.one/episod/other-series-2024/s01-e01/', future_time),
            ('https://fsonline.one/episod/another-show-2023/s02-e05/', future_time),
        ]
        def mock_sitemap(kind, page):
            if page == 1:
                return mock_items
            return []

        with mock.patch('fsonline_one._sitemap_page_with_lastmod', side_effect=mock_sitemap):
            result = self.plugin.fetch_new_episodes(time.time(), {'watched-series-2024'})
            self.assertEqual(result, set())

    def test_fetch_new_episodes_matching_title(self):
        """When sitemap has matching title, returns series URL."""
        future_time = time.time() + 3600
        mock_items = [
            ('https://fsonline.one/episod/watched-series-2024-online-subtitrat/s01-e01/', future_time),
        ]
        def mock_sitemap(kind, page):
            if page == 1:
                return mock_items
            return []

        with mock.patch('fsonline_one._sitemap_page_with_lastmod', side_effect=mock_sitemap):
            result = self.plugin.fetch_new_episodes(time.time(), {'watched-series-2024'})
            self.assertEqual(len(result), 1)
            self.assertIn('https://fsonline.one/serial/watched-series-2024-online-subtitrat/', result)

    def test_fetch_new_episodes_stops_when_older_than_since(self):
        """Stops pagination when items on a page are older than since_timestamp.
        Since sitemap is sorted newest-first, if the first item is older, we stop."""
        since = time.time() - 7200  # 2 hours ago
        # Page 1: first item is older than since, so we should stop immediately
        page1_items = [
            ('https://fsonline.one/episod/series-a-2024/s01-e01/', time.time() - 10000),
        ]
        call_count = [0]

        def mock_sitemap(kind, page):
            call_count[0] += 1
            if page == 1:
                return page1_items
            return []

        with mock.patch('fsonline_one._sitemap_page_with_lastmod', side_effect=mock_sitemap):
            result = self.plugin.fetch_new_episodes(since, {'series-a-2024'})
            # Should only call page 1, then stop because first item is older than since
            self.assertEqual(call_count[0], 1)
            self.assertEqual(result, set())

    def test_fetch_new_episodes_paginates_when_all_newer(self):
        """Continues to next page when all items on page are newer than since."""
        since = time.time() - 7200
        page1_items = [
            ('https://fsonline.one/episod/series-a-2024/s01-e01/', time.time()),
            ('https://fsonline.one/episod/series-b-2024/s01-e01/', time.time() - 3600),
        ]
        page2_items = [
            ('https://fsonline.one/episod/series-c-2024/s01-e01/', time.time() - 1800),
        ]
        page3_items = []  # Empty page 3 stops the loop
        call_count = [0]

        def mock_sitemap(kind, page):
            call_count[0] += 1
            if page == 1:
                return page1_items
            elif page == 2:
                return page2_items
            elif page == 3:
                return page3_items
            return []

        with mock.patch('fsonline_one._sitemap_page_with_lastmod', side_effect=mock_sitemap):
            result = self.plugin.fetch_new_episodes(since, {'series-a-2024', 'series-b-2024', 'series-c-2024'})
            # Calls page 1, page 2, page 3 (empty, stops)
            self.assertEqual(call_count[0], 3)
            self.assertEqual(len(result), 3)

    def test_fetch_new_movies_matching_title(self):
        """fetch_new_movies returns movie URL for matching title."""
        future_time = time.time() + 3600
        mock_items = [
            ('https://fsonline.one/film/watched-movie-2024-online-subtitrat/', future_time),
        ]
        def mock_sitemap(kind, page):
            if page == 1:
                return mock_items
            return []

        with mock.patch('fsonline_one._sitemap_page_with_lastmod', side_effect=mock_sitemap):
            result = self.plugin.fetch_new_movies(time.time(), {'watched-movie-2024'})
            self.assertEqual(len(result), 1)
            self.assertIn('https://fsonline.one/film/watched-movie-2024-online-subtitrat/', result)

    def test_fetch_new_movies_stops_when_older(self):
        """fetch_new_movies stops when items are older than since_timestamp."""
        since = time.time() - 7200
        mock_items = [
            ('https://fsonline.one/film/new-movie-2024-online-subtitrat/', time.time()),
            ('https://fsonline.one/film/old-movie-2023-online-subtitrat/', time.time() - 10000),
        ]
        call_count = [0]

        def mock_sitemap(kind, page):
            call_count[0] += 1
            if page == 1:
                return mock_items
            return []

        with mock.patch('fsonline_one._sitemap_page_with_lastmod', side_effect=mock_sitemap):
            result = self.plugin.fetch_new_movies(since, {'new-movie-2024', 'old-movie-2023'})
            self.assertEqual(call_count[0], 1)
            self.assertIn('https://fsonline.one/film/new-movie-2024-online-subtitrat/', result)
            self.assertNotIn('https://fsonline.one/film/old-movie-2023-online-subtitrat/', result)

    def test_sitemap_cache_works(self):
        """Sitemap pages are cached for SITEMAP_CACHE_SECONDS (5 minutes)."""
        mock_items = [('https://fsonline.one/film/test-2024-online-subtitrat/', time.time() + 3600)]
        with mock.patch('fsonline_one._fetch_sitemap_with_lastmod', return_value=mock_items) as mock_fetch:
            # First call
            result1 = self.plugin._sitemap_page_with_lastmod('movies', 1)
            # Second call (should use cache)
            result2 = self.plugin._sitemap_page_with_lastmod('movies', 1)
            self.assertEqual(result1, mock_items)
            self.assertEqual(result2, mock_items)
            # Should only fetch once
            mock_fetch.assert_called_once()

    def test_sitemap_cache_expires(self):
        """Cache expires after SITEMAP_CACHE_SECONDS."""
        self.plugin._sitemap_cache[('movies', 1)] = (time.time() - 400, [('https://fsonline.one/film/old/', time.time())])
        mock_items = [('https://fsonline.one/film/new-2024-online-subtitrat/', time.time() + 3600)]
        with mock.patch('fsonline_one._fetch_sitemap_with_lastmod', return_value=mock_items) as mock_fetch:
            result = self.plugin._sitemap_page_with_lastmod('movies', 1)
            self.assertEqual(result, mock_items)
            mock_fetch.assert_called_once()

    def test_extract_series_url(self):
        """_extract_series_url converts episode URL to series URL."""
        ep_url = 'https://fsonline.one/episod/breaking-bad-2008-online-subtitrat/s05-e07/'
        result = self.plugin._extract_series_url(ep_url)
        self.assertEqual(result, 'https://fsonline.one/serial/breaking-bad-2008-online-subtitrat/')

    def test_extract_series_url_none_for_invalid(self):
        """_extract_series_url returns None for non-episode URLs."""
        self.assertIsNone(self.plugin._extract_series_url('https://fsonline.one/film/movie-2024/'))
        self.assertIsNone(self.plugin._extract_series_url('https://fsonline.one/serial/series-2024/'))

    def test_extract_movie_url(self):
        """_extract_movie_url validates movie URLs."""
        movie_url = 'https://fsonline.one/film/dune-2024-online-subtitrat/'
        self.assertEqual(self.plugin._extract_movie_url(movie_url), movie_url)
        self.assertIsNone(self.plugin._extract_movie_url('https://fsonline.one/serial/series-2024/'))

    def test_norm_title_in_plugin(self):
        """_norm_title in plugin normalizes titles correctly."""
        self.assertEqual(self.plugin._norm_title('Dune: Part Two (2024)'), 'dune-part-two-2024')
        self.assertEqual(self.plugin._norm_title('Breaking Bad'), 'breaking-bad')
        self.assertEqual(self.plugin._norm_title('Él Niño'), 'el-nino')


@unittest.skipUnless(HAVE_PLUGIN_DEPENDENCIES, 'the site plugins need requests and beautifulsoup4 (CI installs them)')
class TestFsonlineResolve(unittest.TestCase):
    """resolve(): the site lists several servers for a title, one may not have it, and one may be a player that only a
    browser window gets through (the plugin names its hosts in BROWSER_HOSTS; here it is browser.example)."""

    PAGE = 'https://fsonline.example/film/dune-2024-online-subtitrat/'
    OTHER = {'link': 'https://other.example/e/abc?token=SECRET'}
    KAEMBED = {'link': 'https://kaembed.example/embed-xyz.html?sub.info=https://subs.example/k.json'}
    BROWSER = {'link': 'https://browser.example/e/xyz'}

    def setUp(self):
        plugin_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'addons', 'providers')
        if plugin_path not in sys.path:
            sys.path.insert(0, plugin_path)
        import requests
        import fsonline_one
        self.plugin = fsonline_one
        self.requests = requests
        self.default_hosts = fsonline_one.BROWSER_HOSTS
        self.streams = {}  # embed address -> a stream, an exception to raise, or None for a page without one
        self.asked = []
        self.troubles = {}  # stream address -> what is wrong with its video

        def extract(embed_url):
            self.asked.append(embed_url)
            result = self.streams[embed_url]
            if isinstance(result, Exception):
                raise result
            return result

        patcher = mock.patch.object(fsonline_one, 'BROWSER_HOSTS', ('browser.example',))
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, value in (('_get_soup', mock.Mock()), ('_extract_token', mock.Mock(return_value='t' * 60)),
                            ('_extract_vidmoly_m3u8', mock.Mock(side_effect=extract)),
                            ('_why_the_video_fails', mock.Mock(side_effect=lambda url, headers: self.troubles.get(url))),
                            ('_fetch_subtitles', mock.Mock(return_value=[{'url': 'https://subs.example/k.vtt', 'lang': 'ro', 'ext': '.vtt'}]))):
            patcher = mock.patch.object(fsonline_one, name, value)
            setattr(self, name.strip('_'), patcher.start())
            self.addCleanup(patcher.stop)

    def serve(self, *servers):
        patcher = mock.patch.object(self.plugin, '_get_servers', return_value=list(servers))
        patcher.start()
        self.addCleanup(patcher.stop)

    def http_error(self, code):
        return self.requests.HTTPError(f'{code} Client Error: Not Found for url: https://x.example/y?token=SECRET',
                                       response=mock.Mock(status_code=code))

    def resolve(self):
        return self.plugin.resolve({'ref': self.PAGE})

    def test_the_server_the_plugin_knows_is_tried_first_whatever_the_order_on_the_site(self):
        self.serve(self.OTHER, self.KAEMBED)
        self.streams = {self.KAEMBED['link']: 'https://cdn.example/a.m3u8', self.OTHER['link']: 'https://cdn.example/b.m3u8'}
        got = self.resolve()
        self.assertEqual(got['video']['url'], 'https://cdn.example/a.m3u8')
        self.assertEqual(got['video']['headers']['Referer'], self.KAEMBED['link'])
        self.assertEqual(self.asked, [self.KAEMBED['link']])  # the other was not needed
        self.fetch_subtitles.assert_called_once_with('https://subs.example/k.json')

    def test_when_that_server_does_not_have_the_title_the_next_one_is_tried(self):
        self.serve(self.OTHER, self.KAEMBED)
        self.streams = {self.KAEMBED['link']: self.http_error(404), self.OTHER['link']: 'https://cdn.example/b.m3u8'}
        got = self.resolve()
        self.assertEqual(got['video']['url'], 'https://cdn.example/b.m3u8')
        self.assertEqual(got['video']['headers']['Referer'], self.OTHER['link'])  # the stream is asked for as the server that has it
        self.assertEqual(self.asked, [self.KAEMBED['link'], self.OTHER['link']])
        self.assertEqual(got['subs'], [])  # this server names no subtitles, so none are asked for
        self.fetch_subtitles.assert_not_called()

    def test_a_server_whose_video_cannot_be_had_is_passed_over_for_the_next(self):
        self.serve(self.KAEMBED, self.OTHER)
        self.streams = {self.KAEMBED['link']: 'https://cdn.example/a.m3u8', self.OTHER['link']: 'https://cdn.example/b.m3u8'}
        self.troubles = {'https://cdn.example/a.m3u8': 'its video: HTTP 403'}
        got = self.resolve()
        self.assertEqual(got['video']['url'], 'https://cdn.example/b.m3u8')
        self.assertEqual(got['video']['headers']['Referer'], self.OTHER['link'])
        self.troubles['https://cdn.example/b.m3u8'] = 'its playlist has no video'
        with self.assertRaises(ValueError) as caught:
            self.resolve()
        self.assertIn('kaembed.example: its video: HTTP 403', str(caught.exception))
        self.assertIn('other.example: its playlist has no video', str(caught.exception))

    def test_a_server_whose_page_has_no_stream_is_passed_over_too(self):
        self.serve(self.KAEMBED, self.OTHER)
        self.streams = {self.KAEMBED['link']: None, self.OTHER['link']: 'https://cdn.example/b.m3u8'}
        self.assertEqual(self.resolve()['video']['url'], 'https://cdn.example/b.m3u8')

    def test_when_none_has_it_the_message_says_what_each_said_and_shows_no_address_or_token(self):
        self.serve(self.OTHER, self.KAEMBED)
        self.streams = {self.KAEMBED['link']: self.http_error(404), self.OTHER['link']: None}
        with self.assertRaises(ValueError) as caught:
            self.resolve()
        message = str(caught.exception)
        self.assertIn('kaembed.example: has no such video (HTTP 404)', message)
        self.assertIn('other.example: no stream in its page', message)
        self.assertNotIn('SECRET', message)
        self.assertNotIn('https://', message)

    def test_another_answer_of_a_server_is_named_by_its_code(self):
        self.serve(self.KAEMBED)
        self.streams = {self.KAEMBED['link']: self.http_error(500)}
        with self.assertRaises(ValueError) as caught:
            self.resolve()
        self.assertIn('kaembed.example: HTTP 500', str(caught.exception))

    def test_a_player_only_a_browser_gets_through_is_asked_for_when_no_server_gives_a_stream(self):
        self.serve(self.KAEMBED, self.BROWSER)
        self.streams = {self.KAEMBED['link']: self.http_error(404), self.BROWSER['link']: None}
        got = self.resolve()
        self.assertEqual(got, {'browser': {'page': self.BROWSER['link'], 'referer': self.PAGE, 'ext': '.ts'}, 'subs': []})  # '.ts' like its own streams
        self.assertEqual(self.asked, [self.KAEMBED['link'], self.BROWSER['link']])
        from facade import rt
        kind, request = rt.normalize_resolution(got)  # and the app takes it as a request for a window
        self.assertEqual((kind, request['page'], request['referer'], request['match'], request['ext']), ('browser', self.BROWSER['link'], self.PAGE, r'\.m3u8', '.ts'))

    def test_a_stream_any_server_gives_wins_over_the_browser_in_any_order(self):
        self.streams = {self.KAEMBED['link']: 'https://cdn.example/a.m3u8', self.BROWSER['link']: None, self.OTHER['link']: 'https://cdn.example/b.m3u8'}
        self.serve(self.BROWSER, self.KAEMBED)
        self.assertEqual(self.resolve()['video']['url'], 'https://cdn.example/a.m3u8')
        self.serve(self.BROWSER, self.OTHER)  # the player of the browser is asked first, has no stream, and the next one has
        self.asked.clear()
        got = self.resolve()
        self.assertEqual(got['video']['url'], 'https://cdn.example/b.m3u8')
        self.assertEqual(self.asked, [self.BROWSER['link'], self.OTHER['link']])
        self.assertNotIn('browser', got)

    def test_the_browser_is_asked_for_only_for_the_players_the_plugin_names(self):
        self.serve(self.KAEMBED, self.OTHER)
        self.streams = {self.KAEMBED['link']: None, self.OTHER['link']: None}
        with self.assertRaises(ValueError) as caught:
            self.resolve()
        self.assertIn('kaembed.example: no stream in its page', str(caught.exception))
        self.assertIn('other.example: no stream in its page', str(caught.exception))

    def test_a_named_player_that_failed_in_another_way_is_not_opened_in_a_window(self):
        self.serve(self.BROWSER)
        for failure in (self.http_error(403), self.http_error(500), self.requests.ConnectionError('boom')):
            self.streams = {self.BROWSER['link']: failure}
            with self.assertRaises(ValueError) as caught:
                self.resolve()
            self.assertIn('No server gave a stream (browser.example: ', str(caught.exception))

    def test_the_hosts_are_matched_whole_or_as_a_parent(self):
        for link, asked in (('https://cdn.browser.example/e/1', True), ('https://BROWSER.example:8443/e/1', True),
                            ('https://notbrowser.example/e/1', False), ('https://browser.example.evil.example/e/1', False),
                            ('https://other.example/browser.example', False), ('not an address', False)):
            self.assertEqual(self.plugin._needs_a_browser(link), asked, link)

    def test_the_first_player_of_the_browser_hosts_in_the_sites_order_is_the_one_opened(self):
        second = {'link': 'https://cdn.browser.example/e/2'}
        self.serve(self.BROWSER, second)
        self.streams = {self.BROWSER['link']: None, second['link']: None}
        self.assertEqual(self.resolve()['browser']['page'], self.BROWSER['link'])

    def test_the_subtitles_a_player_names_come_with_the_browser_request(self):
        named = {'link': 'https://browser.example/e/xyz?sub.info=https://subs.example/b.json'}
        self.serve(named)
        self.streams = {named['link']: None}
        got = self.resolve()
        self.fetch_subtitles.assert_called_once_with('https://subs.example/b.json')
        self.assertEqual(got['subs'], [{'url': 'https://subs.example/k.vtt', 'lang': 'ro', 'ext': '.vtt'}])
        self.assertEqual(got['browser']['page'], named['link'])

    def test_the_default_browser_host_is_mfw09_org_only(self):
        with mock.patch.object(self.plugin, 'BROWSER_HOSTS', self.default_hosts):
            self.assertEqual(self.plugin.BROWSER_HOSTS, ('mfw09.org',))
            self.assertTrue(self.plugin._needs_a_browser('https://mfw09.org/e/abc'))
            self.assertFalse(self.plugin._needs_a_browser('https://kaembed.net/e/abc'))

    def test_an_error_that_is_not_an_answer_of_the_site_is_named_by_its_kind(self):
        self.serve(self.KAEMBED)
        self.streams = {self.KAEMBED['link']: self.requests.ConnectionError('boom')}
        with self.assertRaises(ValueError) as caught:
            self.resolve()
        self.assertIn('kaembed.example: ConnectionError', str(caught.exception))

    def test_a_server_without_a_link_is_skipped_and_no_servers_is_said_so(self):
        self.serve({'name': 'broken'}, self.KAEMBED)
        self.streams = {self.KAEMBED['link']: 'https://cdn.example/a.m3u8'}
        self.assertEqual(self.resolve()['video']['url'], 'https://cdn.example/a.m3u8')
        self.serve()
        with self.assertRaisesRegex(ValueError, 'No vidmoly server found'):
            self.resolve()


@unittest.skipUnless(HAVE_PLUGIN_DEPENDENCIES, 'the site plugins need requests and beautifulsoup4 (CI installs them)')
class TestWhetherTheVideoOfAStreamCanBeHad(unittest.TestCase):
    MASTER = b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nlow/index.m3u8\n'
    MEDIA = b'#EXTM3U\n#EXTINF:20,\ns1.ts\n'

    def setUp(self):
        plugin_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'addons', 'providers')
        if plugin_path not in sys.path:
            sys.path.insert(0, plugin_path)
        import fsonline_one
        self.plugin = fsonline_one

    def why(self, files):
        self.asked = []

        def start(url, headers, size):
            self.asked.append(url)
            body = files.get(url.removeprefix('https://cdn.example/'))
            if body is None:
                raise OSError('gone')
            return body[:size]
        with mock.patch.object(self.plugin, '_start_of', side_effect=start):
            return self.plugin._why_the_video_fails('https://cdn.example/m.m3u8', {})

    def test_the_first_piece_is_looked_at_through_a_master_playlist_too(self):
        self.assertIsNone(self.why({'m.m3u8': self.MASTER, 'low/index.m3u8': self.MEDIA, 'low/s1.ts': b'G' * 9}))
        self.assertEqual(self.asked[-1], 'https://cdn.example/low/s1.ts')
        self.assertIsNone(self.why({'m.m3u8': self.MEDIA, 's1.ts': b'G'}))

    def test_a_piece_that_is_gone_empty_or_a_web_page_is_said(self):
        self.assertEqual(self.why({'m.m3u8': self.MEDIA}), 'its video: OSError')
        for body in (b'', b'  <html>no</html>'):
            self.assertEqual(self.why({'m.m3u8': self.MEDIA, 's1.ts': body}), 'its video is empty or a web page')

    def test_a_playlist_that_is_none_is_said(self):
        for body in (b'<html></html>', b'#EXTM3U\n'):
            self.assertEqual(self.why({'m.m3u8': body}), 'its playlist has no video')

    def test_only_the_start_of_an_answer_is_read_and_a_refusal_raises(self):
        answer = mock.MagicMock()
        answer.__enter__.return_value = answer
        answer.iter_content.return_value = iter([b'a' * 4096, b'b' * 4096])
        with mock.patch.object(self.plugin._session, 'get', return_value=answer) as get:
            self.assertEqual(self.plugin._start_of('https://cdn.example/s', {'Referer': 'r'}, 512), b'a' * 512)
        self.assertEqual((get.call_args.kwargs['headers'], get.call_args.kwargs['stream']), ({'Referer': 'r'}, True))
        answer.raise_for_status.assert_called_once_with()


@unittest.skipUnless(HAVE_PLUGIN_DEPENDENCIES, 'the site plugins need requests and beautifulsoup4 (CI installs them)')
class TestFsonlineSubtitles(unittest.TestCase):
    """_fetch_subtitles(): Romanian if the site has it, else English; never both."""

    RO = {'file': 'https://subs.example/ro.vtt', 'label': 'Romanian'}
    EN = {'file': 'https://subs.example/en.vtt', 'label': 'English'}
    FR = {'file': 'https://subs.example/fr.vtt', 'label': 'French'}

    def setUp(self):
        plugin_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'addons', 'providers')
        if plugin_path not in sys.path:
            sys.path.insert(0, plugin_path)
        import fsonline_one
        self.plugin = fsonline_one

    def fetch(self, offered):
        answer = mock.Mock()
        answer.json.return_value = offered
        with mock.patch.object(self.plugin._session, 'get', return_value=answer) as get:
            got = self.plugin._fetch_subtitles('https://subs.example/k.json')
        get.assert_called_once()
        return got

    def test_when_romanian_is_on_offer_only_romanian_is_taken(self):
        self.assertEqual(self.fetch([self.EN, self.RO]), [{'url': 'https://subs.example/ro.vtt', 'lang': 'ro', 'ext': '.vtt'}])

    def test_the_order_the_site_lists_them_in_does_not_matter(self):
        self.assertEqual(self.fetch([self.RO, self.EN]), [{'url': 'https://subs.example/ro.vtt', 'lang': 'ro', 'ext': '.vtt'}])

    def test_without_romanian_english_is_taken(self):
        self.assertEqual(self.fetch([self.FR, self.EN]), [{'url': 'https://subs.example/en.vtt', 'lang': 'en', 'ext': '.vtt'}])

    def test_a_romanian_entry_without_a_file_does_not_count_as_on_offer(self):
        self.assertEqual(self.fetch([{'label': 'Romanian'}, {'file': '', 'label': 'Romanian'}, self.EN]),
                         [{'url': 'https://subs.example/en.vtt', 'lang': 'en', 'ext': '.vtt'}])

    def test_neither_language_gives_no_subtitles_and_so_does_a_list_that_is_not_one(self):
        self.assertEqual(self.fetch([self.FR]), [])
        self.assertEqual(self.fetch([]), [])
        self.assertEqual(self.fetch({'error': 'no subtitles'}), [])


@unittest.skipUnless(HAVE_PLUGIN_DEPENDENCIES, 'the site plugins need requests and beautifulsoup4 (CI installs them)')
class TestFindingATitleByItsIds(unittest.TestCase):
    """`find` with the IMDb id and the TMDb id: the site's pages declare both (window.DFO_COMMUNITY_V5)."""

    def setUp(self):
        plugin_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'addons', 'providers')
        if plugin_path not in sys.path:
            sys.path.insert(0, plugin_path)
        import fsonline_one
        self.plugin = fsonline_one

    def find(self, pages, ids, **wanted):
        """`find` for a site whose sitemap lists `pages` (urls) and whose pages declare `ids` ({url: ids or None})."""
        def sitemap(kind, page):
            return pages if page == 1 else []
        with mock.patch.object(self.plugin, '_sitemap_page', side_effect=sitemap), \
                mock.patch.object(self.plugin, '_page_ids', side_effect=lambda url: ids.get(url)):
            return self.plugin.find('The Show', **wanted)

    SHOW_A = 'https://fsonline.example/serial/the-show-2019-online-subtitrat/'
    SHOW_B = 'https://fsonline.example/serial/the-show-2022-online-subtitrat/'

    def test_the_tmdb_id_alone_picks_the_page_that_declares_it(self):
        ids = {self.SHOW_A: {'imdb_id': 'tt1', 'tmdb_id': '10'}, self.SHOW_B: {'imdb_id': 'tt2', 'tmdb_id': '20'}}
        self.assertEqual(self.find([self.SHOW_A, self.SHOW_B], ids, kind='series', tmdb_id=20), self.SHOW_B)
        self.assertEqual(self.find([self.SHOW_A, self.SHOW_B], ids, kind='series', tmdb_id='10'), self.SHOW_A)

    def test_the_imdb_id_still_does_it_without_the_tmdb_id(self):
        ids = {self.SHOW_A: {'imdb_id': 'tt1', 'tmdb_id': '10'}, self.SHOW_B: {'imdb_id': 'tt2', 'tmdb_id': '20'}}
        self.assertEqual(self.find([self.SHOW_A, self.SHOW_B], ids, kind='series', imdb_id='tt2'), self.SHOW_B)

    def test_either_id_will_do_when_both_are_given(self):
        ids = {self.SHOW_A: {'tmdb_id': '10'}, self.SHOW_B: {'imdb_id': 'tt2'}}
        self.assertEqual(self.find([self.SHOW_A, self.SHOW_B], ids, kind='series', imdb_id='tt2', tmdb_id=10), self.SHOW_A)

    def test_a_page_that_declares_another_title_is_not_the_one(self):
        ids = {self.SHOW_A: {'imdb_id': 'tt1', 'tmdb_id': '10'}}
        self.assertIsNone(self.find([self.SHOW_A], ids, kind='series', tmdb_id=99))
        # a page that declares only another TMDb id is not one that says nothing
        self.assertIsNone(self.find([self.SHOW_A], {self.SHOW_A: {'tmdb_id': '10'}}, kind='series', tmdb_id=99))

    def test_a_page_that_declares_nothing_is_taken_only_when_there_is_nothing_better(self):
        ids = {self.SHOW_A: {}, self.SHOW_B: {'tmdb_id': '20'}}
        self.assertEqual(self.find([self.SHOW_A, self.SHOW_B], ids, kind='series', tmdb_id=20), self.SHOW_B)
        self.assertEqual(self.find([self.SHOW_A], {self.SHOW_A: {}}, kind='series', tmdb_id=20), self.SHOW_A)

    def test_with_no_id_at_all_the_first_page_of_the_name_is_it(self):
        self.assertEqual(self.find([self.SHOW_A, self.SHOW_B], {}, kind='series'), self.SHOW_A)

    def test_the_guessed_address_is_checked_against_the_tmdb_id_too(self):
        with mock.patch.object(self.plugin, '_page_ids', return_value={'imdb_id': 'tt1', 'tmdb_id': '10'}), \
                mock.patch.object(self.plugin, '_sitemap_page', return_value=[]):
            self.assertEqual(self.plugin.find('The Show', year='2019', kind='series', tmdb_id=10),
                             f'{self.plugin.BASE_URL}/serial/the-show-2019-online-subtitrat/')
            self.assertIsNone(self.plugin.find('The Show', year='2019', kind='series', tmdb_id=11))


@unittest.skipUnless(HAVE_PLUGIN_DEPENDENCIES, 'the site plugins need requests and beautifulsoup4 (CI installs them)')
class TestWhenTheSitemapCannotBeRead(unittest.TestCase):
    """`find` raises where it found nothing and the site could not be read, so that the app can log why."""

    def setUp(self):
        plugin_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'addons', 'providers')
        if plugin_path not in sys.path:
            sys.path.insert(0, plugin_path)
        import fsonline_one
        self.plugin = fsonline_one

    FILM = 'https://fsonline.example/film/the-film-2022-online-subtitrat/'

    def find(self, sitemap, **wanted):
        with mock.patch.object(self.plugin, '_sitemap_page', side_effect=sitemap), \
                mock.patch.object(self.plugin, '_page_ids', return_value=None):  # the guessed address: not there
            return self.plugin.find('The Film', year='2022', **wanted)

    def test_a_site_that_cannot_be_read_raises_and_the_app_logs_it_with_the_name_of_the_plugin(self):
        from facade import rt
        rt._find_failing.clear()
        self.addCleanup(rt._find_failing.clear)
        with self.assertRaises(OSError):
            self.find(lambda kind, page: None)
        finder = types.SimpleNamespace(name='fsonline_one', module=self.plugin)
        with mock.patch.object(self.plugin, '_sitemap_page', return_value=None), \
                mock.patch.object(self.plugin, '_page_ids', return_value=None), mock.patch.object(rt, '_log') as log:
            self.assertIsNone(rt.find_page([finder], {'title': 'The Film', 'type': 'movie', 'year': 2022}))
        self.assertIn('fsonline_one', str(log.call_args_list))
        self.assertIn('cannot be read', str(log.call_args_list))

    def test_a_title_found_on_the_pages_that_could_be_read_is_returned_all_the_same(self):
        pages = {1: [self.FILM], 2: None}
        self.assertEqual(self.find(lambda kind, page: pages.get(page, [])), self.FILM)

    def test_a_site_that_is_read_and_has_no_such_title_gives_none_and_raises_nothing(self):
        pages = {1: ['https://fsonline.example/film/another-2021-online-subtitrat/']}
        self.assertIsNone(self.find(lambda kind, page: pages.get(page, [])))

    def test_a_guessed_address_that_is_not_there_is_not_a_failure(self):
        self.assertIsNone(self.find(lambda kind, page: []))  # the sitemap is read and empty; the guess gave nothing


if __name__ == '__main__':
    unittest.main()