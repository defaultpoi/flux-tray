import os
import threading
import unittest
from unittest import mock

from facade import rt
from helpers import TmpConfigCase
from flux_tray import hls


class FakeStreamlinkProc:
    def __init__(self, output_lines):
        self.stdout = iter(output_lines)
        self.terminated = False

    def poll(self):
        return 0 if self.terminated else None

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.terminated = True


class TestLiveRowHelpers(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, rt, '_playing', rt._playing)

    def test_window_title_is_bullet_separated_and_skips_empties(self):
        self.assertEqual(rt.stream_window_title('Twitch', 'user', 'My title'), 'Twitch \u00b7 user \u00b7 My title')
        self.assertEqual(rt.stream_window_title('YouTube', 'user', None), 'YouTube \u00b7 user')
        self.assertEqual(rt.stream_window_title('YouTube', 'user', ''), 'YouTube \u00b7 user')

    def test_marker_is_dot_or_text_form_triangle(self):
        self.assertIn('\u25cf', rt.live_marker_markup('#123456', False))
        playing = rt.live_marker_markup('#123456', True)
        self.assertIn('\u25b6\ufe0e', playing)
        self.assertNotIn('\u25cf', playing)
        self.assertIn('#123456', playing)

    def test_is_stream_playing_tracks_site_channel_and_process(self):
        proc = FakeStreamlinkProc([])
        rt._playing = (proc, 'Twitch', 'chan')
        self.assertTrue(rt.is_stream_playing('Twitch', 'chan'))
        self.assertFalse(rt.is_stream_playing('YouTube', 'chan'))
        self.assertFalse(rt.is_stream_playing('Twitch', 'other'))
        proc.terminated = True  # streamlink exited -> no longer playing
        self.assertFalse(rt.is_stream_playing('Twitch', 'chan'))

    def test_nothing_playing(self):
        rt._playing = None
        self.assertFalse(rt.is_stream_playing('Twitch', 'chan'))

    def test_playing_is_recorded_after_successful_load_with_bullet_title(self):
        rt._streamlink_proc = None
        proc = FakeStreamlinkProc(['access with one of:\n'])
        titles = []
        with mock.patch.object(rt.subprocess, 'Popen', return_value=proc), \
                mock.patch.object(rt, '_load_in_mpv', side_effect=lambda u, t: titles.append(t) or True), \
                mock.patch.object(rt.threading, 'Thread'), mock.patch.object(rt.threading, 'Timer'):
            rt._play_in_shared_mpv('twitch.tv/x', 'best', 'Twitch', 'x', 'https://twitch.tv/x', 'Stream title')
        self.assertEqual(titles, ['Twitch \u00b7 x \u00b7 Stream title'])
        self.assertTrue(rt.is_stream_playing('Twitch', 'x'))
        rt._streamlink_proc = None


class TestTheLatestClickWins(unittest.TestCase):
    def test_every_way_of_playing_takes_the_place_of_a_lookup_clicked_before_it(self):
        for play in (lambda: rt.play_media_file('/tmp/no-such-file', 'x'), lambda: rt.play_stream('https://cdn.example/x', 'x'),
                     lambda: rt.open_twitch_stream('chan'), lambda: rt.open_youtube_stream('@chan')):
            earlier = rt.PlayRequest()
            self.assertFalse(earlier.superseded())
            with mock.patch.object(rt.shutil, 'which', return_value=None), mock.patch.object(rt.subprocess, 'Popen'), \
                    mock.patch.object(rt.webbrowser, 'open'):
                play()
            self.assertTrue(earlier.superseded())

    def test_a_live_stream_clicked_before_something_else_is_not_loaded_and_the_one_playing_stays(self):
        old, new = FakeStreamlinkProc([]), FakeStreamlinkProc(['access with one of:\n'])
        rt._streamlink_proc = old
        self.addCleanup(setattr, rt, '_streamlink_proc', None)
        request = rt.PlayRequest()
        rt.PlayRequest()  # something else was clicked while streamlink was starting
        with mock.patch.object(rt.subprocess, 'Popen', return_value=new), mock.patch.object(rt, '_load_in_mpv') as load, \
                mock.patch.object(rt.webbrowser, 'open') as wb_open:
            rt._play_in_shared_mpv('twitch.tv/y', 'best', 'Twitch', 'y', 'https://twitch.tv/y', request=request)
        load.assert_not_called()
        wb_open.assert_not_called()
        self.assertTrue(new.terminated)
        self.assertFalse(old.terminated)
        self.assertIs(rt._streamlink_proc, old)


class TestOpenLiveStream(unittest.TestCase):
    def _which_ok(self):
        return mock.patch.object(rt.shutil, 'which', side_effect=lambda x: '/usr/bin/' + x)

    def test_twitch_starts_worker_thread_with_url_and_quality(self):
        with self._which_ok(), mock.patch.object(rt.threading, 'Thread') as thread, \
                mock.patch.object(rt.webbrowser, 'open') as wb_open:
            rt.open_twitch_stream('somechan', '720p60')
        thread.assert_called_once()
        self.assertIs(thread.call_args.kwargs['target'], rt._play_in_shared_mpv)
        self.assertEqual(thread.call_args.kwargs['args'], (
            'twitch.tv/somechan', '720p60', 'Twitch', 'somechan', 'https://twitch.tv/somechan', None, None))
        thread.return_value.start.assert_called_once()
        wb_open.assert_not_called()

    def test_twitch_defaults_to_best_quality(self):
        with self._which_ok(), mock.patch.object(rt.threading, 'Thread') as thread, \
                mock.patch.object(rt.webbrowser, 'open'):
            rt.open_twitch_stream('somechan')
        self.assertEqual(thread.call_args.kwargs['args'][1], 'best')

    def test_twitch_falls_back_to_browser_when_streamlink_missing(self):
        with mock.patch.object(rt.shutil, 'which', return_value=None), \
                mock.patch.object(rt.threading, 'Thread') as thread, \
                mock.patch.object(rt.webbrowser, 'open') as wb_open:
            rt.open_twitch_stream('somechan')
        thread.assert_not_called()
        wb_open.assert_called_once_with('https://twitch.tv/somechan')

    def test_twitch_falls_back_to_browser_when_thread_start_raises(self):
        with self._which_ok(), mock.patch.object(rt.threading, 'Thread', side_effect=RuntimeError), \
                mock.patch.object(rt.webbrowser, 'open') as wb_open:
            rt.open_twitch_stream('somechan')
        wb_open.assert_called_once_with('https://twitch.tv/somechan')

    def test_youtube_starts_worker_thread(self):
        with self._which_ok(), mock.patch.object(rt.threading, 'Thread') as thread, \
                mock.patch.object(rt.webbrowser, 'open') as wb_open:
            rt.open_youtube_stream('@somehandle', '720p60')
        self.assertEqual(thread.call_args.kwargs['args'], (
            'https://www.youtube.com/@somehandle/live', '720p60', 'YouTube',
            '@somehandle', 'https://www.youtube.com/@somehandle', None, None))
        wb_open.assert_not_called()

    def test_a_display_name_travels_with_the_title_to_the_worker(self):
        with self._which_ok(), mock.patch.object(rt.threading, 'Thread') as thread:
            rt.open_twitch_stream('somechan', '720p60', title='Stream title', name='Some Name')
            twitch_args = thread.call_args.kwargs['args']
            rt.open_youtube_stream('@somehandle', '720p60', title='Stream title', name='Other Name')
            youtube_args = thread.call_args.kwargs['args']
        self.assertEqual(twitch_args[-2:], ('Stream title', 'Some Name'))
        self.assertEqual(youtube_args[-2:], ('Stream title', 'Other Name'))

    def test_youtube_falls_back_to_channel_page_when_mpv_missing(self):
        with mock.patch.object(rt.shutil, 'which', side_effect=lambda x: None if x == 'mpv' else '/x'), \
                mock.patch.object(rt.webbrowser, 'open') as wb_open:
            rt.open_youtube_stream('@somehandle')
        wb_open.assert_called_once_with('https://www.youtube.com/@somehandle')


class TestDisplayNameInTheWindowTitle(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, rt, '_playing', rt._playing)
        self.addCleanup(setattr, rt, '_streamlink_proc', rt._streamlink_proc)

    def play(self, name):
        rt._streamlink_proc = None
        proc = FakeStreamlinkProc(['access with one of:\n'])
        titles = []
        with mock.patch.object(rt.subprocess, 'Popen', return_value=proc), \
                mock.patch.object(rt, '_load_in_mpv', side_effect=lambda u, t: titles.append(t) or True), \
                mock.patch.object(rt.threading, 'Thread') as thread, mock.patch.object(rt.threading, 'Timer'):
            rt._play_in_shared_mpv('twitch.tv/x', 'best', 'Twitch', 'x', 'https://twitch.tv/x', 'Stream title', name)
        return titles, thread

    def test_the_window_is_titled_with_the_display_name_instead_of_the_channel(self):
        titles, _ = self.play('Some Name')
        self.assertEqual(titles, ['Twitch \u00b7 Some Name \u00b7 Stream title'])

    def test_without_a_display_name_the_channel_is_used_as_before(self):
        titles, _ = self.play(None)
        self.assertEqual(titles, ['Twitch \u00b7 x \u00b7 Stream title'])

    def test_the_name_is_handed_on_to_the_title_refresh(self):
        _, thread = self.play('Some Name')
        refresh = [c for c in thread.call_args_list if c.kwargs.get('target') is rt._apply_stream_title][0]
        self.assertEqual(refresh.kwargs['args'][-1], 'Some Name')

    def refined(self, name, author):
        proc = FakeStreamlinkProc([])
        result = mock.Mock(stdout='{"metadata": {"author": %s, "title": "Live now"}}' % ('"%s"' % author if author else 'null'))
        with mock.patch.object(rt.subprocess, 'run', return_value=result), \
                mock.patch.object(rt, '_is_current_streamlink', return_value=True), \
                mock.patch.object(rt, '_mpv_ipc') as ipc:
            rt._apply_stream_title(proc, 'twitch.tv/x', 'Twitch', 'x', name)
        return ipc.call_args.args[0][0][2]

    def test_the_refined_title_keeps_the_configured_name_over_the_platforms_author(self):
        self.assertEqual(self.refined('Some Name', 'SomeAuthor'), 'Twitch \u00b7 Some Name \u00b7 Live now')

    def test_a_title_that_cannot_be_read_checks_the_connection(self):
        with mock.patch.object(rt.subprocess, 'run', side_effect=OSError('down')), mock.patch.object(rt, 'request_failed') as failed:
            rt._apply_stream_title(FakeStreamlinkProc([]), 'twitch.tv/x', 'Twitch', 'x')
        failed.assert_called_once_with()

    def test_without_a_name_the_platforms_author_is_used_as_before(self):
        self.assertEqual(self.refined(None, 'SomeAuthor'), 'Twitch \u00b7 SomeAuthor \u00b7 Live now')
        self.assertEqual(self.refined(None, None), 'Twitch \u00b7 x \u00b7 Live now')


