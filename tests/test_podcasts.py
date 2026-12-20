import os
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from facade import rt


def episode(episode_id, date='', title=None, url=None, ext='.mp3'):
    return {'id': episode_id, 'title': title or f'Episode {episode_id}', 'date': date,
            'url': url or f'http://h/{episode_id}.mp3', 'ext': ext}


class FeedSite:
    """A local web server with one feed that answers a conditional request the way a real server does: the ETag and the
    Last-Modified it gave come back as If-None-Match and If-Modified-Since, and then it says 304 with no body."""

    def __init__(self, body=b'', etag='"v1"', modified='Mon, 01 Jun 2026 10:00:00 GMT', status=200):
        self.body, self.etag, self.modified, self.status = body, etag, modified, status
        self.requests = []
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                site.requests.append(dict(self.headers))
                if site.status != 200:
                    self.send_error(site.status)
                    return
                if (site.etag and self.headers.get('If-None-Match') == site.etag) or \
                        (site.modified and self.headers.get('If-Modified-Since') == site.modified):
                    self.send_response(304)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'application/rss+xml')
                if site.etag:
                    self.send_header('ETag', site.etag)
                if site.modified:
                    self.send_header('Last-Modified', site.modified)
                self.send_header('Content-Length', str(len(site.body)))
                self.end_headers()
                self.wfile.write(site.body)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_port}/feed.xml'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def rss(*items, title='A Podcast'):
    body = ''.join(f'<item><title>{t}</title><guid>{g}</guid><pubDate>{d}</pubDate>'
                   f'<enclosure url="http://h/{g}.mp3" type="audio/mpeg" length="1"/></item>' for g, t, d in items)
    return (f'<?xml version="1.0"?><rss version="2.0"><channel><title>{title}</title>{body}</channel></rss>').encode()


class TestSourceKinds(unittest.TestCase):
    def test_a_web_address_is_a_feed_and_a_youtube_one_is_read_by_yt_dlp(self):
        self.assertEqual(rt.source_kind('https://example.com/feed.xml'), 'feed')
        self.assertEqual(rt.source_kind('http://example.com/feed.xml'), 'feed')
        self.assertEqual(rt.source_kind('https://www.youtube.com/@SomeChannel'), 'ytdlp')
        self.assertEqual(rt.source_kind('https://youtu.be/abc'), 'ytdlp')

    def test_a_yt_dlp_line_is_read_by_yt_dlp_whatever_it_points_at(self):
        self.assertEqual(rt.source_kind('yt-dlp:https://vimeo.com/channels/x'), 'ytdlp')
        self.assertEqual(rt.source_kind('YT-DLP:https://vimeo.com/channels/x'), 'ytdlp')
        self.assertEqual(rt.source_target('yt-dlp:https://vimeo.com/channels/x'), 'https://vimeo.com/channels/x')
        self.assertEqual(rt.source_target('https://example.com/feed.xml'), 'https://example.com/feed.xml')

    def test_anything_else_is_nothing_a_podcast_can_be_read_from(self):
        for source in ('ftp://example.com/feed.xml', 'mysite:show-1', 'archive:something', '/home/me/feed.xml'):
            self.assertIsNone(rt.source_kind(source), source)
            with self.assertRaises(ValueError):
                rt.read_podcast(source)


class TestCleaningAndOrder(unittest.TestCase):
    def test_an_episode_without_an_id_or_an_address_is_dropped_and_an_id_counts_once(self):
        clean = rt.clean_episodes([episode('a'), {'title': 'no id', 'url': 'http://h/x.mp3'}, {'id': 'b', 'title': 'no url'},
                                   episode('a', title='again'), 'not a dict', episode(7)])
        self.assertEqual([e['id'] for e in clean], ['a', '7'])
        self.assertEqual(clean[0]['title'], 'Episode a')  # the first of an id

    def test_a_date_is_kept_as_day_or_dropped_and_a_missing_title_is_the_id(self):
        clean = rt.clean_episodes([episode('a', date='2026-03-04T10:00:00'), episode('b', date='yesterday'),
                                   {'id': 'c', 'url': 'http://h/c.mp3'}])
        self.assertEqual([(e['date'], e['title']) for e in clean], [('2026-03-04', 'Episode a'), ('', 'Episode b'), ('', 'c')])

    def test_the_extension_is_what_the_reader_said_or_nothing(self):
        clean = rt.clean_episodes([episode('a', ext='.m4a'), episode('b', ext='mp3'), {'id': 'c', 'url': 'http://h/c'}])
        self.assertEqual([e['ext'] for e in clean], ['.m4a', '', ''])

    def test_newest_first_by_date_and_the_same_day_keeps_the_given_order(self):
        episodes = [episode('a', '2026-01-01'), episode('b', '2026-01-03'), episode('c', '2026-01-03'), episode('d', '2026-01-02')]
        self.assertEqual([e['id'] for e in rt.newest_first(episodes)], ['b', 'c', 'd', 'a'])

    def test_episodes_without_a_date_come_after_those_with_one_in_the_order_given(self):
        episodes = [episode('a'), episode('b', '2026-01-01'), episode('c')]
        self.assertEqual([e['id'] for e in rt.newest_first(episodes)], ['b', 'a', 'c'])


