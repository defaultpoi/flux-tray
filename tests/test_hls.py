import json
import http.server
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from facade import rt
from flux_tray import hls
from helpers import open_pipes, watched_children


MEDIA_PLAYLIST = ('#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:10\n#EXT-X-PLAYLIST-TYPE:VOD\n'
                  '#EXTINF:10.000,\nseg0.ts\n#EXTINF:10.000,\nseg1.ts\n#EXTINF:5.500,\nseg2.ts\n#EXT-X-ENDLIST\n')
MASTER_PLAYLIST = ('#EXTM3U\n'
                   '#EXT-X-STREAM-INF:PROGRAM-ID=1,BANDWIDTH=358300,RESOLUTION=720x360,CODECS="avc1.4d401f,mp4a.40.2"\nlow.m3u8?token=a\n'
                   '#EXT-X-STREAM-INF:PROGRAM-ID=1,BANDWIDTH=1276054,RESOLUTION=1440x720,CODECS="avc1.640020,mp4a.40.2"\nhigh/index.m3u8?token=b\n')

FAKE_FFMPEG = r'''#!/usr/bin/env python3
import json, os, sys, time
args = sys.argv[1:]
with open(os.environ['FAKE_LOG'], 'a') as f:
    f.write(json.dumps(args) + '\n')
mode = os.environ.get('FAKE_FF_MODE', 'ok')
out = args[-1]
if mode == 'fail':
    print('[hls @ 0x55] Error when loading first segment', flush=True)
    print('Invalid data found when processing input', flush=True)
    sys.exit(1)
if mode == 'stall':
    time.sleep(60)
if mode == 'slow':
    print('out_time_us=1000000', flush=True)
    time.sleep(60)
if mode == 'noisy':   # far more output than a pipe holds, with nobody reading it fast
    for i in range(60000):
        print('frame=%d' % i)
    sys.stdout.flush()
steps = [(1, 1000), (2, 2000), (3, 3000)]
if mode == 'nan':
    steps = []
    print('out_time_us=N/A\nout_time_ms=-9223372036854775807\ntotal_size=N/A\nprogress=continue', flush=True)
for seconds, size in steps:
    print('out_time_us=%d\nout_time_ms=%d\ntotal_size=%d\nspeed=1x\nprogress=continue' % (seconds * 1000000, seconds * 1000000, size), flush=True)
    time.sleep(0.12)
if mode != 'empty':
    open(out, 'wb').write(b'video' * 100)
else:
    open(out, 'wb').close()
print('progress=end', flush=True)
'''


