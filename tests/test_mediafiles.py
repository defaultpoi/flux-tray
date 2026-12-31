import json
import os
import re
import shutil
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import feedparser
from facade import rt


class FakeSite:
    """A local web server for the tests: routes map a path to (status, content
    type, body) and honour Range requests; every request is recorded."""

    def __init__(self):
        self.routes = {}
        self.requests = []
        self.header_log = []  # the headers of every request, in order
        self.truncate = {}  # path -> bytes to send before cutting the connection
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                path = urllib.parse.urlparse(self.path).path
                query = urllib.parse.urlparse(self.path).query
                site.requests.append((urllib.parse.unquote(path), query, self.headers.get('Range')))
                site.header_log.append(dict(self.headers))
                route = site.routes.get(urllib.parse.unquote(path))
                if route is None:
                    self.send_error(404)
                    return
                status, ctype, body = route
                body = body if isinstance(body, bytes) else json.dumps(body).encode()
                start = 0
                match = re.match(r'bytes=(\d+)-', self.headers.get('Range') or '')
                if status == 200 and match and not getattr(site, 'ignore_range', False):
                    start = int(match.group(1))
                    if start >= len(body):
                        self.send_response(416)
                        self.end_headers()
                        return
                    status = 206
                self.send_response(status)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(body) - start))
                if status == 206:
                    self.send_header('Content-Range', f'bytes {start}-{len(body) - 1}/{len(body)}')
                self.end_headers()
                cut = site.truncate.get(urllib.parse.unquote(path))
                self.wfile.write(body[start:start + cut] if cut is not None else body[start:])

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class SiteCase(unittest.TestCase):
    def setUp(self):
        self.site = FakeSite()
        self.addCleanup(self.site.close)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def route(self, path, body, status=200, ctype='application/json'):
        self.site.routes[path] = (status, ctype, body)


class TestTitlesAndNumbers(unittest.TestCase):
    def test_season_and_episode_come_from_the_title(self):
        self.assertEqual(rt.season_episode('Show S01E05 Pilot'), (1, 5))
        self.assertEqual(rt.season_episode('show s2 e10'), (2, 10))
        self.assertEqual(rt.season_episode('Show s02e10'), (2, 10))
        self.assertEqual(rt.season_episode('Show 3x07 Title'), (3, 7))
        self.assertEqual(rt.season_episode('1080x1920 wallpaper'), (None, None))  # no episode number that long
        self.assertEqual(rt.season_episode(''), (None, None))
        self.assertEqual(rt.season_episode(None), (None, None))

    def test_the_label_is_the_number_or_else_the_date(self):
        self.assertEqual(rt.episode_label({'season': 1, 'episode': 5, 'date': '2020-01-01'}), 'S01E05')
        self.assertEqual(rt.episode_label({'season': None, 'episode': None, 'date': '2020-01-01'}), '2020-01-01')
        self.assertEqual(rt.episode_label({}), '')

    def test_the_title_loses_the_series_name_and_the_number(self):
        self.assertEqual(rt.clean_title('Classic Show S01E01 Pilot', ['Classic Show']), 'Pilot')
        self.assertEqual(rt.clean_title('Show - 1x05 - The Fifth', ['Show']), 'The Fifth')
        self.assertEqual(rt.clean_title('classic show s01e01 pilot', ['Classic Show']), 'pilot')
        # the longest name that begins the title is the one cut, whichever comes first
        self.assertEqual(rt.clean_title('Echo (the site) S01E01 Name', ['Echo', 'Echo (the site)']), 'Name')
        self.assertEqual(rt.clean_title('Echo (the site) S01E01 Name', ['Echo (the site)', 'Echo']), 'Name')
        self.assertEqual(rt.clean_title('Echo S01E01 Name', ['Echo (the site)', 'Echo', None]), 'Name')
        self.assertEqual(rt.clean_title('Something: S02E10 \u2013 Finale'), 'Something - Finale')

    def test_a_title_that_would_vanish_stays_whole(self):
        self.assertEqual(rt.clean_title('S01E01', ['Show']), 'S01E01')
        self.assertEqual(rt.clean_title('Classic Show', ['Classic Show']), 'Classic Show')
        self.assertEqual(rt.clean_title('', ['x']), '')
        self.assertEqual(rt.clean_title(None), '')

    def test_other_titles_are_left_alone(self):
        self.assertEqual(rt.clean_title('Pod episode 3', ['Daily Pod']), 'Pod episode 3')
        self.assertEqual(rt.clean_title('Mission: Impossible'), 'Mission: Impossible')