class TestReadingAFeed(unittest.TestCase):
    def serve(self, **kwargs):
        site = FeedSite(**kwargs)
        self.addCleanup(site.close)
        return site

    def test_the_title_and_the_episodes_come_newest_first_with_what_to_ask_next_time(self):
        site = self.serve(body=rss(('old', 'Old one', 'Mon, 01 Sep 2025 10:00:00 +0000'),
                                   ('new', 'New one', 'Wed, 01 Oct 2025 10:00:00 +0000')))
        read = rt.read_feed(site.url)
        self.assertEqual(read['title'], 'A Podcast')
        self.assertEqual([(e['title'], e['date'], e['url'], e['ext']) for e in read['episodes']],
                         [('New one', '2025-10-01', 'http://h/new.mp3', '.mp3'), ('Old one', '2025-09-01', 'http://h/old.mp3', '.mp3')])
        self.assertEqual((read['etag'], read['modified']), ('"v1"', 'Mon, 01 Jun 2026 10:00:00 GMT'))
        self.assertNotIn('If-None-Match', site.requests[0])  # nothing to ask yet

    def test_a_feed_that_has_not_changed_is_asked_with_its_etag_and_is_not_read_again(self):
        site = self.serve(body=rss(('a', 'A', 'Mon, 01 Sep 2025 10:00:00 +0000')))
        first = rt.read_feed(site.url)
        self.assertIsNone(rt.read_feed(site.url, first['etag'], first['modified']))
        self.assertEqual(site.requests[1]['If-None-Match'], '"v1"')
        self.assertEqual(site.requests[1]['If-Modified-Since'], 'Mon, 01 Jun 2026 10:00:00 GMT')

    def test_the_last_modified_alone_is_enough(self):
        site = self.serve(body=rss(('a', 'A', 'Mon, 01 Sep 2025 10:00:00 +0000')), etag=None)
        first = rt.read_feed(site.url)
        self.assertIsNone(first['etag'])
        self.assertIsNone(rt.read_feed(site.url, first['etag'], first['modified']))
        self.assertNotIn('If-None-Match', site.requests[1])

    def test_a_feed_that_changed_is_read_with_its_new_etag(self):
        site = self.serve(body=rss(('a', 'A', 'Mon, 01 Sep 2025 10:00:00 +0000')))
        first = rt.read_feed(site.url)
        site.body, site.etag, site.modified = (rss(('a', 'A', 'Mon, 01 Sep 2025 10:00:00 +0000'), ('b', 'B', 'Wed, 01 Oct 2025 10:00:00 +0000')),
                                               '"v2"', 'Tue, 02 Jun 2026 10:00:00 GMT')
        second = rt.read_feed(site.url, first['etag'], first['modified'])
        self.assertEqual([e['id'] for e in second['episodes']], [f'{site.url.rsplit("/", 1)[0]}/b', f'{site.url.rsplit("/", 1)[0]}/a'])
        self.assertEqual(second['etag'], '"v2"')

    def test_a_server_that_refuses_is_an_error_that_says_what_it_answered(self):
        for status in (404, 500):
            site = self.serve(status=status)
            with self.assertRaises(ValueError) as caught:
                rt.read_feed(site.url)
            self.assertIn(str(status), str(caught.exception))

    def test_a_page_that_is_not_a_feed_is_an_error_whether_or_not_it_is_well_formed(self):
        for body in (b'<html><body>not a feed</body></html>', b'<html><body>not a feed'):
            site = self.serve(body=body, etag=None, modified=None)
            with self.assertRaises(ValueError, msg=body):
                rt.read_feed(site.url)

    def test_a_feed_with_no_episodes_is_no_error(self):
        site = self.serve(body=rss())
        self.assertEqual(rt.read_feed(site.url)['episodes'], [])

    def test_entries_without_audio_or_video_are_not_episodes(self):
        body = (b'<?xml version="1.0"?><rss version="2.0"><channel><title>T</title><item><title>Text</title><guid>t</guid></item>'
                b'<item><title>Pic</title><guid>p</guid><enclosure url="http://h/p.jpg" type="image/jpeg" length="1"/></item>'
                b'</channel></rss>')
        self.assertEqual(rt.read_feed(self.serve(body=body).url)['episodes'], [])

    def test_read_podcast_reads_a_feed_with_what_was_asked_before(self):
        site = self.serve(body=rss(('a', 'A', 'Mon, 01 Sep 2025 10:00:00 +0000')))
        first = rt.read_podcast(site.url)
        self.assertIsNone(rt.read_podcast(site.url, (), first['etag'], first['modified']))


