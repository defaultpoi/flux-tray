import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import test_ytdlp
from facade import rt
from helpers import TmpConfigCase, isolate_media_caches


POD = 'https://example.com/pod.xml'
POD2 = 'https://example.com/pod2.xml'
YT = 'https://www.youtube.com/@SomeChannel'


def episode(episode_id, date='', title=None, url=None, ext='.mp3'):
    return {'id': episode_id, 'title': title or f'Episode {episode_id}', 'date': date,
            'url': url or f'http://h/{episode_id}.mp3', 'ext': ext}


def read(*episodes, title='Pod', etag=None, modified=None):
    return {'title': title, 'episodes': list(episodes), 'etag': etag, 'modified': modified}


class FileSite:
    """A local web server for one kind of file: the paths it has give their bytes, the others 404."""

    def __init__(self, files):
        self.files, self.requests = files, []
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                site.requests.append(self.path)
                body = site.files.get(self.path)
                if body is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Stub:
    """Everything the mixin does, on a store of its own; what is outside it (the connectivity probe, the Trash, the rows of
    the media accordion, the popover) is a mock."""

    def __init__(self, db):
        self.init_podcasts(rt.PodcastStore(db))
        self.popup = mock.MagicMock()
        self.popup.get_visible.return_value = False
        self.note_request_failure = mock.Mock()
        self._trash_episode_files = mock.Mock(return_value=True)
        self._media_rows_removed = mock.Mock(return_value=False)
        self._show_row_menu = mock.Mock()
        self.on_new_items = mock.Mock()


for _name, _value in vars(rt.PodcastsMixin).items():
    if not _name.startswith('__'):
        setattr(Stub, _name, _value)