class TestReadingFeeds(unittest.TestCase):
    def episodes(self, items, title='A Podcast'):
        body = (f'<?xml version="1.0"?><rss version="2.0"><channel><title>{title}</title>{items}</channel></rss>').encode()
        return rt.feed_episodes(feedparser.parse(body))

    def test_entries_with_an_audio_or_video_enclosure_are_episodes(self):
        episodes = self.episodes('<item><title>One</title><guid>g1</guid><pubDate>Mon, 01 Sep 2025 10:00:00 +0000</pubDate>'
                                 '<enclosure url="http://h/one.mp3" type="audio/mpeg" length="1"/></item>'
                                 '<item><title>Two</title><guid>g2</guid><enclosure url="http://h/two.mp4" type="video/mp4" length="1"/></item>')
        self.assertEqual([(e['id'], e['title'], e['date'], e['url'], e['ext']) for e in episodes],
                         [('g1', 'One', '2025-09-01', 'http://h/one.mp3', '.mp3'), ('g2', 'Two', '', 'http://h/two.mp4', '.mp4')])
        self.assertTrue(all(e['kind'] == 'feed' and e['subs'] == [] for e in episodes))

    def test_entries_without_media_are_skipped(self):
        episodes = self.episodes('<item><title>Text only</title><guid>t</guid></item>'
                                 '<item><title>A picture</title><guid>p</guid><enclosure url="http://h/a.jpg" type="image/jpeg" length="1"/></item>'
                                 '<item><title>Audio</title><guid>a</guid><enclosure url="http://h/a.mp3" type="audio/mpeg" length="1"/></item>')
        self.assertEqual([e['id'] for e in episodes], ['a'])

    def test_the_extension_comes_from_the_url_else_the_type(self):
        episodes = self.episodes('<item><title>A</title><guid>a</guid><enclosure url="http://h/download?id=5" type="audio/mp4" length="1"/></item>'
                                 '<item><title>B</title><guid>b</guid><enclosure url="http://h/stream?id=6" type="video/webm" length="1"/></item>'
                                 '<item><title>C</title><guid>c</guid><enclosure url="http://h/x/ep.ogg" type="application/octet-stream" length="1"/></item>')
        self.assertEqual([e['ext'] for e in episodes], ['.m4a', '.webm', '.ogg'])

    def test_without_a_guid_the_media_url_identifies_the_episode(self):
        episodes = self.episodes('<item><title>A</title><enclosure url="http://h/a.mp3" type="audio/mpeg" length="1"/></item>')
        self.assertEqual(episodes[0]['id'], 'http://h/a.mp3')

    def test_an_empty_feed_or_a_page_that_is_not_one_has_no_episodes(self):
        self.assertEqual(self.episodes(''), [])
        self.assertEqual(rt.feed_episodes(feedparser.parse(b'<html><body>not a feed')), [])