class TestSharedMpv(unittest.TestCase):
    def setUp(self):
        rt._streamlink_proc = None
        self.addCleanup(setattr, rt, '_streamlink_proc', None)

    def test_streamlink_serves_locally_then_loads_into_mpv(self):
        proc = FakeStreamlinkProc(['[cli][info] Starting server, access with one of:\n', ' http://127.0.0.1:1/\n'])
        with mock.patch.object(rt.subprocess, 'Popen', return_value=proc) as popen, \
                mock.patch.object(rt, '_load_in_mpv', return_value=True) as load, \
                mock.patch.object(rt.threading, 'Thread'), \
                mock.patch.object(rt.threading, 'Timer'), \
                mock.patch.object(rt.webbrowser, 'open') as wb_open:
            rt._play_in_shared_mpv('twitch.tv/x', '720p60', 'Twitch', 'x', 'https://twitch.tv/x')
        args = popen.call_args[0][0]
        self.assertEqual(args[:5], ['streamlink', '--player-external-http',
                                    '--player-external-http-interface', '127.0.0.1',
                                    '--player-external-http-port'])
        self.assertEqual(args[6:], ['twitch.tv/x', '720p60'])
        # streamlink's log goes to stdout or stderr depending on version: merge them
        self.assertIs(popen.call_args.kwargs['stderr'], rt.subprocess.STDOUT)
        self.assertIs(popen.call_args.kwargs['stdout'], rt.subprocess.PIPE)
        load.assert_called_once_with('http://127.0.0.1:%s/' % args[5], 'Twitch \u00b7 x')
        wb_open.assert_not_called()
        self.assertFalse(proc.terminated)

    def test_never_ready_failure_is_logged_with_last_output(self):
        proc = FakeStreamlinkProc(['error: boom\n'])
        with mock.patch.object(rt.subprocess, 'Popen', return_value=proc), \
                mock.patch.object(rt.webbrowser, 'open'), \
                mock.patch.object(rt, '_log') as log:
            rt._play_in_shared_mpv('twitch.tv/x', 'best', 'Twitch', 'x', 'https://twitch.tv/x')
        self.assertIn('error: boom', log.call_args[0][0])

    def test_browser_fallback_when_streamlink_never_ready(self):
        proc = FakeStreamlinkProc(['error: no plugin\n'])
        with mock.patch.object(rt.subprocess, 'Popen', return_value=proc), \
                mock.patch.object(rt, '_load_in_mpv') as load, \
                mock.patch.object(rt, 'request_failed') as failed, \
                mock.patch.object(rt.webbrowser, 'open') as wb_open:
            rt._play_in_shared_mpv('twitch.tv/x', 'best', 'Twitch', 'x', 'https://twitch.tv/x')
        failed.assert_called_once_with()  # a stream that could not be had: the connection is checked
        load.assert_not_called()
        wb_open.assert_called_once_with('https://twitch.tv/x')
        self.assertTrue(proc.terminated)

    def test_browser_fallback_when_mpv_load_fails(self):
        proc = FakeStreamlinkProc(['access with one of:\n'])
        with mock.patch.object(rt.subprocess, 'Popen', return_value=proc), \
                mock.patch.object(rt, '_load_in_mpv', return_value=False), \
                mock.patch.object(rt.webbrowser, 'open') as wb_open:
            rt._play_in_shared_mpv('twitch.tv/x', 'best', 'Twitch', 'x', 'https://twitch.tv/x')
        wb_open.assert_called_once_with('https://twitch.tv/x')

    def test_browser_fallback_when_streamlink_launch_raises(self):
        with mock.patch.object(rt.subprocess, 'Popen', side_effect=OSError), \
                mock.patch.object(rt.webbrowser, 'open') as wb_open:
            rt._play_in_shared_mpv('twitch.tv/x', 'best', 'Twitch', 'x', 'https://twitch.tv/x')
        wb_open.assert_called_once_with('https://twitch.tv/x')

    def test_new_click_stops_previous_stream_only_after_mpv_took_the_new_one(self):
        old = FakeStreamlinkProc([])
        rt._streamlink_proc = old
        new = FakeStreamlinkProc(['access with one of:\n'])
        seen = {}

        def load(url, title):
            seen['old_alive_during_load'] = not old.terminated
            return True
        with mock.patch.object(rt.subprocess, 'Popen', return_value=new), \
                mock.patch.object(rt, '_load_in_mpv', side_effect=load), \
                mock.patch.object(rt.threading, 'Thread'), \
                mock.patch.object(rt.threading, 'Timer'):
            rt._play_in_shared_mpv('twitch.tv/y', 'best', 'Twitch', 'y', 'https://twitch.tv/y')
        self.assertTrue(seen['old_alive_during_load'])  # else mpv would quit at EOF
        self.assertTrue(old.terminated)
        self.assertFalse(new.terminated)

    def test_failed_new_click_leaves_previous_stream_playing(self):
        old = FakeStreamlinkProc([])
        rt._streamlink_proc = old
        new = FakeStreamlinkProc(['no marker\n'])
        with mock.patch.object(rt.subprocess, 'Popen', return_value=new), \
                mock.patch.object(rt.webbrowser, 'open'), mock.patch.object(rt, '_log'):
            rt._play_in_shared_mpv('twitch.tv/y', 'best', 'Twitch', 'y', 'https://twitch.tv/y')
        self.assertFalse(old.terminated)
        self.assertTrue(new.terminated)
        self.assertIs(rt._streamlink_proc, old)

    def test_superseded_failure_does_not_open_browser(self):
        def lines():
            rt._streamlink_proc = FakeStreamlinkProc([])  # a newer click took over
            yield 'no marker\n'
        proc = FakeStreamlinkProc([])
        proc.stdout = lines()
        with mock.patch.object(rt.subprocess, 'Popen', return_value=proc), \
                mock.patch.object(rt.webbrowser, 'open') as wb_open:
            rt._play_in_shared_mpv('twitch.tv/x', 'best', 'Twitch', 'x', 'https://twitch.tv/x')
        wb_open.assert_not_called()

    def test_load_in_mpv_sends_title_then_loadfile(self):
        with mock.patch.object(rt, '_ensure_mpv', return_value=True), \
                mock.patch.object(rt, '_mpv_ipc', return_value=True) as ipc:
            self.assertTrue(rt._load_in_mpv('http://127.0.0.1:9/', 'T'))
        ipc.assert_called_once_with([['set_property', 'force-media-title', 'T'],
                                     ['loadfile', 'http://127.0.0.1:9/', 'replace']])

    def test_load_in_mpv_fails_when_mpv_cannot_start(self):
        with mock.patch.object(rt, '_ensure_mpv', return_value=False):
            self.assertFalse(rt._load_in_mpv('u', 'T'))

    def test_load_in_mpv_retries_once(self):
        with mock.patch.object(rt, '_ensure_mpv', return_value=True), \
                mock.patch.object(rt, '_mpv_ipc', side_effect=[False, True]), \
                mock.patch.object(rt.time_module, 'sleep'):
            self.assertTrue(rt._load_in_mpv('u', 'T'))

    def test_ensure_mpv_reuses_running_instance(self):
        with mock.patch.object(rt, '_mpv_ipc', return_value=True), \
                mock.patch.object(rt.subprocess, 'Popen') as popen:
            self.assertTrue(rt._ensure_mpv())
        popen.assert_not_called()

    def test_ensure_mpv_launches_maximized_idle_with_ipc(self):
        mpv = mock.Mock()
        mpv.poll.return_value = None
        with mock.patch.object(rt, '_mpv_ipc', side_effect=[False, True]), \
                mock.patch.object(rt.subprocess, 'Popen', return_value=mpv) as popen, \
                mock.patch.object(rt.time_module, 'sleep'):
            self.assertTrue(rt._ensure_mpv())
        args = popen.call_args[0][0]
        self.assertEqual(args[0], 'mpv')
        self.assertIn('--window-maximized=yes', args)
        self.assertIn('--idle=once', args)
        self.assertIn(f'--input-ipc-server={rt.MPV_IPC_SOCKET}', args)

    def test_ensure_mpv_false_when_mpv_dies_at_startup(self):
        mpv = mock.Mock()
        mpv.poll.return_value = 1
        with mock.patch.object(rt, '_mpv_ipc', return_value=False), \
                mock.patch.object(rt.subprocess, 'Popen', return_value=mpv):
            self.assertFalse(rt._ensure_mpv())



class FakeMpvSocket:
    """A unix socket speaking enough of mpv's JSON IPC to answer get_property."""

    def __init__(self, path, properties, hang_up=False):
        import socket
        import threading
        self.path = path
        self.properties = properties
        self.hang_up = hang_up
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(1)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        import json
        conn, _ = self.sock.accept()
        with conn:
            buf = b''
            while True:
                chunk = conn.recv(4096)
                if not chunk or self.hang_up:
                    return
                buf += chunk
                *lines, buf = buf.split(b'\n')
                for line in lines:
                    request = json.loads(line)
                    name = request['command'][1]
                    conn.sendall(b'{"event": "property-change"}\n')  # events come between replies
                    if name in self.properties:
                        reply = {'data': self.properties[name], 'request_id': request['request_id'], 'error': 'success'}
                    else:
                        reply = {'request_id': request['request_id'], 'error': 'property unavailable'}
                    conn.sendall((json.dumps(reply) + '\n').encode())

    def close(self):
        self.sock.close()