class Playlists:
    """A local web server for playlists: routes map a path to text; the headers of
    every request are kept. Optionally it insists on a Referer."""

    def __init__(self, routes, referer=None):
        self.routes, self.referer, self.header_log, self.paths = routes, referer, [], []
        self.cuts = {}  # path -> how many more times its connection ends halfway
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                site.header_log.append(dict(self.headers))
                site.paths.append(self.path)
                if site.referer and self.headers.get('Referer') != site.referer:
                    self.send_error(403)
                    return
                body = site.routes.get(self.path.split('?')[0])
                if body is None:
                    self.send_error(404)
                    return
                body = body.encode() if isinstance(body, str) else body
                wanted = self.headers.get('Range')
                start = int(wanted[len('bytes='):-1]) if wanted else 0
                self.send_response(206 if wanted else 200)
                self.send_header('Content-Length', str(len(body) - start))
                self.end_headers()
                if site.cuts.get(self.path, 0):
                    site.cuts[self.path] -= 1
                    self.wfile.write(body[start:start + (len(body) - start) // 2])
                    return  # HTTP/1.0: the connection is closed, short of its length
                self.wfile.write(body[start:])

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class TestPlaylistReading(unittest.TestCase):
    def test_hls_addresses(self):
        for url in ('https://h/x/master.m3u8', 'https://h/x/index.M3U8?token=a', 'https://h/x/list.m3u'):
            self.assertTrue(rt.is_hls(url), url)
        for url in ('https://h/x/video.mp4', 'https://h/x/m3u8', 'https://h/x/page?file=a.m3u8', ''):
            self.assertFalse(rt.is_hls(url), url)

    def test_the_variants_of_a_master_playlist(self):
        variants = rt.parse_master(MASTER_PLAYLIST, 'https://cdn.example/a/master.m3u8?x=1')
        self.assertEqual(variants, [
            {'url': 'https://cdn.example/a/low.m3u8?token=a', 'bandwidth': 358300, 'width': 720, 'height': 360},
            {'url': 'https://cdn.example/a/high/index.m3u8?token=b', 'bandwidth': 1276054, 'width': 1440, 'height': 720}])

    def test_a_media_playlist_has_no_variants(self):
        self.assertEqual(rt.parse_master(MEDIA_PLAYLIST, 'https://h/index.m3u8'), [])

    def test_absolute_variant_urls_and_missing_attributes(self):
        text = '#EXTM3U\n#EXT-X-STREAM-INF:PROGRAM-ID=1\nhttps://other.example/v.m3u8\n#EXT-X-STREAM-INF:BANDWIDTH=5\n'
        self.assertEqual(rt.parse_master(text, 'https://h/m.m3u8'), [{'url': 'https://other.example/v.m3u8', 'bandwidth': 0, 'width': 0, 'height': 0}])

    def test_a_comment_between_the_tag_and_its_uri_is_skipped(self):
        text = '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=100\n# a comment\n\nv.m3u8\n'
        self.assertEqual(rt.parse_master(text, 'https://h/m.m3u8')[0]['url'], 'https://h/v.m3u8')

    @staticmethod
    def variants(*sizes):
        """Variants given as (width, height, bandwidth); a size of 0 is one the playlist did not state."""
        return [{'url': f'{w}x{h}@{b}', 'bandwidth': b, 'width': w, 'height': h} for w, h, b in sizes]

    def picked(self, sizes, screen):
        return rt.pick_variant(self.variants(*sizes), screen)['url']

    SCREEN = (1366, 768)

    def test_without_a_screen_the_most_bandwidth_wins(self):
        self.assertEqual(self.picked([(1920, 1080, 5000), (1280, 720, 2500), (640, 360, 800)], None), '1920x1080@5000')

    def test_the_best_that_fits_the_screen(self):
        self.assertEqual(self.picked([(1920, 1080, 5000), (1280, 720, 2500), (640, 360, 800)], self.SCREEN), '1280x720@2500')

    def test_a_version_a_little_wider_than_the_screen_still_fits_when_its_height_does(self):
        # fsonline's 1440x720 on 1366x768: shown scaled to fit it is within 5 % of the screen
        self.assertEqual(self.picked([(1440, 720, 1276054), (720, 360, 358300)], self.SCREEN), '1440x720@1276054')

    def test_a_film_in_scope_ratio_is_judged_by_its_width(self):
        self.assertEqual(self.picked([(1920, 800, 6000), (1280, 534, 2500), (854, 356, 1000)], self.SCREEN), '1280x534@2500')

    def test_when_the_only_version_is_larger_than_the_screen_it_is_taken(self):
        self.assertEqual(self.picked([(1920, 1080, 5000)], self.SCREEN), '1920x1080@5000')
        self.assertEqual(self.picked([(1920, 800, 6000)], self.SCREEN), '1920x800@6000')

    def test_when_every_version_is_larger_the_smallest_is_taken(self):
        self.assertEqual(self.picked([(3840, 2160, 20000), (1920, 1080, 5000), (2560, 1440, 9000)], self.SCREEN), '1920x1080@5000')

    def test_the_tolerance_is_a_little_over_the_screen_and_no_more(self):
        screen = (1000, 500)
        self.assertEqual(self.picked([(1150, 575, 900), (500, 250, 100)], screen), '1150x575@900')  # exactly 15 % over fits
        self.assertEqual(self.picked([(1160, 580, 900), (500, 250, 100)], screen), '500x250@100')  # 16 % over does not

    def test_a_smaller_screen_takes_a_smaller_version(self):
        sizes = [(1920, 1080, 5000), (1280, 720, 2500), (640, 360, 800)]
        self.assertEqual(self.picked(sizes, (1920, 1080)), '1920x1080@5000')
        self.assertEqual(self.picked(sizes, (1280, 720)), '1280x720@2500')
        self.assertEqual(self.picked(sizes, (800, 480)), '640x360@800')
        self.assertEqual(self.picked(sizes, (3840, 2160)), '1920x1080@5000')  # a bigger screen takes the best there is

    def test_nothing_fitting_and_everything_larger_still_picks_the_closest(self):
        self.assertEqual(self.picked([(1920, 1080, 5000), (1280, 720, 2500)], (640, 360)), '1280x720@2500')

    def test_of_two_versions_of_the_same_size_the_one_with_more_bandwidth(self):
        self.assertEqual(self.picked([(1280, 720, 1500), (1280, 720, 2500)], self.SCREEN), '1280x720@2500')

    def test_a_portrait_video_is_judged_by_its_height(self):
        self.assertEqual(self.picked([(1080, 1920, 5000), (720, 1280, 2500), (360, 640, 800)], self.SCREEN), '360x640@800')

    def test_versions_that_do_not_say_their_size_fall_back_to_bandwidth(self):
        self.assertEqual(self.picked([(0, 0, 900), (0, 0, 300)], self.SCREEN), '0x0@900')

    def test_versions_that_do_say_are_preferred_when_some_do_not(self):
        self.assertEqual(self.picked([(0, 0, 9000), (1280, 720, 2500), (1920, 1080, 5000)], self.SCREEN), '1280x720@2500')

    def test_the_best_of_only_one_is_that_one(self):
        self.assertEqual(self.picked([(1920, 1080, 5000)], None), '1920x1080@5000')

    def test_the_length_is_the_sum_of_the_segments(self):
        self.assertEqual(rt.playlist_seconds(MEDIA_PLAYLIST), 25.5)
        self.assertEqual(rt.playlist_seconds('#EXTM3U\n'), 0)
        self.assertEqual(rt.playlist_seconds('#EXTM3U\n#EXTINF:abc,\n'), 0)

    def test_headers_for_ffmpeg(self):
        self.assertEqual(rt._ffmpeg_headers({'Referer': 'https://e/', 'User-Agent': 'UA', 'Cookie': 'a=b'}),
                         ['-user_agent', 'UA', '-headers', 'Referer: https://e/\r\nCookie: a=b\r\n'])
        self.assertEqual(rt._ffmpeg_headers({'user-agent': 'lower'}), ['-user_agent', 'lower'])
        self.assertEqual(rt._ffmpeg_headers({})[0], '-user_agent')
        self.assertEqual(rt._ffmpeg_headers({})[1], rt.DEFAULT_USER_AGENT)

    def test_ffmpegs_complaint_is_its_last_line_that_is_not_progress(self):
        lines = ['out_time_us=5', '[hls] Error when loading first segment', 'progress=end', '', 'Invalid data found', 'total_size=1']
        self.assertEqual(rt._ffmpeg_error_text(lines), 'Invalid data found')
        self.assertEqual(rt._ffmpeg_error_text(['out_time_us=5']), 'ffmpeg failed')
        self.assertEqual(rt._ffmpeg_error_text([]), 'ffmpeg failed')


class FakeFfmpegCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        bin_dir = os.path.join(self.dir, 'bin')
        os.mkdir(bin_dir)
        script = os.path.join(bin_dir, 'ffmpeg')
        with open(script, 'w') as f:
            f.write(FAKE_FFMPEG)
        os.chmod(script, os.stat(script).st_mode | stat.S_IEXEC)
        self.log = os.path.join(self.dir, 'ffmpeg.log')
        patcher = mock.patch.dict(os.environ, {'PATH': bin_dir + os.pathsep + os.environ.get('PATH', ''), 'FAKE_LOG': self.log})
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(rt, 'POLL_SECONDS', 0.05)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.site = Playlists({'/index.m3u8': MEDIA_PLAYLIST, '/master.m3u8': MASTER_PLAYLIST,
                               '/high/index.m3u8': MEDIA_PLAYLIST, '/low.m3u8': MEDIA_PLAYLIST, '/live.m3u8': '#EXTM3U\n#EXTINF:5,\na.ts\n',
                               '/empty.m3u8': '#EXTM3U\n#EXT-X-ENDLIST\n'})
        self.addCleanup(self.site.close)
        self.dest = os.path.join(self.dir, 'videos', 'Dr. House', 'Dr. House - S01E01 - Pilot.mkv')

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [json.loads(line) for line in f]

    def run_download(self, url='/index.m3u8', mode='ok', **kwargs):
        with mock.patch.dict(os.environ, {'FAKE_FF_MODE': mode}):
            return rt.download_hls(self.site.base + url, self.dest, **kwargs)


class TestDownloadingWithAFakeFfmpeg(FakeFfmpegCase):
    def test_the_file_appears_under_its_name_and_the_dots_in_it_survive(self):
        self.assertEqual(self.run_download(), self.dest)
        self.assertTrue(os.path.isfile(self.dest))
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.dest))), ['Dr. House - S01E01 - Pilot.mkv'])  # no .part left

    def test_ffmpeg_writes_a_part_file_and_copies_the_streams(self):
        self.run_download(headers={'Referer': 'https://embed.example/', 'User-Agent': 'UA'})
        command = self.calls()[0]
        self.assertEqual(command[:4], ['-nostdin', '-y', '-loglevel', 'error'])
        self.assertEqual(command[command.index('-user_agent') + 1], 'UA')
        self.assertEqual(command[command.index('-headers') + 1], 'Referer: https://embed.example/\r\n')
        self.assertRegex(command[command.index('-i') + 1], r'^http://127\.0\.0\.1:\d+/[\w-]+\.m3u8$')  # this program's copy
        self.assertEqual(command[command.index('-c') + 1], 'copy')  # audio included: no re-encoding
        self.assertNotIn('aac', command)
        self.assertEqual(command[command.index('-f') + 1], 'matroska')
        self.assertEqual(command[command.index('-progress') + 1], 'pipe:1')
        self.assertEqual(command[-1], self.dest + '.part')
        self.assertEqual(command.count('-map'), 2)

    def test_a_master_playlist_is_read_and_the_best_variant_downloaded(self):
        self.run_download('/master.m3u8', headers={'X-Test': '1'})
        self.assertEqual(self.site.paths, ['/master.m3u8', '/high/index.m3u8?token=b'])
        self.assertTrue(all(h.get('X-Test') == '1' for h in self.site.header_log))  # the playlists were asked for the same way

    def test_the_variant_that_suits_the_screen_is_downloaded(self):
        for screen, expected in (((1366, 768), '/high/index.m3u8?token=b'), ((640, 360), '/low.m3u8?token=a'), ((320, 180), '/low.m3u8?token=a'),
                                 (None, '/high/index.m3u8?token=b')):
            self.site.paths.clear()
            self.run_download('/master.m3u8', screen=screen)
            self.assertEqual(self.site.paths[-1], expected, screen)

    def test_the_containers(self):
        for extension, name in (('.ts', 'mpegts'), ('.mkv', 'matroska'), ('.mp4', 'mp4'), ('.MKV', 'matroska')):
            self.dest = os.path.join(self.dir, 'out', 'name' + extension)
            self.run_download()
            command = self.calls()[-1]
            self.assertEqual(command[command.index('-f') + 1], name, extension)
            self.assertEqual('-bsf:a' in command, extension == '.mp4', extension)  # mp4 wants the AAC header turned around

    def test_other_extensions_are_refused_before_anything_runs(self):
        for extension in ('.avi', '', '.m3u8'):
            with self.assertRaises(ValueError, msg=extension):
                rt.download_hls(self.site.base + '/index.m3u8', os.path.join(self.dir, 'x' + extension))
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.site.paths, [])

    def test_progress_is_in_seconds_against_the_length_of_the_playlist(self):
        seen = []
        self.run_download(progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(seen[-1], (25, 25))  # finished: exactly the length
        self.assertTrue(all(total == 25 for _d, total in seen))
        self.assertEqual([d for d, _t in seen], sorted(d for d, _t in seen))
        self.assertGreater(len(seen), 2)

    def test_a_playlist_without_a_length_has_no_total(self):
        seen = []
        self.site.routes['/empty.m3u8'] = '#EXTM3U\n#EXT-X-ENDLIST\n'
        self.run_download('/empty.m3u8', progress=lambda done, total: seen.append((done, total)))
        self.assertTrue(seen)
        self.assertTrue(all(total is None for _d, total in seen))

    def test_unknown_values_from_ffmpeg_are_ignored(self):
        seen = []
        self.run_download(mode='nan', progress=lambda done, total: seen.append((done, total)))
        self.assertTrue(os.path.isfile(self.dest))
        self.assertTrue(all(done >= 0 for done, _t in seen))

    def test_a_stream_that_is_still_being_recorded_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            self.run_download('/live.m3u8')
        self.assertIn('live or not finished', str(caught.exception))
        self.assertEqual(self.calls(), [])

    def test_a_failure_gives_ffmpegs_reason_and_leaves_nothing(self):
        with self.assertRaises(ValueError) as caught:
            self.run_download(mode='fail')
        self.assertEqual(str(caught.exception), 'Invalid data found when processing input')
        self.assertEqual(os.listdir(os.path.dirname(self.dest)), [])

    def test_ffmpeg_that_saves_nothing_is_an_error(self):
        with self.assertRaises(ValueError) as caught:
            self.run_download(mode='empty')
        self.assertIn('without saving anything', str(caught.exception))
        self.assertFalse(os.path.exists(self.dest))
        self.assertEqual(os.listdir(os.path.dirname(self.dest)), [])

    def test_a_playlist_address_that_is_not_http_is_refused_before_it_is_read(self):
        secret = os.path.join(self.dir, 'secret.m3u8')
        with open(secret, 'w') as f:
            f.write('#EXTM3U\n#EXTINF:5,\na.ts\n#EXT-X-ENDLIST\n')
        for url in ('file://' + secret, 'ftp://example.com/a.m3u8', 'gopher://example.com/a.m3u8'):
            with self.assertRaises(ValueError) as caught:
                rt.download_hls(url, self.dest)
            self.assertIn('http', str(caught.exception))
        self.assertEqual(self.calls(), [])

    def test_a_master_playlist_cannot_send_the_download_to_a_local_file(self):
        secret = os.path.join(self.dir, 'secret.m3u8')
        with open(secret, 'w') as f:
            f.write('#EXTM3U\n#EXTINF:5,\na.ts\n#EXT-X-ENDLIST\n')
        self.site.routes['/sneaky.m3u8'] = '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=900000,RESOLUTION=160x90\nfile://' + secret + '\n'
        with self.assertRaises(ValueError) as caught:
            self.run_download('/sneaky.m3u8')
        self.assertIn('http', str(caught.exception))
        self.assertEqual(self.calls(), [])
        self.assertFalse(os.path.exists(self.dest))

    def test_a_server_that_refuses_the_playlist_is_reported(self):
        self.site.referer = 'https://embed.example/'
        with self.assertRaises(urllib.error.HTTPError):
            self.run_download()
        self.assertEqual(self.calls(), [])
        self.run_download(headers={'Referer': 'https://embed.example/'})  # and the right header gets through
        self.assertTrue(os.path.isfile(self.dest))

    def test_a_stream_that_stops_delivering_is_given_up_on(self):
        started = time.monotonic()
        with self.assertRaises(ValueError) as caught:
            self.run_download(mode='stall', stall_seconds=0.6)
        self.assertIn('stopped delivering', str(caught.exception))
        self.assertLess(time.monotonic() - started, 10)  # the fake would have slept for a minute
        self.assertEqual(os.listdir(os.path.dirname(self.dest)), [])

    def test_progress_that_keeps_moving_is_not_a_stall(self):
        self.run_download(stall_seconds=0.4)  # the fake reports every 0.12 s for about 0.4 s
        self.assertTrue(os.path.isfile(self.dest))

    def test_cancelling_stops_ffmpeg_and_removes_the_partial_file(self):
        started = time.monotonic()
        calls = []

        def cancelled():
            calls.append(1)
            return len(calls) > 2
        with self.assertRaises(rt.DownloadCancelled):
            self.run_download(mode='slow', cancelled=cancelled)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(os.listdir(os.path.dirname(self.dest)), [])

    def test_nothing_of_ffmpegs_is_left_open_when_the_download_is_done(self):
        with watched_children() as children:
            self.run_download()
        self.assertEqual(len(children), 1)
        self.assertEqual(open_pipes(children), [])

    def test_nothing_of_ffmpegs_is_left_open_when_the_download_fails(self):
        with watched_children() as children, self.assertRaises(ValueError):
            self.run_download(mode='fail')
        self.assertEqual(len(children), 1)
        self.assertEqual(open_pipes(children), [])

    def test_nothing_of_ffmpegs_is_left_open_when_the_download_is_cancelled(self):
        polls = []

        def cancelled():  # not at once: the download checks before it starts ffmpeg
            polls.append(1)
            return len(polls) > 2
        with watched_children() as children, self.assertRaises(rt.DownloadCancelled):
            self.run_download(mode='slow', cancelled=cancelled)
        self.assertEqual(len(children), 1)
        self.assertEqual(open_pipes(children), [])

    def test_a_great_deal_of_output_does_not_hold_ffmpeg_up(self):
        started = time.monotonic()
        self.run_download(mode='noisy')
        self.assertLess(time.monotonic() - started, 10)  # a reader that stopped reading would block ffmpeg for ever
        self.assertTrue(os.path.isfile(self.dest))

    def test_an_error_in_the_progress_callback_stops_ffmpeg_too(self):
        def boom(done, total):
            raise RuntimeError('ui went away')
        with self.assertRaises(RuntimeError):
            self.run_download(mode='slow', progress=boom)
        self.assertEqual(os.listdir(os.path.dirname(self.dest)), [])

    def test_without_ffmpeg_it_says_how_to_get_it(self):
        with mock.patch.dict(os.environ, {'PATH': tempfile.gettempdir() + '/nowhere'}), mock.patch.object(rt.os.path, 'isdir', return_value=False):
            with self.assertRaises(ValueError) as caught:
                rt.download_hls(self.site.base + '/index.m3u8', self.dest)
        self.assertIn('ffmpeg is not installed', str(caught.exception))
        self.assertEqual(self.site.paths, [])


class RealStream:
    """A short HLS stream made by ffmpeg and served locally, only to clients that send the right Referer."""

    REFERER = 'https://embed.example/'

    def __init__(self):
        self.dir = tempfile.mkdtemp()
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=duration=12:size=160x90:rate=10',
                        '-f', 'lavfi', '-i', 'sine=frequency=440:duration=12', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
                        '-g', '10', '-c:a', 'aac', '-shortest', '-f', 'hls', '-hls_time', '2', '-hls_list_size', '0', '-hls_playlist_type', 'vod',
                        os.path.join(self.dir, 'index.m3u8')], check=True)
        routes = {}
        for name in os.listdir(self.dir):
            with open(os.path.join(self.dir, name), 'rb') as f:
                routes['/' + name] = f.read()
        routes['/master.m3u8'] = ('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=100,RESOLUTION=80x45\nnot-there.m3u8\n'
                                  '#EXT-X-STREAM-INF:BANDWIDTH=900000,RESOLUTION=160x90\nindex.m3u8?token=abc\n')
        self.site = Playlists(routes, referer=self.REFERER)
        self.base = self.site.base

    def close(self):
        self.site.close()
        shutil.rmtree(self.dir, ignore_errors=True)


