import json
import json
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from facade import rt
from helpers import open_pipes, watched_children


FAKE_YTDLP = r'''#!/usr/bin/env python3
import json, os, sys, time
args = sys.argv[1:]
with open(os.environ['FAKE_LOG'], 'a') as f:
    f.write(json.dumps(args) + '\n')
url = args[-1]
mode = os.environ.get('FAKE_MODE', 'ok')
if '--dump-single-json' in args:
    answer = json.load(open(os.environ['FAKE_DATA'])).get(url)
    if answer is None:
        print('ERROR: [generic] Unsupported URL: ' + url, file=sys.stderr)
        sys.exit(1)
    if isinstance(answer, dict) and 'error' in answer:
        print('WARNING: something minor', file=sys.stderr)
        print('ERROR: ' + answer['error'], file=sys.stderr)
        sys.exit(1)
    if answer == 'garbage':
        print('this is not json')
        sys.exit(0)
    if answer == 'empty':
        sys.exit(0)
    print(json.dumps(answer))
    sys.exit(0)
out = args[args.index('-o') + 1]
if '--skip-download' in args:  # the run for the auto-generated captions
    auto = os.environ.get('FAKE_AUTO', 'none')
    if auto == 'slow':
        time.sleep(30)
    if auto in ('ok', 'refused'):
        open(out[:-len('.%(ext)s')] + '.en.srt', 'w').write('auto\n')
    if auto == 'refused':
        print('WARNING: Unable to download video subtitles for ro: HTTP Error 429: Too Many Requests', file=sys.stderr)
        sys.exit(1)
    sys.exit(0)
if mode == 'fail':
    print('[youtube] abc: Downloading webpage')
    print('[download] 12 more lines of chatter')
    print('ERROR: [youtube] abc: Video unavailable. This video is private')
    sys.exit(1)
path = out.replace('%(ext)s', 'mp4')
base = out[:-len('.%(ext)s')]
os.makedirs(os.path.dirname(path), exist_ok=True)
print('[download] Destination: ' + path)
name = path
lines = ['YTDLP_PROGRESS 44 44 NA ' + base + '.en.srt', 'YTDLP_PROGRESS 250 1000 NA ' + name, 'YTDLP_PROGRESS 500 1000 NA ' + name,
         'YTDLP_PROGRESS 1000 1000 NA ' + name]
if mode == 'variants':
    lines = ['YTDLP_PROGRESS 100 NA 2000 ' + name, 'YTDLP_PROGRESS NA NA NA ' + name, 'YTDLP_PROGRESS 50 NA NA ' + name, 'YTDLP_PROGRESS 7']
for line in lines:
    print(line, flush=True)
    if mode == 'slow':
        time.sleep(30)
open(path, 'wb').write(b'video')
if mode != 'nosubs':
    open(base + '.en.srt', 'w').write('1\n')
    open(base + '.ro.vtt', 'w').write('WEBVTT\n')
open(base + '.jpg', 'w').write('thumbnail')  # not a subtitle
open(os.path.join(os.path.dirname(base), 'Other - 2020-01-01 - Episode.en.srt'), 'w').write('another episode')
if mode != 'nofile':
    print('YTDLP_FILE ' + path)
'''


def video(ident, title=None, **extra):
    entry = {'_type': 'url', 'ie_key': 'Youtube', 'id': ident, 'url': f'https://www.youtube.com/watch?v={ident}',
             'title': title or f'Video {ident}'}
    entry.update(extra)
    return entry


class FakeCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.bin = os.path.join(self.dir, 'bin')
        os.mkdir(self.bin)
        script = os.path.join(self.bin, 'yt-dlp')
        with open(script, 'w') as f:
            f.write(FAKE_YTDLP)
        os.chmod(script, os.stat(script).st_mode | stat.S_IEXEC)
        self.log = os.path.join(self.dir, 'calls.log')
        self.data = os.path.join(self.dir, 'data.json')
        self.answers = {}
        with open(self.data, 'w') as f:
            f.write('{}')
        self.env = {'PATH': self.bin + os.pathsep + os.environ.get('PATH', ''), 'FAKE_LOG': self.log, 'FAKE_DATA': self.data}
        patcher = mock.patch.dict(os.environ, self.env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def answer(self, url, data):
        self.answers[url] = data
        with open(self.data, 'w') as f:
            json.dump(self.answers, f)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [json.loads(line) for line in f]


class TestUrls(unittest.TestCase):
    def test_youtube_addresses(self):
        for url in ('https://www.youtube.com/@StarTalk/podcasts', 'https://youtube.com/playlist?list=PL1',
                    'https://m.youtube.com/watch?v=x', 'https://music.youtube.com/playlist?list=x', 'https://youtu.be/abc',
                    'HTTPS://WWW.YOUTUBE.COM/@x'):
            self.assertTrue(rt.is_youtube_url(url), url)

    def test_other_addresses(self):
        for url in ('https://example.com/feed.xml', 'https://notyoutube.com/x', 'https://www.youtube.com.evil.example/x',
                    'https://vimeo.com/channels/x', 'youtube.com/@x', ''):
            self.assertFalse(rt.is_youtube_url(url), url)


class TestFindingIt(unittest.TestCase):
    def test_it_is_found_on_the_given_path(self):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        path = os.path.join(directory, 'yt-dlp')
        open(path, 'w').close()
        os.chmod(path, 0o755)
        self.assertEqual(rt.find_ytdlp({'PATH': directory}), path)

    def test_missing_is_an_error_that_says_how_to_install_it(self):
        with self.assertRaises(ValueError) as caught:
            rt.find_ytdlp({'PATH': tempfile.gettempdir() + '/nowhere'})
        self.assertEqual(str(caught.exception), 'yt-dlp is not installed (sudo xbps-install yt-dlp)')

    def test_error_text_is_the_last_error_line_without_its_prefix(self):
        output = 'WARNING: a\nERROR: [youtube] abc: first\nmore\nERROR: [youtube] abc: Video unavailable\ntrailing chatter\n'
        self.assertEqual(rt._error_text(output), 'abc: Video unavailable')
        self.assertEqual(rt._error_text('ERROR: plain message'), 'plain message')
        self.assertEqual(rt._error_text('only chatter\nlast line'), 'last line')
        self.assertEqual(rt._error_text(''), 'yt-dlp failed')
        self.assertEqual(len(rt._error_text('ERROR: ' + 'x' * 1000)), 300)


class TestMpvYtdlOptions(unittest.TestCase):
    """What mpv's yt-dlp hook is asked for when a podcast is streamed: what a download asks for, and `ytdlp=` over it."""

    def options(self, extra=(), screen=None):
        pairs, left_out = rt.mpv_ytdl_options(extra, screen)
        return dict(pairs), left_out

    def test_it_asks_for_what_a_download_asks_for_the_best_video_no_taller_than_the_screen_and_the_subtitles(self):
        pairs, left_out = rt.mpv_ytdl_options((), (1920, 720))
        self.assertEqual(pairs, [('format-sort', 'res:720'), ('write-subs', ''), ('write-auto-subs', ''), ('sub-langs', 'en.*,-live_chat')])
        self.assertEqual(left_out, [])
        self.assertEqual(self.options()[0]['format-sort'], 'res:1080')  # no screen: 1080, as for a download

    def test_the_options_of_the_owner_come_later_and_win_for_the_names_they_set(self):
        pairs, _ = rt.mpv_ytdl_options(['--sub-langs', 'en,ro', '-S', 'res:480'], (1920, 1080))
        self.assertEqual([p for p in pairs if p[0] == 'sub-langs'], [('sub-langs', 'en,ro')])
        self.assertEqual([p for p in pairs if p[0] == 'format-sort'], [('format-sort', 'res:480')])
        self.assertIn(('write-auto-subs', ''), pairs)  # what they did not set stays

    def test_the_three_forms_of_a_long_option_and_a_flag(self):
        pairs, left_out = rt.mpv_ytdl_options(['--cookies-from-browser', 'firefox:default', '--proxy=http://p:3128', '--no-check-certificates',
                                               '--extractor-args', 'youtube:player_client=a,b'])
        self.assertEqual(pairs[4:], [('cookies-from-browser', 'firefox:default'), ('proxy', 'http://p:3128'), ('no-check-certificates', ''),
                                     ('extractor-args', 'youtube:player_client=a,b')])
        self.assertEqual(left_out, [])

    def test_a_repeated_option_is_given_as_often_as_it_was_set(self):
        pairs, _ = rt.mpv_ytdl_options(['--extractor-args', 'a:b=1', '--extractor-args', 'c:d=2'])
        self.assertEqual([p for p in pairs if p[0] == 'extractor-args'], [('extractor-args', 'a:b=1'), ('extractor-args', 'c:d=2')])

    def test_short_options_of_the_table_become_their_long_names(self):
        pairs, left_out = rt.mpv_ytdl_options(['-f', 'bv*+ba', '-4', '-r', '2M', '-N', '4'])
        self.assertEqual(pairs[4:], [('format', 'bv*+ba'), ('force-ipv4', ''), ('limit-rate', '2M'), ('concurrent-fragments', '4')])
        self.assertEqual(left_out, [])

    def test_a_short_option_that_is_not_in_the_table_is_left_out_with_its_value_and_only_it_is_named(self):
        pairs, left_out = rt.mpv_ytdl_options(['-X', 'secret-password', '--proxy', 'http://p', '-Z'])
        self.assertEqual(left_out, ['-X', '-Z'])
        self.assertEqual(pairs[4:], [('proxy', 'http://p')])
        self.assertNotIn('secret-password', str(left_out) + str(pairs))

    def test_a_stray_word_is_left_out_and_not_named(self):
        pairs, left_out = rt.mpv_ytdl_options(['stray', '--proxy', 'http://p'])
        self.assertEqual((pairs[4:], left_out), ([('proxy', 'http://p')], ['(a word that is no option)']))

    def test_a_bare_double_dash_is_no_option(self):
        self.assertEqual(rt.mpv_ytdl_options(['--'])[1], ['--'])


class TestListing(FakeCase):
    PLAYLIST = 'https://www.youtube.com/playlist?list=PL1'
    CHANNEL = 'https://www.youtube.com/@Chan/videos'

    def list(self, url, entries=None, **top):
        data = {'_type': 'playlist', 'title': 'The Playlist'}
        if entries is not None:
            data['entries'] = entries
        data.update(top)
        self.answer(url, data)
        return rt.list_ytdlp(url)

    def test_a_playlist_keeps_its_own_order(self):
        title, episodes = self.list(self.PLAYLIST, [video('a'), video('b'), video('c')])
        self.assertEqual(title, 'The Playlist')
        self.assertEqual([e['id'] for e in episodes], ['a', 'b', 'c'])
        self.assertEqual(episodes[0], {'id': 'a', 'title': 'Video a', 'date': '', 'url': 'https://www.youtube.com/watch?v=a'})

    def test_a_channel_tab_is_turned_around_to_oldest_first(self):
        _, episodes = self.list(self.CHANNEL, [video('new'), video('mid'), video('old')])
        self.assertEqual([e['id'] for e in episodes], ['old', 'mid', 'new'])

    def test_every_kind_of_channel_address_counts_as_a_channel(self):
        for url in ('https://www.youtube.com/@Chan', 'https://www.youtube.com/channel/UCabc/videos',
                    'https://www.youtube.com/c/Chan/streams', 'https://www.youtube.com/user/Chan'):
            _, episodes = self.list(url, [video('new'), video('old')])
            self.assertEqual([e['id'] for e in episodes], ['old', 'new'], url)

    def test_dates_come_from_the_upload_date_or_the_timestamp(self):
        _, episodes = self.list(self.PLAYLIST, [video('a', upload_date='20210203'), video('b', timestamp=1612310400),
                                                video('c', release_timestamp=1612310400), video('d', upload_date='soon'), video('e')])
        self.assertEqual([e['date'] for e in episodes], ['2021-02-03', '2021-02-03', '2021-02-03', '', ''])

    def test_the_watch_page_is_preferred_and_a_bare_youtube_id_becomes_one(self):
        _, episodes = self.list(self.PLAYLIST, [
            video('a', webpage_url='https://www.youtube.com/watch?v=a&list=PL1'),
            {'ie_key': 'Youtube', 'id': 'b', 'url': 'b', 'title': 'Bare'},
            {'ie_key': 'Vimeo', 'id': 'c', 'url': 'c', 'title': 'Not usable'},
            {'id': 'd', 'title': 'No url'}, {'url': 'https://x/y', 'title': 'No id'}])
        self.assertEqual([e['url'] for e in episodes],
                         ['https://www.youtube.com/watch?v=a&list=PL1', 'https://www.youtube.com/watch?v=b'])

    def test_videos_that_cannot_be_downloaded_are_left_out(self):
        _, episodes = self.list(self.PLAYLIST, [
            video('ok'), video('p', '[Private video]'), video('d', '[deleted video]'), video('live', live_status='is_live'),
            video('soon', live_status='is_upcoming'), video('past', live_status='was_live'),
            video('priv', availability='private'), video('login', availability='needs_auth'),
            video('members', availability='subscriber_only'), video('pay', availability='premium_only'),
            video('public', availability='public')])
        self.assertEqual([e['id'] for e in episodes], ['ok', 'past', 'public'])

    def test_a_youtube_video_with_no_title_yet_is_left_out_until_it_has_one(self):
        untitled = video('none')
        del untitled['title']
        hidden = [untitled, dict(video('null'), title=None), dict(video('blank'), title=''), dict(video('spaces'), title='  '),
                  dict(video('same'), title='same'), {'ie_key': 'Youtube', 'id': 'bare', 'url': 'bare'}]
        _, episodes = self.list(self.PLAYLIST, [video('ok'), *hidden])
        self.assertEqual([e['id'] for e in episodes], ['ok'])
        _, episodes = self.list(self.PLAYLIST, [video('ok'), *(dict(entry, title=f'Now {entry["id"]}') for entry in hidden)])
        self.assertEqual([(e['id'], e['title']) for e in episodes],
                         [('ok', 'Video ok'), ('none', 'Now none'), ('null', 'Now null'), ('blank', 'Now blank'),
                          ('spaces', 'Now spaces'), ('same', 'Now same'), ('bare', 'Now bare')])

    def test_an_entry_of_another_site_with_no_title_keeps_its_id_as_the_title(self):
        _, episodes = self.list(self.PLAYLIST, [{'id': 'v1', 'url': 'https://vimeo.com/1'},
                                                {'id': 'v2', 'url': 'https://vimeo.com/2', 'title': 'v2'}])
        self.assertEqual([(e['id'], e['title']) for e in episodes], [('v1', 'v1'), ('v2', 'v2')])

    def test_a_single_youtube_video_with_no_title_yet_is_nothing(self):
        url = 'https://www.youtube.com/watch?v=abc'
        self.answer(url, {'id': 'abc', 'webpage_url': url})
        self.assertEqual(rt.list_ytdlp(url)[1], [])

    def test_a_video_in_two_places_is_listed_once(self):
        _, episodes = self.list(self.PLAYLIST, [video('a'), video('a', 'Again'), video('b')])
        self.assertEqual([(e['id'], e['title']) for e in episodes], [('a', 'Video a'), ('b', 'Video b')])

    def test_names_fall_back(self):
        self.answer(self.PLAYLIST, {'entries': [video('a', title=None)], 'uploader': 'The Uploader'})
        self.answer(self.PLAYLIST, {'entries': [{'id': 'a', 'url': 'https://example.com/a'}], 'uploader': 'The Uploader'})
        title, episodes = rt.list_ytdlp(self.PLAYLIST)
        self.assertEqual((title, episodes[0]['title']), ('The Uploader', 'a'))
        self.answer(self.PLAYLIST, {'entries': [], 'channel': 'The Channel'})
        self.assertEqual(rt.list_ytdlp(self.PLAYLIST)[0], 'The Channel')
        self.answer(self.PLAYLIST, {'entries': []})
        self.assertEqual(rt.list_ytdlp(self.PLAYLIST)[0], self.PLAYLIST)

    def test_an_empty_playlist_has_no_episodes(self):
        self.assertEqual(self.list(self.PLAYLIST, [])[1], [])

    def test_junk_in_the_entries_is_ignored(self):
        _, episodes = self.list(self.PLAYLIST, [None, 'text', 5, [], video('a')])
        self.assertEqual([e['id'] for e in episodes], ['a'])

    def test_a_single_video_is_one_episode(self):
        url = 'https://www.youtube.com/watch?v=abc'
        self.answer(url, {'id': 'abc', 'title': 'A Movie', 'webpage_url': url, 'upload_date': '20200102'})
        title, episodes = rt.list_ytdlp(url)
        self.assertEqual(title, 'A Movie')
        self.assertEqual(episodes, [{'id': 'abc', 'title': 'A Movie', 'date': '2020-01-02', 'url': url}])

    def test_a_single_video_that_is_live_is_nothing(self):
        url = 'https://www.youtube.com/watch?v=abc'
        self.answer(url, {'id': 'abc', 'title': 'Live now', 'webpage_url': url, 'live_status': 'is_live'})
        self.assertEqual(rt.list_ytdlp(url)[1], [])

    TABS = 'https://www.youtube.com/@StarTalk/podcasts'

    def playlist_entry(self, number):
        return {'_type': 'url', 'ie_key': 'YoutubeTab', 'id': f'PL{number}', 'title': f'Show {number}',
                'url': f'https://www.youtube.com/playlist?list=PL{number}'}

    def test_the_shows_in_a_podcasts_tab_are_opened_and_their_episodes_used(self):
        self.answer(self.TABS, {'_type': 'playlist', 'title': 'StarTalk - Podcasts',
                                'entries': [self.playlist_entry(1), video('stray'), self.playlist_entry(2)]})
        self.answer('https://www.youtube.com/playlist?list=PL1', {'entries': [video('a'), video('b')]})
        self.answer('https://www.youtube.com/playlist?list=PL2', {'entries': [video('b'), video('c')]})
        title, episodes = rt.list_ytdlp(self.TABS)
        self.assertEqual(title, 'StarTalk - Podcasts')
        self.assertEqual([e['id'] for e in episodes], ['a', 'b', 'stray', 'c'])  # tab order, not turned around, no repeats
        self.assertEqual([c[-1] for c in self.calls()],
                         [self.TABS, 'https://www.youtube.com/playlist?list=PL1', 'https://www.youtube.com/playlist?list=PL2'])

    def test_a_show_that_cannot_be_read_does_not_lose_the_others(self):
        self.answer(self.TABS, {'entries': [self.playlist_entry(1), self.playlist_entry(2)]})
        self.answer('https://www.youtube.com/playlist?list=PL1', {'error': 'Playlist does not exist'})
        self.answer('https://www.youtube.com/playlist?list=PL2', {'entries': [video('c')]})
        self.assertEqual([e['id'] for e in rt.list_ytdlp(self.TABS)[1]], ['c'])

    def test_playlists_within_those_playlists_are_not_followed(self):
        self.answer(self.TABS, {'entries': [self.playlist_entry(1)]})
        self.answer('https://www.youtube.com/playlist?list=PL1', {'entries': [self.playlist_entry(9), video('a')]})
        self.assertEqual([e['id'] for e in rt.list_ytdlp(self.TABS)[1]], ['a'])
        self.assertEqual(len(self.calls()), 2)

    def test_only_so_many_shows_are_opened(self):
        entries = [self.playlist_entry(n) for n in range(rt.MAX_PLAYLISTS + 3)]
        self.answer(self.TABS, {'entries': entries})
        for n in range(rt.MAX_PLAYLISTS + 3):
            self.answer(f'https://www.youtube.com/playlist?list=PL{n}', {'entries': [video(f'v{n}')]})
        _, episodes = rt.list_ytdlp(self.TABS)
        self.assertEqual(len(episodes), rt.MAX_PLAYLISTS)
        self.assertEqual(len(self.calls()), rt.MAX_PLAYLISTS + 1)

    def test_a_nested_entry_is_recognised_by_its_type_or_its_address(self):
        self.answer(self.TABS, {'entries': [
            {'_type': 'playlist', 'id': 'X', 'title': 'by type', 'url': 'https://www.youtube.com/playlist?list=X'},
            {'id': 'Y', 'title': 'by address', 'url': 'https://www.youtube.com/playlist?list=Y'}]})
        self.answer('https://www.youtube.com/playlist?list=X', {'entries': [video('x1')]})
        self.answer('https://www.youtube.com/playlist?list=Y', {'entries': [video('y1')]})
        self.assertEqual([e['id'] for e in rt.list_ytdlp(self.TABS)[1]], ['x1', 'y1'])

    def test_the_command_lists_without_touching_the_videos(self):
        self.list(self.PLAYLIST, [video('a')])
        command = self.calls()[0]
        self.assertEqual(command, ['--flat-playlist', '--dump-single-json', '--no-warnings', '--extractor-args',
                                   'youtubetab:approximate_date', '--', self.PLAYLIST])

    def test_extra_arguments_come_before_the_url_and_after_the_defaults(self):
        self.answer(self.PLAYLIST, {'entries': []})
        rt.list_ytdlp(self.PLAYLIST, ['--cookies-from-browser', 'firefox'])
        command = self.calls()[0]
        self.assertEqual(command[-4:], ['--cookies-from-browser', 'firefox', '--', self.PLAYLIST])
        self.assertLess(command.index('--flat-playlist'), command.index('--cookies-from-browser'))

    def test_a_url_that_looks_like_an_option_cannot_be_one(self):
        self.answer('--exec=evil', {'entries': []})
        rt.list_ytdlp('--exec=evil')
        self.assertEqual(self.calls()[0][-2:], ['--', '--exec=evil'])

    def test_a_failure_gives_ytdlps_reason(self):
        self.answer(self.PLAYLIST, {'error': '[youtube:tab] PL1: The playlist does not exist.'})
        with self.assertRaises(ValueError) as caught:
            rt.list_ytdlp(self.PLAYLIST)
        self.assertEqual(str(caught.exception), 'PL1: The playlist does not exist.')

    def test_an_unsupported_site_is_reported(self):
        with self.assertRaises(ValueError) as caught:
            rt.list_ytdlp('https://nowhere.example/x')
        self.assertEqual(str(caught.exception), 'Unsupported URL: https://nowhere.example/x')

    def test_an_answer_that_is_not_json_is_reported(self):
        self.answer(self.PLAYLIST, 'garbage')
        with self.assertRaises(ValueError) as caught:
            rt.list_ytdlp(self.PLAYLIST)
        self.assertIn('not JSON', str(caught.exception))

    def test_no_answer_at_all_is_an_error(self):
        self.answer(self.PLAYLIST, 'empty')
        with self.assertRaises(ValueError):
            rt.list_ytdlp(self.PLAYLIST)

    def test_taking_too_long_is_reported(self):
        with mock.patch.object(rt.subprocess, 'run', side_effect=subprocess.TimeoutExpired('yt-dlp', 1)):
            with self.assertRaises(ValueError) as caught:
                rt.list_ytdlp(self.PLAYLIST)
        self.assertIn('too long', str(caught.exception))

    def test_without_ytdlp_the_listing_says_how_to_get_it(self):
        with mock.patch.dict(os.environ, {'PATH': tempfile.gettempdir() + '/nowhere'}), \
                mock.patch.object(rt.os.path, 'isdir', return_value=False):
            with self.assertRaises(ValueError) as caught:
                rt.list_ytdlp(self.PLAYLIST)
        self.assertIn('yt-dlp is not installed', str(caught.exception))


class TestDownloading(FakeCase):
    def setUp(self):
        super().setUp()
        self.base = os.path.join(self.dir, 'videos', 'Show', 'Show - 2020-01-02 - Episode')
        self.episode = {'id': 'abc', 'title': 'Episode', 'url': 'https://www.youtube.com/watch?v=abc'}

    def run_download(self, mode='ok', **kwargs):
        with mock.patch.dict(os.environ, {'FAKE_MODE': mode}):
            return rt.download_ytdlp(self.episode, self.base, **kwargs)

    def test_the_video_and_its_own_subtitles_are_returned(self):
        saved = self.run_download()
        self.assertEqual(saved['video'], self.base + '.mp4')
        self.assertEqual(saved['subs'], [self.base + '.en.srt', self.base + '.ro.vtt'])  # not the thumbnail, not another episode's
        self.assertTrue(os.path.isfile(saved['video']))

    def test_the_folder_is_made(self):
        self.assertFalse(os.path.exists(os.path.dirname(self.base)))
        self.run_download()
        self.assertTrue(os.path.isdir(os.path.dirname(self.base)))

    def test_an_episode_without_subtitles_has_an_empty_list(self):
        self.assertEqual(self.run_download('nosubs')['subs'], [])

    def test_nothing_of_yt_dlps_is_left_open_when_the_download_is_done(self):
        with watched_children() as children:
            self.run_download()
        self.assertGreaterEqual(len(children), 1)
        self.assertEqual(open_pipes(children), [])

    def test_nothing_of_yt_dlps_is_left_open_when_the_download_is_cancelled(self):
        with watched_children() as children, self.assertRaises(rt.DownloadCancelled):
            self.run_download('slow', cancelled=lambda: True)
        self.assertGreaterEqual(len(children), 1)
        self.assertEqual(open_pipes(children), [])

    def test_the_command(self):
        self.run_download()
        command = self.calls()[0]
        self.assertEqual(command[-2:], ['--', self.episode['url']])
        self.assertEqual(command[command.index('-o') + 1], self.base + '.%(ext)s')
        for expected in ('--write-subs', '--no-playlist', '--newline', '--no-simulate', '--progress'):
            self.assertIn(expected, command)
        self.assertEqual(command[command.index('-S') + 1], 'res:1080')
        self.assertEqual(command[command.index('--sub-langs') + 1], 'en.*,-live_chat')
        self.assertEqual(command[command.index('--sub-format') + 1], 'srt/vtt/best')
        self.assertIn('YTDLP_PROGRESS %(progress.downloaded_bytes)s', command[command.index('--progress-template') + 1])
        self.assertTrue(command[command.index('--progress-template') + 1].endswith('%(progress.filename)s'))
        self.assertIn('YTDLP_FILE %(filepath)s', command[command.index('--print') + 1])

    def run_auto(self, auto, **kwargs):
        with mock.patch.dict(os.environ, {'FAKE_AUTO': auto}):
            return self.run_download('nosubs', **kwargs)

    def test_an_episode_with_subtitles_is_downloaded_in_one_run(self):
        self.run_download()
        self.assertEqual(len(self.calls()), 1)

    def test_an_episode_without_subtitles_gets_its_auto_generated_captions_from_a_second_run(self):
        saved = self.run_auto('ok')
        self.assertEqual(saved['video'], self.base + '.mp4')
        self.assertEqual(saved['subs'], [self.base + '.en.srt'])
        self.assertEqual(len(self.calls()), 2)
        command = self.calls()[1]
        for expected in ('--skip-download', '--write-auto-subs', '--ignore-errors'):
            self.assertIn(expected, command)
        self.assertEqual(command[command.index('--sub-langs') + 1], 'en.*,-live_chat')
        self.assertEqual(command[command.index('-o') + 1], self.base + '.%(ext)s')
        self.assertEqual(command[-2:], ['--', self.episode['url']])

    def test_the_second_run_takes_the_ytdlp_setting_too(self):
        self.run_auto('ok', extra_args=['--sub-langs', 'en,ro'])
        command = self.calls()[1]
        self.assertGreater(command.index('en,ro'), command.index('en.*,-live_chat'))

    def test_an_episode_nobody_has_captions_for_ends_with_none(self):
        saved = self.run_auto('none')
        self.assertEqual(saved['subs'], [])
        self.assertEqual(len(self.calls()), 2)

    def test_captions_that_are_turned_away_do_not_fail_the_episode(self):
        saved = self.run_auto('refused')
        self.assertEqual(saved['video'], self.base + '.mp4')
        self.assertEqual(saved['subs'], [self.base + '.en.srt'])  # what was written before the refusal stays

    def test_why_captions_were_not_saved_goes_to_the_debug_log(self):
        with mock.patch.object(rt, '_log') as log:
            self.run_auto('refused')
        self.assertIn('429', log.call_args[0][0])

    def test_a_cancel_stops_the_second_run_and_keeps_the_video(self):
        started = time.monotonic()
        saved = self.run_auto('slow', cancelled=lambda: len(self.calls()) > 1)  # true once the second run has started
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(saved['video'], self.base + '.mp4')
        self.assertEqual(saved['subs'], [])

    def test_a_second_run_that_takes_too_long_is_stopped(self):
        started = time.monotonic()
        with mock.patch.object(rt, 'AUTO_SUBS_TIMEOUT_SECONDS', 1):
            saved = self.run_auto('slow')
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(saved['video'], self.base + '.mp4')

    def test_extra_arguments_follow_the_defaults_so_they_win(self):
        self.run_download(extra_args=['-S', 'res:480', '--sub-langs', 'en,ro'])
        command = self.calls()[0]
        self.assertGreater(len(command) - command[::-1].index('res:480') - 1, command.index('res:1080'))
        self.assertGreater(command.index('en,ro'), command.index('en.*,-live_chat'))
        self.assertEqual(command[-2:], ['--', self.episode['url']])

    def test_progress_is_reported_as_bytes_and_a_total(self):
        seen = []
        self.run_download(progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(seen, [(250, 1000), (500, 1000), (1000, 1000)])

    def test_a_subtitles_own_progress_is_not_shown_as_the_videos(self):
        seen = []
        self.run_download(progress=lambda done, total: seen.append((done, total)))
        self.assertNotIn((44, 44), seen)  # the .srt line comes first in the fake, as it does in the real yt-dlp

    def test_an_estimated_total_is_used_when_the_exact_one_is_not_known_and_unknown_numbers_are_skipped(self):
        seen = []
        self.run_download('variants', progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(seen, [(100, 2000), (50, None), (7, None)])

    def test_a_failure_gives_ytdlps_reason_and_nothing_else(self):
        with self.assertRaises(ValueError) as caught:
            self.run_download('fail')
        self.assertEqual(str(caught.exception), 'abc: Video unavailable. This video is private')

    def test_finishing_without_saying_where_the_file_is_an_error(self):
        with self.assertRaises(ValueError) as caught:
            self.run_download('nofile')
        self.assertIn('finished without saving a file', str(caught.exception))

    def test_cancelling_stops_yt_dlp_quickly(self):
        started = time.monotonic()
        with self.assertRaises(rt.DownloadCancelled):
            self.run_download('slow', cancelled=lambda: True)
        self.assertLess(time.monotonic() - started, 10)  # the fake would otherwise sleep for 30 seconds

    def test_without_ytdlp_the_download_says_how_to_get_it(self):
        with mock.patch.dict(os.environ, {'PATH': tempfile.gettempdir() + '/nowhere'}), \
                mock.patch.object(rt.os.path, 'isdir', return_value=False):
            with self.assertRaises(ValueError) as caught:
                rt.download_ytdlp(self.episode, self.base)
        self.assertIn('yt-dlp is not installed', str(caught.exception))


class TestDownloadingAudio(FakeCase):
    def setUp(self):
        super().setUp()
        self.base = os.path.join(self.dir, 'Music', 'Mix', 'Band - Song')
        self.url = 'https://www.youtube.com/watch?v=abc'

    def run_download(self, mode='ok', ffmpeg=True, **kwargs):
        real_which = shutil.which
        with mock.patch.dict(os.environ, {'FAKE_MODE': mode}), \
                mock.patch.object(shutil, 'which', side_effect=lambda name, *a, **k: ('/usr/bin/ffmpeg' if ffmpeg else None) if name == 'ffmpeg'
                                  else real_which(name, *a, **k)):
            return rt.download_ytdlp_audio(self.url, self.base, **kwargs)

    def test_the_path_of_the_file_is_returned_and_its_folder_is_made(self):
        self.assertFalse(os.path.exists(os.path.dirname(self.base)))
        path = self.run_download()
        self.assertEqual(path, self.base + '.mp4')
        self.assertTrue(os.path.isfile(path))

    def test_the_command_asks_for_the_best_audio_with_the_tags_and_no_subtitles_or_video_size(self):
        self.run_download(extra_args=['--cookies-from-browser', 'firefox'])
        command = self.calls()[0]
        self.assertEqual(command[-2:], ['--', self.url])
        self.assertEqual(command[command.index('-f') + 1], 'bestaudio/best')
        self.assertEqual(command[command.index('-o') + 1], self.base + '.%(ext)s')
        for expected in ('--embed-metadata', '--no-playlist', '--newline', '--no-simulate', '--progress'):
            self.assertIn(expected, command)
        for unwanted in ('--write-subs', '-S'):
            self.assertNotIn(unwanted, command)
        self.assertLess(command.index('--no-warnings'), command.index('--cookies-from-browser'))  # the config's arguments come later and win

    def test_without_ffmpeg_the_tags_are_not_asked_for_because_yt_dlp_would_fail_after_saving_the_file(self):
        self.run_download(ffmpeg=False)
        command = self.calls()[0]
        self.assertNotIn('--embed-metadata', command)
        self.assertIn('bestaudio/best', command)

    def test_progress_is_reported(self):
        seen = []
        self.run_download(progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(seen[-1], (1000, 1000))

    def test_a_failure_says_why(self):
        with self.assertRaises(ValueError) as caught:
            self.run_download('fail')
        self.assertIn('Video unavailable', str(caught.exception))

    def test_a_download_that_is_cancelled_ends_at_once(self):
        started = time.monotonic()
        with self.assertRaises(rt.DownloadCancelled):
            self.run_download('slow', cancelled=lambda: True)
        self.assertLess(time.monotonic() - started, 10)

    def test_a_run_that_saves_no_file_is_an_error(self):
        with self.assertRaises(ValueError):
            self.run_download('nofile')


@unittest.skipUnless(shutil.which('yt-dlp') and shutil.which('ffmpeg'), 'yt-dlp and ffmpeg are not installed')
class TestAudioWithTheRealYtDlp(unittest.TestCase):
    """The real binary against a local web server that has one song (made with ffmpeg: a second of a tone)."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.dir, ignore_errors=True)
        song = os.path.join(cls.dir, 'song.mp3')
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1', song], check=True)
        body = open(song, 'rb').read()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path != '/song.mp3':
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'audio/mpeg')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        cls.body = body
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=lambda: cls.server.serve_forever(poll_interval=0.01), daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        cls.url = f'http://127.0.0.1:{cls.server.server_port}/song.mp3'

    def test_the_song_is_saved_as_the_site_has_it_with_tags_and_progress_comes_through(self):
        base = os.path.join(self.dir, 'Mix', 'Band - Song')
        seen = []
        path = rt.download_ytdlp_audio(self.url, base, lambda done, total: seen.append((done, total)))
        self.assertEqual(path, base + '.mp3')  # no re-encoding: the container stays what it was
        tags = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format_tags', '-of', 'default=nw=1', path],
                              capture_output=True, text=True).stdout
        self.assertIn('TAG:title=song', tags)  # --embed-metadata wrote what yt-dlp knows of it
        self.assertTrue(seen)
        self.assertEqual(seen[-1][0], len(self.body))

    def test_the_artist_and_title_the_popup_shows_are_the_tags(self):
        artist, song = 'AC\\DC: 100% \'Live\'', '-Track \\1 (%(id)s): é'
        path = rt.download_ytdlp_audio(self.url, os.path.join(self.dir, 'Mix', 'tagged'), tags=(artist, song))
        tags = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format_tags', '-of', 'json', path],
                              capture_output=True, text=True, encoding='utf-8').stdout
        found = json.loads(tags)['format']['tags']
        self.assertEqual((found['artist'], found['title']), (artist, song))

    def test_a_song_that_is_not_there_is_an_error_with_a_reason(self):
        with self.assertRaises(ValueError) as caught:
            rt.download_ytdlp_audio(self.url.replace('song.mp3', 'missing.mp3'), os.path.join(self.dir, 'x', 'y'))
        self.assertTrue(str(caught.exception))

class RealPage:
    """A web page with a video and two subtitle tracks, which yt-dlp's generic
    extractor reads, so the real binary can be run without the internet."""

    def __init__(self):
        routes = {
            '/page.html': ('text/html', b'<html><head><title>A Local Movie</title></head><body>'
                           b'<video controls src="/clip.mp4">'
                           b'<track kind="subtitles" srclang="en" label="English" src="/en.vtt">'
                           b'<track kind="subtitles" srclang="ro" label="Romanian" src="/ro.vtt"></video></body></html>'),
            '/clip.mp4': ('video/mp4', b'not really a video but yt-dlp does not look inside' * 100),
            '/en.vtt': ('text/vtt', b'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello\n'),
            '/ro.vtt': ('text/vtt', b'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nSalut\n'),
        }

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                route = routes.get(self.path.split('?')[0])
                if not route:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header('Content-Type', route[0])
                self.send_header('Content-Length', str(len(route[1])))
                self.end_headers()
                self.wfile.write(route[1])

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_port}/page.html'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@unittest.skipUnless(shutil.which('yt-dlp'), 'yt-dlp is not installed')
class TestWithTheRealYtDlp(unittest.TestCase):
    """The real binary against a local page (each run of it takes a second or two,
    so the page is listed once for the whole class)."""

    @classmethod
    def setUpClass(cls):
        cls.page = RealPage()
        cls.addClassCleanup(cls.page.close)
        cls.dir = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.dir, ignore_errors=True)
        cls.title, cls.episodes = rt.list_ytdlp(cls.page.url)

    def test_a_page_with_a_video_is_listed_as_one_episode(self):
        self.assertEqual(len(self.episodes), 1)
        episode = self.episodes[0]
        self.assertTrue(episode['id'])
        self.assertEqual(episode['url'], self.page.url)
        self.assertTrue(self.title)

    def test_the_video_and_its_english_subtitles_are_downloaded(self):
        base = os.path.join(self.dir, 'Show', 'Show - Movie')
        seen = []
        saved = rt.normalize_saved(rt.download_ytdlp(self.episodes[0], base, lambda d, t: seen.append((d, t)), lambda: False))
        self.assertEqual(saved['video'], base + '.mp4')
        self.assertGreater(os.path.getsize(saved['video']), 1000)
        self.assertEqual(saved['subs'], [base + '.en.vtt'])  # the default asks for English only
        with open(saved['subs'][0]) as f:
            self.assertIn('Hello', f.read())
        self.assertTrue(seen)  # progress comes through, though yt-dlp is quiet because of --print
        self.assertEqual(seen[-1][0], os.path.getsize(saved['video']))

    def test_other_languages_come_with_the_extra_arguments(self):
        base = os.path.join(self.dir, 'Other', 'Other - Movie')
        saved = rt.download_ytdlp(self.episodes[0], base, extra_args=['--sub-langs', 'en,ro'])
        self.assertEqual(saved['subs'], [base + '.en.vtt', base + '.ro.vtt'])

    def test_a_page_that_is_not_there_is_an_error_with_a_reason(self):
        with self.assertRaises(ValueError) as caught:
            rt.list_ytdlp(self.page.url.replace('page.html', 'missing.html'))
        self.assertTrue(str(caught.exception))


FAKE_YOUTUBE_PLUGIN = r'''
from yt_dlp.extractor.common import InfoExtractor


class FluxFakeIE(InfoExtractor):
    _VALID_URL = r'https?://127\.0\.0\.1:(?P<port>\d+)/video/(?P<id>\w+)'

    def _real_extract(self, url):
        port, ident = self._match_valid_url(url).group('port', 'id')
        site = f'http://127.0.0.1:{port}'
        track = lambda name: [{'url': f'{site}/{name}.vtt', 'ext': 'vtt'}]
        manual = {'en': track('manual-en')} if ident == 'manual' else {}
        auto = {'en': track('auto-en'), 'ro': track('auto-ro')}
        if ident == 'refused':
            auto['en'] = track('refused-en')  # the server answers 429, as YouTube does for a caption it will not give
        if ident == 'ownrefused':  # a subtitle of its own that is turned away, beside one that is not
            manual = {'en': track('refused-en'), 'ro': track('manual-ro')}
        return {'id': ident, 'title': 'Episode', 'url': f'{site}/clip.mp4', 'ext': 'mp4',
                'subtitles': manual, 'automatic_captions': auto}


class FluxFakeListIE(InfoExtractor):
    """A YouTube playlist as the flat listing shows it: one video with its title, one its author has not made public yet."""
    _VALID_URL = r'https?://127\.0\.0\.1:(?P<port>\d+)/list'

    def _real_extract(self, url):
        watch = lambda ident: f'https://www.youtube.com/watch?v={ident}'
        return self.playlist_result([
            self.url_result(watch('pubvid00001'), 'Youtube', 'pubvid00001', 'Public episode'),
            self.url_result(watch('hidvid00002'), 'Youtube', 'hidvid00002')], 'flux-list', 'The Show')
'''


class FakeYouTube:
    """A local site and a yt-dlp plugin for it: `/video/manual` has an English subtitle of its own and auto-generated captions
    in English and Romanian, `/video/bare` the captions only, `/video/refused` captions of which the English one (the
    first yt-dlp asks for) is answered with 429. The real binary reads it, so what yt-dlp does with `--write-subs` and `--write-auto-subs` is not guessed."""

    def __init__(self, directory):
        package = os.path.join(directory, 'plugins', 'fake', 'yt_dlp_plugins', 'extractor')
        os.makedirs(package)
        with open(os.path.join(package, 'fluxfake.py'), 'w') as f:
            f.write(FAKE_YOUTUBE_PLUGIN)
        self.plugins = os.path.join(directory, 'plugins')

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                name = self.path.split('?')[0].lstrip('/')
                if name.startswith('refused'):
                    self.send_error(429)
                    return
                body = b'not really a video' * 100 if name == 'clip.mp4' else \
                    f'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n{name}\n'.encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True).start()
        self.site = f'http://127.0.0.1:{self.server.server_port}'

    def episode(self, ident):
        return {'id': ident, 'title': 'Episode', 'url': f'{self.site}/video/{ident}'}

    def listing(self):
        return f'{self.site}/list'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@unittest.skipUnless(shutil.which('yt-dlp'), 'yt-dlp is not installed')
class TestHiddenEpisodesWithTheRealYtDlp(unittest.TestCase):
    """What the real binary prints for a flat listing, read by `list_ytdlp`: a video that comes with no title is left out."""

    @classmethod
    def setUpClass(cls):
        help_text = subprocess.run([shutil.which('yt-dlp'), '--help'], capture_output=True, text=True).stdout
        if '--plugin-dirs' not in help_text:
            raise unittest.SkipTest('this yt-dlp takes no --plugin-dirs')
        cls.dir = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.dir, ignore_errors=True)
        cls.site = FakeYouTube(cls.dir)
        cls.addClassCleanup(cls.site.close)

    def test_a_video_the_listing_gives_no_title_is_not_an_episode_yet(self):
        title, episodes = rt.list_ytdlp(self.site.listing(), ['--plugin-dirs', self.site.plugins])
        self.assertEqual(title, 'The Show')
        self.assertEqual([(e['id'], e['title']) for e in episodes], [('pubvid00001', 'Public episode')])


@unittest.skipUnless(shutil.which('yt-dlp'), 'yt-dlp is not installed')
class TestAutoGeneratedCaptionsWithTheRealYtDlp(unittest.TestCase):
    """The real binary against a local stand-in for YouTube (see FakeYouTube), asked for English and Romanian, as the
    owner's `ytdlp=--sub-langs en,ro` does."""

    @classmethod
    def setUpClass(cls):
        help_text = subprocess.run([shutil.which('yt-dlp'), '--help'], capture_output=True, text=True).stdout
        if '--plugin-dirs' not in help_text:  # the stand-in for YouTube is a plugin; an old yt-dlp (2024.04) has no such option
            raise unittest.SkipTest('this yt-dlp takes no --plugin-dirs')
        cls.dir = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.dir, ignore_errors=True)
        cls.site = FakeYouTube(cls.dir)
        cls.addClassCleanup(cls.site.close)

    def download(self, ident):
        base = os.path.join(self.dir, ident, f'Show - {ident}')
        saved = rt.download_ytdlp(self.site.episode(ident), base,
                                  extra_args=['--plugin-dirs', self.site.plugins, '--sub-langs', 'en,ro'])
        self.assertTrue(os.path.isfile(saved['video']))
        return base, saved

    def text(self, path):
        with open(path) as f:
            return f.read()

    def test_an_episode_with_no_subtitle_of_its_own_gets_the_captions_in_both_languages(self):
        base, saved = self.download('bare')
        self.assertEqual(saved['subs'], [base + '.en.vtt', base + '.ro.vtt'])
        self.assertIn('auto-en', self.text(saved['subs'][0]))
        self.assertIn('auto-ro', self.text(saved['subs'][1]))

    def test_an_episode_with_a_subtitle_of_its_own_keeps_it_and_gets_no_captions(self):
        base, saved = self.download('manual')
        self.assertEqual(saved['subs'], [base + '.en.vtt'])
        self.assertIn('manual-en', self.text(saved['subs'][0]))

    def test_a_subtitle_of_its_own_that_is_turned_away_costs_the_episode_nothing(self):
        base, saved = self.download('ownrefused')  # the video came with it (checked in download)
        self.assertEqual(saved['subs'], [base + '.ro.vtt'])
        self.assertIn('manual-ro', self.text(base + '.ro.vtt'))

    def test_a_caption_that_is_turned_away_costs_the_episode_nothing_and_does_not_stop_the_next(self):
        base, saved = self.download('refused')  # the video came with it (checked in download)
        self.assertEqual(saved['subs'], [base + '.ro.vtt'])
        self.assertIn('auto-ro', self.text(saved['subs'][0]))


if __name__ == '__main__':
    unittest.main()