class TestReadingWithYtDlp(unittest.TestCase):
    def test_a_listing_is_turned_around_and_the_prefix_is_not_given_to_yt_dlp(self):
        listing = ('Some Channel', [{'id': 'a', 'title': 'A', 'date': '2026-01-01', 'url': 'https://www.youtube.com/watch?v=a'},
                                    {'id': 'b', 'title': 'B', 'date': '2026-01-02', 'url': 'https://www.youtube.com/watch?v=b'}])
        with mock.patch.object(rt, 'list_ytdlp', return_value=listing) as lister:
            read = rt.read_podcast('yt-dlp:https://vimeo.com/channels/x', ['-S', 'res:720'])
        lister.assert_called_once_with('https://vimeo.com/channels/x', ['-S', 'res:720'])
        self.assertEqual((read['title'], [e['id'] for e in read['episodes']]), ('Some Channel', ['b', 'a']))
        self.assertEqual((read['etag'], read['modified']), (None, None))

    def test_episodes_without_dates_keep_the_newest_first_order_the_turning_gives(self):
        listing = ('Playlist', [{'id': 'first', 'title': '1', 'date': '', 'url': 'https://www.youtube.com/watch?v=1'},
                                {'id': 'last', 'title': '2', 'date': '', 'url': 'https://www.youtube.com/watch?v=2'}])
        with mock.patch.object(rt, 'list_ytdlp', return_value=listing):
            read = rt.read_podcast('https://www.youtube.com/playlist?list=PL1')
        self.assertEqual([e['id'] for e in read['episodes']], ['last', 'first'])

    def test_yt_dlp_failing_is_the_readers_error(self):
        with mock.patch.object(rt, 'list_ytdlp', side_effect=ValueError('yt-dlp is not installed')):
            with self.assertRaises(ValueError):
                rt.read_podcast('https://www.youtube.com/@x')


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.db = rt.Db(':memory:', rt.MIGRATIONS + rt.PODCAST_MIGRATIONS)
        self.addCleanup(self.db.close)
        self.store = rt.PodcastStore(self.db)

    def ids(self, episodes):
        return [e['id'] for e in episodes]


class TestFirstRead(StoreCase):
    URL = 'https://example.com/pod.xml'

    def test_only_the_latest_episode_waits_and_nothing_is_new(self):
        new = self.store.merge(self.URL, 'Pod', [episode('c', '2026-03-01'), episode('b', '2026-02-01'), episode('a', '2026-01-01')])
        self.assertEqual(new, [])
        self.assertEqual(self.ids(self.store.next_unwatched(self.URL, 10)), ['c'])
        self.assertEqual(self.store.counts(self.URL), (1, 0, 3))
        self.assertEqual(self.ids(self.store.episodes(self.URL)), ['c', 'b', 'a'])

    def test_the_episodes_that_count_as_watched_are_not_the_last_watched(self):
        self.store.merge(self.URL, 'Pod', [episode('b', '2026-02-01'), episode('a', '2026-01-01')])
        self.assertIsNone(self.store.last_watched(self.URL))

    def test_a_podcast_with_no_episodes_yet_has_its_baseline_too(self):
        self.assertEqual(self.store.merge(self.URL, 'Pod', []), [])
        self.assertEqual(self.store.counts(self.URL), (0, 0, 0))
        new = self.store.merge(self.URL, 'Pod', [episode('a', '2026-01-01')])
        self.assertEqual(self.ids(new), ['a'])  # the first episode of a podcast that started empty is news
        self.assertEqual(self.store.counts(self.URL), (1, 1, 1))

    def test_what_the_feed_is_called_and_what_to_ask_next_time_are_kept(self):
        self.store.merge(self.URL, 'Pod', [], etag='"x"', modified='Mon, 01 Jun 2026 10:00:00 GMT')
        self.assertEqual(self.store.info(self.URL), {'title': 'Pod', 'etag': '"x"', 'modified': 'Mon, 01 Jun 2026 10:00:00 GMT'})
        self.assertIsNone(self.store.info('https://other.example/'))
        self.assertEqual(self.store.urls(), [self.URL])