class TestMpvProperties(unittest.TestCase):
    def setUp(self):
        import shutil
        import tempfile
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.path = self.dir + '/mpv.sock'
        patcher = mock.patch.object(rt, 'MPV_IPC_SOCKET', self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def serve(self, properties, **kwargs):
        server = FakeMpvSocket(self.path, properties, **kwargs)
        self.addCleanup(server.close)

    def test_properties_come_back_by_name(self):
        self.serve({'path': '/v/a.mp4', 'percent-pos': 41.5})
        self.assertEqual(rt._mpv_get_properties(['path', 'percent-pos']), {'path': '/v/a.mp4', 'percent-pos': 41.5})

    def test_a_property_mpv_cannot_give_is_none(self):
        self.serve({'path': '/v/a.mp4'})
        self.assertEqual(rt._mpv_get_properties(['path', 'time-remaining']), {'path': '/v/a.mp4', 'time-remaining': None})

    def test_an_mpv_that_is_not_running_gives_none(self):
        self.assertIsNone(rt._mpv_get_properties(['path']))

    def test_an_mpv_that_hangs_up_gives_none(self):
        self.serve({}, hang_up=True)
        self.assertIsNone(rt._mpv_get_properties(['path']))


class TestCountsAsWatched(unittest.TestCase):
    def test_through_to_the_credits(self):
        self.assertTrue(rt.counts_as_watched(95.0, 60.0))
        self.assertTrue(rt.counts_as_watched(90.0, None))

    def test_the_last_seconds_of_something_mostly_played(self):
        self.assertTrue(rt.counts_as_watched(75.0, 12.0))
        self.assertFalse(rt.counts_as_watched(75.0, 300.0))

    def test_a_clip_that_was_barely_started_is_not_watched(self):
        self.assertFalse(rt.counts_as_watched(10.0, 5.0))

    def test_never_seen_playing_is_not_watched(self):
        self.assertFalse(rt.counts_as_watched(None, None))
        self.assertFalse(rt.counts_as_watched(None, 3.0))

    def test_stopped_part_way(self):
        self.assertFalse(rt.counts_as_watched(40.0, 900.0))


class WatcherCase(unittest.TestCase):
    def watch(self, script, clock=None, total=None, **options):
        """Runs the watcher over scripted poll results (followed by enough silence for mpv to
        count as gone); returns what on_finished got. What on_stopped got is in self.stopped."""
        results = iter(list(script) + [None] * rt.WATCH_MAX_MISSES)
        done = []
        self.asked, self.stopped = [], []
        with mock.patch.object(rt, '_mpv_get_properties', side_effect=lambda names: self.asked.append(list(names)) or next(results)), \
                mock.patch.object(rt.time_module, 'sleep'), \
                mock.patch.object(rt.time_module, 'monotonic', side_effect=clock or (lambda: 0.0)):
            rt._watch_local_playback('/v/a.mp4', lambda percent, remaining: done.append((percent, remaining)), total_seconds=total,
                                     on_stopped=self.stopped.append, **options)
        return done

    @staticmethod
    def at(percent, remaining, path='/v/a.mp4'):
        return {'path': path, 'percent-pos': percent, 'time-remaining': remaining}


class TestWatchLocalPlayback(WatcherCase):
    def test_it_reports_the_furthest_point_when_mpv_quits(self):
        self.assertEqual(self.watch([self.at(5, 95), self.at(50, 50), self.at(96, 4), None]), [(96, 4)])

    def test_it_keeps_the_best_even_if_the_person_seeks_back(self):
        self.assertEqual(self.watch([self.at(80, 20), self.at(10, 90), None]), [(80, 20)])

    def test_it_waits_for_the_file_to_load(self):
        idle = {'path': None, 'percent-pos': None, 'time-remaining': None}
        self.assertEqual(self.watch([idle, idle, self.at(30, 70), None]), [(30, 70)])

    def test_another_file_taking_its_place_ends_the_watch(self):
        other = self.at(1, 99, path='/v/b.mp4')
        self.assertEqual(self.watch([self.at(60, 40), other, self.at(99, 1)]), [(60, 40)])

    def test_a_file_the_caller_claims_is_followed_to_its_own_end(self):
        # mpv goes on to the next file of its playlist by itself: that file is watched too, with its own callbacks
        second, claimed = [], []

        def follow(path):
            claimed.append(path)
            return {'on_finished': lambda percent, remaining: second.append((percent, remaining))}
        done = self.watch([self.at(60, 40), self.at(98, 2), self.at(1, 99, path='/v/b.mp4'), self.at(97, 3, path='/v/b.mp4'), None], follow=follow)
        self.assertEqual(done, [(98, 2)])
        self.assertEqual(claimed, ['/v/b.mp4'])
        self.assertEqual(second, [(97, 3)])  # the first reading of the second file (1 %) is not what counts: the furthest is

    def test_a_file_nobody_claims_ends_the_watch_as_before(self):
        asked = []
        done = self.watch([self.at(60, 40), self.at(1, 99, path='/v/b.mp4'), self.at(99, 1, path='/v/b.mp4')], follow=lambda path: asked.append(path))
        self.assertEqual(done, [(60, 40)])
        self.assertEqual(asked, ['/v/b.mp4'])

    def test_a_file_is_followed_after_a_followed_file_too(self):
        finished = {'/v/b.mp4': [], '/v/c.mp4': []}

        def follow(path):
            return {'on_finished': lambda percent, remaining: finished[path].append(percent)} if path in finished else None
        self.watch([self.at(90, 10), self.at(5, 95, path='/v/b.mp4'), self.at(99, 1, path='/v/b.mp4'), self.at(2, 98, path='/v/c.mp4'),
                    self.at(50, 50, path='/v/c.mp4'), None], follow=follow)
        self.assertEqual(finished, {'/v/b.mp4': [99], '/v/c.mp4': [50]})

    def test_mpv_quitting_ends_the_watch_without_asking_for_a_next_file(self):
        asked = []
        self.watch([self.at(60, 40), None], follow=lambda path: asked.append(path))
        self.assertEqual(asked, [])

    def test_a_file_that_never_loads_gives_up(self):
        idle = {'path': '/v/other.mp4', 'percent-pos': 1, 'time-remaining': 9}
        ticks = iter([0.0, 1.0, rt.WATCH_LOAD_TIMEOUT_SECONDS + 1])
        self.assertEqual(self.watch([idle, idle, idle], clock=lambda: next(ticks)), [(None, None)])

    def test_mpv_gone_before_anything_loaded(self):
        self.assertEqual(self.watch([None]), [(None, None)])

    def test_against_a_known_length_how_far_it_got_comes_from_the_time_not_mpvs_percent(self):
        # mpv's own percent for a file that is still growing is against its length so far: it says 95 % here
        growing = {'path': '/v/a.mp4', 'percent-pos': 95.0, 'time-remaining': 3.0, 'time-pos': 600.0}
        self.assertEqual(self.watch([growing, None], total=2400), [(25.0, 1800.0)])

    def test_it_always_asks_for_the_time_and_the_length_since_it_measures_what_was_played(self):
        self.watch([None])
        self.assertEqual(self.asked[0], ['path', 'percent-pos', 'time-remaining', 'time-pos', 'duration', 'pause'])
        self.watch([None], total=100)
        self.assertEqual(self.asked[0], ['path', 'percent-pos', 'time-remaining', 'time-pos', 'duration', 'pause'])

    def test_the_furthest_point_and_the_least_remaining_are_kept_against_a_known_length(self):
        at = lambda pos: {'path': '/v/a.mp4', 'percent-pos': 1, 'time-remaining': 1, 'time-pos': pos}
        self.assertEqual(self.watch([at(100), at(2300), at(50), None], total=2400), [(2300 * 100 / 2400, 100.0)])

    def test_watching_past_the_estimated_end_is_a_hundred_percent_at_most(self):
        self.assertEqual(self.watch([{'path': '/v/a.mp4', 'percent-pos': 1, 'time-remaining': 1, 'time-pos': 3000.0}, None], total=2400), [(100.0, 0.0)])

    def test_a_missing_time_is_ignored_against_a_known_length(self):
        self.assertEqual(self.watch([{'path': '/v/a.mp4', 'percent-pos': 50, 'time-remaining': 5, 'time-pos': None}, None], total=100), [(None, None)])

    def test_finishing_a_partial_file_counts_as_watched_by_the_playlists_length(self):
        percent, remaining = self.watch([{'path': '/v/a.mp4', 'percent-pos': 1, 'time-remaining': 1, 'time-pos': 2300.0}, None], total=2400)[0]
        self.assertTrue(rt.counts_as_watched(percent, remaining))
        percent, remaining = self.watch([{'path': '/v/a.mp4', 'percent-pos': 99, 'time-remaining': 1, 'time-pos': 600.0}, None], total=2400)[0]
        self.assertFalse(rt.counts_as_watched(percent, remaining))  # mpv said 99 %, the playlist says a quarter

    def test_values_that_are_not_numbers_are_ignored(self):
        bad = {'path': '/v/a.mp4', 'percent-pos': 'x', 'time-remaining': None}
        self.assertEqual(self.watch([bad, self.at(20, 80), None]), [(20, 80)])


class TestPlayMediaFile(unittest.TestCase):
    def test_a_file_is_loaded_with_its_title_and_watched(self):
        done = mock.Mock()
        with mock.patch.object(rt.shutil, 'which', return_value='/usr/bin/mpv'), \
                mock.patch.object(rt, '_load_in_mpv', return_value=True) as load, \
                mock.patch.object(rt.threading, 'Thread') as thread:
            self.assertTrue(rt.play_media_file('/v/a.mp4', 'Show \u00b7 Pilot', done))
        load.assert_called_once_with('/v/a.mp4', 'Show \u00b7 Pilot', start=None)
        self.assertEqual(thread.call_args.kwargs['target'], rt._watch_local_playback)
        self.assertEqual(thread.call_args.kwargs['args'], ('/v/a.mp4', done))
        self.assertEqual(thread.call_args.kwargs['kwargs'], {'total_seconds': None, 'on_stopped': None, 'sleep_seconds': 0, 'follow': None})
        thread.return_value.start.assert_called_once_with()

    def test_the_length_of_an_unfinished_download_is_handed_to_the_watcher(self):
        with mock.patch.object(rt.shutil, 'which', return_value='/usr/bin/mpv'), \
                mock.patch.object(rt, '_load_in_mpv', return_value=True), \
                mock.patch.object(rt.threading, 'Thread') as thread:
            rt.play_media_file('/v/a.ts.part', 'T', mock.Mock(), total_seconds=2501)
        self.assertEqual(thread.call_args.kwargs['kwargs'], {'total_seconds': 2501, 'on_stopped': None, 'sleep_seconds': 0, 'follow': None})

    def test_without_a_callback_nothing_is_watched(self):
        with mock.patch.object(rt.shutil, 'which', return_value='/usr/bin/mpv'), \
                mock.patch.object(rt, '_load_in_mpv', return_value=True), \
                mock.patch.object(rt.threading, 'Thread') as thread:
            self.assertTrue(rt.play_media_file('/v/a.mp4', 'T'))
        thread.assert_not_called()

    def test_an_mpv_that_cannot_start_means_false_and_no_watch(self):
        with mock.patch.object(rt.shutil, 'which', return_value='/usr/bin/mpv'), \
                mock.patch.object(rt, '_load_in_mpv', return_value=False), \
                mock.patch.object(rt.threading, 'Thread') as thread:
            self.assertFalse(rt.play_media_file('/v/a.mp4', 'T', mock.Mock()))
        thread.assert_not_called()

    def test_without_mpv_the_desktop_default_player_gets_the_file(self):
        with mock.patch.object(rt.shutil, 'which', return_value=None), \
                mock.patch.object(rt.subprocess, 'Popen') as popen, \
                mock.patch.object(rt, '_load_in_mpv') as load:
            self.assertTrue(rt.play_media_file('/v/a.mp4', 'T', mock.Mock()))
        self.assertEqual(popen.call_args.args[0], ['xdg-open', '/v/a.mp4'])
        load.assert_not_called()

    def test_without_mpv_or_xdg_open_it_says_so(self):
        with mock.patch.object(rt.shutil, 'which', return_value=None), \
                mock.patch.object(rt.subprocess, 'Popen', side_effect=OSError):
            self.assertFalse(rt.play_media_file('/v/a.mp4', 'T'))


class TestAWatchThatLooksBetweenTwoEntries(unittest.TestCase):
    def test_no_path_for_a_moment_is_not_the_end_of_the_watch(self):
        seen = iter([{'path': '/a', 'time-pos': 3.0}, {'path': None}, {'path': None}, {'path': '/b'}])
        ended = []
        with mock.patch.object(rt, '_mpv_get_properties', lambda names: next(seen)):
            taken_by = rt._watch_one_file('/a', lambda *a: None, poll=0.01, on_stopped=ended.append)
        self.assertEqual((taken_by, ended[0]['went_on_to']), ('/b', '/b'))


if __name__ == '__main__':
    unittest.main()


def timed(position, duration=1320.0, pause=False, path='/v/a.mp4'):
    """What mpv answers at a position of a file of `duration` seconds."""
    return {'path': path, 'percent-pos': position * 100.0 / duration, 'time-remaining': duration - position,
            'time-pos': float(position), 'duration': duration, 'pause': pause}


class TestWatchingTime(WatcherCase):
    """What the watcher measures besides the furthest point: time actually played, and where it stopped."""
    def played(self, positions, **kw):
        self.watch([timed(p) for p in positions], **kw)
        return self.stopped[0]['played']

    def test_steps_of_normal_playback_add_up(self):
        self.assertEqual(self.played([0, 2, 4, 6, 8]), 8.0)

    def test_what_played_before_the_first_look_counts(self):
        self.assertEqual(self.played([2, 4, 6]), 6.0)

    def test_a_first_reading_further_in_than_a_step_of_playing_is_not_played_time(self):
        self.assertEqual(self.played([900, 902]), 2.0)  # carried on from a place (counted by the caller), or a seek

    def test_a_file_carried_on_from_a_place_is_never_near_enough_to_the_beginning_to_count_twice(self):
        # the caller adds the place it carried on from to what was played, so the first look must not count it too
        self.assertGreater(rt.resume_point(rt.RESUME_MIN_SECONDS, watched=False), rt.WATCH_POLL_SECONDS * rt.WATCH_MAX_PLAY_SPEED + 1)

    def test_a_short_file_looked_at_too_early_the_first_time_is_still_watched_when_played_through(self):
        # CI's failure: a 1.5 s clip, the first look before mpv has a time, and mpv gone to the next file at 1.05 s
        early = {'path': '/v/a.mp4', 'percent-pos': None, 'time-remaining': None, 'time-pos': None, 'duration': None, 'pause': False}
        done = self.watch([early] + [timed(p, 1.5) for p in (0.21, 0.42, 0.63, 0.84)], poll=0.2)
        info = self.stopped[0]
        self.assertTrue(rt.counts_as_watched(*done[0], info['played'] / info['duration']), info)

    def test_a_seek_forward_is_not_played_time(self):
        self.assertEqual(self.played([0, 2, 4, 900, 902]), 6.0)

    def test_a_seek_back_is_not_played_time_and_playing_on_from_there_is(self):
        self.assertEqual(self.played([100, 102, 30, 32, 34]), 6.0)

    def test_a_pause_adds_nothing(self):
        self.assertEqual(self.played([10, 12, 12, 12, 12, 14]), 4.0)

    def test_double_speed_is_still_playing(self):
        self.assertEqual(self.played([0, 4, 8, 12]), 12.0)

    def test_a_skip_of_a_few_seconds_counts_as_the_playing_it_looks_like(self):
        self.assertEqual(self.played([0, 2, 7, 9]), 9.0)  # one 5 s key press: below the step that is told from a seek

    def test_seeking_to_the_end_to_find_ones_place_does_not_make_a_film_watched(self):
        self.watch([timed(p, 7200) for p in (0, 2, 4, 6900, 7100, 1500, 1502)])
        percent, remaining = self.watch([timed(p, 7200) for p in (0, 2, 4, 6900, 7100, 1500, 1502)])[0]
        info = self.stopped[0]
        self.assertGreaterEqual(percent, rt.WATCHED_PERCENT)  # the furthest point alone would have said watched
        self.assertFalse(rt.counts_as_watched(percent, remaining, info['played'] / info['duration']))

    def test_watching_through_does_count(self):
        self.watch([timed(p, 600) for p in range(0, 601, 2)])
        percent, remaining = self.watch([timed(p, 600) for p in range(0, 601, 2)])[0]
        info = self.stopped[0]
        self.assertTrue(rt.counts_as_watched(percent, remaining, info['played'] / info['duration']))

    def test_where_it_stopped_is_the_last_position_not_the_furthest(self):
        self.watch([timed(p) for p in (100, 102, 104, 40)])
        self.assertEqual(self.stopped[0]['position'], 40.0)

    def test_the_length_comes_from_mpv_or_from_the_playlist_when_given(self):
        self.watch([timed(10, 1320.0)])
        self.assertEqual(self.stopped[0]['duration'], 1320.0)
        self.watch([timed(10, 1320.0)], total=2400)
        self.assertEqual(self.stopped[0]['duration'], 2400)

    def test_without_times_from_mpv_nothing_is_claimed_about_playing(self):
        self.watch([self.at(30, 70), self.at(35, 65)])
        self.assertEqual(self.stopped, [{'position': None, 'played': None, 'duration': None, 'went_on_to': None}])

    def test_on_stopped_comes_before_on_finished(self):
        order = []
        results = iter([timed(10)] + [None] * rt.WATCH_MAX_MISSES)
        with mock.patch.object(rt, '_mpv_get_properties', side_effect=lambda names: next(results)), \
                mock.patch.object(rt.time_module, 'sleep'):
            rt._watch_local_playback('/v/a.mp4', lambda p, r: order.append('finished'), on_stopped=lambda i: order.append('stopped'))
        self.assertEqual(order, ['stopped', 'finished'])


class TestWatchingThroughSilence(WatcherCase):
    def test_mpv_not_answering_for_a_few_polls_does_not_end_the_watch(self):
        script = [timed(100), None, None, None, None, timed(102), timed(104)]
        self.assertEqual(self.watch(script)[0][0], 104 * 100.0 / 1320)

    def test_the_watch_goes_on_counting_after_the_silence(self):
        self.watch([timed(100), timed(102), None, None, timed(104), timed(106)])
        self.assertEqual(self.stopped[0]['played'], 6.0)

    def test_mpv_silent_for_the_allowed_polls_in_a_row_is_gone(self):
        results = iter([timed(100)] + [None] * rt.WATCH_MAX_MISSES + [timed(500)])
        done = []
        with mock.patch.object(rt, '_mpv_get_properties', side_effect=lambda names: next(results)), mock.patch.object(rt.time_module, 'sleep'):
            rt._watch_local_playback('/v/a.mp4', lambda p, r: done.append(p))
        self.assertEqual(done, [100 * 100.0 / 1320])  # the later answer was never asked for

    def test_one_fewer_silent_poll_is_still_waited_out(self):
        results = iter([timed(100)] + [None] * (rt.WATCH_MAX_MISSES - 1) + [timed(500)] + [None] * rt.WATCH_MAX_MISSES)
        done = []
        with mock.patch.object(rt, '_mpv_get_properties', side_effect=lambda names: next(results)), mock.patch.object(rt.time_module, 'sleep'):
            rt._watch_local_playback('/v/a.mp4', lambda p, r: done.append(p))
        self.assertEqual(done, [500 * 100.0 / 1320])

    def test_silence_that_comes_in_separate_stretches_never_adds_up(self):
        script = []
        for pos in range(100, 120, 2):
            script += [timed(pos)] + [None] * (rt.WATCH_MAX_MISSES - 1)
        self.assertEqual(self.watch(script)[0][0], 118 * 100.0 / 1320)


class TestSleepTimer(WatcherCase):
    LIMIT = 30 * 60

    def run_with_idle(self, idles, values=None, **kw):
        """The watcher over as many polls as there are idle readings, mpv's commands recorded."""
        values = values or [timed(100 + 2 * i) for i in range(len(idles))]
        readings = iter(idles)
        self.commands = []
        with mock.patch.object(rt, '_mpv_ipc', side_effect=lambda cmds, **k: self.commands.append(cmds) or True):
            self.watch(values, sleep_seconds=self.LIMIT, idle_seconds=lambda: next(readings, 0), **kw)
        return self.commands

    def test_input_within_the_limit_leaves_playback_alone(self):
        self.assertEqual(self.run_with_idle([0, 60, 900, self.LIMIT - 1]), [])

    def test_the_limit_without_input_pauses_playback_and_asks(self):
        commands = self.run_with_idle([0, 60, self.LIMIT])
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0][0], ['set_property', 'pause', True])
        self.assertEqual(commands[0][1][0:2], ['show-text', rt.SLEEP_PROMPT])

    def test_it_pauses_once_not_at_every_poll(self):
        self.assertEqual(len(self.run_with_idle([self.LIMIT, self.LIMIT + 2, self.LIMIT + 4, self.LIMIT + 6])), 1)

    def test_the_next_input_carries_playback_on(self):
        commands = self.run_with_idle([self.LIMIT, self.LIMIT + 2, 0.4, 3])
        self.assertEqual([c[0] for c in commands], [['set_property', 'pause', True], ['set_property', 'pause', False]])

    def test_after_carrying_on_it_can_pause_again_later(self):
        commands = self.run_with_idle([self.LIMIT, 0.4, self.LIMIT])
        self.assertEqual([c[0][2] for c in commands if c[0][0] == 'set_property'], [True, False, True])

    def test_a_pause_by_the_person_is_left_alone(self):
        values = [timed(100, pause=True), timed(100, pause=True)]
        self.assertEqual(self.run_with_idle([self.LIMIT, self.LIMIT + 2], values=values), [])

    def test_when_the_idle_time_cannot_be_told_nothing_happens(self):
        with mock.patch.object(rt, '_mpv_ipc') as ipc:
            self.watch([timed(100), timed(102)], sleep_seconds=self.LIMIT, idle_seconds=lambda: None)
        ipc.assert_not_called()

    def test_off_means_the_idle_time_is_not_even_read(self):
        reader = mock.Mock(return_value=10 ** 6)
        with mock.patch.object(rt, '_mpv_ipc') as ipc:
            self.watch([timed(100), timed(102)], sleep_seconds=0, idle_seconds=reader)
        reader.assert_not_called()
        ipc.assert_not_called()

    def test_a_pause_that_mpv_did_not_take_is_tried_again_at_the_next_poll(self):
        results = iter([False, True, True])
        self.commands = []
        with mock.patch.object(rt, '_mpv_ipc', side_effect=lambda cmds, **k: self.commands.append(cmds) or next(results)):
            self.watch([timed(100), timed(102), timed(104)], sleep_seconds=self.LIMIT, idle_seconds=lambda: self.LIMIT)
        self.assertEqual(len(self.commands), 2)

    def test_the_time_asleep_adds_nothing_to_what_was_played(self):
        self.run_with_idle([0, self.LIMIT, self.LIMIT, self.LIMIT], values=[timed(100), timed(102), timed(102), timed(102)])
        self.assertEqual(self.stopped[0]['played'], 2.0)


