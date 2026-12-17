import os
import random
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from facade import rt


class TestOrderingTheEntries(unittest.TestCase):
    ENTRIES = [(f'/m/{n}.mp3', n) for n in 'abcde']

    def test_without_shuffle_the_order_stays_and_the_start_is_where_it_begins(self):
        self.assertEqual(rt.order_entries(self.ENTRIES, 2), (self.ENTRIES, 2))
        self.assertEqual(rt.order_entries(self.ENTRIES), (self.ENTRIES, 0))
        self.assertEqual(rt.order_entries(self.ENTRIES, 9), (self.ENTRIES, 0))
        self.assertEqual(rt.order_entries(self.ENTRIES, -1), (self.ENTRIES, 0))

    def test_shuffled_the_track_that_was_clicked_comes_first_and_all_the_others_follow_once(self):
        ordered, start = rt.order_entries(self.ENTRIES, 3, shuffle=True, rng=random.Random(7))
        self.assertEqual(start, 0)
        self.assertEqual(ordered[0], self.ENTRIES[3])
        self.assertEqual(sorted(ordered), sorted(self.ENTRIES))

    def test_shuffled_with_no_start_every_entry_is_there_once(self):
        ordered, start = rt.order_entries(self.ENTRIES, None, shuffle=True, rng=random.Random(1))
        self.assertEqual((sorted(ordered), start), (sorted(self.ENTRIES), 0))

    def test_what_is_given_is_not_changed_and_nothing_is_nothing(self):
        copy = list(self.ENTRIES)
        rt.order_entries(copy, 1, shuffle=True)
        self.assertEqual(copy, self.ENTRIES)
        self.assertEqual(rt.order_entries([], 3, shuffle=True), ([], 0))