class TestLaterReads(StoreCase):
    URL = 'https://example.com/pod.xml'

    def setUp(self):
        super().setUp()
        self.first = [episode('b', '2026-02-01'), episode('a', '2026-01-01')]
        self.store.merge(self.URL, 'Pod', self.first)

    def test_an_episode_that_was_not_there_is_new_and_the_new_ones_come_newest_first(self):
        new = self.store.merge(self.URL, 'Pod', [episode('d', '2026-04-01'), episode('c', '2026-03-01')] + self.first)
        self.assertEqual(self.ids(new), ['d', 'c'])
        self.assertEqual(self.ids(self.store.next_unwatched(self.URL, 10)), ['d', 'c', 'b'])
        self.assertEqual(self.store.counts(self.URL), (3, 2, 4))

    def test_reading_the_same_thing_again_finds_nothing_new(self):
        self.assertEqual(self.store.merge(self.URL, 'Pod', self.first), [])
        self.assertEqual(self.store.counts(self.URL), (1, 0, 2))

    def test_what_changed_in_an_episode_is_updated_and_it_is_not_new(self):
        changed = [dict(self.first[0], title='Renamed', url='http://h/b2.mp3', ext='.m4a'), self.first[1]]
        self.assertEqual(self.store.merge(self.URL, 'Pod Renamed', changed), [])
        stored = self.store.episode(self.URL, 'b')
        self.assertEqual((stored['title'], stored['url'], stored['ext']), ('Renamed', 'http://h/b2.mp3', '.m4a'))
        self.assertEqual(self.store.info(self.URL)['title'], 'Pod Renamed')

    def test_an_episode_that_left_the_feed_is_out_of_sight_and_is_not_new_when_it_comes_back(self):
        self.store.merge(self.URL, 'Pod', [self.first[1]])  # b is gone from the feed
        self.assertEqual(self.ids(self.store.episodes(self.URL)), ['a'])
        self.assertEqual(self.store.counts(self.URL), (0, 0, 1))
        self.assertEqual(self.store.merge(self.URL, 'Pod', self.first), [])  # and back
        self.assertEqual(self.ids(self.store.next_unwatched(self.URL, 1)), ['b'])

    def test_an_episode_with_the_same_date_as_another_keeps_the_feeds_order(self):
        self.store.merge(self.URL, 'Pod', [episode('x', '2026-05-01'), episode('y', '2026-05-01')] + self.first)
        self.assertEqual(self.ids(self.store.episodes(self.URL))[:2], ['x', 'y'])

    def test_a_podcast_is_kept_apart_from_another_with_the_same_episode_ids(self):
        other = 'https://other.example/feed.xml'
        self.store.merge(other, 'Other', [episode('b', '2026-02-01')])
        self.store.mark_watched(other, 'b', 100.0)
        self.assertEqual(self.ids(self.store.next_unwatched(self.URL, 5)), ['b'])
        self.assertEqual(self.ids(self.store.next_unwatched(other, 5)), [])


class TestWatching(StoreCase):
    URL = 'https://example.com/pod.xml'

    def setUp(self):
        super().setUp()
        self.store.merge(self.URL, 'Pod', [episode('a', '2026-01-01')])
        self.store.merge(self.URL, 'Pod', [episode('c', '2026-03-01'), episode('b', '2026-02-01'), episode('a', '2026-01-01')])

    def test_watching_an_episode_takes_it_off_the_list_and_the_new_count(self):
        self.assertEqual(self.store.counts(self.URL), (3, 2, 3))  # the one that waited at the baseline, and two new ones
        self.store.mark_watched(self.URL, 'c', 500.0)
        self.assertEqual(self.ids(self.store.next_unwatched(self.URL, 5)), ['b', 'a'])
        self.assertEqual(self.store.counts(self.URL), (2, 1, 3))
        self.assertEqual(self.store.last_watched(self.URL)['id'], 'c')

    def test_the_last_watched_is_the_one_watched_last_not_the_newest(self):
        self.store.mark_watched(self.URL, 'b', 500.0)
        self.store.mark_watched(self.URL, 'c', 400.0)
        self.assertEqual(self.store.last_watched(self.URL)['id'], 'b')

    def test_putting_it_back_makes_it_the_next_again_and_says_whether_it_was_watched(self):
        self.store.mark_watched(self.URL, 'c', 500.0)
        self.assertTrue(self.store.mark_unwatched(self.URL, 'c'))
        self.assertEqual(self.ids(self.store.next_unwatched(self.URL, 1)), ['c'])
        self.assertFalse(self.store.mark_unwatched(self.URL, 'c'))  # it was not watched any more
        self.assertFalse(self.store.mark_unwatched(self.URL, 'nope'))
        self.assertIsNone(self.store.last_watched(self.URL))

    def test_where_playback_stopped_is_kept_until_it_is_watched_through(self):
        self.store.set_resume(self.URL, 'c', 61.5)
        self.assertEqual(self.store.episode(self.URL, 'c')['resume'], 61.5)
        self.store.set_resume(self.URL, 'c', None)
        self.assertIsNone(self.store.episode(self.URL, 'c')['resume'])
        self.store.set_resume(self.URL, 'c', 10.0)
        self.store.mark_watched(self.URL, 'c', 1.0)
        self.assertIsNone(self.store.episode(self.URL, 'c')['resume'])

    def test_an_episode_that_is_not_there_is_none(self):
        self.assertIsNone(self.store.episode(self.URL, 'nope'))
        self.assertIsNone(self.store.episode('https://other.example/', 'c'))

    def test_the_number_in_a_title_is_given_for_the_file_names(self):
        self.store.merge(self.URL, 'Pod', [episode('z', '2026-04-01', title='Pod S02E05 Hello')])
        stored = self.store.episode(self.URL, 'z')
        self.assertEqual((stored['season'], stored['episode']), (2, 5))
        self.assertEqual((self.store.episode(self.URL, 'c')['season'], self.store.episode(self.URL, 'c')['episode']), (None, None))