class TestFilenames(unittest.TestCase):
    def test_safe_names(self):
        self.assertEqual(rt.safe_name('A/B\\C:D*E?F"G<H>I|J'), 'A B C D E F G H I J')
        self.assertEqual(rt.safe_name('  ..hidden.. '), 'hidden')
        self.assertEqual(rt.safe_name(''), 'untitled')
        self.assertEqual(rt.safe_name(None), 'untitled')
        self.assertEqual(rt.safe_name('x' * 200), 'x' * 90)
        self.assertEqual(rt.safe_name('a\nb\tc'), 'a b c')
        self.assertEqual(rt.safe_name('..'), 'untitled')

    def test_the_basename_is_show_label_and_title(self):
        ep = {'title': 'The Show S01E05 Pilot', 'season': 1, 'episode': 5, 'date': '1955-01-01'}
        self.assertEqual(rt.episode_basename('The Show', ep), 'The Show - S01E05 - Pilot')

    def test_without_a_number_the_date_stands_in(self):
        ep = {'title': 'Pod episode 3', 'season': None, 'episode': None, 'date': '2025-09-03'}
        self.assertEqual(rt.episode_basename('Daily Pod', ep), 'Daily Pod - 2025-09-03 - Pod episode 3')

    def test_without_either_there_is_just_show_and_title(self):
        self.assertEqual(rt.episode_basename('Show', {'title': 'Pilot'}), 'Show - Pilot')

    def test_other_names_of_the_source_are_cut_from_the_title_too(self):
        ep = {'title': 'Real Name S01E01 Pilot', 'season': 1, 'episode': 1}
        self.assertEqual(rt.episode_basename('My Name', ep, names=('Real Name',)), 'My Name - S01E01 - Pilot')

    def files(self, subs=()):
        return {'video': {'url': 'u', 'ext': '.mp4'}, 'subs': list(subs)}

    def test_paths_are_in_a_folder_named_after_the_source(self):
        ep = {'title': 'Pilot', 'season': 1, 'episode': 1}
        paths = rt.episode_paths('/videos', 'The Show', ep, self.files())
        self.assertEqual(paths, {'video': '/videos/The Show/The Show - S01E01 - Pilot.mp4', 'subs': []})

    def test_the_root_is_expanded(self):
        paths = rt.episode_paths('~/videos', 'S', {'title': 'T'}, self.files())
        self.assertEqual(paths['video'], os.path.join(os.path.expanduser('~/videos'), 'S', 'S - T.mp4'))

    def test_subtitles_sit_next_to_the_video_named_for_mpv_to_find(self):
        subs = [{'url': 'a', 'ext': '.srt', 'lang': 'en'}, {'url': 'b', 'ext': '.vtt', 'lang': 'ro'}, {'url': 'c', 'ext': '.srt', 'lang': None}]
        paths = rt.episode_paths('/v', 'S', {'title': 'T'}, self.files(subs))
        self.assertEqual(paths['subs'], ['/v/S/S - T.en.srt', '/v/S/S - T.ro.vtt', '/v/S/S - T.srt'])

    def test_two_subtitles_in_one_language_do_not_overwrite_each_other(self):
        subs = [{'url': 'a', 'ext': '.srt', 'lang': 'en'}, {'url': 'b', 'ext': '.srt', 'lang': 'en'}]
        paths = rt.episode_paths('/v', 'S', {'title': 'T'}, self.files(subs))
        self.assertEqual(len(set(paths['subs'])), 2)

    def test_the_base_path_is_the_video_path_without_its_extension(self):
        self.assertEqual(rt.episode_basepath('/v', 'S', {'title': 'T'}), '/v/S/S - T')

    def test_the_base_path_avoids_taken_names_whatever_their_extension(self):
        self.assertEqual(rt.episode_basepath('/v', 'S', {'title': 'T'}, taken={'/v/S/S - T.mkv'}), '/v/S/S - T (2)')
        self.assertEqual(rt.episode_basepath('/v', 'S', {'title': 'T'}, taken={'/v/S/S - T.mkv', '/v/S/S - T (2)'}), '/v/S/S - T (3)')

    def test_a_name_another_episode_uses_gets_a_number(self):
        taken = {'/v/S/S - T.mp4', '/v/S/S - T (2).mp4'}
        paths = rt.episode_paths('/v', 'S', {'title': 'T'}, self.files([{'url': 'a', 'ext': '.srt', 'lang': 'en'}]), taken)
        self.assertEqual(paths, {'video': '/v/S/S - T (3).mp4', 'subs': ['/v/S/S - T (3).en.srt']})