class TestTheVersionToPlay(unittest.TestCase):
    """docs/FAVOURITES-PLAN.md, F2: a stream played in mpv is given the version that suits the screen, as the downloads take it."""

    REFERER = 'https://embed.example/'
    MASTER = ('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=500000,RESOLUTION=640x360\nlow/index.m3u8?token=a\n'
              '#EXT-X-STREAM-INF:BANDWIDTH=4000000,RESOLUTION=1920x1080\nhigh/index.m3u8?token=a\n')

    def setUp(self):
        self.site = Playlists({'/master.m3u8': self.MASTER, '/media.m3u8': '#EXTM3U\n#EXTINF:4.0,\nseg.ts\n#EXT-X-ENDLIST\n'},
                              referer=self.REFERER)
        self.addCleanup(self.site.close)

    def test_the_version_that_fits_the_screen_is_taken_and_the_playlist_is_asked_for_the_way_the_site_wants(self):
        url = rt.variant_to_play(self.site.base + '/master.m3u8', {'Referer': self.REFERER}, (1366, 768))
        self.assertEqual(url, self.site.base + '/low/index.m3u8?token=a')
        self.assertEqual(self.site.header_log[0]['Referer'], self.REFERER)

    def test_a_screen_that_is_big_enough_gets_the_best_version_and_no_screen_known_the_best_too(self):
        for screen in ((3840, 2160), None):
            self.assertEqual(rt.variant_to_play(self.site.base + '/master.m3u8', {'Referer': self.REFERER}, screen),
                             self.site.base + '/high/index.m3u8?token=a', screen)

    def test_a_media_playlist_comes_back_as_it_is(self):
        url = self.site.base + '/media.m3u8'
        self.assertEqual(rt.variant_to_play(url, {'Referer': self.REFERER}, (1366, 768)), url)

    def test_an_address_that_is_not_a_playlist_is_not_asked_for_at_all(self):
        url = self.site.base + '/film.mp4'
        self.assertEqual(rt.variant_to_play(url, None, (1366, 768)), url)
        self.assertEqual(self.site.paths, [])

    def test_a_site_that_turns_the_request_away_raises(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            rt.variant_to_play(self.site.base + '/master.m3u8', {}, (1366, 768))
        self.assertEqual(caught.exception.code, 403)

    def test_an_address_that_is_not_http_is_refused(self):
        with self.assertRaises(ValueError):
            rt.variant_to_play('file:///etc/master.m3u8', None, None)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg is not installed')
class TestWithTheRealFfmpeg(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stream = RealStream()
        cls.addClassCleanup(cls.stream.close)

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def duration(self, path):
        out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', path],
                             capture_output=True, text=True).stdout
        return float(out)

    def test_a_stream_behind_a_referer_is_downloaded_whole(self):
        dest = os.path.join(self.dir, 'Dr. House', 'Dr. House - S01E01 - Pilot.mkv')
        seen = []
        rt.download_hls(self.stream.base + '/master.m3u8', dest, headers={'Referer': RealStream.REFERER},
                        progress=lambda done, total: seen.append((done, total)))
        self.assertAlmostEqual(self.duration(dest), 12, delta=1)
        self.assertEqual(seen[-1][0], seen[-1][1])
        self.assertAlmostEqual(seen[-1][1], 12, delta=1)  # the total came from the playlist
        self.assertEqual(os.listdir(os.path.dirname(dest)), ['Dr. House - S01E01 - Pilot.mkv'])
        streams = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_name', '-of', 'csv=p=0', dest],
                                 capture_output=True, text=True).stdout.split()
        self.assertEqual(sorted(streams), ['aac', 'h264'])  # copied, not re-encoded

    def frames(self, path):
        return int(subprocess.run(['ffprobe', '-v', 'error', '-count_frames', '-select_streams', 'v', '-show_entries',
                                   'stream=nb_read_frames', '-of', 'csv=p=0', path], capture_output=True, text=True).stdout)

    def test_a_piece_that_is_cut_is_asked_for_again_and_nothing_is_missing(self):
        piece = '/index2.ts'
        self.stream.site.cuts[piece] = 1
        self.addCleanup(self.stream.site.cuts.clear)
        before = len(self.stream.site.paths)
        dest = os.path.join(self.dir, 'x.mkv')
        with mock.patch.object(hls, 'PIECE_WAIT_SECONDS', 0):
            rt.download_hls(self.stream.base + '/index.m3u8', dest, headers={'Referer': RealStream.REFERER})
        self.assertEqual(self.frames(dest), 120)
        self.assertEqual(self.stream.site.paths[before:].count(piece), 2)

    def test_a_piece_that_cannot_be_had_whole_fails_the_download(self):
        self.stream.site.cuts['/index2.ts'] = 1000
        self.addCleanup(self.stream.site.cuts.clear)
        with mock.patch.object(hls, 'PIECE_WAIT_SECONDS', 0), mock.patch.object(hls, 'PIECE_TRIES', 2):
            with mock.patch.object(hls, '_fetch_piece', side_effect=OSError('cut')):
                with self.assertRaisesRegex(ValueError, 'a part of the stream'):
                    rt.download_hls(self.stream.base + '/index.m3u8', os.path.join(self.dir, 'x.mkv'),
                                    headers={'Referer': RealStream.REFERER})
        self.assertEqual(os.listdir(self.dir), [])

    def test_a_cut_piece_is_taken_up_where_it_stopped_and_given_up_after_the_tries(self):
        headers = {'Referer': RealStream.REFERER}
        whole = self.stream.site.routes['/index2.ts']
        self.addCleanup(self.stream.site.cuts.clear)
        with mock.patch.object(hls, 'PIECE_WAIT_SECONDS', 0):
            self.stream.site.cuts['/index2.ts'] = 2
            self.assertEqual(hls._fetch_piece(self.stream.base + '/index2.ts', headers), whole)
            self.stream.site.cuts['/index2.ts'] = 1000
            with self.assertRaises(OSError):
                hls._fetch_piece(self.stream.base + '/index2.ts', headers)

    def test_the_real_ffmpeg_leaves_nothing_open(self):
        dest = os.path.join(self.dir, 'x.mkv')
        with watched_children() as children:
            rt.download_hls(self.stream.base + '/index.m3u8', dest, headers={'Referer': RealStream.REFERER})
        self.assertEqual(len(children), 1)
        self.assertEqual(open_pipes(children), [])

    def test_the_other_containers_work_too(self):
        for extension in ('.ts', '.mp4'):
            dest = os.path.join(self.dir, 'x' + extension)
            rt.download_hls(self.stream.base + '/index.m3u8', dest, headers={'Referer': RealStream.REFERER})
            self.assertAlmostEqual(self.duration(dest), 12, delta=1, msg=extension)

    def test_a_site_that_answers_ffmpeg_with_other_addresses_is_still_saved(self):
        with open(os.path.join(self.stream.dir, 'index.m3u8')) as f:
            good = f.read()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(handler):
                name = handler.path.lstrip('/')
                if name == 'index.m3u8':  # ffmpeg is told apart by a header only it sends
                    body = (good.replace('index', 'refused') if handler.headers.get('Icy-MetaData') else good).encode()
                elif os.path.isfile(os.path.join(self.stream.dir, name)) and handler.headers.get('Referer') == RealStream.REFERER:
                    with open(os.path.join(self.stream.dir, name), 'rb') as piece:
                        body = piece.read()
                else:
                    handler.send_error(403)
                    return
                handler.send_response(200)
                handler.send_header('Content-Length', str(len(body)))
                handler.end_headers()
                handler.wfile.write(body)

            def log_message(handler, *_args):
                pass

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        dest = os.path.join(self.dir, 'x.mkv')
        rt.download_hls(f'http://127.0.0.1:{server.server_port}/index.m3u8', dest, headers={'Referer': RealStream.REFERER})
        self.assertAlmostEqual(self.duration(dest), 12, delta=1)

    def test_without_the_referer_the_download_is_refused(self):
        with self.assertRaises(urllib.error.HTTPError):
            rt.download_hls(self.stream.base + '/master.m3u8', os.path.join(self.dir, 'x.mkv'))

    def test_cancelling_a_real_download_leaves_nothing(self):
        dest = os.path.join(self.dir, 'x.mkv')
        with self.assertRaises(rt.DownloadCancelled):
            rt.download_hls(self.stream.base + '/index.m3u8', dest, headers={'Referer': RealStream.REFERER}, cancelled=lambda: True)
        self.assertEqual(os.listdir(self.dir), [])