class TestEpisodesNotPublicYet(StoreCase):
    """A YouTube podcast whose author adds an episode hidden first: it has no title in the listing and mpv cannot play it."""
    URL = 'https://www.youtube.com/playlist?list=PL1'

    def read(self, *entries):
        def entry(ident, day, title):
            data = {'_type': 'url', 'ie_key': 'Youtube', 'id': ident, 'url': f'https://www.youtube.com/watch?v={ident}',
                    'upload_date': f'202601{day:02d}'}
            return dict(data, title=title) if title else data
        listing = {'_type': 'playlist', 'title': 'Show', 'entries': [entry(*e) for e in entries]}
        with mock.patch('flux_tray.ytdlp._dump', return_value=listing):
            read = rt.read_podcast(self.URL)
        return self.store.merge(self.URL, read['title'], read['episodes'])

    def test_it_is_not_stored_and_is_new_when_it_has_its_title(self):
        self.read(('a', 1, 'Older'), ('b', 2, None))
        self.assertEqual(self.store.counts(self.URL), (1, 0, 1))
        self.assertEqual([e['id'] for e in self.store.next_unwatched(self.URL, 5)], ['a'])
        new = self.read(('a', 1, 'Older'), ('b', 2, 'Newer'))
        self.assertEqual([e['id'] for e in new], ['b'])
        self.assertEqual(self.store.counts(self.URL), (2, 1, 2))
        self.assertEqual(self.store.next_unwatched(self.URL, 1)[0]['title'], 'Newer')

    def test_a_podcast_with_nothing_public_yet_lists_no_episode_and_the_first_public_one_is_new(self):
        self.read(('a', 1, None))
        self.assertEqual(self.store.counts(self.URL), (0, 0, 0))
        self.assertEqual([e['id'] for e in self.read(('a', 1, 'First'))], ['a'])

    def test_one_stored_with_its_id_as_the_title_before_goes_out_of_sight_and_comes_back_with_its_title(self):
        self.store.merge(self.URL, 'Show', [episode('a', '2026-01-01', title='Older')])
        self.store.merge(self.URL, 'Show', [episode('b', '2026-01-02', title='b'), episode('a', '2026-01-01', title='Older')])
        self.assertEqual([e['id'] for e in self.store.next_unwatched(self.URL, 5)], ['b', 'a'])
        self.assertEqual(self.read(('a', 1, 'Older'), ('b', 2, None)), [])
        self.assertEqual([e['id'] for e in self.store.next_unwatched(self.URL, 5)], ['a'])
        self.assertEqual(self.read(('a', 1, 'Older'), ('b', 2, 'Newer')), [])  # it was announced when it was first seen
        self.assertEqual([e['title'] for e in self.store.next_unwatched(self.URL, 5)], ['Newer', 'Older'])