class TestCountingAsWatchedByPlayedTime(unittest.TestCase):
    def test_without_the_played_fraction_nothing_changes(self):
        self.assertTrue(rt.counts_as_watched(95, 100))
        self.assertTrue(rt.counts_as_watched(60, 10))
        self.assertFalse(rt.counts_as_watched(60, 100))

    def test_less_than_half_played_is_not_watched_however_far_the_playhead_got(self):
        self.assertFalse(rt.counts_as_watched(99, 5, 0.1))
        self.assertFalse(rt.counts_as_watched(99, 5, rt.WATCH_MIN_PLAYED_FRACTION - 0.01))

    def test_half_or_more_played_and_at_the_end_is_watched(self):
        self.assertTrue(rt.counts_as_watched(99, 5, rt.WATCH_MIN_PLAYED_FRACTION))
        self.assertTrue(rt.counts_as_watched(95, 300, 0.9))

    def test_playing_a_lot_but_stopping_early_is_not_watched(self):
        self.assertFalse(rt.counts_as_watched(60, 900, 0.6))


class TestResumePoint(unittest.TestCase):
    def test_nowhere_for_a_file_that_was_watched_through(self):
        self.assertIsNone(rt.resume_point(1300, watched=True))

    def test_nowhere_for_a_file_that_hardly_started_or_has_no_position(self):
        for position in (None, 0, 5, rt.RESUME_MIN_SECONDS - 0.1):
            self.assertIsNone(rt.resume_point(position, watched=False), position)

    def test_a_few_seconds_before_where_it_stopped(self):
        self.assertEqual(rt.resume_point(754.0, watched=False), 754.0 - rt.RESUME_REWIND_SECONDS)
        self.assertEqual(rt.resume_point(rt.RESUME_MIN_SECONDS, watched=False), rt.RESUME_MIN_SECONDS - rt.RESUME_REWIND_SECONDS)


class TestWhichEpisodeIsPlaying(unittest.TestCase):
    def setUp(self):
        rt.clear_media_playing()
        self.addCleanup(rt.clear_media_playing)

    def test_the_episode_of_the_source_that_is_marked(self):
        rt.set_media_playing('tv:5', 'e2')
        self.assertEqual(rt.playing_media_episode('tv:5'), 'e2')
        self.assertTrue(rt.is_media_playing('tv:5'))

    def test_another_source_nothing_and_an_ended_playback_have_none(self):
        self.assertIsNone(rt.playing_media_episode('tv:5'))
        rt.set_media_playing('tv:5', 'e2')
        self.assertIsNone(rt.playing_media_episode('tv:6'))
        rt.clear_media_playing('tv:5', 'e2')
        self.assertIsNone(rt.playing_media_episode('tv:5'))

    def test_going_on_to_the_next_episode_changes_which(self):
        rt.set_media_playing('tv:5', 'e1')
        rt.set_media_playing('tv:5', 'e2')
        rt.clear_media_playing('tv:5', 'e1')  # (what the first one's end does, later)
        self.assertEqual(rt.playing_media_episode('tv:5'), 'e2')


class TestStoppingAtTheEndOfAFile(WatcherCase):
    """A file loaded with `stop_at_end` stays on its last frame when it ends (mpv's keep-open, for that file alone) and the
    watcher quits mpv there, so a playlist never rolls into the next file by itself; pressing next still goes on."""

    def eof(self, percent=100.0, remaining=0.0, path='/v/a.mp4'):
        return {**self.at(percent, remaining, path), 'eof-reached': True}

    def test_at_its_end_mpv_is_quit_and_the_file_is_finished(self):
        with mock.patch.object(rt, '_mpv_ipc') as ipc:
            done = self.watch([self.at(60, 40), self.eof()], stop_at_end=True)
        self.assertEqual(done, [(100.0, 0.0)])
        ipc.assert_called_once_with([['quit']])

    def test_it_asks_mpv_whether_the_end_was_reached_only_when_told_to(self):
        self.watch([self.at(60, 40), None])
        self.assertNotIn('eof-reached', self.asked[0])
        self.watch([self.at(60, 40), None], stop_at_end=True)
        self.assertIn('eof-reached', self.asked[0])

    def test_without_the_flag_the_end_is_left_to_mpv(self):
        with mock.patch.object(rt, '_mpv_ipc') as ipc:
            self.watch([self.eof(), None])
        ipc.assert_not_called()

    def test_a_file_not_yet_at_its_end_is_left_playing(self):
        with mock.patch.object(rt, '_mpv_ipc') as ipc:
            self.watch([{**self.at(60, 40), 'eof-reached': False}, {**self.at(61, 39), 'eof-reached': None}, None], stop_at_end=True)
        ipc.assert_not_called()

    def test_the_end_of_another_file_is_not_the_end_of_this_one(self):
        asked = []
        with mock.patch.object(rt, '_mpv_ipc') as ipc:
            self.watch([self.at(60, 40), self.eof(path='/v/b.mp4'), None], stop_at_end=True, follow=lambda p: asked.append(p))
        ipc.assert_not_called()
        self.assertEqual(asked, ['/v/b.mp4'])

    def test_the_next_files_of_a_playlist_are_watched_to_their_end_too(self):
        finished = {}
        with mock.patch.object(rt, '_mpv_ipc') as ipc:
            self.watch([self.at(40, 60), self.at(3, 97, path='/v/b.mp4'), self.eof(path='/v/b.mp4')], stop_at_end=True,
                       follow=lambda path: {'on_finished': lambda percent, remaining: finished.update({path: percent})})
        self.assertEqual(finished, {'/v/b.mp4': 100.0})
        ipc.assert_called_once_with([['quit']])

    def test_a_file_that_somebody_moved_on_from_says_which_file_took_its_place(self):
        self.watch([self.at(30, 70), self.at(1, 99, path='/v/b.mp4')], stop_at_end=True)
        self.assertEqual(self.stopped[0]['went_on_to'], '/v/b.mp4')

    def test_a_file_that_ended_with_mpv_quitting_went_on_to_nothing(self):
        self.watch([self.at(30, 70), None])
        self.assertIsNone(self.stopped[0]['went_on_to'])


class TestLoadingToStayAtTheEnd(unittest.TestCase):
    def load(self, **kw):
        sent = []
        with mock.patch.object(rt, '_ensure_mpv', return_value=True), \
                mock.patch.object(rt, '_mpv_ipc', side_effect=lambda cmds, **k: sent.append(cmds[1]) or True):
            self.assertTrue(rt._load_in_mpv('/v/a.mp4', 'T', **kw))
        return sent

    def test_the_option_is_one_of_that_file_alone(self):
        self.assertEqual(self.load(stop_at_end=True), [['loadfile', '/v/a.mp4', 'replace', -1, 'keep-open=always']])

    def test_with_a_start_both_options_go_in_one_string(self):
        self.assertEqual(self.load(start=95.0, stop_at_end=True), [['loadfile', '/v/a.mp4', 'replace', -1, 'start=95.0,keep-open=always']])

    def test_without_the_flag_nothing_changes(self):
        self.assertEqual(self.load(), [['loadfile', '/v/a.mp4', 'replace']])
        self.assertEqual(self.load(start=95.0), [['loadfile', '/v/a.mp4', 'replace', -1, 'start=95.0']])

    def test_an_mpv_that_refuses_the_option_plays_the_file_plain(self):
        sent, answers = [], iter([False, True])
        with mock.patch.object(rt, '_ensure_mpv', return_value=True), mock.patch.object(rt, '_log') as log, \
                mock.patch.object(rt, '_mpv_ipc', side_effect=lambda cmds, **k: sent.append(cmds[1]) or next(answers)):
            self.assertTrue(rt._load_in_mpv('/v/a.mp4', 'T', stop_at_end=True))
        self.assertEqual(sent[1], ['loadfile', '/v/a.mp4', 'replace'])
        self.assertIn('without it', log.call_args[0][0])

    def test_play_media_file_hands_the_flag_to_the_loader_and_the_watcher_only_when_given(self):
        for flag, expected in ((True, {'stop_at_end': True}), (False, {})):
            with mock.patch.object(rt.shutil, 'which', return_value='/usr/bin/mpv'), \
                    mock.patch.object(rt, '_load_in_mpv', return_value=True) as load, mock.patch.object(rt, '_retire_stream'), \
                    mock.patch.object(rt.threading, 'Thread') as thread:
                rt.play_media_file('/v/a.mp4', 'T', mock.Mock(), stop_at_end=flag)
            self.assertEqual(load.call_args.kwargs, {'start': None, **expected})
            self.assertEqual({k: v for k, v in thread.call_args.kwargs['kwargs'].items() if k == 'stop_at_end'}, expected)


class TestAppendingToThePlaylist(unittest.TestCase):
    """Each file appended has its own title: `force-media-title` as a property is global, and setting it after an append
    renamed the episode that was playing (and every one after it) to the title of the last one appended."""

    def append(self, title='Echo \u00b7 S01E02 Name', answers=(True,)):
        with mock.patch.object(rt, '_mpv_ipc', side_effect=list(answers)) as ipc:
            result = rt.mpv_append_playlist('/v/b.mp4', title)
        return result, [call.args[0] for call in ipc.call_args_list]

    def test_the_title_is_an_option_of_the_file_after_the_index(self):
        result, calls = self.append()
        self.assertTrue(result)
        self.assertEqual(calls, [[['loadfile', '/v/b.mp4', 'append-play', -1, 'force-media-title=%19%Echo \u00b7 S01E02 Name']]])

    def test_the_end_option_is_added_to_that_file_when_asked_for(self):
        with mock.patch.object(rt, '_mpv_ipc', return_value=True) as ipc:
            rt.mpv_append_playlist('/v/b.mp4', 'T', stop_at_end=True)
        self.assertEqual(ipc.call_args.args[0][0][-1], 'force-media-title=%1%T,keep-open=always')

    def test_the_global_property_is_never_set(self):
        _result, calls = self.append()
        self.assertFalse([c for batch in calls for c in batch if c[0] == 'set_property'])

    def test_a_title_with_commas_colons_and_percent_signs_is_counted_in_bytes(self):
        title = '\u00c9cho: 50% off, S01E02'
        _result, calls = self.append(title)
        self.assertEqual(calls[0][0][-1], f'force-media-title=%{len(title.encode())}%{title}')
        self.assertEqual(len(title.encode()), len(title) + 1)  # the byte count is not the character count

    def test_an_mpv_that_refuses_the_option_gets_the_file_without_it_and_the_title_is_left_alone(self):
        result, calls = self.append(answers=(False, True))
        self.assertTrue(result)
        self.assertEqual(calls[1], [['loadfile', '/v/b.mp4', 'append-play']])

    def test_an_mpv_that_cannot_be_reached_is_false(self):
        self.assertFalse(self.append(answers=(False, False))[0])


class TestLoadingWithAStart(unittest.TestCase):
    def load(self, start):
        with mock.patch.object(rt, '_ensure_mpv', return_value=True), mock.patch.object(rt, '_mpv_ipc', return_value=True) as ipc:
            self.assertTrue(rt._load_in_mpv('/v/a.mp4', 'T', start=start))
        return ipc.call_args[0][0]

    def test_the_index_goes_before_the_options(self):
        self.assertEqual(self.load(95.04), [['set_property', 'force-media-title', 'T'],
                                            ['loadfile', '/v/a.mp4', 'replace', -1, 'start=95.0']])

    def test_without_a_start_the_command_is_what_it_always_was(self):
        for start in (None, 0, 0.0):
            self.assertEqual(self.load(start)[1], ['loadfile', '/v/a.mp4', 'replace'])