class TestPartialFiles(unittest.TestCase):
    """What a download that is cut off leaves behind, found by the name its episode would have."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.folder = os.path.join(self.dir, 'Show')
        os.makedirs(self.folder)
        self.base = os.path.join(self.folder, 'Show - S01E01 - Pilot')

    def touch(self, name):
        path = os.path.join(self.folder, name)
        with open(path, 'w') as f:
            f.write('x')
        return path

    def test_the_unfinished_files_of_the_episode_are_found_whatever_the_extension(self):
        found = [self.touch('Show - S01E01 - Pilot.mkv.part'), self.touch('Show - S01E01 - Pilot.mp4.part'),
                 self.touch('Show - S01E01 - Pilot.en.srt.part'), self.touch('Show - S01E01 - Pilot.f137.mp4.ytdl'),
                 self.touch('Show - S01E01 - Pilot.f137.mp4.part-Frag12')]
        self.assertEqual(rt.partial_files(self.base), sorted(found))

    def test_a_finished_file_is_not_one(self):
        self.touch('Show - S01E01 - Pilot.mkv')
        self.touch('Show - S01E01 - Pilot.en.srt')
        self.assertEqual(rt.partial_files(self.base), [])

    def test_another_episode_whose_name_begins_the_same_is_left_alone(self):
        self.touch('Show - S01E01 - Pilot (2).mkv.part')
        self.touch('Show - S01E01 - Pilot Part Two.mkv.part')
        self.touch('Show - S01E02 - Next.mkv.part')
        self.assertEqual(rt.partial_files(self.base), [])
        self.assertEqual(rt.partial_files(self.base + ' (2)'), [os.path.join(self.folder, 'Show - S01E01 - Pilot (2).mkv.part')])

    def test_a_folder_that_is_not_there_has_none(self):
        self.assertEqual(rt.partial_files(os.path.join(self.dir, 'Nowhere', 'Show - S01E01 - Pilot')), [])


class TestDownloads(SiteCase):
    BODY = bytes(range(256)) * 400  # 102400 bytes

    def setUp(self):
        super().setUp()
        self.route('/file.bin', self.BODY, ctype='application/octet-stream')
        self.dest = os.path.join(self.dir, 'out', 'file.bin')  # the folder does not exist yet
        self.url = f'{self.site.base}/file.bin'

    def read(self, path):
        with open(path, 'rb') as f:
            return f.read()

    def test_a_download_lands_in_place_with_no_partial_file_left(self):
        rt.download_file(self.url, self.dest)
        self.assertEqual(self.read(self.dest), self.BODY)
        self.assertFalse(os.path.exists(self.dest + '.part'))

    def test_progress_reports_bytes_and_total(self):
        seen = []
        rt.download_file(self.url, self.dest, progress=lambda done, total: seen.append((done, total)), block_size=32768)
        self.assertEqual(seen[-1], (len(self.BODY), len(self.BODY)))
        self.assertEqual([d for d, _t in seen], sorted(d for d, _t in seen))
        self.assertGreater(len(seen), 1)

    def test_a_partial_file_is_carried_on_from_where_it_stopped(self):
        os.makedirs(os.path.dirname(self.dest))
        with open(self.dest + '.part', 'wb') as f:
            f.write(self.BODY[:30000])
        seen = []
        rt.download_file(self.url, self.dest, progress=lambda d, t: seen.append((d, t)))
        self.assertEqual(self.read(self.dest), self.BODY)
        self.assertEqual(self.site.requests[-1][2], 'bytes=30000-')
        self.assertEqual(seen[-1], (len(self.BODY), len(self.BODY)))  # the total counts what was already there

    def test_a_server_that_ignores_range_restarts_from_scratch(self):
        self.site.ignore_range = True
        os.makedirs(os.path.dirname(self.dest))
        with open(self.dest + '.part', 'wb') as f:
            f.write(b'stale bytes that must not stay')
        rt.download_file(self.url, self.dest)
        self.assertEqual(self.read(self.dest), self.BODY)

    def test_a_partial_file_that_is_already_everything_is_finished_off(self):
        os.makedirs(os.path.dirname(self.dest))
        with open(self.dest + '.part', 'wb') as f:
            f.write(self.BODY)
        rt.download_file(self.url, self.dest)  # the server answers 416
        self.assertEqual(self.read(self.dest), self.BODY)
        self.assertFalse(os.path.exists(self.dest + '.part'))

    def test_a_cut_connection_raises_and_keeps_what_arrived(self):
        self.site.truncate['/file.bin'] = 40000
        with self.assertRaises(Exception):
            rt.download_file(self.url, self.dest)
        self.assertFalse(os.path.exists(self.dest))
        self.assertEqual(os.path.getsize(self.dest + '.part'), 40000)
        del self.site.truncate['/file.bin']
        rt.download_file(self.url, self.dest)  # the next try resumes
        self.assertEqual(self.read(self.dest), self.BODY)

    def test_an_error_status_raises_and_leaves_nothing(self):
        self.route('/gone.bin', b'', status=404)
        with self.assertRaises(Exception):
            rt.download_file(f'{self.site.base}/gone.bin', self.dest)
        self.assertFalse(os.path.exists(self.dest))

    def test_cancelling_stops_between_blocks_and_keeps_the_partial_file(self):
        calls = []

        def cancelled():
            calls.append(1)
            return len(calls) > 2
        with self.assertRaises(rt.DownloadCancelled):
            rt.download_file(self.url, self.dest, cancelled=cancelled, block_size=1024)
        self.assertTrue(os.path.exists(self.dest + '.part'))
        self.assertFalse(os.path.exists(self.dest))

    def test_headers_are_sent_with_the_request(self):
        rt.download_file(self.url, self.dest, headers={'Referer': 'https://embed.example/', 'X-Token': 'abc'})
        sent = self.site.header_log[-1]
        self.assertEqual((sent.get('Referer'), sent.get('X-Token')), ('https://embed.example/', 'abc'))
        self.assertIn('flux-tray', sent['User-Agent'])  # ours unless the caller sets one

    def test_a_user_agent_in_the_headers_replaces_ours(self):
        rt.download_file(self.url, self.dest, headers={'User-Agent': 'Mozilla/5.0 (test)'})
        self.assertEqual(self.site.header_log[-1]['User-Agent'], 'Mozilla/5.0 (test)')

    def test_a_resumed_download_keeps_its_headers_and_adds_the_range(self):
        os.makedirs(os.path.dirname(self.dest))
        with open(self.dest + '.part', 'wb') as f:
            f.write(self.BODY[:1000])
        rt.download_file(self.url, self.dest, headers={'Referer': 'https://embed.example/'})
        self.assertEqual((self.site.header_log[-1].get('Referer'), self.site.header_log[-1].get('Range')), ('https://embed.example/', 'bytes=1000-'))

    def test_the_download_names_us(self):
        rt.download_file(self.url, self.dest)
        self.assertEqual(self.site.requests[-1][0], '/file.bin')

    def paths_and_files(self):
        base = os.path.join(self.dir, 'S')
        files = {'video': {'url': f'{self.site.base}/file.bin', 'ext': '.mp4'},
                 'subs': [{'url': f'{self.site.base}/a.srt', 'ext': '.srt', 'lang': 'en'},
                          {'url': f'{self.site.base}/b.srt', 'ext': '.srt', 'lang': 'ro'}]}
        paths = {'video': os.path.join(base, 'S - T.mp4'),
                 'subs': [os.path.join(base, 'S - T.en.srt'), os.path.join(base, 'S - T.ro.srt')]}
        return paths, files

    def test_an_episode_is_its_subtitles_and_its_video(self):
        self.route('/a.srt', b'1\n00:00:01,000 --> 00:00:02,000\nHi\n\n', ctype='text/plain')
        self.route('/b.srt', b'1\n00:00:01,000 --> 00:00:02,000\nSalut\n\n', ctype='text/plain')
        paths, files = self.paths_and_files()
        saved = rt.download_episode(paths, files)
        self.assertEqual(saved, {'video': paths['video'], 'subs': paths['subs']})
        self.assertEqual(self.read(paths['video']), self.BODY)
        self.assertEqual([r[0] for r in self.site.requests], ['/a.srt', '/b.srt', '/file.bin'])  # subtitles first: they are small

    def test_a_subtitle_that_fails_is_skipped_not_fatal(self):
        self.route('/b.srt', b'ok\n', ctype='text/plain')  # /a.srt is a 404
        paths, files = self.paths_and_files()
        saved = rt.download_episode(paths, files)
        self.assertEqual(saved['subs'], [paths['subs'][1]])
        self.assertTrue(os.path.exists(paths['video']))

    def test_a_video_that_fails_fails_the_episode(self):
        paths, files = self.paths_and_files()
        files['video']['url'] = f'{self.site.base}/missing.bin'
        with self.assertRaises(Exception):
            rt.download_episode(paths, files)

    def test_each_file_is_asked_for_with_its_own_headers(self):
        self.route('/a.srt', b'x', ctype='text/plain')
        paths, files = self.paths_and_files()
        files['subs'] = files['subs'][:1]
        paths['subs'] = paths['subs'][:1]
        files['subs'][0]['headers'] = {'X-For': 'subtitle'}
        files['video']['headers'] = {'X-For': 'video'}
        rt.download_episode(paths, files)
        self.assertEqual([h.get('X-For') for h in self.site.header_log], ['subtitle', 'video'])

    def test_an_hls_video_goes_to_ffmpeg_with_its_headers(self):
        paths, files = self.paths_and_files()
        files['video'] = {'url': 'https://cdn.example/a/master.m3u8?t=1', 'ext': '.mkv', 'headers': {'Referer': 'https://embed.example/'}}
        files['subs'] = []
        paths['subs'] = []
        paths['video'] = os.path.join(self.dir, 'S', 'S - T.mkv')
        progress, cancelled = mock.Mock(), mock.Mock()
        with mock.patch.object(rt, 'download_hls', return_value=paths['video']) as hls, mock.patch.object(rt, 'download_file') as plain:
            saved = rt.download_episode(paths, files, progress=progress, cancelled=cancelled)
        hls.assert_called_once_with('https://cdn.example/a/master.m3u8?t=1', paths['video'], headers={'Referer': 'https://embed.example/'},
                                    progress=progress, cancelled=cancelled, screen=None)
        plain.assert_not_called()
        self.assertEqual(saved, {'video': paths['video'], 'subs': []})

    def test_the_size_of_the_screen_is_handed_to_the_hls_download(self):
        paths, files = self.paths_and_files()
        files['video'] = {'url': 'https://cdn.example/master.m3u8', 'ext': '.mkv'}
        files['subs'] = []
        paths['subs'] = []
        with mock.patch.object(rt, 'download_hls') as hls:
            rt.download_episode(paths, files, screen=(1366, 768))
        self.assertEqual(hls.call_args.kwargs['screen'], (1366, 768))

    def test_a_plain_file_does_not_go_to_ffmpeg(self):
        self.route('/a.srt', b'x', ctype='text/plain')
        paths, files = self.paths_and_files()
        with mock.patch.object(rt, 'download_hls') as hls:
            rt.download_episode(paths, files)
        hls.assert_not_called()

    def test_the_subtitles_of_an_hls_episode_are_still_tolerant(self):
        paths, files = self.paths_and_files()  # /a.srt and /b.srt are not routes here: 404
        files['video'] = {'url': 'https://cdn.example/index.m3u8', 'ext': '.mkv'}
        with mock.patch.object(rt, 'download_hls') as hls:
            saved = rt.download_episode(paths, files)
        hls.assert_called_once()
        self.assertEqual(saved['subs'], [])

    def test_cancelling_during_a_subtitle_is_not_swallowed(self):
        paths, files = self.paths_and_files()
        self.route('/a.srt', b'x' * 5000, ctype='text/plain')
        with self.assertRaises(rt.DownloadCancelled):
            rt.download_episode(paths, files, cancelled=lambda: True)


class TestTheNameOfAFileWithNoTitle(unittest.TestCase):
    def test_what_there_is_none_of_is_left_out(self):
        self.assertEqual(rt.episode_basename('Show', {'title': '', 'season': 1, 'episode': 5, 'date': ''}), 'Show - S01E05')
        self.assertEqual(rt.episode_basename('Delta', {}), 'Delta')


if __name__ == '__main__':
    unittest.main()