class TestSkipping(StoreCase):
    URL = 'https://example.com/pod.xml'

    def setUp(self):
        super().setUp()
        self.store.merge(self.URL, 'Pod', [episode('a', '2026-01-01')])
        self.store.merge(self.URL, 'Pod', [episode('c', '2026-03-01'), episode('b', '2026-02-01'), episode('a', '2026-01-01')])

    def test_a_skipped_episode_is_off_the_list_and_the_new_count_and_is_not_the_one_watched_last(self):
        self.store.set_resume(self.URL, 'c', 61.5)
        self.assertTrue(self.store.mark_skipped(self.URL, 'c', 500.0))
        self.assertEqual(self.ids(self.store.next_unwatched(self.URL, 5)), ['b', 'a'])
        self.assertEqual(self.store.counts(self.URL), (2, 1, 3))
        self.assertIsNone(self.store.episode(self.URL, 'c')['resume'])
        self.assertIsNone(self.store.last_watched(self.URL))
        self.assertEqual(self.store.last_skipped(self.URL)['id'], 'c')

    def test_the_last_skipped_is_the_one_skipped_last_not_the_newest(self):
        self.store.mark_skipped(self.URL, 'b', 500.0)
        self.store.mark_skipped(self.URL, 'c', 400.0)
        self.assertEqual(self.store.last_skipped(self.URL)['id'], 'b')

    def test_an_episode_that_was_watched_or_skipped_already_is_left_as_it_was(self):
        self.store.mark_watched(self.URL, 'c', 500.0)
        self.assertFalse(self.store.mark_skipped(self.URL, 'c', 900.0))
        self.assertEqual(self.store.episode(self.URL, 'c')['played'], 500.0)
        self.assertTrue(self.store.mark_skipped(self.URL, 'b', 600.0))
        self.assertFalse(self.store.mark_skipped(self.URL, 'b', 900.0))
        self.assertEqual(self.store.episode(self.URL, 'b')['played'], -600.0)
        self.assertFalse(self.store.mark_skipped(self.URL, 'nope', 900.0))

    def test_putting_a_skipped_episode_back_makes_it_the_next_again(self):
        self.store.mark_skipped(self.URL, 'c', 500.0)
        self.assertTrue(self.store.mark_unwatched(self.URL, 'c'))
        self.assertEqual(self.ids(self.store.next_unwatched(self.URL, 1)), ['c'])
        self.assertIsNone(self.store.last_skipped(self.URL))

    def test_an_episode_that_counted_as_watched_at_the_baseline_was_not_skipped(self):
        other = 'https://example.com/other.xml'
        self.store.merge(other, 'Other', [episode('y', '2026-01-01'), episode('x', '2026-02-01')])
        self.assertEqual(self.ids(self.store.next_unwatched(other, 5)), ['x'])
        self.assertIsNone(self.store.last_skipped(other))

    def test_an_episode_the_source_no_longer_lists_is_not_offered_back(self):
        self.store.mark_skipped(self.URL, 'c', 500.0)
        self.store.merge(self.URL, 'Pod', [episode('b', '2026-02-01'), episode('a', '2026-01-01')])
        self.assertIsNone(self.store.last_skipped(self.URL))

    def test_the_file_of_a_skipped_episode_is_pruned_before_those_of_watched_ones(self):
        self.store.set_file(self.URL, 'c', '/files/c.mp3')
        self.store.set_file(self.URL, 'b', '/files/b.mp3')
        self.store.mark_watched(self.URL, 'b', 100.0)
        self.store.mark_skipped(self.URL, 'c', 900.0)
        self.assertEqual([i for i, _files in self.store.files_watched(self.URL)], ['c', 'b'])


class TestFilesOfEpisodes(StoreCase):
    URL = 'https://example.com/pod.xml'

    def setUp(self):
        super().setUp()
        self.store.merge(self.URL, 'Pod', [episode('a', '2026-01-01')])
        self.store.merge(self.URL, 'Pod', [episode('c', '2026-03-01'), episode('b', '2026-02-01'), episode('a', '2026-01-01')])

    def test_a_file_and_its_subtitles_are_kept_with_the_episode(self):
        self.store.set_file(self.URL, 'c', '/v/c.mp3', ['/v/c.en.srt'])
        stored = self.store.episode(self.URL, 'c')
        self.assertEqual((stored['video'], stored['subs']), ('/v/c.mp3', ['/v/c.en.srt']))
        self.assertIsNone(self.store.episode(self.URL, 'b')['video'])

    def test_the_files_other_episodes_use_are_taken(self):
        self.store.set_file(self.URL, 'c', '/v/c.mp3')
        self.store.set_file(self.URL, 'b', '/v/b.mp3')
        self.assertEqual(self.store.taken_paths(self.URL, 'c'), {'/v/b.mp3'})
        self.assertEqual(self.store.taken_paths(self.URL), {'/v/b.mp3', '/v/c.mp3'})

    def test_the_watched_ones_with_files_come_the_one_watched_first_first(self):
        for name, when in (('a', 100.0), ('b', 300.0), ('c', 200.0)):
            self.store.set_file(self.URL, name, f'/v/{name}.mp3')
            self.store.mark_watched(self.URL, name, when)
        self.assertEqual([i for i, _f in self.store.files_watched(self.URL)], ['a', 'c', 'b'])

    def test_an_unwatched_episode_is_not_among_the_watched_files(self):
        self.store.set_file(self.URL, 'c', '/v/c.mp3')
        self.assertEqual(self.store.files_watched(self.URL), [])
        self.assertEqual([i for i, _f in self.store.files_of(self.URL)], ['c'])

    def test_forgetting_the_files_of_some_episodes_leaves_the_others(self):
        for name in ('a', 'b', 'c'):
            self.store.set_file(self.URL, name, f'/v/{name}.mp3', ['/v/x.srt'])
        self.store.clear_files(self.URL, ['a', 'c'])
        self.assertEqual([i for i, _f in self.store.files_of(self.URL)], ['b'])
        self.assertEqual(self.store.episode(self.URL, 'a')['subs'], [])

    def test_forgetting_a_podcast_forgets_its_episodes_and_only_its_own(self):
        other = 'https://other.example/feed.xml'
        self.store.merge(other, 'Other', [episode('a', '2026-01-01')])
        self.store.forget(self.URL)
        self.assertEqual(self.store.urls(), [other])
        self.assertEqual(self.db.value('SELECT COUNT(*) FROM podcast_episodes WHERE podcast = ?', (self.URL,)), 0)
        self.assertEqual(self.db.value('SELECT COUNT(*) FROM podcast_episodes WHERE podcast = ?', (other,)), 1)
        self.assertIsNone(self.store.info(self.URL))