class TestAFileReplacingAStream(unittest.TestCase):
    def play(self, loaded=True, mpv=True, **kw):
        with mock.patch.object(rt.shutil, 'which', return_value='/usr/bin/mpv' if mpv else None), \
                mock.patch.object(rt, '_load_in_mpv', return_value=loaded) as load, \
                mock.patch.object(rt, '_retire_stream') as retire, mock.patch.object(rt.subprocess, 'Popen'), \
                mock.patch.object(rt.threading, 'Thread'):
            result = rt.play_media_file('/v/a.mp4', 'T', mock.Mock(), **kw)
        return result, load, retire

    def test_the_stream_is_retired_once_the_file_is_in_the_window(self):
        result, _load, retire = self.play()
        self.assertTrue(result)
        retire.assert_called_once_with()

    def test_a_file_that_could_not_be_loaded_leaves_the_stream_alone(self):
        result, _load, retire = self.play(loaded=False)
        self.assertFalse(result)
        retire.assert_not_called()

    def test_without_mpv_there_is_no_window_to_take_over(self):
        _result, _load, retire = self.play(mpv=False)
        retire.assert_not_called()

    def test_the_start_is_handed_to_mpv(self):
        _result, load, _retire = self.play(start=95.0)
        load.assert_called_once_with('/v/a.mp4', 'T', start=95.0)

    def test_retiring_stops_streamlink_and_clears_the_playing_marker(self):
        proc = mock.Mock()
        proc.poll.return_value = None
        rt._streamlink_proc, rt._playing = proc, (proc, 'Twitch', 'chan')
        self.addCleanup(setattr, rt, '_playing', None)
        self.addCleanup(setattr, rt, '_streamlink_proc', None)
        rt._retire_stream()
        proc.terminate.assert_called_once_with()
        self.assertFalse(rt.is_stream_playing('Twitch', 'chan'))

    def test_retiring_when_no_stream_was_playing_is_harmless(self):
        rt._streamlink_proc = rt._playing = None
        rt._retire_stream()


class TestLoadingWhenTheStartIsRefused(unittest.TestCase):
    def test_a_refused_start_falls_back_to_playing_from_the_beginning(self):
        sent = []
        answers = iter([False, True])  # the form with a start is refused, the plain one is taken
        with mock.patch.object(rt, '_ensure_mpv', return_value=True), mock.patch.object(rt, '_log') as log, \
                mock.patch.object(rt, '_mpv_ipc', side_effect=lambda cmds, **k: sent.append(cmds[1]) or next(answers)):
            self.assertTrue(rt._load_in_mpv('/v/a.mp4', 'T', start=95.0))
        self.assertEqual(sent, [['loadfile', '/v/a.mp4', 'replace', -1, 'start=95.0'], ['loadfile', '/v/a.mp4', 'replace']])
        self.assertIn('from the beginning', log.call_args[0][0])

    def test_with_no_start_a_refusal_is_just_a_failure_as_before(self):
        with mock.patch.object(rt, '_ensure_mpv', return_value=True), mock.patch.object(rt.time_module, 'sleep'), \
                mock.patch.object(rt, '_mpv_ipc', return_value=False) as ipc:
            self.assertFalse(rt._load_in_mpv('/v/a.mp4', 'T'))
        self.assertEqual(ipc.call_count, 2)


class TestStrippingEmojis(unittest.TestCase):
    def test_emoji_go_and_the_space_they_leave_is_not_doubled(self):
        self.assertEqual(rt._strip_emojis('🔴 LIVE: Counter-Strike 🎮 !drops'), 'LIVE: Counter-Strike !drops')
        self.assertEqual(rt._strip_emojis('Chill 🇷🇴 stream ⭐ with 👨‍👩‍👧 friends 1️⃣'), 'Chill stream with friends 1')

    def test_text_in_every_script_stays(self):
        for text in ('日本語の配信 | Hello', '한국어 방송 시작합니다', '中文直播 — 今晚打游戏', 'Română: Știri în direct',
                     'Привет, стрим! Играем', 'مرحبا بالعالم', 'Ｆｕｌｌｗｉｄｔｈ ＴＩＴＬＥ', 'Ελληνικά & Ñandú — «ok» “q” (c) ™'):
            self.assertEqual(rt._strip_emojis(text), text, text)

    def test_nothing_and_only_emoji(self):
        self.assertIsNone(rt._strip_emojis(None))
        self.assertEqual(rt._strip_emojis(''), '')
        self.assertEqual(rt._strip_emojis('🔥🔥'), '')


class FakeMpvServer:
    """A socket where a listener can connect as to mpv's: keeps what arrives, can send events."""

    def __init__(self, directory):
        import socket
        import threading
        self.path = directory + '/mpv.sock'
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(self.path)
        self.server.listen(1)
        self.server.settimeout(5)
        self.conn = None
        self.received = b''
        self.closed = threading.Event()
        self.connected = threading.Event()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        try:
            self.conn, _ = self.server.accept()
        except OSError:
            return
        self.connected.set()
        self.conn.settimeout(0.1)
        while not self.closed.is_set():
            try:
                chunk = self.conn.recv(4096)
            except OSError as error:
                if isinstance(error, __import__('socket').timeout):
                    continue
                break
            if not chunk:
                self.closed.set()
                break
            self.received += chunk

    def commands(self):
        import json
        return [json.loads(line)['command'] for line in self.received.splitlines() if line]

    def send_event(self, *args):
        import json
        self.conn.sendall(json.dumps({'event': 'client-message', 'args': list(args)}).encode() + b'\n')

    def close(self):
        self.closed.set()
        self.server.close()
        if self.conn:
            self.conn.close()


def wait_until(condition, seconds=3):
    import time
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