class PodcastCase(unittest.TestCase):
    def setUp(self):
        isolate_media_caches(self)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.db = rt.Db(':memory:', rt.MIGRATIONS + rt.PODCAST_MIGRATIONS)
        self.addCleanup(self.db.close)
        self.sources = [(POD, 'Pod', None)]
        self.settings = {'path': self.dir, 'interval': 3600, 'ahead': 2, 'behind': None, 'sleep': 0, 'ytdlp': [], 'screen': None}
        self.idle = []
        self.mode = 'save'  # what `mode=` of [podcasts] says: most of these tests are of the files; TestStreaming sets 'stream'
        for name, value in (('load_podcast_sources', mock.Mock(side_effect=lambda: list(self.sources))),
                            ('podcast_mode', mock.Mock(side_effect=lambda: self.mode)),
                            ('load_media_settings', mock.Mock(side_effect=lambda: dict(self.settings))),
                            ('media_target_size', mock.Mock(return_value=None)),
                            ('leftover_media_sources', mock.Mock(return_value=[]))):
            patcher = mock.patch.object(rt, name, value)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(rt.GLib, 'idle_add', side_effect=lambda f, *a: self.idle.append((f, a)))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(rt.GLib, 'markup_escape_text', side_effect=lambda t: t.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.stub = Stub(self.db)
        self.addCleanup(self.stub.podcast_queue.cancel_group, POD)

    def queued(self, name):
        return [a for f, a in self.idle if f == getattr(self.stub, name)]

    def run_idle(self):
        """Runs what was handed to GLib.idle_add, as the main loop would; the mock that stood for the sound."""
        queued, self.idle[:] = list(self.idle), []
        with mock.patch.object(rt, 'play_notification_sound') as sound:
            for f, a in queued:
                f(*a)
        return sound

    def read_with(self, **by_source):
        """A reader that answers from {source: result or exception}; returns the mock."""
        def reader(source, extra_args=(), etag=None, modified=None):
            result = by_source[source]
            if isinstance(result, Exception):
                raise result
            return result
        patcher = mock.patch.object(rt, 'read_podcast', side_effect=reader)
        mocked = patcher.start()
        self.addCleanup(patcher.stop)
        return mocked

    def merge(self, url=POD, *episodes, title='Pod'):
        return self.stub.podcasts.merge(url, title, list(episodes))

    def settle(self):
        self.assertTrue(self.stub.podcast_queue.wait_idle(10), 'the download queue did not go idle')


class TestChecking(PodcastCase):
    def test_the_first_check_sets_the_baseline_and_announces_nothing(self):
        self.read_with(**{POD: read(episode('b', '2026-02-01'), episode('a', '2026-01-01'))})
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._check_podcasts()
        store = self.stub.podcasts
        self.assertEqual([e['id'] for e in store.next_unwatched(POD, 5)], ['b'])
        self.assertEqual(len(self.queued('_refresh_podcast_rows')), 1)
        self.assertEqual(self.queued('_on_podcasts_new'), [])
        self.stub._plan_podcast_downloads.assert_called_once_with()

    def test_a_new_episode_is_announced_by_a_sound_alone(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.read_with(**{POD: read(episode('b', '2026-02-01'), episode('a', '2026-01-01'))})
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._check_podcasts()
        self.assertEqual(len(self.queued('_on_podcasts_new')), 1)
        self.assertEqual(self.queued('_refresh_podcast_rows'), [])
        self.run_idle().assert_called_once_with()
        self.stub.on_new_items.assert_not_called()  # a podcast never opens the popup

    def test_the_sound_stays_quiet_over_a_fullscreen_mpv(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.read_with(**{POD: read(episode('b', '2026-02-01'), episode('a', '2026-01-01'))})
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._check_podcasts()
        with mock.patch.object(rt, 'is_mpv_fullscreen', return_value=True):
            self.run_idle().assert_not_called()

    def test_the_sound_is_one_however_many_podcasts_have_something_new(self):
        self.sources = [(POD, None, None), (POD2, None, None)]
        self.merge(POD, episode('a', '2026-01-01'))
        self.merge(POD2, episode('x', '2026-01-01'))
        self.read_with(**{POD: read(episode('b', '2026-02-01'), episode('a', '2026-01-01')),
                          POD2: read(episode('y', '2026-02-01'), episode('x', '2026-01-01'))})
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._check_podcasts()
        self.assertEqual(len(self.queued('_on_podcasts_new')), 1)

    def test_a_feed_that_has_not_changed_changes_nothing_and_is_no_error(self):
        self.merge(POD, episode('a', '2026-01-01'))
        reader = self.read_with(**{POD: None})
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._check_podcasts()
        self.assertEqual(self.stub.podcasts.counts(POD), (1, 0, 1))
        self.assertEqual(self.stub.podcast_errors, {})
        self.assertEqual(self.queued('_on_podcasts_new'), [])
        reader.assert_called_once()

    def test_what_the_last_read_said_is_asked_again_and_the_ytdlp_arguments_go_with_it(self):
        self.settings['ytdlp'] = ['-S', 'res:720']
        self.stub.podcasts.merge(POD, 'Pod', [episode('a', '2026-01-01')], etag='"v1"', modified='Mon, 01 Jun 2026 10:00:00 GMT')
        reader = self.read_with(**{POD: None})
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._check_podcasts()
        reader.assert_called_once_with(POD, ['-S', 'res:720'], '"v1"', 'Mon, 01 Jun 2026 10:00:00 GMT')

    def test_a_podcast_never_read_is_asked_with_nothing(self):
        reader = self.read_with(**{POD: read()})
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._check_podcasts()
        reader.assert_called_once_with(POD, [], None, None)

    def test_the_etag_of_a_read_is_kept_for_the_next_one(self):
        self.read_with(**{POD: read(episode('a', '2026-01-01'), etag='"v7"', modified='Tue, 02 Jun 2026 10:00:00 GMT')})
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._check_podcasts()
        self.assertEqual(self.stub.podcasts.info(POD)['etag'], '"v7"')

    def test_a_podcast_that_cannot_be_read_keeps_what_is_known_and_the_others_go_on(self):
        self.sources = [(POD, None, None), (POD2, None, None)]
        self.merge(POD, episode('a', '2026-01-01'))
        self.read_with(**{POD: OSError('offline'), POD2: read(episode('p', '2026-01-01'), title='Two')})
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._check_podcasts()
        self.stub.note_request_failure.assert_called_once_with()  # a network error may mean the connection is down
        self.assertEqual(self.stub.podcast_errors, {POD: 'OSError: offline'})
        self.assertEqual([e['id'] for e in self.stub.podcasts.episodes(POD)], ['a'])
        self.assertEqual([e['id'] for e in self.stub.podcasts.episodes(POD2)], ['p'])
        self.stub._plan_podcast_downloads.assert_called_once_with()

    def test_a_readers_own_complaint_is_shown_as_it_is_and_checks_the_network_like_any_failed_read(self):
        self.read_with(**{POD: ValueError('the server answered 404')})
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._check_podcasts()
        self.assertEqual(self.stub.podcast_errors, {POD: 'the server answered 404'})
        self.stub.note_request_failure.assert_called_once_with()

    def test_a_podcast_that_reads_again_loses_its_error(self):
        self.stub.podcast_errors[POD] = 'timed out'
        self.read_with(**{POD: read(episode('a', '2026-01-01'))})
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._check_podcasts()
        self.assertEqual(self.stub.podcast_errors, {})

    def test_a_feed_that_has_not_changed_loses_its_error_too(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.stub.podcast_errors[POD] = 'timed out'
        self.read_with(**{POD: None})
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._check_podcasts()
        self.assertEqual(self.stub.podcast_errors, {})

    def test_only_the_asked_for_podcasts_are_read(self):
        self.sources = [(POD, None, None), (POD2, None, None)]
        reader = self.read_with(**{POD: read(episode('a', '2026-01-01')), POD2: read(episode('x', '2026-01-01'))})
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._check_podcasts(only={POD2})
        self.assertEqual([c.args[0] for c in reader.call_args_list], [POD2])
        self.assertEqual(self.stub.podcasts.urls(), [POD2])

    def test_a_podcast_no_longer_in_the_config_is_not_read(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.sources = []
        reader = self.read_with()
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._check_podcasts()
        reader.assert_not_called()


class TestCheckRequests(PodcastCase):
    def test_a_full_check_is_skipped_while_another_runs(self):
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.stub.start_podcast_check()
            self.stub._podcast_pending_all = False  # the thread has taken the first request
            self.stub.start_podcast_check()
        thread.return_value.start.assert_called_once_with()
        self.assertFalse(self.stub._podcast_pending_all)  # skipped, not put off until the running one is done

    def test_a_check_of_particular_podcasts_is_queued_behind_the_running_one_not_lost(self):
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.stub.start_podcast_check()
            self.stub.start_podcast_check(only=[POD2])
        thread.return_value.start.assert_called_once_with()
        self.assertEqual(self.stub._podcast_pending, {POD2})

    def test_the_requested_checks_run_one_after_another_until_none_is_waiting(self):
        calls = []
        self.stub._podcast_checking = True
        self.stub._podcast_pending_all = True

        def check(only):
            calls.append(only)
            if len(calls) == 1:  # a request that comes in while the first runs
                self.stub.start_podcast_check(only=[POD2])
        self.stub._check_podcasts = check
        self.stub._check_podcasts_guarded()
        self.assertEqual(calls, [None, {POD2}])
        self.assertFalse(self.stub._podcast_checking)

    def test_a_check_that_dies_lets_the_next_one_start(self):
        self.stub._podcast_checking = True
        self.stub._podcast_pending_all = True
        self.stub._check_podcasts = mock.Mock(side_effect=RuntimeError('boom'))
        with self.assertRaises(RuntimeError):
            self.stub._check_podcasts_guarded()
        self.assertFalse(self.stub._podcast_checking)

    def test_the_first_check_waits_for_the_network_and_the_next_ones_rearm_the_timer_from_the_config(self):
        with mock.patch.object(rt, 'run_when_online') as online:
            self.assertFalse(self.stub.initial_podcast_check())
        online.assert_called_once_with(self.stub.start_podcast_check)
        self.stub.start_podcast_check = mock.Mock()
        with mock.patch.object(rt.GLib, 'timeout_add_seconds') as timer:
            self.assertFalse(self.stub.periodic_podcast_check())
        self.stub.start_podcast_check.assert_called_once_with()
        timer.assert_called_once_with(3600, self.stub.periodic_podcast_check)

    def test_a_new_podcast_in_the_config_is_read_at_once(self):
        self.sources = [(POD, None, None), (POD2, None, None)]
        self.stub._podcast_known = {POD}
        self.stub.start_podcast_check = mock.Mock()
        self.assertFalse(self.stub._podcast_config_changed())
        self.stub.start_podcast_check.assert_called_once_with(only=[POD2])
        self.assertEqual(self.stub._podcast_known, {POD, POD2})

    def test_a_change_that_adds_no_podcast_replans_the_downloads_and_redraws(self):
        self.stub._podcast_known = {POD}
        self.stub.start_podcast_check = mock.Mock()
        self.stub._plan_podcast_downloads = mock.Mock()
        self.stub._refresh_podcast_rows = mock.Mock()
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.stub._podcast_config_changed()
        self.stub.start_podcast_check.assert_not_called()
        thread.assert_called_once_with(target=self.stub._plan_podcast_downloads, daemon=True)
        self.stub._refresh_podcast_rows.assert_called_once_with()

    def test_a_burst_of_changes_makes_one_reaction(self):
        with mock.patch.object(rt.GLib, 'timeout_add', return_value=7) as add, \
                mock.patch.object(rt.GLib, 'source_remove') as remove:
            self.stub._on_podcast_config_event(None, None, None, None)
            self.stub._on_podcast_config_event(None, None, None, None)
        self.assertEqual(add.call_count, 2)
        remove.assert_called_once_with(7)


class TestNoticeOfTheNewSection(PodcastCase):
    def test_nothing_is_said_without_source_lines_left_in_media(self):
        self.assertEqual(self.stub.podcast_notice(), '')

    def test_one_line_left_is_named_and_says_where_to_move_it(self):
        self.leftover_media_sources.return_value = [('https://old.example/feed.xml', 'Old Pod')]
        text = self.stub.podcast_notice()
        self.assertIn('1 line is still in [movies]', text)
        self.assertIn('Old Pod', text)
        self.assertIn('[podcasts]', text)
        self.assertIn('Find', text)

    def test_a_line_without_a_name_is_named_by_its_address_and_many_are_counted(self):
        self.leftover_media_sources.return_value = [(f'https://old.example/{n}.xml', None if n == 0 else f'Pod {n}') for n in range(7)]
        text = self.stub.podcast_notice()
        self.assertIn('7 lines are still in [movies]', text)
        self.assertIn('https://old.example/0.xml, Pod 1, Pod 2, Pod 3 and 3 more', text)

    def test_it_is_written_to_the_log_once_until_the_lines_change(self):
        self.leftover_media_sources.return_value = [('https://old.example/feed.xml', 'Old Pod')]
        with mock.patch.object(rt, '_log') as log:
            self.stub.podcast_notice()
            self.stub.podcast_notice()
            self.assertEqual(log.call_count, 1)
            self.leftover_media_sources.return_value = []
            self.stub.podcast_notice()
            self.leftover_media_sources.return_value = [('https://old.example/feed.xml', 'Old Pod')]
            self.stub.podcast_notice()
        self.assertEqual(log.call_count, 2)


class TestPlanning(PodcastCase):
    def setUp(self):
        super().setUp()
        self.queue = mock.Mock()
        self.stub.podcast_queue = self.queue

    def jobs(self):
        return [job.key for call in self.queue.enqueue.call_args_list for job in call.args[0]]

    def test_the_next_unwatched_episodes_newest_first_are_wanted_up_to_ahead(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.merge(POD, episode('d', '2026-04-01'), episode('c', '2026-03-01'), episode('b', '2026-02-01'), episode('a', '2026-01-01'))
        self.stub._plan_podcast_downloads()
        self.assertEqual(self.jobs(), [(POD, 'd'), (POD, 'c')])

    def test_the_keep_of_a_podcast_wins_over_ahead_and_zero_downloads_nothing(self):
        self.sources = [(POD, 'Pod', 1), (POD2, 'Two', 0)]
        for url in (POD, POD2):
            self.merge(url, episode('a', '2026-01-01'))
            self.merge(url, episode('c', '2026-03-01'), episode('b', '2026-02-01'), episode('a', '2026-01-01'))
        self.stub._plan_podcast_downloads()
        self.assertEqual(self.jobs(), [(POD, 'c')])

    def test_ahead_zero_downloads_nothing_unless_the_podcast_has_a_keep(self):
        self.settings['ahead'] = 0
        self.sources = [(POD, 'Pod', None), (POD2, 'Two', 1)]
        for url in (POD, POD2):
            self.merge(url, episode('a', '2026-01-01'))
        self.stub._plan_podcast_downloads()
        self.assertEqual(self.jobs(), [(POD2, 'a')])

    def test_watched_episodes_are_not_wanted_and_the_next_ones_are(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.merge(POD, episode('c', '2026-03-01'), episode('b', '2026-02-01'), episode('a', '2026-01-01'))
        self.stub.podcasts.mark_watched(POD, 'c', 1.0)
        self.stub._plan_podcast_downloads()
        self.assertEqual(self.jobs(), [(POD, 'b'), (POD, 'a')])

    def test_an_episode_that_is_on_disk_is_not_queued(self):
        self.merge(POD, episode('a', '2026-01-01'))
        path = os.path.join(self.dir, 'a.mp3')
        open(path, 'wb').close()
        self.stub.podcasts.set_file(POD, 'a', path)
        self.stub._plan_podcast_downloads()
        self.assertEqual(self.jobs(), [])

    def test_a_file_that_was_taken_away_is_downloaded_again(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.stub.podcasts.set_file(POD, 'a', os.path.join(self.dir, 'gone.mp3'))
        self.stub._plan_podcast_downloads()
        self.assertEqual(self.jobs(), [(POD, 'a')])

    def test_a_file_that_is_there_under_the_name_it_would_get_is_taken_not_downloaded(self):
        self.merge(POD, episode('a', '2026-01-01', title='Hello'))
        folder = os.path.join(self.dir, 'Pod')
        os.makedirs(folder)
        path = os.path.join(folder, 'Pod - 2026-01-01 - Hello.mp3')
        open(path, 'wb').close()
        self.stub._plan_podcast_downloads()
        self.assertEqual(self.jobs(), [])
        self.assertEqual(self.stub.podcasts.episode(POD, 'a')['video'], path)

    def test_a_podcast_not_read_yet_is_ignored(self):
        self.stub._plan_podcast_downloads()
        self.queue.enqueue.assert_not_called()

    def test_a_podcast_that_left_the_config_is_ignored(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.sources = []
        self.stub._plan_podcast_downloads()
        self.queue.enqueue.assert_not_called()

    def test_every_job_is_of_its_podcast_so_that_all_of_them_can_be_cancelled_at_once(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.stub._plan_podcast_downloads()
        self.assertEqual([job.group for call in self.queue.enqueue.call_args_list for job in call.args[0]], [POD])


class TestDownloading(PodcastCase):
    def setUp(self):
        super().setUp()
        self.site = FileSite({'/a.mp3': b'audio-a', '/b.mp3': b'audio-b'})
        self.addCleanup(self.site.close)

    def run_job(self, url, episode_id):
        self.stub.podcast_queue.enqueue([self.stub._podcast_job(url, episode_id)])
        self.settle()

    def test_a_feed_episode_is_saved_in_a_folder_of_the_podcast_under_its_date_and_title(self):
        self.merge(POD, episode('a', '2026-03-01', title='Pod: Hello', url=self.site.base + '/a.mp3'))
        self.run_job(POD, 'a')
        path = os.path.join(self.dir, 'Pod', 'Pod - 2026-03-01 - Hello.mp3')
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), b'audio-a')
        self.assertEqual(self.stub.podcasts.episode(POD, 'a')['video'], path)
        self.assertEqual(self.stub.podcast_queue.states(), {})
        self.assertEqual(os.listdir(os.path.join(self.dir, 'Pod')), ['Pod - 2026-03-01 - Hello.mp3'])

    def test_the_extension_is_the_one_of_the_enclosure(self):
        self.merge(POD, episode('a', '2026-03-01', url=self.site.base + '/a.mp3', ext='.m4a'))
        self.run_job(POD, 'a')
        self.assertTrue(self.stub.podcasts.episode(POD, 'a')['video'].endswith('.m4a'))

    def test_two_episodes_with_the_same_name_do_not_share_a_file(self):
        self.merge(POD, episode('a', '2026-03-01', title='Same', url=self.site.base + '/a.mp3'),
                   episode('b', '2026-03-01', title='Same', url=self.site.base + '/b.mp3'))
        self.run_job(POD, 'a')
        self.run_job(POD, 'b')
        files = sorted(self.stub.podcasts.episode(POD, i)['video'] for i in 'ab')
        self.assertEqual(len(set(files)), 2)
        self.assertEqual([open(f, 'rb').read() for f in files if f.endswith('Same.mp3')] + [open(f, 'rb').read() for f in files if f.endswith('(2).mp3')],
                         [b'audio-a', b'audio-b'])

    def test_a_podcast_without_a_name_in_the_config_is_filed_under_what_its_source_calls_it(self):
        self.sources = [(POD, None, None)]
        self.merge(POD, episode('a', '2026-03-01', title='Hello', url=self.site.base + '/a.mp3'), title='What The Feed Says')
        self.run_job(POD, 'a')
        self.assertEqual(os.listdir(self.dir), ['What The Feed Says'])

    def test_a_youtube_episode_is_downloaded_by_yt_dlp_to_where_the_app_chose(self):
        self.sources = [(YT, 'Channel', None)]
        self.settings['ytdlp'] = ['-S', 'res:480']
        self.merge(YT, episode('v1', '2026-03-01', title='Video One', url='https://www.youtube.com/watch?v=v1', ext=''), title='Channel')
        calls = []

        def download(ep, base, progress, cancelled, extra, screen):
            calls.append((ep['url'], base, extra, screen))
            os.makedirs(os.path.dirname(base))
            open(base + '.mp4', 'wb').write(b'v')
            open(base + '.en.srt', 'wb').write(b's')
            return {'video': base + '.mp4', 'subs': [base + '.en.srt']}
        with mock.patch.object(rt, 'download_ytdlp', side_effect=download):
            self.run_job(YT, 'v1')
        base = os.path.join(self.dir, 'Channel', 'Channel - 2026-03-01 - Video One')
        self.assertEqual(calls, [('https://www.youtube.com/watch?v=v1', base, ['-S', 'res:480'], None)])
        stored = self.stub.podcasts.episode(YT, 'v1')
        self.assertEqual((stored['video'], stored['subs']), (base + '.mp4', [base + '.en.srt']))

    def test_a_download_that_fails_says_why_keeps_the_partial_file_and_does_not_stop_the_next(self):
        self.merge(POD, episode('a', '2026-03-01', url=self.site.base + '/missing.mp3'),
                   episode('b', '2026-03-02', url=self.site.base + '/b.mp3'))
        self.stub.podcast_queue.enqueue([self.stub._podcast_job(POD, 'a'), self.stub._podcast_job(POD, 'b')])
        self.settle()
        state = self.stub.podcast_queue.state((POD, 'a'))
        self.assertEqual(state['state'], 'failed')
        self.assertIn('404', state['error'])
        self.stub.note_request_failure.assert_called_once_with()
        self.assertIsNone(self.stub.podcasts.episode(POD, 'a')['video'])
        self.assertTrue(self.stub.podcasts.episode(POD, 'b')['video'])  # the one behind it was downloaded

    def test_a_failed_one_is_tried_again_by_the_next_plan(self):
        self.merge(POD, episode('a', '2026-03-01', url=self.site.base + '/a.mp3'))
        self.site.files.pop('/a.mp3')
        self.stub._plan_podcast_downloads()
        self.settle()
        self.assertEqual(self.stub.podcast_queue.state((POD, 'a'))['state'], 'failed')
        self.site.files['/a.mp3'] = b'audio-a'
        self.stub._plan_podcast_downloads()
        self.settle()
        self.assertIsNone(self.stub.podcast_queue.state((POD, 'a')))
        self.assertTrue(os.path.exists(self.stub.podcasts.episode(POD, 'a')['video']))

    def test_a_cancelled_download_leaves_no_partial_file_behind(self):
        self.merge(POD, episode('a', '2026-03-01', title='Hello', url=self.site.base + '/a.mp3'))
        started, folder = threading.Event(), os.path.join(self.dir, 'Pod')

        def download(paths, files, progress=None, cancelled=None, screen=None):
            os.makedirs(folder, exist_ok=True)
            open(paths['video'] + '.part', 'wb').write(b'half')
            started.set()
            while not cancelled():
                threading.Event().wait(0.01)
            raise rt.DownloadCancelled()
        with mock.patch.object(rt, 'download_episode', side_effect=download):
            self.stub.podcast_queue.enqueue([self.stub._podcast_job(POD, 'a')])
            self.assertTrue(started.wait(10))
            self.assertTrue(self.stub.podcast_queue.cancel_group(POD, wait=10))
        self.assertEqual(os.listdir(folder), [])
        self.assertIsNone(self.stub.podcast_queue.state((POD, 'a')))  # a cancelled download is no failure

    def test_a_failed_download_keeps_what_it_had_so_that_the_next_try_carries_on(self):
        self.merge(POD, episode('a', '2026-03-01', title='Hello', url=self.site.base + '/a.mp3'))
        folder = os.path.join(self.dir, 'Pod')

        def download(paths, files, progress=None, cancelled=None, screen=None):
            os.makedirs(folder, exist_ok=True)
            open(paths['video'] + '.part', 'wb').write(b'half')
            raise OSError('the connection closed')
        with mock.patch.object(rt, 'download_episode', side_effect=download):
            self.run_job(POD, 'a')
        self.assertEqual(os.listdir(folder), ['Pod - 2026-03-01 - Hello.mp3.part'])
        self.assertIn('the connection closed', self.stub.podcast_queue.state((POD, 'a'))['error'])

    def test_the_progress_of_the_download_is_what_the_row_shows(self):
        self.merge(POD, episode('a', '2026-03-01', url=self.site.base + '/a.mp3'))
        seen = []

        def download(paths, files, progress=None, cancelled=None, screen=None):
            progress(50, 100)
            seen.append(self.stub.podcast_queue.state((POD, 'a')))
            raise OSError('stop here')
        with mock.patch.object(rt, 'download_episode', side_effect=download):
            self.run_job(POD, 'a')
        self.assertEqual(seen, [{'state': 'downloading', 'percent': 50}])

    def test_an_episode_that_left_the_feed_before_its_turn_is_skipped_quietly(self):
        self.merge(POD, episode('a', '2026-03-01', url=self.site.base + '/a.mp3'))
        job = self.stub._podcast_job(POD, 'a')
        self.stub.podcasts.forget(POD)
        self.stub.podcast_queue.enqueue([job])
        self.settle()
        self.assertIsNone(self.stub.podcast_queue.state((POD, 'a')))

    def test_a_finished_download_joins_the_playlist_when_mpv_is_on_that_podcast(self):
        self.merge(POD, episode('a', '2026-03-01', title='Hello', url=self.site.base + '/a.mp3'))
        with mock.patch.object(rt, 'is_media_playing', return_value=True) as playing, \
                mock.patch.object(rt, 'mpv_append_playlist') as append:
            self.run_job(POD, 'a')
        playing.assert_called_with(POD)
        path = self.stub.podcasts.episode(POD, 'a')['video']
        append.assert_called_once_with(path, 'Pod \u00b7 2026-03-01 Hello')

    def test_it_does_not_when_mpv_is_playing_something_else(self):
        self.merge(POD, episode('a', '2026-03-01', url=self.site.base + '/a.mp3'))
        with mock.patch.object(rt, 'mpv_append_playlist') as append:
            self.run_job(POD, 'a')
        append.assert_not_called()

    def test_a_podcast_is_downloading_while_one_of_its_episodes_is_queued_or_running(self):
        self.assertFalse(self.stub._podcast_downloading(POD))
        gate = threading.Event()
        job = rt.DownloadJob((POD, 'a'), lambda control: gate.wait(10), POD)
        self.stub.podcast_queue.enqueue([job])
        self.assertTrue(self.stub._podcast_downloading(POD))
        self.assertFalse(self.stub._podcast_downloading(POD2))
        gate.set()
        self.settle()
        self.assertFalse(self.stub._podcast_downloading(POD))

    def test_the_queue_tells_the_main_loop_to_redraw_the_rows(self):
        self.stub._podcast_queue_changed()
        self.assertEqual(len(self.queued('_refresh_podcast_rows')), 1)


class TestPlaying(PodcastCase):
    def setUp(self):
        super().setUp()
        self.merge(POD, episode('a', '2026-01-01'))
        self.merge(POD, episode('c', '2026-03-01'), episode('b', '2026-02-01'), episode('a', '2026-01-01'))
        self.files = {}
        for name in 'abc':
            self.files[name] = os.path.join(self.dir, f'{name}.mp3')
            open(self.files[name], 'wb').close()
        patches = {name: mock.patch.object(rt, name) for name in ('play_media_file', 'mpv_append_playlist')}
        self.mocks = {name: patcher.start() for name, patcher in patches.items()}
        for patcher in patches.values():
            self.addCleanup(patcher.stop)

    def have(self, *names):
        for name in names:
            self.stub.podcasts.set_file(POD, name, self.files[name])

    def test_a_click_plays_the_newest_unwatched_and_queues_the_others_behind_it(self):
        self.have('a', 'b', 'c')
        self.stub.on_podcast_row_clicked(POD)
        play = self.mocks['play_media_file']
        self.assertEqual(play.call_args.args, (self.files['c'], 'Pod \u00b7 2026-03-01 Episode c'))
        self.assertIsNone(play.call_args.kwargs['start'])
        self.assertEqual([c.args for c in self.mocks['mpv_append_playlist'].call_args_list],
                         [(self.files['b'], 'Pod \u00b7 2026-02-01 Episode b'), (self.files['a'], 'Pod \u00b7 2026-01-01 Episode a')])
        self.stub.popup.hide.assert_called_once_with()
        self.assertTrue(rt.is_media_playing(POD))

    def test_only_the_episodes_that_are_on_disk_are_in_the_playlist(self):
        self.have('c', 'a')
        self.stub.on_podcast_row_clicked(POD)
        self.assertEqual([c.args[0] for c in self.mocks['mpv_append_playlist'].call_args_list], [self.files['a']])

    def test_a_watched_episode_is_not_played_again(self):
        self.have('a', 'b', 'c')
        self.stub.podcasts.mark_watched(POD, 'c', 1.0)
        self.stub.on_podcast_row_clicked(POD)
        self.assertEqual(self.mocks['play_media_file'].call_args.args[0], self.files['b'])

    def test_it_carries_on_from_where_it_stopped_and_the_sleep_setting_goes_with_it(self):
        self.settings['sleep'] = 1800
        self.have('c')
        self.stub.podcasts.set_resume(POD, 'c', 125.5)
        self.stub.on_podcast_row_clicked(POD)
        kwargs = self.mocks['play_media_file'].call_args.kwargs
        self.assertEqual((kwargs['start'], kwargs['sleep_seconds']), (125.5, 1800))

    def test_an_episode_not_on_disk_is_downloaded_first_at_the_front_of_the_queue(self):
        self.stub.podcast_queue = mock.Mock()
        self.stub.podcast_queue.state.return_value = None
        self.stub.on_podcast_row_clicked(POD)
        self.mocks['play_media_file'].assert_not_called()
        (jobs,), kwargs = self.stub.podcast_queue.enqueue.call_args
        self.assertEqual(([job.key for job in jobs], kwargs), ([(POD, 'c')], {'front': True}))

    def test_one_that_is_already_queued_or_downloading_is_left_to_it(self):
        self.stub.podcast_queue = mock.Mock()
        for state in ('queued', 'downloading'):
            self.stub.podcast_queue.state.return_value = {'state': state}
            self.stub.on_podcast_row_clicked(POD)
        self.stub.podcast_queue.enqueue.assert_not_called()

    def test_one_that_failed_is_tried_again_by_the_click(self):
        self.stub.podcast_queue = mock.Mock()
        self.stub.podcast_queue.state.return_value = {'state': 'failed', 'error': 'x'}
        self.stub.on_podcast_row_clicked(POD)
        self.stub.podcast_queue.enqueue.assert_called_once()

    def test_a_podcast_with_nothing_left_does_nothing_and_one_that_failed_to_read_is_read_again(self):
        for name in 'abc':
            self.stub.podcasts.mark_watched(POD, name, 1.0)
        self.stub.start_podcast_check = mock.Mock()
        self.stub.podcast_errors[POD] = 'timed out'
        self.stub.on_podcast_row_clicked(POD)
        self.stub.start_podcast_check.assert_not_called()  # it was read: the error is of a later read, and it has episodes
        self.mocks['play_media_file'].assert_not_called()

    def test_a_click_on_a_podcast_that_never_read_is_the_retry(self):
        self.stub.start_podcast_check = mock.Mock()
        self.stub.podcasts.forget(POD)
        self.stub.podcast_errors[POD] = 'timed out'
        self.stub.on_podcast_row_clicked(POD)
        self.stub.start_podcast_check.assert_called_once_with(only={POD})

    def test_watching_an_episode_through_marks_it_and_keeps_the_next_ones_ready(self):
        self.stub._plan_podcast_downloads = mock.Mock()
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.stub._on_podcast_played(POD, 'c', 100.0, 0, {}, None)
        self.assertEqual([e['id'] for e in self.stub.podcasts.next_unwatched(POD, 5)], ['b', 'a'])
        self.stub._plan_podcast_downloads.assert_called_once_with()
        thread.assert_called_once_with(target=self.stub._prune_watched_podcast_files, args=(POD,), daemon=True)
        self.assertEqual(len(self.queued('_refresh_podcast_rows')), 1)

    def test_stopping_part_of_the_way_remembers_the_place(self):
        self.stub._on_podcast_played(POD, 'c', 30.0, 600, {'played': 300.0, 'duration': 1000.0, 'position': 300.0}, None)
        stored = self.stub.podcasts.episode(POD, 'c')
        self.assertIsNone(stored['played'])
        self.assertEqual(stored['resume'], rt.resume_point(300.0, watched=False))

    def test_where_it_carried_on_from_counts_as_seen(self):
        """40 s played of a 100 s file is not half of it, unless it carried on from 55 s: then 95 % of it was seen."""
        info = {'played': 40.0, 'duration': 100.0, 'position': 99.0}
        self.stub._plan_podcast_downloads = mock.Mock()
        with mock.patch.object(rt.threading, 'Thread'):
            self.stub._on_podcast_played(POD, 'c', 99.0, 1, dict(info), None)
            self.assertIsNone(self.stub.podcasts.episode(POD, 'c')['played'])  # only 40 % of it was played
            self.stub._on_podcast_played(POD, 'c', 99.0, 1, dict(info), 55.0)
        self.assertIsNotNone(self.stub.podcasts.episode(POD, 'c')['played'])

    def test_nothing_seen_changes_nothing(self):
        self.stub.podcasts.set_resume(POD, 'c', 12.0)
        self.stub._on_podcast_played(POD, 'c', 0.0, 900, {}, None)
        stored = self.stub.podcasts.episode(POD, 'c')
        self.assertEqual((stored['played'], stored['resume']), (None, 12.0))

    def test_when_playback_ends_the_row_stops_saying_playing(self):
        rt.set_media_playing(POD, 'c')
        self.stub._on_podcast_played(POD, 'c', 0.0, 900, {}, None)
        self.assertFalse(rt.is_media_playing(POD))

    def test_playback_that_went_on_to_another_episode_keeps_its_own_mark(self):
        rt.set_media_playing(POD, 'b')
        self.stub._on_podcast_played(POD, 'c', 0.0, 900, {}, None)
        self.assertTrue(rt.is_media_playing(POD))

    def test_mark_unwatched_puts_it_back_and_replans(self):
        self.stub.podcasts.mark_watched(POD, 'c', 1.0)
        self.stub._plan_podcast_downloads = mock.Mock()
        self.assertTrue(self.stub.mark_podcast_unwatched(POD, 'c'))
        self.assertEqual(self.stub.podcasts.next_unwatched(POD, 1)[0]['id'], 'c')
        self.stub._plan_podcast_downloads.assert_called_once_with()
        self.assertFalse(self.stub.mark_podcast_unwatched(POD, 'c'))

    def test_the_watcher_follows_mpv_on_to_the_next_episode_of_the_podcast(self):
        self.have('b', 'c')
        self.stub.on_podcast_row_clicked(POD)
        session = self.stub._podcast_session
        follow = self.mocks['play_media_file'].call_args.kwargs['follow']
        handed = follow(self.files['b'])
        self.assertEqual(set(handed), {'on_stopped', 'on_finished'})
        self.assertIsNone(follow(os.path.join(self.dir, 'not-ours.mp3')))
        self.assertIsNone(self.stub._follow_podcast_playback(POD, object(), self.files['b']))  # a later click started something else
        self.assertIs(self.stub._podcast_session, session)

    def test_a_watched_episode_is_not_followed(self):
        self.have('b', 'c')
        self.stub.podcasts.mark_watched(POD, 'b', 1.0)
        self.stub._podcast_session = session = object()
        self.assertIsNone(self.stub._follow_podcast_playback(POD, session, self.files['b']))

    def test_a_followed_episode_is_marked_when_it_is_watched_through(self):
        self.have('b')
        self.stub._podcast_session = session = object()
        handed = self.stub._follow_podcast_playback(POD, session, self.files['b'])
        self.stub._plan_podcast_downloads = mock.Mock()
        with mock.patch.object(rt.threading, 'Thread'):
            handed['on_finished'](100.0, 0)
            self.run_idle()
        self.assertIsNotNone(self.stub.podcasts.episode(POD, 'b')['played'])


class TestStreaming(PodcastCase):
    """mode=stream of [podcasts]: an episode of a feed is played from its address and nothing is downloaded."""

    def setUp(self):
        super().setUp()
        self.mode = 'stream'
        self.merge(POD, episode('a', '2026-01-01'))
        self.merge(POD, episode('c', '2026-03-01'), episode('b', '2026-02-01'), episode('a', '2026-01-01'))
        patches = {name: mock.patch.object(rt, name, return_value=True) for name in ('play_stream', 'mpv_append_stream')}
        self.mocks = {name: patcher.start() for name, patcher in patches.items()}
        for patcher in patches.values():
            self.addCleanup(patcher.stop)
        self.addCleanup(rt.clear_media_playing)
        self.stub.podcast_queue = mock.Mock()

    def appended(self):
        return [c.args for c in self.mocks['mpv_append_stream'].call_args_list]

    def test_a_click_plays_the_newest_unwatched_from_its_address_and_appends_the_next_ahead_ones(self):
        self.stub.on_podcast_row_clicked(POD)
        play = self.mocks['play_stream']
        self.assertEqual(play.call_args.args, ('http://h/c.mp3', 'Pod \u00b7 2026-03-01 Episode c'))
        self.assertEqual(play.call_args.kwargs['stop_at_end'], False)  # as through files: mpv goes on to the next by itself
        self.assertIsNone(play.call_args.kwargs['start'])
        self.assertEqual(self.appended(), [('http://h/b.mp3', 'Pod \u00b7 2026-02-01 Episode b'), ('http://h/a.mp3', 'Pod \u00b7 2026-01-01 Episode a')])
        self.assertTrue(all(c.kwargs == {'stop_at_end': False} for c in self.mocks['mpv_append_stream'].call_args_list))
        self.stub.popup.hide.assert_called_once_with()
        self.assertTrue(rt.is_media_playing(POD))
        self.stub.podcast_queue.enqueue.assert_not_called()  # nothing was downloaded for it

    def test_no_file_is_looked_at_and_none_is_played(self):
        with mock.patch.object(rt, 'play_media_file') as files, mock.patch.object(rt, 'mpv_append_playlist') as playlist:
            self.stub.on_podcast_row_clicked(POD)
        files.assert_not_called()
        playlist.assert_not_called()

    def test_the_keep_of_the_podcast_is_how_many_follow_the_one_clicked_and_zero_is_that_one_alone(self):
        for keep, wanted in ((1, ['b']), (0, []), (None, ['b', 'a'])):
            self.mocks['mpv_append_stream'].reset_mock()
            self.sources = [(POD, 'Pod', keep)]
            self.stub.on_podcast_row_clicked(POD)
            self.assertEqual([a[0] for a in self.appended()], [f'http://h/{n}.mp3' for n in wanted], keep)

    def test_ahead_is_what_follows_when_the_line_has_no_keep(self):
        self.settings['ahead'] = 1
        self.stub.on_podcast_row_clicked(POD)
        self.assertEqual([a[0] for a in self.appended()], ['http://h/b.mp3'])

    def test_watched_episodes_are_left_out_and_it_carries_on_from_where_it_stopped(self):
        self.settings['sleep'] = 1800
        self.stub.podcasts.mark_watched(POD, 'c', 1.0)
        self.stub.podcasts.set_resume(POD, 'b', 125.5)
        self.stub.on_podcast_row_clicked(POD)
        play = self.mocks['play_stream']
        self.assertEqual(play.call_args.args[0], 'http://h/b.mp3')
        self.assertEqual((play.call_args.kwargs['start'], play.call_args.kwargs['sleep_seconds']), (125.5, 1800))
        self.assertEqual([a[0] for a in self.appended()], ['http://h/a.mp3'])

    def test_an_address_that_is_not_http_is_not_handed_to_mpv(self):
        self.merge(POD, episode('d', '2026-04-01', url='file:///etc/passwd'), episode('c', '2026-03-01'), episode('b', '2026-02-01'), episode('a', '2026-01-01'))
        self.stub.on_podcast_row_clicked(POD)
        self.mocks['play_stream'].assert_not_called()
        self.mocks['mpv_append_stream'].assert_not_called()
        self.assertIn('not an http or https', self.stub.podcast_play_errors[POD])
        self.assertFalse(rt.is_media_playing(POD))
        self.stub.popup.hide.assert_not_called()

    def test_a_later_one_that_is_no_web_address_is_left_out_of_the_list_and_not_of_the_click(self):
        self.merge(POD, episode('c', '2026-03-01'), episode('x', '2026-02-15', url='gopher://h/x'), episode('b', '2026-02-01'), episode('a', '2026-01-01'))
        self.stub.on_podcast_row_clicked(POD)
        self.assertEqual(self.mocks['play_stream'].call_args.args[0], 'http://h/c.mp3')
        self.assertEqual([a[0] for a in self.appended()], ['http://h/b.mp3', 'http://h/a.mp3'])

    def test_when_mpv_will_not_play_it_the_row_says_so_nothing_is_appended_and_the_popup_stays(self):
        self.mocks['play_stream'].return_value = False
        self.stub.on_podcast_row_clicked(POD)
        self.mocks['mpv_append_stream'].assert_not_called()
        self.stub.popup.hide.assert_not_called()
        self.assertFalse(rt.is_media_playing(POD))
        self.assertIn('mpv would not play it', self.stub.podcast_play_errors[POD])
        self.stub.forget_podcast_play_failures()
        self.assertEqual(self.stub.podcast_play_errors, {})

    def test_a_click_that_works_forgets_what_the_one_before_said(self):
        self.stub.podcast_play_errors[POD] = 'mpv would not play it (is it installed?)'
        self.stub.on_podcast_row_clicked(POD)
        self.assertEqual(self.stub.podcast_play_errors, {})

    def test_an_address_that_mpv_would_not_take_is_not_followed(self):
        self.mocks['mpv_append_stream'].side_effect = lambda address, *a, **k: address != 'http://h/b.mp3'
        self.stub.on_podcast_row_clicked(POD)
        session = self.stub._podcast_session
        self.assertEqual(session.addresses, {'http://h/c.mp3': 'c', 'http://h/a.mp3': 'a'})

    def test_mpv_going_on_to_the_next_entry_is_followed_as_a_file_is(self):
        self.stub.on_podcast_row_clicked(POD)
        session = self.stub._podcast_session
        followed = self.stub._follow_podcast_playback(POD, session, 'http://h/b.mp3')
        self.assertEqual(set(followed), {'on_stopped', 'on_finished'})
        self.assertEqual(self.stub.podcasts.next_unwatched(POD, 1)[0]['id'], 'c')  # (nothing marked yet)
        self.assertEqual(rt.playing_media_episode(POD), 'b')
        followed['on_stopped'].__self__.update({'position': 10.0})  # the watcher says where it stopped...
        followed['on_finished'](0.0, 900)  # ...and that it ended: the place is kept for the next click
        self.run_idle()
        self.assertEqual(self.stub.podcasts.episode(POD, 'b')['resume'], rt.resume_point(10.0, watched=False))

    def test_an_address_that_is_not_the_sessions_or_a_session_that_was_replaced_is_not_followed(self):
        self.stub.on_podcast_row_clicked(POD)
        first = self.stub._podcast_session
        self.assertIsNone(self.stub._follow_podcast_playback(POD, first, 'http://elsewhere/x.mp3'))
        self.stub.on_podcast_row_clicked(POD)
        self.assertIsNone(self.stub._follow_podcast_playback(POD, first, 'http://h/b.mp3'))  # the click after it owns mpv now
        self.assertIsNotNone(self.stub._follow_podcast_playback(POD, self.stub._podcast_session, 'http://h/b.mp3'))

    def test_an_entry_that_was_watched_meanwhile_is_not_followed(self):
        self.stub.on_podcast_row_clicked(POD)
        self.stub.podcasts.mark_watched(POD, 'b', 1.0)
        self.assertIsNone(self.stub._follow_podcast_playback(POD, self.stub._podcast_session, 'http://h/b.mp3'))

    def test_watching_an_episode_through_marks_it_as_for_a_file(self):
        self.stub._plan_podcast_downloads = mock.Mock()
        with mock.patch.object(rt.threading, 'Thread'):
            self.stub._on_podcast_played(POD, 'c', 100.0, 0, {}, None)
        self.assertEqual([e['id'] for e in self.stub.podcasts.next_unwatched(POD, 5)], ['b', 'a'])

    def test_nothing_is_planned_and_what_waits_for_a_podcast_is_dropped_the_running_one_finishes(self):
        self.sources = [(POD, 'Pod', None), (YT, 'Channel', None)]
        self.merge(YT, episode('v1', '2026-03-01', url='https://www.youtube.com/watch?v=v1', ext=''), title='Channel')
        self.stub._plan_podcast_downloads()
        self.stub.podcast_queue.drop_waiting.assert_called_once_with({POD, YT})
        self.stub.podcast_queue.enqueue.assert_not_called()

    def test_in_mode_save_the_same_podcast_is_downloaded_and_not_streamed(self):
        self.mode = 'save'
        self.stub._plan_podcast_downloads()
        self.stub.podcast_queue.drop_waiting.assert_not_called()
        jobs = [job.key for call in self.stub.podcast_queue.enqueue.call_args_list for job in call.args[0]]
        self.assertEqual(jobs, [(POD, 'c'), (POD, 'b')])
        self.stub.podcast_queue.state.return_value = None
        self.stub.on_podcast_row_clicked(POD)
        self.mocks['play_stream'].assert_not_called()

    def youtube(self, *ids):
        self.sources = [(YT, 'Channel', None)]
        episodes = [episode(i, f'2026-0{n}-01', url=f'https://www.youtube.com/watch?v={i}', ext='') for n, i in enumerate(ids, 1)][::-1]
        self.merge(YT, episodes[-1], title='Channel')  # (what the first read of a podcast sees is the baseline: only the newest is unwatched)
        self.merge(YT, *episodes, title='Channel')
        patchers = [mock.patch.object(rt, 'find_ytdlp', return_value='/usr/bin/yt-dlp'),
                    mock.patch.object(rt, 'media_target_size', return_value=(1920, 720))]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_youtube_podcast_is_played_from_its_pages_through_mpvs_yt_dlp_and_not_downloaded(self):
        self.youtube('v1', 'v2', 'v3')
        self.stub.on_podcast_row_clicked(YT)
        play = self.mocks['play_stream']
        self.assertEqual(play.call_args.args[0], 'https://www.youtube.com/watch?v=v3')
        pairs = play.call_args.kwargs['ytdl']
        self.assertIn(('format-sort', 'res:720'), pairs)  # as a download: the best no taller than the screen
        self.assertIn(('sub-langs', 'en.*,-live_chat'), pairs)
        self.assertEqual(play.call_args.kwargs['ytdl_path'], '/usr/bin/yt-dlp')
        appended = self.mocks['mpv_append_stream'].call_args_list
        self.assertEqual([c.args[0] for c in appended], ['https://www.youtube.com/watch?v=v2', 'https://www.youtube.com/watch?v=v1'])
        self.assertTrue(all(c.kwargs['ytdl'] == pairs and c.kwargs['ytdl_path'] == '/usr/bin/yt-dlp' for c in appended))
        self.stub.podcast_queue.enqueue.assert_not_called()

    def test_the_ytdlp_of_movies_goes_to_mpvs_yt_dlp_and_wins_over_ours(self):
        self.youtube('v1')
        self.settings['ytdlp'] = ['--sub-langs', 'en,ro', '--cookies-from-browser', 'firefox']
        self.stub.on_podcast_row_clicked(YT)
        pairs = self.mocks['play_stream'].call_args.kwargs['ytdl']
        self.assertEqual([p for p in pairs if p[0] == 'sub-langs'], [('sub-langs', 'en,ro')])
        self.assertIn(('cookies-from-browser', 'firefox'), pairs)

    def test_an_option_that_cannot_be_given_to_mpvs_yt_dlp_is_left_out_and_named_once_without_its_value(self):
        self.youtube('v1')
        self.settings['ytdlp'] = ['-X', 'secret-password', '--cookies-from-browser', 'firefox']
        rt._left_out_of_streams.clear()
        self.addCleanup(rt._left_out_of_streams.clear)
        with mock.patch.object(rt, '_log') as log:
            self.stub.on_podcast_row_clicked(YT)
            self.stub.on_podcast_row_clicked(YT)
        self.assertEqual(len(log.call_args_list), 1)
        self.assertIn('-X', log.call_args.args[0])
        self.assertNotIn('secret-password', log.call_args.args[0])
        self.assertIn(('cookies-from-browser', 'firefox'), self.mocks['play_stream'].call_args.kwargs['ytdl'])

    def test_a_feed_podcast_is_asked_for_nothing_of_yt_dlp(self):
        self.stub.on_podcast_row_clicked(POD)
        self.assertNotIn('ytdl', self.mocks['play_stream'].call_args.kwargs)
        self.assertTrue(all('ytdl' not in c.kwargs for c in self.mocks['mpv_append_stream'].call_args_list))

    def test_without_yt_dlp_the_row_says_how_to_get_it_and_nothing_is_played(self):
        self.youtube('v1')
        with mock.patch.object(rt, 'find_ytdlp', side_effect=ValueError('yt-dlp is not installed (sudo xbps-install yt-dlp)')):
            self.stub.on_podcast_row_clicked(YT)
        self.mocks['play_stream'].assert_not_called()
        self.assertEqual(self.stub.podcast_play_errors[YT], 'yt-dlp is not installed (sudo xbps-install yt-dlp)')

    def test_mpv_going_on_to_the_next_page_is_followed_by_the_page(self):
        self.youtube('v1', 'v2')
        self.stub.on_podcast_row_clicked(YT)
        followed = self.stub._follow_podcast_playback(YT, self.stub._podcast_session, 'https://www.youtube.com/watch?v=v1')
        self.assertEqual(set(followed), {'on_stopped', 'on_finished'})
        self.assertEqual(rt.playing_media_episode(YT), 'v1')

    def test_in_mode_save_a_youtube_podcast_is_downloaded_first_as_before(self):
        self.youtube('v1')
        self.mode = 'save'
        self.stub.podcast_queue.state.return_value = None
        self.stub.on_podcast_row_clicked(YT)
        self.mocks['play_stream'].assert_not_called()
        (jobs,), kwargs = self.stub.podcast_queue.enqueue.call_args
        self.assertEqual(([job.key for job in jobs], kwargs), ([(YT, 'v1')], {'front': True}))

    def test_a_download_that_was_running_and_finishes_is_not_appended_to_a_stream_playlist(self):
        site = FileSite({'/a.mp3': b'audio-a'})
        self.addCleanup(site.close)
        self.stub.podcast_queue = rt.DownloadQueue()
        self.addCleanup(self.stub.podcast_queue.cancel_group, POD)
        self.merge(POD, episode('a', '2026-01-01', url=site.base + '/a.mp3'))
        rt.set_media_playing(POD, 'a')
        with mock.patch.object(rt, 'mpv_append_playlist') as append:
            self.stub.podcast_queue.enqueue([self.stub._podcast_job(POD, 'a')])
            self.settle()
        append.assert_not_called()


def _mpv_facts():
    """(version, whether it has the yt-dlp hook) of the mpv on the PATH: ((0, 0), False) when there is none."""
    if not shutil.which('mpv'):
        return (0, 0), False
    version = subprocess.run(['mpv', '--version'], capture_output=True, text=True).stdout
    options = subprocess.run(['mpv', '--list-options'], capture_output=True, text=True).stdout
    found = re.search(r'mpv v?(\d+)\.(\d+)', version)
    return (int(found.group(1)), int(found.group(2))) if found else (0, 0), 'ytdl-raw-options' in options


MPV_VERSION, MPV_HAS_THE_HOOK = _mpv_facts()


class _RealMpvCase(PodcastCase):
    """A real mpv (idle, with its socket and no window) for the tests that play for real, the watcher polling quickly."""

    def setUp(self):
        super().setUp()
        self.mode = 'stream'
        sockdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, sockdir, ignore_errors=True)
        sock = sockdir + '/mpv.sock'
        proc = subprocess.Popen(['mpv', '--no-config', '--idle=yes', '--force-window=no', '--vo=null', '--ao=null', f'--input-ipc-server={sock}'],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.terminate)
        for _ in range(50):
            probe = socket.socket(socket.AF_UNIX)
            try:
                probe.connect(sock)
                break
            except OSError:
                time.sleep(0.1)
            finally:
                probe.close()
        else:
            self.skipTest('mpv did not start')
        patcher = mock.patch.object(rt, 'MPV_IPC_SOCKET', sock)
        patcher.start()
        self.addCleanup(patcher.stop)
        watchers, original = [], rt._watch_local_playback

        def quick(*args, **kwargs):
            watchers.append(threading.current_thread())
            return original(*args, poll=0.2, **kwargs)
        patcher = mock.patch.object(rt, '_watch_local_playback', side_effect=quick)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.looks, get = [], rt._mpv_get_properties

        def recorded(names, *args, **kwargs):
            values = get(names, *args, **kwargs)
            if 'percent-pos' in names:  # a look of the watcher
                self.looks.append((time.monotonic(), (values or {}).get('path'), (values or {}).get('time-pos')))
            return values
        patcher = mock.patch.object(rt, '_mpv_get_properties', side_effect=recorded)
        patcher.start()
        self.addCleanup(patcher.stop)

        def end():
            try:
                rt._mpv_ipc([['quit']])
            except Exception:
                pass  # mpv is gone already
            for thread in watchers:
                thread.join(10)
        self.addCleanup(end)
        self.addCleanup(rt.clear_media_playing)
        self.stub._prune_watched_podcast_files = mock.Mock()
        if MPV_VERSION < (0, 38):  # loadfile took no index before 0.38: the one the app sends is dropped, nothing else is changed
            original_ipc = rt._mpv_ipc
            patcher = mock.patch.object(rt, '_mpv_ipc', side_effect=lambda commands, *a, **k: original_ipc(
                [c[:3] + c[4:] if c and c[0] == 'loadfile' and len(c) == 5 else c for c in commands], *a, **k))
            patcher.start()
            self.addCleanup(patcher.stop)

    def until(self, condition, seconds=25):
        end = time.time() + seconds
        while time.time() < end:
            self.run_idle()  # what the watcher handed to the main loop
            if condition():
                return True
            time.sleep(0.1)
        return False

    def entries(self):
        return [e['filename'] for e in rt.mpv_playlist() or ()]

    def why(self):
        """The message of a failed wait for a watched mark (CI shows it, and nothing else of the run): what is still unwatched,
        and what the watcher read at each look, as `seconds since its first look=mpv's time in the file`."""
        said, last = [], ''
        for at, path, position in list(self.looks):
            if path != last:
                said.append(f'{os.path.basename(path) if path else "no file"}:')
                last = path
            said.append(f'{at - self.looks[0][0]:.2f}={"-" if position is None else format(position, ".2f")}')
        return f'unwatched {[e["id"] for e in self.stub.podcasts.next_unwatched(POD, 5)]}; the watcher read {" ".join(said)}'


@unittest.skipUnless(shutil.which('mpv') and shutil.which('ffmpeg'), 'needs mpv and ffmpeg')
class TestStreamingInARealMpv(_RealMpvCase):
    """mode=stream with a real mpv (0.42, the one the app supports) and a real web server: a click plays the newest episode from
    its address and the next ones follow by themselves, each under its own title; the watcher follows mpv from one to the next
    and marks each watched when it has played through; nothing is saved."""

    @classmethod
    def setUpClass(cls):
        cls.clips = {}
        with tempfile.TemporaryDirectory() as folder:
            for name, hertz in (('a', 330), ('b', 440), ('c', 550)):
                path = os.path.join(folder, f'{name}.wav')
                subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', f'sine=frequency={hertz}:duration=1.5', path], check=True)
                with open(path, 'rb') as clip:
                    cls.clips[f'/{name}.wav'] = clip.read()
        cls.site = FileSite(cls.clips)
        cls.addClassCleanup(cls.site.close)

    def setUp(self):
        super().setUp()
        self.site.requests.clear()
        base = self.site.base
        self.merge(POD, episode('a', '2026-01-01', url=base + '/a.wav'))
        self.merge(POD, episode('c', '2026-03-01', url=base + '/c.wav'), episode('b', '2026-02-01', url=base + '/b.wav'),
                   episode('a', '2026-01-01', url=base + '/a.wav'))

    def test_a_click_plays_the_episodes_from_their_addresses_in_order_and_each_is_marked_when_played_through(self):
        base = self.site.base
        self.stub.on_podcast_row_clicked(POD)
        self.assertEqual(self.entries(), [f'{base}/c.wav', f'{base}/b.wav', f'{base}/a.wav'])
        self.assertTrue(rt.is_media_playing(POD))
        self.stub.popup.hide.assert_called_once_with()
        self.assertTrue(self.until(lambda: not self.stub.podcasts.next_unwatched(POD, 5)), self.why())
        self.assertEqual([path for path in self.site.requests if path.endswith('.wav')][:3], ['/c.wav', '/b.wav', '/a.wav'])
        self.assertTrue(self.until(lambda: not rt.is_media_playing(POD)))  # the row stops saying playing when the last one ends
        self.assertEqual(os.listdir(self.dir), [])  # nothing was saved
        self.assertEqual(self.stub.podcast_queue.states(), {})  # and nothing was queued to be

    def test_each_entry_plays_under_its_own_title(self):
        self.stub.on_podcast_row_clicked(POD)
        seen = []

        def collect():
            values = rt._mpv_get_properties(['media-title']) or {}
            title = values.get('media-title')
            if title and title.startswith('Pod \u00b7') and title not in seen:
                seen.append(title)
            return len(seen) == 3
        self.assertTrue(self.until(collect), seen)
        self.assertEqual(seen, ['Pod \u00b7 2026-03-01 Episode c', 'Pod \u00b7 2026-02-01 Episode b', 'Pod \u00b7 2026-01-01 Episode a'])

    def test_a_dead_first_address_is_said_on_the_row_and_the_ones_after_it_are_still_followed(self):
        self.merge(POD, episode('d', '2026-04-01', url=self.site.base + '/gone.wav'), episode('c', '2026-03-01', url=self.site.base + '/c.wav'),
                   episode('b', '2026-02-01', url=self.site.base + '/b.wav'), episode('a', '2026-01-01', url=self.site.base + '/a.wav'))
        self.stub.on_podcast_row_clicked(POD)
        self.assertTrue(self.until(lambda: [e['id'] for e in self.stub.podcasts.next_unwatched(POD, 5)] == ['d', 'a']),
                        self.why())  # the two behind it (ahead=) are marked; the dead one is neither watched nor skipped
        self.assertIn((POD, 'd'), self.stub.podcast_unplayable)
        self.assertEqual(len(self.stub.podcast_unplayable), 1)

    def test_a_single_dead_address_is_said_on_the_row_too(self):
        self.settings['ahead'] = 0
        self.merge(POD, episode('d', '2026-04-01', url=self.site.base + '/gone.wav'), episode('c', '2026-03-01', url=self.site.base + '/c.wav'))
        with mock.patch.object(rt, 'request_failed') as failed:
            self.stub.on_podcast_row_clicked(POD)
            self.assertTrue(self.until(lambda: (POD, 'd') in self.stub.podcast_unplayable))
        failed.assert_called()  # a stream mpv could not load: the connection is checked

    def test_stopping_part_of_the_way_keeps_the_episode_to_watch_and_the_next_click_starts_over_the_list(self):
        self.stub.on_podcast_row_clicked(POD)
        self.assertTrue(self.until(lambda: (rt._mpv_get_properties(['time-pos']) or {}).get('time-pos')))
        self.assertTrue(rt._mpv_ipc([['quit']]))  # the owner closes mpv a little way into the first episode
        self.assertTrue(self.until(lambda: not rt.is_media_playing(POD)))
        self.assertEqual([e['id'] for e in self.stub.podcasts.next_unwatched(POD, 5)], ['c', 'b', 'a'])  # nothing was played through


@unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
class TestStreamingWidgets(PodcastCase):
    """The rows and the accordion in mode=stream."""

    def setUp(self):
        super().setUp()
        self.mode = 'stream'
        self.merge(POD, episode('a', '2026-01-01'))
        self.merge(POD, episode('c', '2026-03-01'), episode('b', '2026-02-01'), episode('a', '2026-01-01'))
        self.stub.podcast_queue = mock.Mock()

    def test_the_row_says_ready_for_an_episode_that_is_not_on_disk_and_follows_the_mode(self):
        row = self.stub.build_podcast_row(POD)
        self.assertIn('- ready', row.podcast_stats.get_label())
        self.assertIn('Click to play from its address', row.get_tooltip_markup())
        self.mode = 'save'
        self.stub._update_podcast_row(row)
        self.assertIn('not downloaded', row.podcast_stats.get_label())

    def test_the_row_says_when_mpv_would_not_play_it(self):
        row = self.stub.build_podcast_row(POD)
        self.stub.podcast_play_errors[POD] = 'mpv would not play it (is it installed?)'
        self.stub._update_podcast_row(row)
        self.assertIn('failed', row.podcast_stats.get_label())
        self.assertIn('Could not play it', row.get_tooltip_markup())

    def test_the_accordion_forgets_the_sentence_when_the_popup_is_built_again(self):
        accordion = rt.PodcastAccordion(self.stub)
        accordion.build()
        self.stub.podcast_play_errors[POD] = 'x'
        accordion.refresh()
        self.assertEqual(self.stub.podcast_play_errors, {})


class PlayableYouTube:
    """The stand-in for YouTube of test_ytdlp (a yt-dlp plugin for `/video/<id>`: `manual` has a subtitle of its own and every
    video auto-generated captions in English and Romanian), but with a clip that plays: a real 1.5 second video with sound.
    The page itself is HTML that mpv cannot play, so mpv turns to its yt-dlp hook for it, as it does for a YouTube page."""

    def __init__(self, directory):
        package = os.path.join(directory, 'plugins', 'fake', 'yt_dlp_plugins', 'extractor')
        os.makedirs(package)
        with open(os.path.join(package, 'fluxfake.py'), 'w') as f:
            f.write(test_ytdlp.FAKE_YOUTUBE_PLUGIN)
        self.plugins = os.path.join(directory, 'plugins')
        clip_path = os.path.join(directory, 'clip.mp4')
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=duration=1.5:size=160x90:rate=10', '-f', 'lavfi',
                        '-i', 'sine=frequency=440:duration=1.5', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
                        '-shortest', clip_path], check=True)
        with open(clip_path, 'rb') as f:
            clip = f.read()
        self.requests = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                name = self.path.split('?')[0].lstrip('/')
                owner.requests.append('/' + name)
                if name.startswith('video/'):
                    body, kind = b'<html><body>a page</body></html>', 'text/html'
                elif name == 'clip.mp4':
                    body, kind = clip, 'video/mp4'
                else:
                    body, kind = f'WEBVTT\n\n00:00:00.000 --> 00:00:01.500\n{name}\n'.encode(), 'text/vtt'
                self.send_response(200)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True).start()
        self.site = f'http://127.0.0.1:{self.server.server_port}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@unittest.skipUnless(MPV_HAS_THE_HOOK and shutil.which('ffmpeg') and shutil.which('yt-dlp'),
                     'needs an mpv with its yt-dlp hook (the conda-forge one has none), ffmpeg and yt-dlp')
class TestYoutubeStreamingInARealMpv(_RealMpvCase):
    """A YouTube podcast in mode=stream with a real mpv and the real yt-dlp (the stand-in for YouTube above): the pages of the
    episodes go to mpv, its yt-dlp hook reads each when mpv reaches it, with the options the app builds (the screen, the
    subtitles, the owner's `ytdlp=`), and the watcher follows mpv on by the page."""

    @classmethod
    def setUpClass(cls):
        if '--plugin-dirs' not in subprocess.run([shutil.which('yt-dlp'), '--help'], capture_output=True, text=True).stdout:
            raise unittest.SkipTest('this yt-dlp takes no --plugin-dirs')
        standin = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, standin, ignore_errors=True)
        cls.site = PlayableYouTube(standin)
        cls.addClassCleanup(cls.site.close)

    def setUp(self):
        super().setUp()
        for patcher in (mock.patch.object(rt, 'find_ytdlp', return_value=shutil.which('yt-dlp')),
                        mock.patch.object(rt, 'media_target_size', return_value=(1280, 720))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.settings['ytdlp'] = ['--plugin-dirs', self.site.plugins]
        self.sources = [(YT, 'Channel', None)]
        page = lambda ident: f'{self.site.site}/video/{ident}'
        self.merge(YT, episode('bare', '2026-01-01', url=page('bare'), ext=''), title='Channel')
        self.merge(YT, episode('manual', '2026-02-01', url=page('manual'), ext=''), episode('bare', '2026-01-01', url=page('bare'), ext=''),
                   title='Channel')
        self.site.requests.clear()

    def subtitles(self):
        tracks = (rt._mpv_get_properties(['track-list']) or {}).get('track-list') or []
        return [t.get('lang') for t in tracks if t.get('type') == 'sub'], [t.get('external-filename') or '' for t in tracks if t.get('type') == 'sub']

    def test_the_pages_play_in_order_through_the_hook_each_with_the_subtitles_yt_dlp_gave_and_are_marked_watched(self):
        seen = {}

        def collect():
            langs, names = self.subtitles()
            title = (rt._mpv_get_properties(['media-title']) or {}).get('media-title')
            if title and names:
                seen.setdefault(title, names)
            return len(seen) == 2
        self.stub.on_podcast_row_clicked(YT)
        self.assertEqual(self.entries(), [f'{self.site.site}/video/manual', f'{self.site.site}/video/bare'])
        self.assertTrue(self.until(collect, 40), seen)
        manual, bare = seen['Channel \u00b7 2026-02-01 Episode manual'], seen['Channel \u00b7 2026-01-01 Episode bare']
        self.assertTrue(any('manual-en' in n for n in manual) and not any('auto-' in n for n in manual), manual)  # its own subtitle wins
        self.assertTrue(any('auto-en' in n for n in bare) and not any('auto-ro' in n for n in bare), bare)  # the caption, in English only
        self.assertTrue(self.until(lambda: not self.stub.podcasts.next_unwatched(YT, 5), 40), self.stub.podcasts.next_unwatched(YT, 5))
        self.assertEqual(os.listdir(self.dir), [])  # nothing was saved
        self.assertEqual(self.stub.podcast_queue.states(), {})

    def test_the_owners_sub_langs_reach_yt_dlp_whole_a_value_with_a_comma_survives_mpvs_option_list(self):
        self.settings['ytdlp'] = ['--plugin-dirs', self.site.plugins, '--sub-langs', 'en,ro']
        self.stub.podcasts.mark_watched(YT, 'manual', 1.0)  # leaves `bare`, which has captions in both languages
        self.stub.on_podcast_row_clicked(YT)
        self.assertTrue(self.until(lambda: len(self.subtitles()[0]) == 2, 40), self.subtitles())
        self.assertEqual(sorted(self.subtitles()[0]), ['en', 'ro'])


class TestPruning(PodcastCase):
    def setUp(self):
        super().setUp()
        self.merge(POD, episode('a', '2026-01-01'))
        self.merge(POD, episode('c', '2026-03-01'), episode('b', '2026-02-01'), episode('a', '2026-01-01'))
        for name, when in (('a', 100.0), ('b', 200.0), ('c', 300.0)):
            self.stub.podcasts.set_file(POD, name, f'/v/{name}.mp3', [f'/v/{name}.srt'])
            self.stub.podcasts.mark_watched(POD, name, when)

    def files_left(self):
        return [i for i, _f in self.stub.podcasts.files_of(POD)]

    def test_without_behind_every_file_stays(self):
        self.stub._prune_watched_podcast_files(POD)
        self.stub._trash_episode_files.assert_not_called()
        self.assertEqual(sorted(self.files_left()), ['a', 'b', 'c'])

    def test_behind_keeps_the_files_of_the_last_watched_and_trashes_the_older_ones(self):
        self.settings['behind'] = 1
        self.stub._prune_watched_podcast_files(POD)
        self.assertEqual([c.args[0]['video'] for c in self.stub._trash_episode_files.call_args_list], ['/v/a.mp3', '/v/b.mp3'])
        self.assertEqual(self.files_left(), ['c'])
        self.assertEqual(len(self.queued('_refresh_podcast_rows')), 1)

    def test_behind_zero_trashes_every_watched_file(self):
        self.settings['behind'] = 0
        self.stub._prune_watched_podcast_files(POD)
        self.assertEqual(self.files_left(), [])

    def test_a_file_that_could_not_go_to_the_trash_stays_on_the_books(self):
        self.settings['behind'] = 1
        self.stub._trash_episode_files.side_effect = lambda files: files['video'] != '/v/a.mp3'
        self.stub._prune_watched_podcast_files(POD)
        self.assertEqual(sorted(self.files_left()), ['a', 'c'])

    def test_an_unwatched_episode_keeps_its_file_whatever_behind_says(self):
        self.stub.podcasts.mark_unwatched(POD, 'a')
        self.settings['behind'] = 0
        self.stub._prune_watched_podcast_files(POD)
        self.assertEqual(self.files_left(), ['a'])


class TestWhichPodcastsAreListed(PodcastCase):
    def test_the_list_has_the_podcasts_with_something_to_watch_only(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.stub.podcasts.mark_watched(POD, 'a', 1.0)
        self.assertEqual(self.stub.podcast_source_urls(), [])  # all watched: no Podcasts accordion
        self.merge(POD, episode('b', '2026-02-01'), episode('a', '2026-01-01'))
        self.assertEqual(self.stub.podcast_source_urls(), [POD])

    def test_a_podcast_never_read_is_not_listed(self):
        self.assertEqual(self.stub.podcast_source_urls(), [])

    def test_one_that_cannot_be_read_does_not_show_the_accordion_by_itself(self):
        self.stub.podcast_errors[POD] = 'timed out'
        self.assertEqual(self.stub.podcast_source_urls(), [])

    def test_one_that_cannot_be_read_is_listed_with_one_that_has_something_new_in_config_order(self):
        self.sources = [(POD, None, None), (POD2, None, None)]
        self.stub.podcast_errors[POD] = 'timed out'
        self.merge(POD2, episode('a', '2026-01-01'))
        self.assertEqual(self.stub.podcast_source_urls(), [POD, POD2])  # so the failure can be retried

    def test_one_with_episodes_that_failed_its_last_check_is_still_listed(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.stub.podcast_errors[POD] = 'timed out'
        self.assertEqual(self.stub.podcast_source_urls(), [POD])

    def test_one_with_nothing_left_stays_while_a_download_is_going_on(self):
        self.sources = [(POD, None, None), (POD2, None, None)]
        self.merge(POD, episode('a', '2026-01-01'))
        self.stub.podcasts.mark_watched(POD, 'a', 1.0)
        self.merge(POD2, episode('x', '2026-01-01'))
        gate = threading.Event()
        self.stub.podcast_queue.enqueue([rt.DownloadJob((POD, 'a'), lambda control: gate.wait(10), POD)])
        self.assertEqual(self.stub.podcast_source_urls(), [POD, POD2])
        gate.set()
        self.settle()
        self.assertEqual(self.stub.podcast_source_urls(), [POD2])

    def test_a_podcast_that_left_the_config_is_not_listed(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.sources = []
        self.assertEqual(self.stub.podcast_source_urls(), [])


class TestRemoving(TmpConfigCase):
    def setUp(self):
        super().setUp()
        self.db = rt.Db(':memory:', rt.MIGRATIONS + rt.PODCAST_MIGRATIONS)
        self.addCleanup(self.db.close)
        self.idle = []
        for target, kwargs in ((rt.GLib, {'idle_add': mock.Mock(side_effect=lambda f, *a: self.idle.append((f, a)))}),):
            patcher = mock.patch.multiple(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.conf('[movies]\nahead=1\n\n[podcasts]\n# mine\nhttps://example.com/pod.xml|Pod\nhttps://example.com/pod2.xml|Two\n')
        self.stub = Stub(self.db)
        self.merge(POD, episode('a', '2026-01-01'))
        self.merge(POD2, episode('x', '2026-01-01'))

    def merge(self, url, *episodes):
        self.stub.podcasts.merge(url, 'T', list(episodes))

    def lines(self):
        with open(rt.CONFIG_FILE) as f:
            return f.read()

    def test_a_podcast_with_everything_watched_goes_from_the_config_and_from_the_books(self):
        self.stub.podcasts.mark_watched(POD, 'a', 1.0)
        self.stub.podcast_errors[POD] = 'old'
        self.stub._podcast_known = {POD, POD2}
        self.assertEqual(self.stub.remove_consumed_podcasts([POD]), [POD])
        self.assertEqual(self.lines(), '[movies]\nahead=1\n\n[podcasts]\n# mine\nhttps://example.com/pod2.xml|Two\n')
        self.assertEqual(self.stub.podcasts.urls(), [POD2])
        self.assertEqual(self.stub.podcast_errors, {})
        self.assertEqual(self.stub._podcast_known, {POD2})  # putting it back later reads it as new
        self.assertEqual(self.idle[-1], (self.stub._media_rows_removed, ([POD],)))

    def test_one_with_something_left_is_not_removed_even_when_asked(self):
        self.assertEqual(self.stub.remove_consumed_podcasts([POD]), [])
        self.assertIn('pod.xml', self.lines())
        self.assertEqual(sorted(self.stub.podcasts.urls()), [POD, POD2])
        self.assertEqual(self.idle, [])

    def test_one_that_is_not_in_the_config_is_left_alone(self):
        self.stub.podcasts.mark_watched(POD, 'a', 1.0)
        self.conf('[podcasts]\nhttps://example.com/pod2.xml|Two\n')
        self.assertEqual(self.stub.remove_consumed_podcasts([POD]), [])
        self.assertEqual(self.stub.podcasts.urls().count(POD), 1)

    def test_a_podcast_never_read_is_not_removed(self):
        self.stub.podcasts.forget(POD)
        self.assertEqual(self.stub.remove_consumed_podcasts([POD]), [])
        self.assertIn('pod.xml', self.lines())

    def test_when_the_config_cannot_be_written_nothing_is_forgotten(self):
        self.stub.podcasts.mark_watched(POD, 'a', 1.0)
        with mock.patch.object(rt.os, 'replace', side_effect=OSError('read-only')):
            self.assertEqual(self.stub.remove_consumed_podcasts([POD]), [])
        self.assertIn('pod.xml', self.lines())
        self.assertIn(POD, self.stub.podcasts.urls())

    def test_the_downloads_of_a_removed_podcast_are_stopped(self):
        self.stub.podcasts.mark_watched(POD, 'a', 1.0)
        self.stub.podcast_queue = mock.Mock()
        self.stub.remove_consumed_podcasts([POD])
        self.stub.podcast_queue.cancel_group.assert_called_once_with(POD, wait=5)

    def test_all_the_finished_ones_at_once(self):
        for url, name in ((POD, 'a'), (POD2, 'x')):
            self.stub.podcasts.mark_watched(url, name, 1.0)
        self.assertEqual(self.stub.remove_consumed_podcasts([POD, POD2]), [POD, POD2])
        self.assertEqual(self.lines(), '[movies]\nahead=1\n\n[podcasts]\n# mine\n')

    def test_which_podcasts_are_finished_is_asked_of_the_config_and_the_books(self):
        self.assertEqual(self.stub._consumed_podcasts(), [])
        self.stub.podcasts.mark_watched(POD2, 'x', 1.0)
        self.assertEqual(self.stub._consumed_podcasts(), [(POD2, 'Two')])


class TestSkipping(PodcastCase):
    def setUp(self):
        super().setUp()
        self.merge(POD, episode('a', '2026-01-01'))
        self.merge(POD, episode('c', '2026-03-01', title='Pod: Newest'), episode('b', '2026-02-01', title='Pod: Newer'),
                   episode('a', '2026-01-01'))

    def mock_queue(self):
        self.queue = self.stub.podcast_queue = mock.Mock()
        return self.queue

    def ids(self):
        return [e['id'] for e in self.stub.podcasts.next_unwatched(POD, 10)]

    def test_a_skipped_episode_is_not_played_and_the_podcast_goes_on_to_the_next(self):
        self.mock_queue()
        self.assertTrue(self.stub.skip_podcast_episode(POD, 'c'))
        self.assertEqual(self.ids(), ['b', 'a'])
        self.assertEqual(self.stub.podcasts.last_skipped(POD)['id'], 'c')
        self.assertIsNone(self.stub.podcasts.last_watched(POD))

    def test_what_waits_to_download_of_it_is_dropped_and_the_next_ones_are_planned_instead(self):
        queue = self.mock_queue()
        self.stub.skip_podcast_episode(POD, 'c')
        queue.cancel_keys.assert_called_once_with([(POD, 'c')])
        self.assertEqual([job.key for call in queue.enqueue.call_args_list for job in call.args[0]], [(POD, 'b'), (POD, 'a')])

    def test_the_rows_are_refreshed(self):
        self.mock_queue()
        self.stub._refresh_podcast_rows = mock.Mock()
        self.stub.skip_podcast_episode(POD, 'c')
        self.stub._refresh_podcast_rows.assert_called_once_with()

    def test_a_download_of_it_that_runs_is_told_to_stop_and_leaves_no_partial_file(self):
        self.stub._plan_podcast_downloads = mock.Mock()
        started, folder = threading.Event(), os.path.join(self.dir, 'Pod')

        def download(paths, files, progress=None, cancelled=None, screen=None):
            os.makedirs(folder, exist_ok=True)
            with open(paths['video'] + '.part', 'wb') as part:
                part.write(b'half')
            started.set()
            while not cancelled():
                threading.Event().wait(0.01)
            raise rt.DownloadCancelled()
        with mock.patch.object(rt, 'download_episode', side_effect=download):
            self.stub.podcast_queue.enqueue([self.stub._podcast_job(POD, 'c')])
            self.assertTrue(started.wait(10))
            self.assertTrue(self.stub.skip_podcast_episode(POD, 'c'))
            self.settle()
        self.assertEqual(os.listdir(folder), [])
        self.assertIsNone(self.stub.podcast_queue.state((POD, 'c')))

    def test_a_file_that_is_already_on_disk_stays(self):
        self.mock_queue()
        path = os.path.join(self.dir, 'c.mp3')
        open(path, 'wb').close()
        self.stub.podcasts.set_file(POD, 'c', path)
        self.stub.skip_podcast_episode(POD, 'c')
        self.assertTrue(os.path.exists(path))
        self.assertEqual(self.stub.podcasts.episode(POD, 'c')['video'], path)
        self.stub._trash_episode_files.assert_not_called()

    def test_nothing_is_skipped_while_mpv_is_on_the_podcast(self):
        queue = self.mock_queue()
        rt.set_media_playing(POD, 'c')
        self.addCleanup(rt.clear_media_playing, POD, 'c')
        self.assertFalse(self.stub.skip_podcast_episode(POD, 'c'))
        self.assertEqual(self.ids(), ['c', 'b', 'a'])
        queue.cancel_keys.assert_not_called()

    def test_an_episode_that_was_watched_meanwhile_is_not_skipped_over_it(self):
        queue = self.mock_queue()
        self.stub.podcasts.mark_watched(POD, 'c', 1.0)
        self.assertFalse(self.stub.skip_podcast_episode(POD, 'c'))
        self.assertEqual(self.stub.podcasts.episode(POD, 'c')['played'], 1.0)
        queue.cancel_keys.assert_not_called()
        queue.enqueue.assert_not_called()

    def test_in_stream_mode_it_is_skipped_the_same_and_nothing_is_queued(self):
        queue = self.mock_queue()
        self.mode = 'stream'
        self.assertTrue(self.stub.skip_podcast_episode(POD, 'c'))
        self.assertEqual(self.ids(), ['b', 'a'])
        queue.enqueue.assert_not_called()

    def test_a_podcast_whose_episodes_are_all_skipped_is_finished_like_one_that_was_watched(self):
        self.mock_queue()
        for name in 'cba':
            self.assertTrue(self.stub.skip_podcast_episode(POD, name))
        self.assertEqual(self.stub._consumed_podcasts(), [(POD, 'Pod')])

    def test_the_last_skipped_can_be_brought_back(self):
        self.mock_queue()
        self.stub.skip_podcast_episode(POD, 'c')
        self.stub.skip_podcast_episode(POD, 'b')
        self.assertTrue(self.stub.mark_podcast_unwatched(POD, self.stub.podcasts.last_skipped(POD)['id']))
        self.assertEqual(self.ids(), ['b', 'a'])


@unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
class TestWidgets(PodcastCase):
    def setUp(self):
        super().setUp()
        self.merge(POD, episode('a', '2026-01-01', title='Pod: Older'))
        self.merge(POD, episode('b', '2026-02-01', title='Pod: Newer'), episode('a', '2026-01-01', title='Pod: Older'))

    def texts(self, widget):
        found = []

        def walk(w):
            if isinstance(w, rt.Gtk.Label):
                found.append(w.get_label())
            if isinstance(w, rt.Gtk.Container):
                for child in w.get_children():
                    walk(child)
        walk(widget)
        return found

    def test_a_row_says_the_podcast_the_next_episode_and_where_it_stands(self):
        row = self.stub.build_podcast_row(POD)
        self.assertEqual(row.podcast_source, POD)
        self.assertTrue(row.get_activatable())
        self.assertFalse(row.get_selectable())
        self.assertIn('<b>Pod</b> - 2026-02-01 Newer', row.podcast_label.get_label())
        self.assertIn('- not downloaded - 1 new', row.podcast_stats.get_label())
        self.assertIn('Click to download', row.get_tooltip_markup())

    def test_the_row_follows_the_download_and_the_file(self):
        row = self.stub.build_podcast_row(POD)
        self.stub.podcast_queue = mock.Mock()
        self.stub.podcast_queue.state.return_value = {'state': 'downloading', 'percent': 40}
        self.stub._update_podcast_row(row)
        self.assertIn('40%', row.podcast_stats.get_label())
        self.stub.podcast_queue.state.return_value = None
        path = os.path.join(self.dir, 'b.mp3')
        open(path, 'wb').close()
        self.stub.podcasts.set_file(POD, 'b', path)
        self.stub._update_podcast_row(row)
        self.assertIn('ready', row.podcast_stats.get_label())

    def test_a_row_for_a_podcast_that_never_read_shows_its_error_and_without_one_stays_empty(self):
        self.sources = [(POD2, 'Two', None)]
        row = self.stub.build_podcast_row(POD2)
        self.assertEqual(row.podcast_label.get_label(), '')
        self.stub.podcast_errors[POD2] = 'the server answered 404'
        self.stub._update_podcast_row(row)
        self.assertIn('cannot be read', row.podcast_label.get_label())
        self.assertIn('the server answered 404', row.get_tooltip_markup())

    def test_a_title_with_markup_in_it_cannot_break_the_row(self):
        self.merge(POD, episode('z', '2026-05-01', title='Fish & <chips>'), episode('b', '2026-02-01'), episode('a', '2026-01-01'))
        row = self.stub.build_podcast_row(POD)
        self.assertIn('Fish &amp; &lt;chips&gt;', row.podcast_label.get_label())

    def test_the_rows_are_updated_in_place_only_while_the_popup_is_there(self):
        accordion = rt.PodcastAccordion(self.stub)
        accordion.build()
        self.stub._podcast_accordion = accordion
        accordion.listbox.add(self.stub.build_podcast_row(POD))
        self.stub.podcasts.mark_watched(POD, 'b', 1.0)
        self.stub.popup = None
        self.assertFalse(self.stub._refresh_podcast_rows())
        self.assertIn('Newer', accordion.listbox.get_children()[0].podcast_label.get_label())
        self.stub.popup = mock.MagicMock()
        self.stub._refresh_podcast_rows()
        self.assertIn('Older', accordion.listbox.get_children()[0].podcast_label.get_label())

    def test_the_menu_of_a_podcast_with_something_left_cannot_remove_it_and_says_why(self):
        menu = self.stub._podcast_menu_content(POD, rt.Gtk.Popover())
        buttons = {b.get_label(): b for b in menu.get_children() if isinstance(b, rt.Gtk.Button)}
        self.assertEqual(sorted(buttons), ['Remove from list', 'Skip this episode'])
        self.assertFalse(buttons['Remove from list'].get_sensitive())
        self.assertEqual(buttons['Remove from list'].get_tooltip_text(), '2 unwatched episodes left')

    def test_one_episode_left_is_said_in_the_singular(self):
        self.stub.podcasts.mark_watched(POD, 'a', 1.0)
        menu = self.stub._podcast_menu_content(POD, rt.Gtk.Popover())
        button = [w for w in menu.get_children() if isinstance(w, rt.Gtk.Button) and w.get_label() == 'Remove from list'][0]
        self.assertEqual(button.get_tooltip_text(), '1 unwatched episode left')

    def test_a_finished_podcast_can_be_removed_and_the_last_watched_put_back(self):
        for name in 'ab':
            self.stub.podcasts.mark_watched(POD, name, 100.0 if name == 'a' else 200.0)
        menu = self.stub._podcast_menu_content(POD, rt.Gtk.Popover())
        buttons = {b.get_label(): b for b in menu.get_children() if isinstance(b, rt.Gtk.Button)}
        self.assertEqual(sorted(buttons), ['Mark as not watched', 'Remove from list'])
        self.assertTrue(buttons['Remove from list'].get_sensitive())
        self.assertIn('[podcasts]', buttons['Remove from list'].get_tooltip_text())
        self.assertEqual(buttons['Mark as not watched'].get_tooltip_text(), 'Puts "Pod: Newer" back as not watched.')
        self.assertEqual(self.texts(menu)[0], '<b>Pod</b>')

    def menu_buttons(self, url=POD):
        menu = self.stub._podcast_menu_content(url, rt.Gtk.Popover())
        return {b.get_label(): b for b in menu.get_children() if isinstance(b, rt.Gtk.Button)}

    def test_the_menu_offers_to_skip_the_episode_the_row_shows_and_says_which(self):
        buttons = self.menu_buttons()
        self.assertEqual(list(buttons), ['Skip this episode', 'Remove from list'])
        self.assertTrue(buttons['Skip this episode'].get_sensitive())
        self.assertEqual(buttons['Skip this episode'].get_tooltip_text(),
                         'Skips "Pod: Newer": it is not played and does not come back.')

    def test_the_skip_button_skips_that_episode_and_closes_the_menu(self):
        popover = mock.Mock()
        self.stub._plan_podcast_downloads = mock.Mock()
        menu = self.stub._podcast_menu_content(POD, popover)
        next(b for b in menu.get_children() if isinstance(b, rt.Gtk.Button) and b.get_label() == 'Skip this episode').clicked()
        popover.popdown.assert_called_once_with()
        self.assertEqual([e['id'] for e in self.stub.podcasts.next_unwatched(POD, 5)], ['a'])

    def test_the_skip_button_is_greyed_while_the_podcast_plays(self):
        rt.set_media_playing(POD, 'b')
        self.addCleanup(rt.clear_media_playing, POD, 'b')
        button = self.menu_buttons()['Skip this episode']
        self.assertFalse(button.get_sensitive())
        self.assertEqual(button.get_tooltip_text(), 'Not while this podcast plays.')

    def test_a_skipped_episode_can_be_brought_back_by_the_menu_and_is_not_offered_as_not_watched(self):
        self.stub.podcasts.mark_skipped(POD, 'b', 100.0)
        buttons = self.menu_buttons()
        self.assertEqual(list(buttons), ['Skip this episode', 'Remove from list', 'Bring back the last skipped'])
        self.assertEqual(buttons['Skip this episode'].get_tooltip_text(),
                         'Skips "Pod: Older": it is not played and does not come back.')
        self.assertEqual(buttons['Bring back the last skipped'].get_tooltip_text(), 'Puts "Pod: Newer" back on the list.')
        self.stub._plan_podcast_downloads = mock.Mock()
        popover = mock.Mock()
        menu = self.stub._podcast_menu_content(POD, popover)
        next(b for b in menu.get_children() if isinstance(b, rt.Gtk.Button) and b.get_label() == 'Bring back the last skipped').clicked()
        popover.popdown.assert_called_once_with()
        self.assertEqual(self.stub.podcasts.next_unwatched(POD, 1)[0]['id'], 'b')

    def test_a_podcast_with_everything_skipped_has_nothing_to_skip_and_can_be_removed(self):
        for name in 'ab':
            self.stub.podcasts.mark_skipped(POD, name, 100.0)
        buttons = self.menu_buttons()
        self.assertEqual(list(buttons), ['Remove from list', 'Bring back the last skipped'])
        self.assertTrue(buttons['Remove from list'].get_sensitive())

    def test_the_row_after_a_skip_shows_the_next_episode_and_no_last_watched(self):
        row = self.stub.build_podcast_row(POD)
        self.stub.podcasts.mark_skipped(POD, 'b', 100.0)
        self.stub._update_podcast_row(row)
        self.assertIn('Older', row.podcast_label.get_label())
        self.assertNotIn('Last watched', row.get_tooltip_markup())

    def test_the_buttons_do_what_they_say(self):
        for name in 'ab':
            self.stub.podcasts.mark_watched(POD, name, 100.0 if name == 'a' else 200.0)
        popover = mock.Mock()
        self.stub._plan_podcast_downloads = mock.Mock()
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.stub._podcast_menu_remove(None, popover, [POD])
        popover.popdown.assert_called_once_with()
        thread.assert_called_once_with(target=self.stub.remove_consumed_podcasts, args=([POD],), daemon=True)
        self.stub._podcast_menu_unwatch(None, popover, POD, 'b')
        self.assertEqual(self.stub.podcasts.next_unwatched(POD, 1)[0]['id'], 'b')

    def test_with_more_than_one_finished_there_is_a_button_for_all_of_them(self):
        self.sources = [(POD, 'Pod', None), (POD2, 'Two', None)]
        self.merge(POD2, episode('x', '2026-01-01'))
        for url, name in ((POD, 'a'), (POD, 'b'), (POD2, 'x')):
            self.stub.podcasts.mark_watched(url, name, 1.0)
        menu = self.stub._podcast_menu_content(POD, rt.Gtk.Popover())
        every = [b for b in menu.get_children() if isinstance(b, rt.Gtk.Button) and b.get_label().startswith('Remove all')]
        self.assertEqual([b.get_label() for b in every], ['Remove all 2 fully watched'])
        self.assertIn('Pod, Two', every[0].get_tooltip_text())

    def test_the_menu_of_a_podcast_never_read_says_so(self):
        self.sources = [(POD2, 'Two', None)]
        menu = self.stub._podcast_menu_content(POD2, rt.Gtk.Popover())
        button = [w for w in menu.get_children() if isinstance(w, rt.Gtk.Button)][0]
        self.assertEqual(button.get_tooltip_text(), 'This podcast has not been read yet')

    def test_the_menu_is_shown_by_the_shared_popover_with_this_rows_podcast(self):
        row = mock.Mock(podcast_source=POD)
        self.stub._show_podcast_menu(row, mock.Mock())
        (shown_row, _event, content), _ = self.stub._show_row_menu.call_args
        self.assertIs(shown_row, row)
        self.assertEqual(self.texts(content(rt.Gtk.Popover()))[0], '<b>Pod</b>')


@unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
class TestAccordion(PodcastCase):
    def setUp(self):
        super().setUp()
        self.accordion = rt.PodcastAccordion(self.stub)
        self.header, self.revealer = self.accordion.build()
        self.addCleanup(self.accordion.dispose)

    def rows(self):
        return self.accordion.listbox.get_children()

    def test_nothing_shows_while_there_is_nothing_to_show(self):
        self.accordion.refresh()
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.header.get_visible())
        self.assertFalse(self.revealer.get_visible())

    def test_a_podcast_with_something_to_watch_shows_the_accordion_with_its_count(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.accordion.refresh()
        self.assertEqual([r.podcast_source for r in self.rows()], [POD])
        self.assertTrue(self.header.get_visible())
        self.assertTrue(self.revealer.get_visible())
        self.assertFalse(self.revealer.get_reveal_child())  # collapsed until it is opened
        self.assertEqual(self.accordion.header_label.get_label(), '<b>Podcasts (1)</b>')

    def test_the_accordion_goes_away_again_when_the_last_episode_is_watched(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.accordion.refresh()
        self.stub.podcasts.mark_watched(POD, 'a', 1.0)
        self.accordion.refresh()
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.header.get_visible())

    def test_a_notice_stands_over_the_rows_and_by_itself_it_shows_the_accordion_without_a_count(self):
        self.leftover_media_sources.return_value = [('https://old.example/feed.xml', 'Old Pod')]
        self.accordion.refresh()
        self.assertEqual(len(self.rows()), 1)
        notice = self.rows()[0]
        self.assertTrue(notice.podcast_notice)
        self.assertFalse(notice.get_activatable())
        self.assertIn('Old Pod', notice.get_child().get_label())
        self.assertTrue(self.header.get_visible())
        self.assertEqual(self.accordion.header_label.get_label(), '<b>Podcasts</b>')
        self.merge(POD, episode('a', '2026-01-01'))
        self.accordion.refresh()
        self.assertEqual([getattr(r, 'podcast_notice', False) or r.podcast_source for r in self.rows()], [True, POD])
        self.assertIn('(1)', self.accordion.header_label.get_label())  # the notice is not counted

    def test_clicking_the_header_opens_and_closes_it(self):
        self.header.clicked()
        self.assertTrue(self.revealer.get_reveal_child())
        self.header.clicked()
        self.assertFalse(self.revealer.get_reveal_child())

    def test_activating_a_row_plays_its_podcast_and_the_notice_does_nothing(self):
        self.stub.on_podcast_row_clicked = mock.Mock()
        self.merge(POD, episode('a', '2026-01-01'))
        self.leftover_media_sources.return_value = [('https://old.example/feed.xml', 'Old Pod')]
        self.accordion.refresh()
        notice, row = self.rows()
        self.accordion._on_row_activated(self.accordion.listbox, notice)
        self.stub.on_podcast_row_clicked.assert_not_called()
        self.accordion._on_row_activated(self.accordion.listbox, row)
        self.stub.on_podcast_row_clicked.assert_called_once_with(POD)

    def test_a_right_click_on_a_row_opens_its_menu_and_one_elsewhere_does_not(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.accordion.refresh()
        self.stub._show_podcast_menu = mock.Mock()
        row = self.rows()[0]
        with mock.patch.object(self.accordion.listbox, 'get_row_at_y', return_value=row):
            event = mock.Mock(button=3, y=1)
            self.assertTrue(self.accordion._on_button_press(self.accordion.listbox, event))
            self.stub._show_podcast_menu.assert_called_once_with(row, event)
            self.assertFalse(self.accordion._on_button_press(self.accordion.listbox, mock.Mock(button=1, y=1)))
        with mock.patch.object(self.accordion.listbox, 'get_row_at_y', return_value=None):
            self.assertFalse(self.accordion._on_button_press(self.accordion.listbox, mock.Mock(button=3, y=1)))

    def test_disposing_destroys_the_rows(self):
        self.merge(POD, episode('a', '2026-01-01'))
        self.accordion.refresh()
        row = self.rows()[0]
        self.accordion.dispose()
        self.assertFalse(row.get_realized() and row.get_parent())
        self.assertEqual(self.accordion.listbox.get_children(), [])


class TestTheApp(unittest.TestCase):
    def test_the_database_is_opened_with_the_tables_of_the_podcasts(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = os.path.join(folder, 'media.db')
        with mock.patch.object(rt, 'MEDIA_DB_FILE', path):
            db = rt._open_media_db()
            self.addCleanup(db.close)
        self.assertEqual(db.path, path)
        self.assertIn('podcast_episodes', [r[0] for r in db.all("SELECT name FROM sqlite_master WHERE type = 'table'")])

    def test_a_file_that_cannot_be_opened_is_a_reason_to_run_without_it_not_to_stay_out_of_the_tray(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = os.path.join(folder, 'media.db')
        newer = rt.open_db(path, rt.MIGRATIONS + rt.PODCAST_MIGRATIONS + rt.MUSIC_MIGRATIONS + rt.LIBRARY_MIGRATIONS + ('CREATE TABLE later (x INTEGER);',))  # a later version's file
        newer.close()
        with mock.patch.object(rt, 'MEDIA_DB_FILE', path), mock.patch.object(rt, '_log') as log:
            db = rt._open_media_db()
            self.addCleanup(db.close)
        self.assertEqual(db.path, ':memory:')
        self.assertIn('podcast_episodes', [r[0] for r in db.all("SELECT name FROM sqlite_master WHERE type = 'table'")])
        self.assertIn('media.db could not be opened', log.call_args.args[0])
        self.assertTrue(os.path.exists(path))  # the file it could not use is left as it was

    def test_the_tray_has_the_podcasts_mixin_and_the_podcast_accordion_is_one_of_the_popups(self):
        self.assertTrue(issubclass(rt.FluxTray, rt.PodcastsMixin))
        self.assertIs(rt.PodcastAccordion.__module__, rt.PodcastsMixin.__module__)


if __name__ == '__main__':
    unittest.main()