class TestThePlaylistFile(unittest.TestCase):
    def test_every_entry_has_its_title_and_the_title_is_one_line(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = rt.write_playlist([('/m/a.mp3', 'Band - One'), ('https://x.example/b', 'Two\nlines   here')], os.path.join(folder, 'list.m3u'))
        self.assertEqual(open(path).read().splitlines(), ['#EXTM3U', '#EXTINF:-1,Band - One', '/m/a.mp3', '#EXTINF:-1,Two lines here',
                                                          'https://x.example/b'])

    def test_the_player_has_a_socket_and_a_file_of_its_own(self):
        self.assertNotEqual(rt.AUDIO_IPC_SOCKET, rt.MPV_IPC_SOCKET)
        self.assertIn(str(os.getuid()), rt.PLAYLIST_FILE)


class TestWhenToQuit(unittest.TestCase):
    def test_the_player_is_quit_after_it_has_been_idle_for_a_while_and_not_before(self):
        self.assertFalse(rt.idle_expired(None, 1000.0))
        self.assertFalse(rt.idle_expired(1000.0, 1000.0 + rt.AUDIO_IDLE_QUIT_SECONDS - 1))
        self.assertTrue(rt.idle_expired(1000.0, 1000.0 + rt.AUDIO_IDLE_QUIT_SECONDS))


class TestWithoutMpv(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        patcher = mock.patch.object(rt, 'AUDIO_IPC_SOCKET', os.path.join(folder, 'audio.sock'))  # never the person's own
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_player_that_cannot_be_started_is_no_playback_and_no_crash(self):
        with mock.patch.object(rt, '_mpv_ipc', return_value=False), mock.patch.object(rt.subprocess, 'Popen', side_effect=OSError('no mpv')), \
                mock.patch.object(rt, '_log') as log:
            self.assertFalse(rt.ensure_player())
            self.assertFalse(rt.play([('/m/a.mp3', 'A')]))
        self.assertIn('could not start the audio mpv', log.call_args.args[0])

    def test_nothing_to_play_starts_nothing(self):
        with mock.patch.object(rt, 'ensure_player') as ensure:
            self.assertFalse(rt.play([]))
        ensure.assert_not_called()

    def test_the_commands_of_a_playlist_that_is_looped_and_starts_at_the_third_track(self):
        with mock.patch.object(rt, 'ensure_player', return_value=True), mock.patch.object(rt, '_mpv_ipc', return_value=True) as ipc, \
                mock.patch.object(rt, '_mpv_loadfile_has_index', return_value=True), mock.patch.object(rt, 'write_playlist', return_value='/run/m.m3u'):
            self.assertTrue(rt.play([(f'/m/{n}.mp3', n) for n in 'abc'], start=2, loop=True))
        commands = ipc.call_args.args[0]
        self.assertEqual(commands, [['set_property', 'loop-playlist', 'inf'], ['set_property', 'pause', False],
                                    ['loadfile', '/run/m.m3u', 'replace', -1, 'playlist-start=2']])
        self.assertEqual(ipc.call_args.kwargs['socket_path'], rt.AUDIO_IPC_SOCKET)

    def test_an_older_mpv_gets_the_start_without_the_index_and_one_that_refuses_it_plays_from_the_first(self):
        with mock.patch.object(rt, 'ensure_player', return_value=True), mock.patch.object(rt, 'write_playlist', return_value='/run/m.m3u'), \
                mock.patch.object(rt, '_mpv_loadfile_has_index', return_value=False), \
                mock.patch.object(rt, '_mpv_ipc', side_effect=[False, True]) as ipc, mock.patch.object(rt, '_log'):
            self.assertTrue(rt.play([(f'/m/{n}.mp3', n) for n in 'abc'], start=1))
        self.assertEqual(ipc.call_args_list[0].args[0][-1], ['loadfile', '/run/m.m3u', 'replace', 'playlist-start=1'])
        self.assertEqual(ipc.call_args_list[1].args[0][-1], ['loadfile', '/run/m.m3u', 'replace'])


@unittest.skipUnless(shutil.which('mpv') and shutil.which('ffmpeg'), 'mpv and ffmpeg are not installed')
class TestWithTheRealMpv(unittest.TestCase):
    """A real second mpv with no sound card (ao=null), with a socket and a playlist file in a folder of the test."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.dir, ignore_errors=True)
        os.makedirs(os.path.join(cls.dir, 'config', 'mpv'))
        open(os.path.join(cls.dir, 'config', 'mpv', 'mpv.conf'), 'w').write('ao=null\n')
        cls.songs = []
        for number, frequency in enumerate((440, 550, 660)):
            path = os.path.join(cls.dir, f'{number}.mp3')
            subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', f'sine=frequency={frequency}:duration=30', path], check=True)
            cls.songs.append((path, f'Band - Song {number}'))
        cls.short = os.path.join(cls.dir, 'short.mp3')
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=330:duration=0.3', cls.short], check=True)

    def setUp(self):
        for patcher in (mock.patch.object(rt, 'AUDIO_IPC_SOCKET', os.path.join(self.dir, 'audio.sock')),
                        mock.patch.object(rt, 'PLAYLIST_FILE', os.path.join(self.dir, 'music.m3u')),
                        mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': os.path.join(self.dir, 'config')})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(rt.quit_player)
        self.addCleanup(time.sleep, 0.2)

    def until(self, condition, timeout=8):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            value = condition()
            if value:
                return value
            time.sleep(0.05)
        self.fail('the player did not get there')

    def test_a_playlist_starts_at_the_track_that_was_asked_for_and_names_what_it_plays(self):
        self.assertTrue(rt.play(self.songs, start=1))
        status = self.until(lambda: (s := rt.player_status()) and s['count'] == 3 and s['duration'] and s)  # (first it is the playlist file itself, then the track without its length)
        self.assertEqual((status['title'], status['path'], status['index'], status['count'], status['idle'], status['paused']),
                         ('Band - Song 1', self.songs[1][0], 1, 3, False, False))
        self.assertGreater(status['duration'], 29)

    def test_it_can_be_paused_and_goes_on_and_stops_for_good_when_quit(self):
        rt.play(self.songs)
        self.until(lambda: (s := rt.player_status()) and s['count'] == 3)
        self.assertTrue(rt.pause())
        self.assertTrue(self.until(lambda: rt.player_status()['paused']))
        self.assertTrue(rt.toggle_pause())
        self.assertTrue(self.until(lambda: not rt.player_status()['paused']))
        self.assertTrue(rt.quit_player())
        self.until(lambda: rt.player_status() is None)
        self.assertFalse(rt.is_running())

    def test_a_shuffled_playlist_starts_with_the_track_that_was_clicked(self):
        rt.play(self.songs, start=2, shuffle=True)
        status = self.until(lambda: (s := rt.player_status()) and s['count'] == 3 and s)
        self.assertEqual((status['title'], status['count']), ('Band - Song 2', 3))

    def test_a_playlist_that_ends_leaves_the_player_idle_and_one_that_is_looped_goes_round(self):
        rt.play([(self.short, 'Short')])
        self.until(lambda: (s := rt.player_status()) and s['idle'])
        rt.play([(self.short, 'Short')], loop=True)
        time.sleep(1.5)
        self.assertFalse(rt.player_status()['idle'])

    def test_playing_again_replaces_what_was_playing_in_the_same_player(self):
        rt.play(self.songs)
        self.until(lambda: (s := rt.player_status()) and s['count'] == 3)
        rt.play(self.songs[2:])
        status = self.until(lambda: (s := rt.player_status()) and s['title'] == 'Band - Song 2' and s['count'] == 1 and s)
        self.assertEqual(status['count'], 1)

    def test_pausing_when_nothing_runs_does_nothing_and_does_not_wait(self):
        started = time.monotonic()
        self.assertFalse(rt.pause())
        self.assertIsNone(rt.player_status())
        self.assertLess(time.monotonic() - started, 2)


class TestAFilmPausesTheMusic(unittest.TestCase):
    def test_what_starts_in_the_video_mpv_calls_the_hooks_first_and_a_hook_that_fails_stops_nothing(self):
        calls = []

        def failing():
            raise RuntimeError('boom')

        hooks = [lambda: calls.append('one'), failing, lambda: calls.append('two')]
        with mock.patch.object(rt, 'VIDEO_START_HOOKS', hooks), mock.patch.object(rt, '_ensure_mpv', side_effect=lambda: calls.append('mpv') or False), \
                mock.patch.object(rt, '_log') as log:
            self.assertFalse(rt._load_in_mpv('http://x/film.mkv', 'Film'))
        self.assertEqual(calls[:3], ['one', 'two', 'mpv'])
        self.assertIn('boom', log.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