class TestLiveChannelKeys(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp()
        self.addCleanup(__import__('shutil').rmtree, self.dir, ignore_errors=True)
        self.server = FakeMpvServer(self.dir)
        self.addCleanup(self.server.close)
        patcher = mock.patch.object(rt, 'MPV_IPC_SOCKET', self.server.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(rt, '_cycle_live_channel')
        self.cycle = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(rt._stop_mpv_event_listener)

    def test_the_keys_are_an_input_section_of_their_own(self):
        define, enable = rt._live_keys_commands('flux-tray-live-1')
        self.assertEqual(define[:2], ['define-section', 'flux-tray-live-1'])
        self.assertEqual(sorted(define[2].splitlines()),
                         ['Left script-message flux-tray-prev-channel', 'Right script-message flux-tray-next-channel'])
        self.assertEqual(define[3], 'force')
        self.assertEqual(enable, ['enable-section', 'flux-tray-live-1'])

    def test_the_listener_puts_the_keys_in_over_its_own_connection(self):
        # mpv takes an input section away when the client that defined it disconnects, so it cannot be
        # defined over a short connection that is closed at once
        rt._ensure_mpv_event_listener()
        self.assertTrue(self.server.connected.wait(3))
        self.assertTrue(wait_until(lambda: len(self.server.commands()) == 2))
        self.assertEqual([c[0] for c in self.server.commands()], ['define-section', 'enable-section'])
        self.assertFalse(self.server.closed.is_set())  # and it stays connected

    def test_left_and_right_cycle_the_channels(self):
        rt._ensure_mpv_event_listener()
        self.server.connected.wait(3)
        self.server.send_event('flux-tray-next-channel')
        self.server.send_event('flux-tray-prev-channel')
        self.server.send_event('something-else')
        self.assertTrue(wait_until(lambda: self.cycle.call_count == 2))
        self.assertEqual([c.args for c in self.cycle.call_args_list], [(1,), (-1,)])

    def test_stopping_it_takes_the_keys_out_and_closes_the_connection(self):
        rt._ensure_mpv_event_listener()
        self.server.connected.wait(3)
        wait_until(lambda: len(self.server.commands()) == 2)
        section = self.server.commands()[0][1]
        rt._stop_mpv_event_listener()
        self.assertTrue(self.server.closed.wait(3))
        self.assertEqual(self.server.commands()[-1], ['disable-section', section])

    def test_a_second_start_while_one_runs_changes_nothing_and_one_after_a_stop_has_its_own_section(self):
        rt._ensure_mpv_event_listener()
        first = rt._listener
        rt._ensure_mpv_event_listener()
        self.assertIs(rt._listener, first)
        rt._stop_mpv_event_listener()
        rt._ensure_mpv_event_listener()
        self.assertIsNot(rt._listener, first)
        self.assertNotEqual(first[0].name, rt._listener[0].name)
        first[0].join(3)

    def test_a_stream_replaced_by_a_file_stops_the_listener(self):
        self.addCleanup(setattr, rt, '_playing', rt._playing)
        with mock.patch.object(rt, '_stop_streamlink'), mock.patch.object(rt, '_stop_mpv_event_listener') as stop:
            rt._retire_stream()
        stop.assert_called_once_with()

    def test_the_listener_waits_for_mpv_to_be_up(self):
        self.server.server.close()  # nothing to connect to yet
        rt._ensure_mpv_event_listener()
        self.assertTrue(rt._listener[0].is_alive())
        rt._stop_mpv_event_listener()
        rt._listener[0].join(3)
        self.assertFalse(rt._listener[0].is_alive())


@unittest.skipUnless(__import__('shutil').which('mpv'), 'mpv is not installed')
class TestLiveChannelKeysInARealMpv(unittest.TestCase):
    """What matters is what mpv does, in the version that is installed: the stream's keys reach us
    while the listener runs, and Left and Right are mpv's own again once it has stopped."""

    def setUp(self):
        import socket
        import subprocess
        import tempfile
        import time
        self.dir = tempfile.mkdtemp()
        self.addCleanup(__import__('shutil').rmtree, self.dir, ignore_errors=True)
        self.sock = self.dir + '/mpv.sock'
        self.proc = subprocess.Popen(['mpv', '--no-config', '--idle=yes', '--force-window=no', '--vo=null', '--ao=null',
                                      f'--input-ipc-server={self.sock}'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.proc.wait)
        self.addCleanup(self.proc.terminate)
        for _ in range(50):
            self.conn = socket.socket(socket.AF_UNIX)
            try:
                self.conn.connect(self.sock)
                break
            except OSError:
                self.conn.close()
                time.sleep(0.1)
        else:
            self.skipTest('mpv did not start')
        self.addCleanup(self.conn.close)
        self.buffer = b''
        self.next_id = 0
        for patcher in (mock.patch.object(rt, 'MPV_IPC_SOCKET', self.sock), mock.patch.object(rt, '_cycle_live_channel')):
            started = patcher.start()
            self.addCleanup(patcher.stop)
        self.cycle = started
        self.addCleanup(rt._stop_mpv_event_listener)

    def command(self, *args):
        import json
        import select
        import time
        self.next_id += 1
        self.conn.sendall(json.dumps({'command': list(args), 'request_id': self.next_id}).encode() + b'\n')
        end = time.time() + 3
        while time.time() < end:
            ready, _, _ = select.select([self.conn], [], [], 0.1)
            if ready:
                self.buffer += self.conn.recv(65536)
            *lines, self.buffer = self.buffer.split(b'\n')
            for line in lines:
                reply = json.loads(line)
                if reply.get('request_id') == self.next_id:
                    return reply
        self.fail(f'mpv did not answer {args}')

    def right_bindings(self):
        # not `discnav`, the DVD menu's own RIGHT, which mpv 0.42 lists as well (weak, priority -1): what a section of the app would change is the default one's seek
        return sorted(b['cmd'] for b in self.command('get_property', 'input-bindings')['data'] if b['key'] == 'RIGHT' and b['section'] != 'discnav')

    def test_the_stream_keys_come_while_the_listener_runs_and_seeking_comes_back_after(self):
        default = self.right_bindings()
        self.assertEqual(len(default), 1)  # mpv's own: a seek
        rt._ensure_mpv_event_listener()
        self.assertTrue(wait_until(lambda: self.press_reaches_us()), 'Right did not reach us')
        rt._stop_mpv_event_listener()
        rt._listener[0].join(3)
        self.cycle.reset_mock()
        self.command('keypress', 'RIGHT')
        self.assertTrue(wait_until(lambda: False, 0.5) or True)
        self.assertEqual(self.cycle.call_count, 0)
        self.assertEqual(self.right_bindings(), default)

    def press_reaches_us(self):
        self.cycle.reset_mock()
        self.command('keypress', 'RIGHT')
        return wait_until(lambda: self.cycle.call_count >= 1, 0.4)


class TestCyclingLiveChannels(TmpConfigCase):
    def setUp(self):
        super().setUp()
        self.opened = []
        self.proc = FakeStreamlinkProc([])
        for patcher in (
                mock.patch.object(rt, 'open_twitch_stream', side_effect=lambda ch, **kw: self.opened.append(('Twitch', ch, kw))),
                mock.patch.object(rt, 'open_youtube_stream', side_effect=lambda ch, **kw: self.opened.append(('YouTube', ch, kw))),
                mock.patch.object(rt, 'load_twitch_qualities', return_value={'b': '720p'}),
                mock.patch.object(rt, 'load_twitch_names', return_value={'b': 'Bee'}),
                mock.patch.object(rt, 'load_twitch_default_quality', return_value='best'),
                mock.patch.object(rt, 'load_youtube_qualities', return_value={}),
                mock.patch.object(rt, 'load_youtube_names', return_value={}),
                mock.patch.object(rt, 'load_youtube_default_quality', return_value='480p')):
            patcher.start()
            self.addCleanup(patcher.stop)

    def live(self, twitch=(), youtube=()):
        import json
        self.state_text(json.dumps({'live_channels': [{'channel': c} for c in twitch],
                                    'live_youtube_channels': [{'channel': c} for c in youtube]}))

    def playing(self, site, channel):
        patcher = mock.patch.object(rt, '_playing', (self.proc, site, channel))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_next_is_the_channel_after_the_one_playing_with_its_quality_and_name(self):
        self.live(twitch=['a', 'b', 'c'])
        self.playing('Twitch', 'a')
        self.assertTrue(rt._cycle_live_channel(1))
        self.assertEqual(self.opened, [('Twitch', 'b', {'quality': '720p', 'title': None, 'name': 'Bee'})])

    def test_the_position_is_that_of_the_one_playing_in_the_live_list_not_in_the_configured_one(self):
        # ten channels may be configured and three live: the third live one, whatever its place in the config
        self.live(twitch=['x', 'y'], youtube=['z'])
        self.playing('Twitch', 'y')
        rt._cycle_live_channel(1)
        self.assertEqual(self.opened[0][:2], ('YouTube', 'z'))
        self.assertEqual(self.opened[0][2]['quality'], '480p')

    def test_it_wraps_both_ways(self):
        self.live(twitch=['a', 'b'])
        self.playing('Twitch', 'b')
        rt._cycle_live_channel(1)
        self.playing('Twitch', 'a')
        rt._cycle_live_channel(-1)
        self.assertEqual([o[1] for o in self.opened], ['a', 'b'])

    def test_when_the_one_playing_is_not_live_any_more_it_starts_from_the_first_or_the_last(self):
        self.live(twitch=['a', 'b', 'c'])
        self.playing('Twitch', 'gone')
        rt._cycle_live_channel(1)
        rt._cycle_live_channel(-1)
        self.assertEqual([o[1] for o in self.opened], ['a', 'c'])

    def test_with_no_other_live_channel_nothing_is_restarted(self):
        self.live(twitch=['a'])
        self.playing('Twitch', 'a')
        self.assertFalse(rt._cycle_live_channel(1))
        self.assertFalse(rt._cycle_live_channel(-1))
        self.assertEqual(self.opened, [])

    def test_with_nothing_live_or_no_readable_state_nothing_happens(self):
        self.assertFalse(rt._cycle_live_channel(1))  # no state file
        self.state_text('{"half": ')
        self.assertFalse(rt._cycle_live_channel(1))
        self.state_text('[1]')
        self.assertFalse(rt._cycle_live_channel(1))
        self.live()
        self.assertFalse(rt._cycle_live_channel(1))
        self.assertEqual(self.opened, [])


class TestTheOptionsOfAStream(unittest.TestCase):
    """docs/FAVOURITES-PLAN.md, F2: how a provider's headers and subtitle addresses are told to mpv."""

    REFERER = 'https://embed.example/player?id=1,2:3'
    AGENT = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36'

    def test_the_referer_and_the_user_agent_are_mpvs_own_options_and_any_other_header_is_appended(self):
        options = rt.mpv_stream_options({'Referer': self.REFERER, 'User-Agent': self.AGENT, 'Origin': 'https://embed.example'})
        self.assertEqual(options, ['ytdl=no', f'referrer={rt._mpv_option_value(self.REFERER)}',
                                   f'user-agent={rt._mpv_option_value(self.AGENT)}',
                                   f'http-header-fields-append={rt._mpv_option_value("Origin: https://embed.example")}'])

    def test_the_names_of_headers_are_not_told_apart_by_their_capitals(self):
        options = rt.mpv_stream_options({'referer': 'https://a.example/', 'USER-AGENT': 'x', 'REFERRER': 'https://b.example/'})
        self.assertEqual([o.split('=')[0] for o in options], ['ytdl', 'referrer', 'user-agent', 'referrer'])
        self.assertFalse(any(o.startswith('http-header-fields') for o in options))

    def test_a_value_is_escaped_by_its_length_so_that_its_commas_and_colons_are_not_cut(self):
        options = rt.mpv_stream_options({'X-Token': 'a,b:c'})
        self.assertEqual(options[1], 'http-header-fields-append=%14%X-Token: a,b:c')

    def test_a_subtitle_is_added_by_its_address_and_the_first_is_the_first_added(self):
        subs = [{'url': 'https://s.example/ro.vtt?l=ro,x:y', 'lang': 'ro', 'ext': '.vtt'}, {'url': 'https://s.example/en.vtt'}]
        options = rt.mpv_stream_options({}, subs)
        self.assertEqual(options, ['ytdl=no', f'sub-files-append={rt._mpv_option_value(subs[0]["url"])}',
                                   f'sub-files-append={rt._mpv_option_value(subs[1]["url"])}'])

    def test_a_subtitle_that_is_not_a_web_address_is_left_out_mpv_would_read_it_as_a_file(self):
        subs = [{'url': '/etc/passwd'}, {'url': 'file:///etc/passwd'}, {'url': 'ftp://h/x.srt'}, {'lang': 'ro'}]
        self.assertEqual(rt.mpv_stream_options(None, subs), ['ytdl=no'])

    def test_mpvs_yt_dlp_hook_is_turned_off_it_would_ask_the_address_again_without_the_headers(self):
        self.assertEqual(rt.mpv_stream_options(), ['ytdl=no'])

    def test_with_yt_dlp_options_the_hook_is_on_and_is_given_them_as_one_escaped_list(self):
        options = rt.mpv_stream_options(None, (), [('format-sort', 'res:720'), ('write-subs', ''), ('sub-langs', 'en,ro'), ('extractor-args', 'youtube:player_client=a,b')])
        inner = 'format-sort=%7%res:720,write-subs=,sub-langs=%5%en,ro,extractor-args=%25%youtube:player_client=a,b'
        self.assertEqual(options, ['ytdl=yes', f'ytdl-raw-options={rt._mpv_option_value(inner)}'])

    def test_the_length_of_a_value_is_counted_in_bytes_not_letters(self):
        options = rt.mpv_stream_options(None, (), [('output', 'caf\u00e9')])
        inner = 'output=%5%caf\u00e9'
        self.assertEqual(options[1], f'ytdl-raw-options={rt._mpv_option_value(inner)}')
        self.assertTrue(options[1].startswith('ytdl-raw-options=%' + str(len(inner.encode())) + '%'))

    def test_the_yt_dlp_to_run_is_an_option_of_the_file_for_the_hook(self):
        options = rt.mpv_stream_options(None, (), [('write-subs', '')], '/home/me/.local/bin/yt-dlp')
        self.assertEqual(options[-1], f'script-opts-append={rt._mpv_option_value("ytdl_hook-ytdl_path=/home/me/.local/bin/yt-dlp")}')
        self.assertEqual(rt.mpv_stream_options(None, (), None, '/x/yt-dlp'), ['ytdl=no'])  # no yt-dlp where the hook is off

    def test_the_hook_with_no_options_of_its_own_is_on_and_gets_no_empty_list(self):
        self.assertEqual(rt.mpv_stream_options(None, (), []), ['ytdl=yes'])


class TestLoadingAStreamInMpv(unittest.TestCase):
    def load(self, ipc, **kw):
        with mock.patch.object(rt, '_ensure_mpv', return_value=True), mock.patch.object(rt, '_mpv_ipc', side_effect=ipc) as asked, \
                mock.patch.object(rt.time_module, 'sleep'):
            return rt._load_in_mpv('https://h.example/v.m3u8', 'Delta', **kw), asked

    def test_the_options_follow_the_index_and_the_film_stays_on_its_last_frame(self):
        done, asked = self.load([True], stop_at_end=True, extra_options=['ytdl=no', 'referrer=%3%a:b'])
        self.assertTrue(done)
        asked.assert_called_once_with([['set_property', 'force-media-title', 'Delta'],
                                       ['loadfile', 'https://h.example/v.m3u8', 'replace', -1, 'keep-open=always,ytdl=no,referrer=%3%a:b']])

    def test_when_mpv_does_not_take_them_nothing_is_played_and_nothing_of_them_is_logged(self):
        logs = []
        with mock.patch.object(rt, '_log', side_effect=logs.append):
            done, asked = self.load([False] * 4, extra_options=['referrer=%22%https://secret.example/x'])
        self.assertFalse(done)
        loads = [call.args[0][1] for call in asked.call_args_list]
        self.assertTrue(all(len(load) == 5 for load in loads), loads)  # never the plain form, which would play without the headers
        self.assertFalse(any('secret.example' in str(line) for line in logs), logs)

    def test_a_file_without_such_options_still_falls_back_to_the_plain_form(self):
        done, asked = self.load([False, True], stop_at_end=True)
        self.assertTrue(done)
        self.assertEqual(asked.call_args.args[0][1], ['loadfile', 'https://h.example/v.m3u8', 'replace'])


class TestPlayStream(unittest.TestCase):
    def play(self, url='https://h.example/v.m3u8', which='/usr/bin/mpv', loaded=True, **kw):
        with mock.patch.object(rt.shutil, 'which', return_value=which), mock.patch.object(rt, '_load_in_mpv', return_value=loaded) as load, \
                mock.patch.object(rt, '_retire_stream') as retire:
            return rt.play_stream(url, 'Delta', **kw), load, retire

    def test_the_address_goes_to_mpv_with_the_headers_the_subtitles_and_a_stop_at_the_end(self):
        played, load, retire = self.play(headers={'Referer': 'https://e.example/'}, subs=[{'url': 'https://s.example/ro.vtt'}])
        self.assertTrue(played)
        load.assert_called_once_with('https://h.example/v.m3u8', 'Delta', stop_at_end=True,
                                     extra_options=rt.mpv_stream_options({'Referer': 'https://e.example/'}, [{'url': 'https://s.example/ro.vtt'}]) + rt._only_as_a_stream('https://e.example/index.m3u8', None))
        retire.assert_called_once_with()

    def test_without_mpv_it_is_not_played_and_no_other_player_is_tried(self):
        played, load, _retire = self.play(which=None)
        self.assertFalse(played)
        load.assert_not_called()

    def test_an_address_that_is_not_http_is_not_played(self):
        for url in ('file:///etc/passwd', 'edl://x', '/tmp/a.mp4', ''):
            played, load, _retire = self.play(url)
            self.assertFalse(played, url)
            load.assert_not_called()

    def test_when_mpv_does_not_take_it_a_stream_that_is_in_the_window_is_left_alone(self):
        played, _load, retire = self.play(loaded=False)
        self.assertFalse(played)
        retire.assert_not_called()

    def test_a_start_goes_to_mpv_and_without_one_it_is_not_asked_for(self):
        _played, load, _retire = self.play(start=125.5)
        self.assertEqual(load.call_args.kwargs['start'], 125.5)
        for none in (None, 0, 0.0):  # (a title that has not been watched has no place to carry on from)
            _played, load, _retire = self.play(start=none)
            self.assertNotIn('start', load.call_args.kwargs)

    def test_with_a_callback_a_thread_follows_the_stream_by_its_address_and_mpv_stays_on_its_last_frame_to_be_quit(self):
        done, stopped = mock.Mock(), mock.Mock()
        with mock.patch.object(rt.threading, 'Thread') as thread:
            played, _load, _retire = self.play(on_finished=done, on_stopped=stopped, sleep_seconds=1800)
        self.assertTrue(played)
        self.assertEqual(thread.call_args.kwargs['target'], rt._watch_local_playback)
        self.assertEqual(thread.call_args.kwargs['args'], ('https://h.example/v.m3u8', done))
        self.assertEqual(thread.call_args.kwargs['kwargs'], {'on_stopped': stopped, 'sleep_seconds': 1800, 'stop_at_end': True, 'endings': mock.ANY})
        thread.return_value.start.assert_called_once_with()

    def test_a_follow_is_handed_to_the_watcher_so_that_it_goes_on_to_the_entries_that_follow(self):
        follow = mock.Mock()
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.play(on_finished=mock.Mock(), follow=follow)
        self.assertIs(thread.call_args.kwargs['kwargs']['follow'], follow)

    def test_the_watcher_follows_the_address_that_mpv_was_given_not_the_one_the_provider_gave(self):
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.play('https://h.example/variant-720.m3u8?t=1,2:3', on_finished=mock.Mock())
        self.assertEqual(thread.call_args.kwargs['args'][0], 'https://h.example/variant-720.m3u8?t=1,2:3')

    def test_without_a_callback_nothing_is_watched(self):
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.play()
        thread.assert_not_called()

    def test_a_stream_mpv_did_not_take_is_not_watched_and_neither_is_one_that_is_not_played_at_all(self):
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.play(loaded=False, on_finished=mock.Mock())
            self.play(which=None, on_finished=mock.Mock())
            self.play('file:///etc/passwd', on_finished=mock.Mock())
        thread.assert_not_called()


class TestWatchingAStreamByItsAddress(WatcherCase):
    """The watcher of a stream is the one of a file: mpv's `path` of a stream is its address, and where it stopped and how much
    of it was played come out the same (docs/STREAM-PLAN.md, M2)."""

    URL = 'https://h.example/v.m3u8?t=1,2:3'

    def watch_stream(self, script, **options):
        results = iter(list(script) + [None] * rt.WATCH_MAX_MISSES)
        done, self.stopped = [], []
        with mock.patch.object(rt, '_mpv_get_properties', side_effect=lambda names: next(results)), \
                mock.patch.object(rt.time_module, 'sleep'):
            rt._watch_local_playback(self.URL, lambda percent, remaining: done.append((percent, remaining)),
                                     on_stopped=self.stopped.append, stop_at_end=True, **options)
        return done

    def test_where_it_stopped_and_how_much_was_played_are_reported_for_an_address(self):
        done = self.watch_stream([timed(100, 1320.0, path=self.URL), timed(102, 1320.0, path=self.URL), timed(104, 1320.0, path=self.URL), None])
        self.assertEqual(len(done), 1)
        self.assertAlmostEqual(done[0][0], 104 * 100 / 1320.0)
        self.assertEqual((self.stopped[0]['position'], self.stopped[0]['duration'], self.stopped[0]['went_on_to']), (104.0, 1320.0, None))
        self.assertAlmostEqual(self.stopped[0]['played'], 4.0)

    def test_the_end_of_a_stream_quits_mpv_as_the_end_of_a_file_does(self):
        with mock.patch.object(rt, '_mpv_ipc') as ipc:
            done = self.watch_stream([timed(1300, 1320.0, path=self.URL), {**timed(1320, 1320.0, path=self.URL), 'eof-reached': True}])
        self.assertEqual(done, [(100.0, 0.0)])
        ipc.assert_called_once_with([['quit']])

    def test_a_stream_that_never_played_ends_the_watch_having_seen_nothing(self):
        done = self.watch_stream([{'path': None}, None])  # mpv went idle at once: a dead address
        self.assertEqual((done, self.stopped[0]['position'], self.stopped[0]['played']), ([(None, None)], None, None))
        self.assertFalse(rt.counts_as_watched(*done[0]))



class TestAppendingAStream(unittest.TestCase):
    """docs/STREAM-PLAN.md, M3: an entry of the playlist that is asked for the way a provider says, under its own title."""

    REFERER = 'https://embed.example/player?id=1,2:3'

    def append(self, url='https://h.example/v.m3u8?t=1,2:3', title='Echo \u00b7 S01E02 Name', answers=(True,), **kw):
        with mock.patch.object(rt, '_mpv_ipc', side_effect=list(answers)) as ipc:
            result = rt.mpv_append_stream(url, title, **kw)
        return result, [call.args[0] for call in ipc.call_args_list]

    def test_the_entry_gets_its_title_its_end_and_the_options_of_a_stream_as_options_of_its_own(self):
        subs = [{'url': 'https://s.example/ro.vtt?l=ro,x:y', 'lang': 'ro', 'ext': '.vtt'}]
        result, calls = self.append(headers={'Referer': self.REFERER, 'X-Token': 'a,b:c'}, subs=subs)
        self.assertTrue(result)
        title = 'Echo \u00b7 S01E02 Name'
        options = ','.join([f'force-media-title={rt._mpv_option_value(title)}', 'keep-open=always'] + rt.mpv_stream_options({'Referer': self.REFERER, 'X-Token': 'a,b:c'}, subs) + rt._only_as_a_stream('https://e.example/index.m3u8', None))
        self.assertEqual(calls, [[['loadfile', 'https://h.example/v.m3u8?t=1,2:3', 'append-play', -1, options]]])
        self.assertIn('ytdl=no', options)
        self.assertIn(f'referrer={rt._mpv_option_value(self.REFERER)}', options)
        self.assertIn('sub-files-append=' + rt._mpv_option_value('https://s.example/ro.vtt?l=ro,x:y'), options)

    def test_without_stop_at_end_the_entry_goes_on_to_the_next_by_itself(self):
        _result, calls = self.append(stop_at_end=False)
        self.assertNotIn('keep-open', calls[0][0][-1])

    def test_the_global_title_property_is_never_set(self):
        _result, calls = self.append()
        self.assertFalse([c for batch in calls for c in batch if c[0] == 'set_property'])

    def test_a_refusal_is_not_met_with_a_plainer_form_that_would_play_without_the_headers(self):
        result, calls = self.append(answers=(False, True))
        self.assertFalse(result)
        self.assertEqual(len(calls), 1)

    def test_an_address_that_is_not_http_is_not_appended_and_mpv_is_not_asked(self):
        for url in ('file:///etc/passwd', 'edl://x', '/tmp/a.mp4', ''):
            result, calls = self.append(url=url)
            self.assertFalse(result, url)
            self.assertEqual(calls, [], url)

    def test_no_mpv_is_started_for_it(self):
        with mock.patch.object(rt, '_ensure_mpv') as ensure, mock.patch.object(rt, '_mpv_ipc', return_value=False):
            self.assertFalse(rt.mpv_append_stream('https://h.example/v.m3u8', 'T'))
        ensure.assert_not_called()


class TestThePlaylistOfMpv(unittest.TestCase):
    """docs/STREAM-PLAN.md, M3: reading mpv's playlist, and taking an entry out of it by its address."""

    ENTRIES = [{'filename': 'https://h.example/1.m3u8', 'id': 1}, {'filename': 'https://h.example/2.m3u8', 'current': True, 'playing': True, 'title': 'Two', 'id': 2},
               {'filename': 'https://h.example/3.m3u8', 'id': 3}]

    def setUp(self):
        import shutil
        import tempfile
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.path = self.dir + '/mpv.sock'
        patcher = mock.patch.object(rt, 'MPV_IPC_SOCKET', self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def serve(self, entries):
        server = FakeMpvSocket(self.path, {'playlist': entries})
        self.addCleanup(server.close)

    def test_the_entries_come_back_in_order_with_the_one_mpv_is_on_flagged(self):
        self.serve(self.ENTRIES)
        self.assertEqual(rt.mpv_playlist(), [{'filename': 'https://h.example/1.m3u8', 'current': False},
                                             {'filename': 'https://h.example/2.m3u8', 'current': True},
                                             {'filename': 'https://h.example/3.m3u8', 'current': False}])

    def test_an_empty_playlist_is_a_list_and_an_mpv_that_is_not_running_is_none(self):
        self.serve([])
        self.assertEqual(rt.mpv_playlist(), [])
        with mock.patch.object(rt, 'MPV_IPC_SOCKET', self.dir + '/nobody.sock'):
            self.assertIsNone(rt.mpv_playlist())

    def test_an_answer_that_is_not_a_list_is_none(self):
        self.serve('not a list')
        self.assertIsNone(rt.mpv_playlist())

    def remove(self, address, entries=None):
        entries = self.ENTRIES if entries is None else entries
        playlist = [{'filename': e['filename'], 'current': bool(e.get('current'))} for e in entries]
        with mock.patch.object(rt, 'mpv_playlist', return_value=playlist), mock.patch.object(rt, '_mpv_ipc', return_value=True) as ipc:
            return rt.mpv_remove_entry(address), [call.args[0] for call in ipc.call_args_list]

    def test_an_entry_is_removed_by_its_index(self):
        self.assertEqual(self.remove('https://h.example/1.m3u8'), (True, [[['playlist-remove', 0]]]))
        self.assertEqual(self.remove('https://h.example/3.m3u8'), (True, [[['playlist-remove', 2]]]))

    def test_the_entry_mpv_is_on_stays_removing_it_would_end_what_plays(self):
        self.assertEqual(self.remove('https://h.example/2.m3u8'), (False, []))

    def test_an_address_the_playlist_does_not_have_is_not_removed(self):
        self.assertEqual(self.remove('https://h.example/9.m3u8'), (False, []))

    def test_an_mpv_that_is_not_reachable_removes_nothing(self):
        with mock.patch.object(rt, 'mpv_playlist', return_value=None), mock.patch.object(rt, '_mpv_ipc') as ipc:
            self.assertFalse(rt.mpv_remove_entry('https://h.example/1.m3u8'))
        ipc.assert_not_called()

    def test_mpvs_answer_to_the_command_is_what_is_returned(self):
        playlist = [{'filename': 'a', 'current': False}, {'filename': 'b', 'current': True}]
        with mock.patch.object(rt, 'mpv_playlist', return_value=playlist), mock.patch.object(rt, '_mpv_ipc', return_value=False):
            self.assertFalse(rt.mpv_remove_entry('a'))


class TestOptionsOfAStreamThatIsCut(unittest.TestCase):
    def test_every_hls_stream_is_asked_for_again_when_cut(self):
        options = rt._only_as_a_stream('https://e.example/index.m3u8', None)
        self.assertIn(f'demuxer-lavf-o={rt._mpv_option_value(",".join(rt.STREAM_RETRY))}', options)
        self.assertNotIn('cache=yes', options)  # mpv buffers what comes from the network by itself

    def test_a_local_copy_keeps_the_buffer_of_a_network_stream(self):
        copy = os.path.join(hls.PLAYLIST_COPIES, 'a.m3u8')
        self.assertIn('cache=yes', rt._only_as_a_stream(copy, None))


@unittest.skipUnless(__import__('shutil').which('mpv') and __import__('shutil').which('ffmpeg'), 'mpv and ffmpeg are not installed')
class TestACutPieceInARealMpv(unittest.TestCase):
    """A connection that is closed halfway through a piece: mpv asks for the rest of it instead of skipping it."""

    def test_the_rest_of_the_piece_is_asked_for_and_read_ahead(self):
        import http.server
        import json
        import re
        import shutil
        import socket
        import struct
        import subprocess
        import tempfile
        import threading
        import time
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=duration=20:size=160x90:rate=10',
                        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-g', '20', '-f', 'hls', '-hls_time', '4',
                        '-hls_playlist_type', 'vod', os.path.join(folder, 'index.m3u8')], check=True)
        asked = []

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *args):
                pass

            def do_GET(self):
                with open(folder + self.path, 'rb') as piece:
                    data = piece.read()
                wanted = self.headers.get('Range')
                start = int(re.match(r'bytes=(\d+)', wanted)[1]) if wanted else 0
                cut = self.path == '/index1.ts' and not any(path == self.path for path, _ in asked)
                asked.append((self.path, start))
                self.send_response(206 if start else 200)
                if start:
                    self.send_header('Content-Range', f'bytes {start}-{len(data) - 1}/{len(data)}')
                self.send_header('Accept-Ranges', 'bytes')
                self.send_header('Content-Length', str(len(data) - start))
                self.end_headers()
                self.wfile.write(data[start:len(data) // 2] if cut else data[start:])
                if cut:  # reset, as the video server did: a close in good order is another thing to FFmpeg
                    time.sleep(0.3)
                    self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
                    self.connection.close()
                    self.close_connection = True

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with open(os.path.join(folder, 'index.m3u8')) as playlist:
            text = re.sub(r'(?m)^(index\d+\.ts)$', rf'http://127.0.0.1:{server.server_port}/\1', playlist.read())
        copy = os.path.join(folder, 'copy.m3u8')
        with open(copy, 'w') as written:
            written.write(text)
        path = folder + '/mpv.sock'
        proc = subprocess.Popen(['mpv', '--no-config', '--idle=yes', '--force-window=no', '--vo=null', '--ao=null', '--pause=yes',
                                 f'--input-ipc-server={path}'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.terminate)
        deadline = time.monotonic() + 10
        while not os.path.exists(path) and time.monotonic() < deadline:
            time.sleep(0.05)
        with mock.patch.object(rt.hls, 'PLAYLIST_COPIES', folder):
            options = ','.join(rt._only_as_a_stream(copy, None))
        connection = socket.socket(socket.AF_UNIX)
        self.addCleanup(connection.close)
        connection.connect(path)
        connection.sendall(json.dumps({'command': ['loadfile', copy, 'replace', -1, options]}).encode() + b'\n')
        # paused: only the buffer makes mpv go as far as the last piece
        while not any(name == '/index4.ts' for name, _ in asked) and time.monotonic() < deadline:
            time.sleep(0.05)
        starts = [start for name, start in asked if name == '/index1.ts']
        self.assertEqual((len(starts), starts[0]), (2, 0), asked)
        self.assertGreater(starts[1], 0)
        self.assertIn('/index4.ts', [name for name, _ in asked])


@unittest.skipUnless(__import__('shutil').which('mpv') and __import__('shutil').which('ffmpeg'), 'mpv and ffmpeg are not installed')
class TestPlayStreamInARealMpv(unittest.TestCase):
    """What matters is what mpv does, in the version that is installed: a stream that is served only to a client that sends the
    Referer, a User-Agent with commas in it and another header is played, with its subtitle, and its segments are asked for the
    same way. Run on mpv 0.42, the one the app supports."""

    REFERER = 'https://embed.example/player?id=1,2:3'
    AGENT = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36'
    TOKEN = 'a,b:c'

    @classmethod
    def setUpClass(cls):
        import http.server
        import json
        import os
        import subprocess
        import tempfile
        import threading
        cls.dir = tempfile.mkdtemp()
        cls.addClassCleanup(__import__('shutil').rmtree, cls.dir, ignore_errors=True)
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=duration=4:size=160x90:rate=10', '-f', 'lavfi',
                        '-i', 'sine=frequency=440:duration=4', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-g', '10',
                        '-c:a', 'aac', '-shortest', '-f', 'hls', '-hls_time', '2', '-hls_list_size', '0', '-hls_playlist_type', 'vod',
                        os.path.join(cls.dir, 'index.m3u8')], check=True)
        cls.files = {}
        for name in os.listdir(cls.dir):
            with open(os.path.join(cls.dir, name), 'rb') as served:
                cls.files['/' + name] = served.read()
        cls.files['/ro.vtt'] = b'WEBVTT\n\n00:00:00.000 --> 00:00:03.000\nSalut\n'
        cls.files['/master.m3u8'] = b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=160x90\nindex.m3u8?t=9\n'
        cls.files['/gone.m3u8'] = cls.files['/index.m3u8'].replace(b'index', b'gone')  # its segments are not there
        cls.requests = []
        case = cls

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                headers = dict(self.headers)
                case.requests.append((self.path.split('?')[0], headers))
                right = (headers.get('Referer') == case.REFERER and headers.get('User-Agent') == case.AGENT
                         and headers.get('X-Token') == case.TOKEN)
                body = case.files.get(self.path.split('?')[0])
                if not right or body is None:
                    self.send_error(403 if not right else 404)
                    return
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        cls.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=lambda: cls.server.serve_forever(poll_interval=0.01), daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.json = json

    def setUp(self):
        import socket
        import subprocess
        import tempfile
        import time
        self.requests.clear()
        self.sockdir = tempfile.mkdtemp()
        self.addCleanup(__import__('shutil').rmtree, self.sockdir, ignore_errors=True)
        self.sock = self.sockdir + '/mpv.sock'
        proc = subprocess.Popen(['mpv', '--no-config', '--idle=yes', '--force-window=no', '--vo=null', '--ao=null',
                                 f'--input-ipc-server={self.sock}'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.terminate)
        for _ in range(50):
            probe = socket.socket(socket.AF_UNIX)
            try:
                probe.connect(self.sock)
                break
            except OSError:
                time.sleep(0.1)
            finally:
                probe.close()
        else:
            self.skipTest('mpv did not start')
        patcher = mock.patch.object(rt, 'MPV_IPC_SOCKET', self.sock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def property(self, name):
        import socket
        conn = socket.socket(socket.AF_UNIX)
        conn.settimeout(10)  # (in a full run mpv has been silent for over 3 s)
        conn.connect(self.sock)
        try:
            conn.sendall(self.json.dumps({'command': ['get_property', name], 'request_id': 7}).encode() + b'\n')
            buffer = b''
            while True:
                buffer += conn.recv(65536)
                for line in buffer.split(b'\n'):
                    if line.startswith(b'{') and line.endswith(b'}'):
                        reply = self.json.loads(line)
                        if reply.get('request_id') == 7:
                            return reply.get('data')
        finally:
            conn.close()

    def property_or_none(self, name):
        try:
            return self.property(name)
        except OSError:
            return None  # mpv is gone

    def subtitle_addresses(self):
        return [t.get('external-filename') for t in self.property('track-list') if t['type'] == 'sub']

    def play(self, headers=None, subs=()):
        headers = {'Referer': self.REFERER, 'User-Agent': self.AGENT, 'X-Token': self.TOKEN} if headers is None else headers
        return rt.play_stream(self.base + '/index.m3u8?t=1,2:3', 'Delta', headers=headers, subs=subs)

    def test_a_stream_that_is_served_to_the_right_headers_only_plays_with_its_subtitle(self):
        self.assertTrue(self.play(subs=[{'url': self.base + '/ro.vtt?l=ro,x:y', 'lang': 'ro', 'ext': '.vtt'}]))
        self.assertTrue(wait_until(lambda: self.property('duration'), 8), self.requests)
        self.assertAlmostEqual(self.property('duration'), 4, delta=1)
        self.assertEqual(self.property('media-title'), 'Delta')
        self.assertTrue(wait_until(lambda: self.subtitle_addresses(), 8))  # (mpv adds the track a moment after the duration is known)
        self.assertEqual(self.subtitle_addresses(), [self.base + '/ro.vtt?l=ro,x:y'])
        paths = {path for path, _headers in self.requests}
        self.assertTrue({'/index.m3u8', '/ro.vtt'} <= paths and any(p.endswith('.ts') for p in paths), paths)
        for path, headers in self.requests:  # the playlist, every segment and the subtitle: all asked the way the site wants
            self.assertEqual((headers.get('Referer'), headers.get('User-Agent'), headers.get('X-Token')),
                             (self.REFERER, self.AGENT, self.TOKEN), path)

    def test_mpv_stays_on_the_last_frame_when_the_film_ends(self):
        self.assertTrue(self.play())
        self.assertTrue(wait_until(lambda: self.property('duration'), 8))
        self.assertEqual(self.property('file-local-options/keep-open'), 'always')

    def test_without_the_headers_the_site_turns_it_away_and_nothing_plays(self):
        self.assertTrue(self.play(headers={}))  # (mpv took the command; the stream is what fails)
        wait_until(lambda: self.requests, 5)
        self.assertFalse(wait_until(lambda: self.property('duration'), 2))
        self.assertTrue(all(path == '/index.m3u8' for path, _headers in self.requests), self.requests)

    def test_a_stream_whose_segments_cannot_be_loaded_is_not_read_as_a_list_of_files(self):
        self.assertTrue(rt.play_stream(self.base + '/gone.m3u8', 'Delta',
                                       headers={'Referer': self.REFERER, 'User-Agent': self.AGENT, 'X-Token': self.TOKEN}))
        self.assertTrue(wait_until(lambda: any(path.endswith('.ts') for path, _headers in self.requests), 8), self.requests)
        self.assertFalse(wait_until(lambda: self.property('playlist-count') != 1, 2), self.property('playlist'))

    def test_a_local_copy_of_a_playlist_plays_and_its_pieces_are_asked_for_with_the_headers(self):
        import tempfile
        from flux_tray import hls
        headers = {'Referer': self.REFERER, 'User-Agent': self.AGENT, 'X-Token': self.TOKEN}
        with mock.patch.object(hls, 'PLAYLIST_COPIES', tempfile.mkdtemp(dir=self.dir) + '/copies'):
            address = hls.local_copy(self.base + '/index.m3u8', headers)
            self.assertTrue(hls.is_local_copy(address), address)
            del self.requests[:]
            self.assertTrue(rt.play_stream(address, 'Delta', headers=headers))
            self.assertTrue(wait_until(lambda: self.property('time-pos') is not None, 8), self.requests)
        self.assertTrue(self.requests and all(path.endswith('.ts') for path, _headers in self.requests), self.requests)

    # docs/STREAM-PLAN.md, M2: from a place, and followed to where it stopped

    def watch_quickly(self):
        """The watcher of `play_stream` looks every 0.2 s here, not every 2; the answers are in `self.done` (on_finished) and
        `self.stopped` (on_stopped). When the test ends mpv is quit and the watcher waited for, so that it does not outlive it
        and look at the mpv of the next test."""
        self.done, self.stopped, watchers = [], {}, []
        original = rt._watch_local_playback

        def quick(*args, **kwargs):
            watchers.append(threading.current_thread())
            return original(*args, poll=0.2, **kwargs)
        patcher = mock.patch.object(rt, '_watch_local_playback', side_effect=quick)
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

    def watched(self, **more):
        """Plays the stream, from the start the test gives, with the watcher of `play_stream`."""
        self.watch_quickly()
        return rt.play_stream(self.base + '/index.m3u8?t=1,2:3', 'Delta', headers={'Referer': self.REFERER, 'User-Agent': self.AGENT, 'X-Token': self.TOKEN},
                              on_finished=lambda percent, remaining: self.done.append((percent, remaining)), on_stopped=self.stopped.update, **more)

    def test_a_stream_starts_from_the_place_it_was_asked_to_and_mpv_calls_it_by_its_address(self):
        self.assertTrue(self.watched(start=2.0))
        self.assertTrue(wait_until(lambda: self.property('time-pos'), 8), self.requests)
        self.assertGreaterEqual(self.property('time-pos'), 1.9)  # (not from 0)
        self.assertEqual(self.property('path'), self.base + '/index.m3u8?t=1,2:3')

    def test_without_a_start_it_plays_from_the_beginning(self):
        self.assertTrue(self.watched())
        self.assertTrue(wait_until(lambda: self.property('duration'), 8), self.requests)
        self.assertLess(self.property('time-pos'), 1.5)

    def test_the_watcher_reports_a_stream_that_was_watched_to_its_end_and_mpv_is_quit_there(self):
        self.assertTrue(self.watched(start=1.0))
        self.assertTrue(wait_until(lambda: self.done, 20), 'the watcher did not report')
        percent, remaining = self.done[0]
        self.assertGreaterEqual(percent, 90.0)
        self.assertLess(remaining, 1.5)
        self.assertTrue(rt.counts_as_watched(percent, remaining))
        self.assertAlmostEqual(self.stopped['duration'], 4, delta=1)
        self.assertGreater(self.stopped['position'], 3)
        self.assertGreater(self.stopped['played'], 1)  # (what was played from the start, not what was skipped over)
        self.assertIsNone(self.stopped['went_on_to'])
        self.assertFalse(wait_until(lambda: self.property_or_none('duration') is not None, 1.5))  # mpv quit at the end of it

    def test_a_stream_closed_part_way_says_where_and_does_not_count_as_watched(self):
        import socket
        self.assertTrue(self.watched(start=1.0))
        self.assertTrue(wait_until(lambda: (self.property('time-pos') or 0) >= 1.5, 8))
        conn = socket.socket(socket.AF_UNIX)
        conn.connect(self.sock)
        conn.sendall(self.json.dumps({'command': ['quit']}).encode() + b'\n')  # closed by the owner, as a click on mpv's x does
        conn.close()
        self.assertTrue(wait_until(lambda: self.done, 20), 'the watcher did not report')
        self.assertIsNotNone(self.stopped['position'])
        self.assertGreaterEqual(self.stopped['position'], 1.0)
        self.assertLess(self.stopped['position'], 4.0)

    def test_an_address_that_is_turned_away_ends_the_watch_having_seen_nothing(self):
        self.watch_quickly()
        patcher = mock.patch.object(rt, 'WATCH_LOAD_TIMEOUT_SECONDS', 3)  # (mpv 0.42 is idle again before the first look: its `path` is never seen, and a watcher gives up after this long)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.assertTrue(rt.play_stream(self.base + '/index.m3u8', 'Delta', headers={}, on_finished=lambda p, r: self.done.append((p, r)),
                                       on_stopped=self.stopped.update))
        self.assertTrue(wait_until(lambda: self.done, 20), 'the watcher did not report')
        self.assertEqual(self.done, [(None, None)])
        self.assertIsNone(self.stopped['position'])


@unittest.skipUnless(__import__('shutil').which('mpv') and __import__('shutil').which('ffmpeg'), 'mpv and ffmpeg are not installed')
class TestAStreamPlaylistInARealMpv(unittest.TestCase):
    """docs/STREAM-PLAN.md, M3: the entries that are appended to mpv's playlist are asked for the way the site wants (it turns
    any other client away), keep their own titles and subtitles, can be read back and removed, and a watcher follows mpv from one
    to the next. Set up as `TestPlayStreamInARealMpv` is (the same clip and server, the sandbox's mpv)."""

    REFERER = TestPlayStreamInARealMpv.REFERER
    AGENT = TestPlayStreamInARealMpv.AGENT
    TOKEN = TestPlayStreamInARealMpv.TOKEN

    @classmethod
    def setUpClass(cls):
        TestPlayStreamInARealMpv.setUpClass.__func__(cls)

    setUp = TestPlayStreamInARealMpv.setUp
    property = TestPlayStreamInARealMpv.property
    property_or_none = TestPlayStreamInARealMpv.property_or_none
    subtitle_addresses = TestPlayStreamInARealMpv.subtitle_addresses
    watch_quickly = TestPlayStreamInARealMpv.watch_quickly

    def headers(self):
        return {'Referer': self.REFERER, 'User-Agent': self.AGENT, 'X-Token': self.TOKEN}

    def address(self, number):
        return f'{self.base}/index.m3u8?t={number},{number}:{number}'

    def start(self, **watching):
        """Plays the first entry and appends two, the second with a subtitle: a list of three, the first playing."""
        self.assertTrue(rt.play_stream(self.address(1), 'One', headers=self.headers(), **watching))
        self.assertTrue(rt.mpv_append_stream(self.address(2), 'Two, 2: x', headers=self.headers(),
                                             subs=[{'url': self.base + '/ro.vtt?l=ro,x:y', 'lang': 'ro', 'ext': '.vtt'}]))
        self.assertTrue(rt.mpv_append_stream(self.address(3), 'Three', headers=self.headers()))

    def flags(self):
        return [(entry['filename'], entry['current']) for entry in rt.mpv_playlist()]

    def press_next(self):
        self.assertTrue(rt._mpv_ipc([['playlist-next']]))

    def test_the_entries_are_in_order_each_plays_under_its_own_title_and_asked_the_way_the_site_wants(self):
        self.start()
        self.assertEqual(self.flags(), [(self.address(1), True), (self.address(2), False), (self.address(3), False)])
        self.assertTrue(wait_until(lambda: self.property('duration'), 8), self.requests)
        self.assertEqual(self.property('media-title'), 'One')
        self.press_next()
        self.assertTrue(wait_until(lambda: self.property('media-title') == 'Two, 2: x' and self.property('duration'), 8), self.requests)
        self.assertEqual(self.flags(), [(self.address(1), False), (self.address(2), True), (self.address(3), False)])
        self.assertTrue(wait_until(lambda: self.subtitle_addresses(), 8))
        self.assertEqual(self.subtitle_addresses(), [self.base + '/ro.vtt?l=ro,x:y'])  # (the subtitle is the second entry's alone)
        self.press_next()
        self.assertTrue(wait_until(lambda: self.property('media-title') == 'Three' and self.property('duration'), 8), self.requests)
        self.assertEqual(self.subtitle_addresses(), [])
        paths = {path for path, _headers in self.requests}
        self.assertTrue(any(p.endswith('.ts') for p in paths), paths)
        for path, headers in self.requests:  # the playlists, the segments and the subtitle of every entry
            self.assertEqual((headers.get('Referer'), headers.get('User-Agent'), headers.get('X-Token')),
                             (self.REFERER, self.AGENT, self.TOKEN), path)

    def test_an_entry_before_the_playing_one_is_removed_and_the_playing_one_is_not(self):
        self.start()
        self.press_next()
        self.assertTrue(wait_until(lambda: self.property('media-title') == 'Two, 2: x' and self.property('duration'), 8))
        self.assertTrue(rt.mpv_remove_entry(self.address(1)))
        self.assertEqual(self.flags(), [(self.address(2), True), (self.address(3), False)])
        self.assertFalse(rt.mpv_remove_entry(self.address(2)))  # (the one that plays stays)
        self.assertEqual(self.flags(), [(self.address(2), True), (self.address(3), False)])
        self.assertEqual(self.property('media-title'), 'Two, 2: x')  # and went on playing, not restarted
        self.assertFalse(rt.mpv_remove_entry(self.address(9)))

    def test_playing_a_stream_again_replaces_the_whole_playlist(self):
        self.start()
        self.assertTrue(rt.play_stream(self.address(4), 'Four', headers=self.headers()))
        self.assertEqual(self.flags(), [(self.address(4), True)])

    def test_the_watcher_follows_mpv_to_the_next_entry_and_mpv_is_quit_when_that_one_ends(self):
        self.watch_quickly()
        self.reports, self.claims = [], []

        def claim(address):
            self.claims.append(address)
            return {'on_stopped': lambda info: self.reports.append(('stopped', address, info)),
                    'on_finished': lambda percent, remaining: self.reports.append(('finished', address, percent, remaining))}
        self.start(on_finished=lambda percent, remaining: self.reports.append(('finished', self.address(1), percent, remaining)),
                   on_stopped=lambda info: self.reports.append(('stopped', self.address(1), info)), follow=claim)
        self.assertTrue(wait_until(lambda: self.property('duration'), 8))
        self.press_next()  # (the first entry is 4 s long: this is quick, as the owner's finger is not)
        self.assertTrue(wait_until(lambda: [r for r in self.reports if r[0] == 'finished' and r[1] == self.address(2)], 25), self.reports)
        self.assertEqual(self.claims, [self.address(2)])
        first_stopped = next(r for r in self.reports if r[0] == 'stopped' and r[1] == self.address(1))
        self.assertEqual(first_stopped[2]['went_on_to'], self.address(2))
        second = next(r for r in self.reports if r[0] == 'finished' and r[1] == self.address(2))
        self.assertGreaterEqual(second[2], 90.0)  # (it played to its end, and the third entry did not roll on)
        self.assertFalse(wait_until(lambda: self.property_or_none('duration') is not None, 1.5))  # mpv quit there

    def test_when_mpv_is_gone_nothing_can_be_read_appended_or_removed(self):
        self.start()
        rt._mpv_ipc([['quit']])
        self.assertTrue(wait_until(lambda: self.property_or_none('duration') is None and rt.mpv_playlist() is None, 8))
        self.assertFalse(rt.mpv_append_stream(self.address(4), 'Four', headers=self.headers()))
        self.assertFalse(rt.mpv_remove_entry(self.address(1)))