class TestTheFile(unittest.TestCase):
    def test_the_tables_are_made_once_and_what_was_kept_is_there_after_a_restart(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = os.path.join(folder, 'media.db')
        db = rt.open_db(path, rt.MIGRATIONS + rt.PODCAST_MIGRATIONS)
        self.assertEqual(db.value('PRAGMA user_version'), 2)
        rt.PodcastStore(db).merge('https://example.com/pod.xml', 'Pod', [episode('a', '2026-01-01')])
        db.close()
        again = rt.open_db(path, rt.MIGRATIONS + rt.PODCAST_MIGRATIONS)
        self.addCleanup(again.close)
        self.assertEqual(again.value('PRAGMA user_version'), 2)
        self.assertEqual([e['id'] for e in rt.PodcastStore(again).episodes('https://example.com/pod.xml')], ['a'])

    def test_a_file_made_before_the_podcasts_gets_their_tables_and_keeps_what_it_had(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = os.path.join(folder, 'media.db')
        old = rt.open_db(path, rt.MIGRATIONS)
        old.put('counter', 7)
        old.close()
        db = rt.open_db(path, rt.MIGRATIONS + rt.PODCAST_MIGRATIONS)
        self.addCleanup(db.close)
        self.assertEqual(db.get('counter'), 7)
        self.assertIn('podcast_episodes', [r[0] for r in db.all("SELECT name FROM sqlite_master WHERE type = 'table'")])

    def test_one_thread_can_read_while_another_merges(self):
        db = rt.Db(':memory:', rt.MIGRATIONS + rt.PODCAST_MIGRATIONS)
        self.addCleanup(db.close)
        store = rt.PodcastStore(db)
        url, errors = 'https://example.com/pod.xml', []

        def reader():
            try:
                for _ in range(200):
                    store.counts(url)
                    store.next_unwatched(url, 3)
            except Exception as error:  # the test is whether any
                errors.append(error)

        thread = threading.Thread(target=reader)
        thread.start()
        for n in range(30):
            store.merge(url, 'Pod', [episode(f'e{i}', f'2026-01-{i + 1:02d}') for i in range(n + 1)])
        thread.join()
        self.assertEqual(errors, [])


class TestDownloadedFile(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.base = os.path.join(self.dir, 'Pod', 'Pod - 2026-01-01 - Hello')
        os.makedirs(os.path.dirname(self.base))

    def touch(self, name):
        path = os.path.join(os.path.dirname(self.base), name)
        with open(path, 'wb') as f:
            f.write(b'x')
        return path

    def test_a_finished_file_of_that_name_is_found_whatever_its_extension(self):
        for extension in ('.mp3', '.m4a', '.mp4', '.MKV'):
            path = self.touch('Pod - 2026-01-01 - Hello' + extension)
            self.assertEqual(rt.downloaded_file(self.base), path)
            os.remove(path)

    def test_nothing_is_found_when_there_is_no_such_file_or_folder(self):
        self.assertIsNone(rt.downloaded_file(self.base))
        self.assertIsNone(rt.downloaded_file(os.path.join(self.dir, 'nowhere', 'x')))

    def test_a_partial_download_a_subtitle_and_another_episode_do_not_count(self):
        self.touch('Pod - 2026-01-01 - Hello.mp3.part')
        self.touch('Pod - 2026-01-01 - Hello.ytdl')
        self.touch('Pod - 2026-01-01 - Hello.en.srt')
        self.touch('Pod - 2026-01-01 - Hello (2).mp3')
        self.touch('Pod - 2026-01-01 - Hello world.mp3')
        self.touch('Pod - 2026-01-01 - Hello.en.mp3')
        self.assertIsNone(rt.downloaded_file(self.base))

    def test_a_folder_of_that_name_is_not_a_file(self):
        os.makedirs(self.base + '.mp3')
        self.assertIsNone(rt.downloaded_file(self.base))


class TestRowText(unittest.TestCase):
    def view(self, *episodes, **kwargs):
        defaults = dict(name='Pod', title='Pod', episode=episodes[0] if episodes else None, unwatched=len(episodes), news=0)
        defaults.update(kwargs)
        return rt.podcast_row_view(**defaults)

    def ep(self, title='Hello', date='2026-03-01', **extra):
        return dict({'id': 'a', 'title': title, 'date': date, 'season': None, 'episode': None}, **extra)

    def test_the_row_says_the_date_and_the_title_of_the_next_episode(self):
        name, text, stats, tooltip, color = self.view(self.ep('Pod: Hello there'))
        self.assertEqual((name, text, stats, color), ('Pod', '2026-03-01 Hello there', 'not downloaded', 'idle'))
        self.assertEqual(tooltip.split('\n'), ['2026-03-01 Hello there', 'Click to download', '1 unwatched'])

    def test_a_number_in_the_title_is_the_label(self):
        name, text, *_ = self.view(self.ep('Pod S02E05 Hello', season=2, episode=5))
        self.assertEqual(text, 'S02E05 Hello')

    def test_an_episode_on_disk_is_ready_and_one_that_is_playing_says_so(self):
        self.assertEqual(self.view(self.ep(), downloaded=True)[2:5:2], ('ready', 'ready'))
        view = self.view(self.ep(), downloaded=True, is_playing=True)
        self.assertEqual((view[2], view[4]), ('playing', 'playing'))

    def test_an_episode_played_from_its_address_is_ready_without_a_file(self):
        view = self.view(self.ep(), streaming=True)
        self.assertEqual((view[2], view[4]), ('ready', 'ready'))
        self.assertIn('Click to play from its address', view[3])
        self.assertNotIn('download', view[3].lower())
        self.assertEqual(self.view(self.ep(), streaming=True, is_playing=True)[2], 'playing')
        self.assertEqual(self.view(self.ep())[2], 'not downloaded')  # (it is the mode that makes the difference)

    def test_a_click_that_mpv_could_not_play_says_so_until_it_is_tried_again(self):
        view = self.view(self.ep(), streaming=True, play_error='mpv would not play it (is it installed?)')
        self.assertEqual((view[2], view[4]), ('failed', 'failed'))
        self.assertIn('Could not play it: mpv would not play it (is it installed?)', view[3])
        self.assertIn('click to try again', view[3])

    def test_a_download_in_progress_is_a_percent_and_a_queued_one_waits(self):
        busy = self.view(self.ep(), status={'state': 'downloading', 'percent': 42})
        self.assertEqual((busy[2], busy[4]), ('42%', 'busy'))
        self.assertIn('Downloading', busy[3])
        waiting = self.view(self.ep(), status={'state': 'queued'})
        self.assertEqual((waiting[2], waiting[4]), ('queued', 'busy'))

    def test_a_failed_download_says_why_and_that_it_will_be_retried(self):
        failed = self.view(self.ep(), status={'state': 'failed', 'error': 'HTTPError: 404'})
        self.assertEqual((failed[2], failed[4]), ('failed', 'failed'))
        self.assertIn('Download failed: HTTPError: 404 (retried at the next check; click to retry now)', failed[3])

    def test_the_new_ones_are_counted_after_the_state(self):
        self.assertEqual(self.view(self.ep(), news=2, downloaded=True)[2], 'ready - 2 new')
        self.assertEqual(self.view(episode=None, unwatched=0, news=1)[2], '1 new')

    def test_a_podcast_with_nothing_left_says_so_and_names_the_last_one_watched(self):
        name, text, stats, tooltip, color = self.view(episode=None, unwatched=0, last={'id': 'z', 'title': 'The last one'})
        self.assertEqual((text, stats, color, tooltip), ('all watched', '', 'idle', 'Last watched: The last one'))

    def test_a_last_watched_without_a_title_shows_its_id(self):
        self.assertEqual(self.view(episode=None, unwatched=0, last={'id': 'z', 'title': ''})[3], 'Last watched: z')

    def test_a_podcast_that_has_nothing_in_it_yet(self):
        self.assertEqual(self.view(episode=None, unwatched=0, listed=False)[1:3], ('no episodes yet', ''))

    def test_a_podcast_that_cannot_be_read_shows_why_and_offers_a_retry(self):
        name, text, stats, tooltip, color = self.view(episode=None, unwatched=0, listed=False, error='the server answered 404')
        self.assertEqual((text, stats, color), ('cannot be read', '', 'failed'))
        self.assertEqual(tooltip.split('\n'), ['the server answered 404', 'Click to try again'])

    def test_a_podcast_that_was_read_before_keeps_its_row_and_notes_the_failure(self):
        view = self.view(self.ep(), downloaded=True, error='OSError: offline')
        self.assertEqual((view[1], view[2], view[4]), ('2026-03-01 Hello', 'ready', 'ready'))
        self.assertIn('Last check failed: OSError: offline', view[3])

    def test_the_tooltip_is_markup_and_the_title_cannot_break_it(self):
        view = self.view(self.ep('Q&A <live>'))
        self.assertIn('Q&amp;A &lt;live&gt;', view[3])


if __name__ == '__main__':
    unittest.main()