if __name__ == '__main__':
    unittest.main()


class TestALocalCopyOfAMediaPlaylist(unittest.TestCase):
    URL = 'https://cdn.example/a/index.m3u8?t=1'
    MEDIA = ('#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="k.key"\n#EXTINF:20,\nseg-1.ts?key=a/b&x=1\n'
             '#EXTINF:20,\nhttps://other.example/seg-2.ts\n#EXT-X-ENDLIST\n')

    def setUp(self):
        import tempfile
        from flux_tray import hls
        self.hls = hls
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = mock.patch.object(hls, 'PLAYLIST_COPIES', folder.name + '/copies')
        patcher.start()
        self.addCleanup(patcher.stop)

    def copy(self, text):
        with mock.patch.object(self.hls, '_fetch_text', return_value=text):
            return self.hls.local_copy(self.URL, {'Referer': 'r'})

    def test_it_holds_every_address_written_out_whole_and_only_the_owner_reads_it(self):
        path = self.copy(self.MEDIA)
        self.assertTrue(self.hls.is_local_copy(path) and path.endswith('.m3u8'))
        with open(path) as f:
            text = f.read()
        self.assertIn('URI="https://cdn.example/a/k.key"', text)
        self.assertIn('\nhttps://cdn.example/a/seg-1.ts?key=a/b&x=1\n', text)
        self.assertIn('\nhttps://other.example/seg-2.ts\n', text)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_a_live_or_master_playlist_one_naming_a_local_file_and_no_playlist_stay_the_address(self):
        for text in (self.MEDIA.replace('#EXT-X-ENDLIST\n', ''), self.MEDIA.replace('seg-1', 'file:///etc/passwd?'),
                     '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nlow.m3u8\n#EXT-X-ENDLIST\n', '<html>'):
            self.assertEqual(self.copy(text), self.URL, text)
        self.assertEqual(self.hls.local_copy('https://cdn.example/film.mp4'), 'https://cdn.example/film.mp4')

    def test_a_playlist_that_cannot_be_had_stays_the_address_and_checks_the_connection(self):
        with mock.patch.object(self.hls, '_fetch_text', side_effect=OSError('down')), \
                mock.patch.object(self.hls, 'request_failed') as failed:
            self.assertEqual(self.hls.local_copy(self.URL), self.URL)
            self.assertEqual(self.hls.stream_seconds(self.URL), 0)
        self.assertEqual(failed.call_count, 2)
