import os
import shutil
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from facade import rt
from helpers import isolate_media_caches
from flux_tray.ui import music as ui_music


MIX = 'https://www.youtube.com/playlist?list=PLmix'
RADIO = 'https://radio.example/live.m3u'
ALBUMS = '/srv/albums'


def track(ident, title=None, artist='', site='youtube', duration=None):
    return {'id': ident, 'site': site, 'title': title or f'Song {ident}', 'artist': artist, 'duration': duration,
            'url': f'https://media.example/{ident}'}


class SyncThread:
    """A thread that runs where it is started, so that a test sees what it did."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None):
        self.target, self.args, self.kwargs = target, args, kwargs or {}

    def start(self):
        self.target(*self.args, **self.kwargs)


class Stub:
    """Everything the mixin does on a store of its own; what is outside it (the connectivity probe, the popover, the rows) is a mock."""

    online = True

    def __init__(self, db):
        self.init_music(rt.MusicStore(db))
        self.popup = mock.MagicMock()
        self.note_request_failure = mock.Mock()
        self.update_tray_tooltip = mock.Mock()
        self.toggle_popup = mock.Mock()


for _name, _value in vars(rt.MusicMixin).items():
    if not _name.startswith('__'):
        setattr(Stub, _name, _value)


class MusicUiCase(unittest.TestCase):
    def setUp(self):
        isolate_media_caches(self)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.db = rt.Db(':memory:', rt.MIGRATIONS + rt.PODCAST_MIGRATIONS + rt.MUSIC_MIGRATIONS)
        self.addCleanup(self.db.close)
        self.sources = [(MIX, 'My Mix', False, False)]
        self.settings = {'path': self.dir}
        self.idle = []
        for name, value in (('load_music_sources', mock.Mock(side_effect=lambda: list(self.sources))),
                            ('load_music_settings', mock.Mock(side_effect=lambda: dict(self.settings))),
                            ('load_media_settings', mock.Mock(return_value={'ytdlp': ['--x']})),
                            ('move_to_trash', mock.Mock(return_value=True)),
                            ('run_when_online', mock.Mock())):
            patcher = mock.patch.object(rt, name, value)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        for patcher in (mock.patch.object(rt.GLib, 'idle_add', side_effect=lambda f, *a: self.idle.append((f, a))),
                        mock.patch.object(rt.GLib, 'timeout_add_seconds', return_value=77),
                        mock.patch.object(rt.GLib, 'source_remove'),
                        mock.patch.object(ui_music, 'threading', types.SimpleNamespace(Thread=SyncThread, Lock=threading.Lock)),
                        mock.patch.object(ui_music.audio, 'play', return_value=True),
                        mock.patch.object(ui_music.audio, 'toggle_pause'),
                        mock.patch.object(ui_music.audio, 'quit_player'),
                        mock.patch.object(ui_music.audio, 'player_status', return_value=None)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.stub = Stub(self.db)
        self.store = self.stub.music
        self.addCleanup(self.stub.music_queue.cancel_group, 'music')
        self.addCleanup(lambda: ui_music.playback.VIDEO_START_HOOKS.clear())

    def run_idle(self):
        queued, self.idle[:] = list(self.idle), []
        for f, a in queued:
            f(*a)

    def read(self, source=MIX, tracks=None, title='Site Mix', when=None):
        self.store.merge(source, title, tracks if tracks is not None else [track('a'), track('b'), track('c')], when or time.time())

    def wait_for_queue(self):
        self.stub.music_queue.wait_idle(8)


class TestReading(MusicUiCase):
    def test_a_playlist_that_was_never_read_is_read_and_kept_and_the_popup_is_asked_to_rebuild(self):
        with mock.patch.object(rt, 'read_playlist', return_value={'title': 'Site Mix', 'tracks': [track('a')]}) as reader:
            self.stub.music_sync()
        reader.assert_called_once_with(MIX, ['--x'])
        self.assertEqual(self.store.info(MIX)['title'], 'Site Mix')
        self.assertEqual([f for f, _a in self.idle], [self.stub._rebuild_music])

    def test_a_playlist_that_was_read_is_not_read_again_until_it_is_asked_for(self):
        self.read()
        with mock.patch.object(rt, 'read_playlist') as reader:
            self.stub.music_sync()
            reader.assert_not_called()
            reader.return_value = {'title': 'T', 'tracks': [track('z')]}
            self.stub.music_sync(force=(MIX,))
        self.assertEqual([t['id'] for t in self.store.tracks(MIX)], ['z'])

    def test_one_that_fails_says_why_is_not_tried_again_by_itself_and_leaves_what_it_had(self):
        self.read()
        with mock.patch.object(rt, 'read_playlist', side_effect=ValueError('Video unavailable')) as reader:
            self.stub.music_sync(force=(MIX,))
            self.stub.music_sync()
        self.assertEqual(reader.call_count, 1)
        self.assertEqual(self.stub.music_errors, {MIX: 'Video unavailable'})
        self.assertEqual(self.store.track_count(MIX), 3)
        self.stub.note_request_failure.assert_called_once_with()

    def test_a_playlist_that_was_never_read_and_failed_is_not_tried_again_by_every_rebuild_of_the_popup(self):
        with mock.patch.object(rt, 'read_playlist', side_effect=ValueError('Video unavailable')) as reader:
            self.stub.music_sync()
            self.stub.music_sync()
            self.stub.music_sync()
        self.assertEqual(reader.call_count, 1)

    def test_only_a_playlist_of_the_network_that_cannot_be_read_checks_the_network(self):
        for source, checks in ((ALBUMS, 0), (MIX, 1)):  # a folder of this computer; an address
            self.sources = [(source, None, False, False)]
            self.stub.note_request_failure.reset_mock()
            with mock.patch.object(rt, 'read_playlist', side_effect=RuntimeError('boom')):
                self.stub.music_sync()
            self.assertIn(source, self.stub.music_errors)
            self.assertEqual(self.stub.note_request_failure.call_count, checks, source)

    def test_without_a_connection_only_what_is_on_this_computer_is_read(self):
        self.sources = [(MIX, None, False, False), (ALBUMS, None, False, False)]
        self.stub.online = False
        with mock.patch.object(rt, 'read_playlist', return_value={'title': 'T', 'tracks': []}) as reader:
            self.stub.music_sync()
        reader.assert_called_once_with(ALBUMS, ['--x'])

    def test_a_line_taken_out_of_the_config_is_forgotten(self):
        self.read()
        self.sources = []
        self.stub.music_sync()
        self.assertIsNone(self.store.info(MIX))

    def test_a_source_that_is_being_read_is_not_read_twice(self):
        self.stub._music_reading.add(MIX)
        with mock.patch.object(rt, 'read_playlist') as reader:
            self.stub.music_sync(force=(MIX,))
        reader.assert_not_called()

    def test_at_the_start_the_playlists_are_read_and_the_saved_songs_that_wait_are_queued_when_there_is_a_connection(self):
        with mock.patch.object(rt, 'read_playlist', return_value={'title': 'T', 'tracks': [track('a')]}):
            self.assertFalse(self.stub.initial_music_check())
        self.run_when_online.assert_called_once_with(self.stub.plan_music_downloads)
        self.assertIsNotNone(self.store.info(MIX))

    def test_the_hook_that_pauses_the_music_for_a_film_is_there_once(self):
        self.stub.init_music(self.store)
        self.assertEqual(ui_music.playback.VIDEO_START_HOOKS.count(ui_music.audio.pause), 1)


class TestOpeningRows(MusicUiCase):
    def setUp(self):
        super().setUp()
        self.read()
        self.stub._rebuild_music = mock.Mock()

    def test_a_click_on_a_playlist_opens_its_tracks_and_another_closes_them(self):
        self.stub.on_music_row_clicked(MIX)
        self.assertEqual(self.stub._music_expanded, {MIX})
        self.stub.on_music_row_clicked(MIX)
        self.assertEqual(self.stub._music_expanded, set())
        self.assertEqual(self.stub._rebuild_music.call_count, 2)

    def test_one_that_was_read_more_than_a_day_ago_is_read_again_when_it_is_opened_and_a_young_one_is_not(self):
        with mock.patch.object(rt, 'read_playlist', return_value={'title': 'T', 'tracks': [track('n')]}) as reader:
            self.stub.on_music_row_clicked(MIX)
            reader.assert_not_called()
            self.stub.on_music_row_clicked(MIX)
            self.read(when=time.time() - rt.MUSIC_REREAD_SECONDS - 5)
            self.stub.on_music_row_clicked(MIX)
        reader.assert_called_once_with(MIX, ['--x'])

    def test_a_playlist_that_could_not_be_read_is_read_again_by_a_click_not_opened(self):
        self.store.keep_only([])
        self.stub.music_errors[MIX] = 'timed out'
        with mock.patch.object(rt, 'read_playlist', return_value={'title': 'T', 'tracks': [track('a')]}) as reader:
            self.stub.on_music_row_clicked(MIX)
        reader.assert_called_once()
        self.assertNotIn(MIX, self.stub.music_errors)
        self.assertEqual(self.stub._music_expanded, set())

    def test_a_radio_has_nothing_to_open_so_a_click_plays_it(self):
        self.sources = [(RADIO, 'Radio One', False, False)]
        self.read(RADIO, [{'id': RADIO, 'site': 'stream', 'title': RADIO, 'url': RADIO}])
        self.stub.on_music_row_clicked(RADIO)
        self.assertEqual(self.stub._music_expanded, set())
        self.assertEqual(ui_music.audio.play.call_args.args[0], [(RADIO, 'Radio One')])

    def test_saved_opens_without_being_read(self):
        self.store.save(track('a'), 'Mix', 1.0)
        self.store.set_saved_file('youtube', 'a', '/m/a.opus')
        with mock.patch.object(rt, 'read_playlist') as reader:
            self.stub.on_music_row_clicked(rt.SAVED)
        reader.assert_not_called()
        self.assertEqual(self.stub._music_expanded, {rt.SAVED})

    def test_the_rows_are_saved_first_when_a_song_is_saved_then_the_lines_of_the_config(self):
        self.assertEqual(self.stub.music_sources(), [MIX])
        self.store.save(track('a'), 'Mix', 1.0)
        self.assertEqual(self.stub.music_sources(), [MIX])  # no file yet
        self.store.set_saved_file('youtube', 'a', '/m/a.opus')
        self.assertEqual(self.stub.music_sources(), [rt.SAVED, MIX])


class TestPlaying(MusicUiCase):
    def setUp(self):
        super().setUp()
        self.read()
        self.play = ui_music.audio.play

    def started(self):
        self.run_idle()

    def test_a_playlist_plays_all_its_tracks_with_names_and_the_popup_goes_away(self):
        self.stub.play_music(MIX)
        entries, start, shuffle, loop = self.play.call_args.args
        self.assertEqual(entries, [('https://media.example/a', 'Song a'), ('https://media.example/b', 'Song b'), ('https://media.example/c', 'Song c')])
        self.assertEqual((start, shuffle, loop), (None, False, False))
        self.stub.popup.hide.assert_called_once_with()

    def test_a_film_still_being_looked_for_does_not_start_over_the_music(self):
        looked_for = rt.PlayRequest()
        self.stub.play_music(MIX)
        self.assertTrue(looked_for.superseded())

    def test_the_options_of_its_line_are_given_to_the_player(self):
        self.sources = [(MIX, 'My Mix', True, True)]
        self.stub.play_music(MIX)
        self.assertEqual(self.play.call_args.args[2:], (True, True))

    def test_a_click_on_a_track_plays_from_it(self):
        self.stub.on_music_track_clicked(MIX, 'b')
        self.assertEqual(self.play.call_args.args[1], 1)

    def test_a_saved_song_plays_its_file_and_one_whose_file_is_gone_plays_from_the_site(self):
        for ident in ('a', 'b'):
            self.store.save(track(ident), 'My Mix', 1.0)
        file = os.path.join(self.dir, 'a.opus')
        open(file, 'wb').write(b'x')
        self.store.set_saved_file('youtube', 'a', file)
        self.store.set_saved_file('youtube', 'b', os.path.join(self.dir, 'gone.opus'))
        self.stub.play_music(MIX)
        urls = [url for url, _title in self.play.call_args.args[0]]
        self.assertEqual(urls, [file, 'https://media.example/b', 'https://media.example/c'])

    def test_a_radio_plays_under_the_name_of_its_line(self):
        self.sources = [(RADIO, 'Radio One', False, False)]
        self.read(RADIO, [{'id': RADIO, 'site': 'stream', 'title': RADIO, 'url': RADIO}])
        self.stub.play_music(RADIO)
        self.assertEqual(self.play.call_args.args[0], [(RADIO, 'Radio One')])

    def test_without_a_connection_a_playlist_of_the_site_is_not_played_but_saved_is_and_shuffled(self):
        file = os.path.join(self.dir, 'a.opus')
        open(file, 'wb').write(b'x')
        self.store.save(track('a'), 'Mix', 1.0)
        self.store.set_saved_file('youtube', 'a', file)
        self.stub.online = False
        self.stub.play_music(MIX)
        self.play.assert_not_called()
        self.stub.play_music(rt.SAVED)
        self.assertEqual(self.play.call_args.args[0], [(file, 'Song a')])
        self.assertEqual(self.play.call_args.args[2:], (True, False))
        self.stub.online = True
        self.stub.play_music(rt.SAVED)
        self.assertEqual(self.play.call_args.args[2:], (False, False))

    def test_a_playlist_with_no_tracks_plays_nothing_and_leaves_the_popup_open(self):
        self.read(MIX, [])
        self.stub.play_music(MIX)
        self.play.assert_not_called()
        self.stub.popup.hide.assert_not_called()

    def test_when_the_player_took_it_the_playlist_is_the_one_playing_and_mpv_is_asked_what_it_plays_every_two_seconds(self):
        self.stub.play_music(MIX)
        self.started()
        self.assertEqual(self.stub._music_started, MIX)
        rt.GLib.timeout_add_seconds.assert_called_once_with(rt.MUSIC_POLL_SECONDS, self.stub._music_poll_tick)
        self.assertEqual(self.stub._music_poll, 77)

    def test_when_the_player_could_not_start_nothing_is_marked_as_playing(self):
        self.play.return_value = False
        with mock.patch.object(rt, '_log') as log:
            self.stub.play_music(MIX)
            self.started()
        self.assertIsNone(self.stub._music_started)
        self.assertIsNone(self.stub._music_poll)
        self.assertIn('could not be started', log.call_args.args[0])

    def now(self, **values):
        status = {'title': 'Song b', 'path': 'https://media.example/b', 'position': 3.0, 'duration': 200.0, 'index': 1, 'count': 3,
                  'idle': False, 'paused': False}
        status.update(values)
        return status

    def test_the_playlist_that_plays_has_a_stop_button_and_the_track_that_plays_pauses_when_clicked(self):
        self.stub._music_started = MIX
        self.stub._music_now = self.now()
        self.assertEqual(self.stub._music_playing_source(), MIX)
        self.stub.on_music_track_clicked(MIX, 'b')
        ui_music.audio.toggle_pause.assert_called_once_with()
        self.play.assert_not_called()
        self.stub.on_music_track_clicked(MIX, 'c')  # another track: plays from it
        self.assertEqual(self.play.call_args.args[1], 2)
        self.stub.on_music_play_clicked(MIX)
        ui_music.audio.quit_player.assert_called_once_with()

    def test_the_tray_tooltip_names_the_song_that_plays_and_where_it_is(self):
        self.sources = [(MIX, 'My Mix', False, False)]
        self.read(tracks=[track('a'), track('b', 'Song b', 'Band', duration=215), track('c')])
        self.assertEqual(self.stub.music_tray_tip(), '')  # nothing plays
        self.stub._music_started = MIX
        self.stub._music_now = self.now()
        self.assertEqual(self.stub.music_tray_tip(), '\u266a Band - Song b\nMy Mix \u00b7 2 of 3 \u00b7 3:35\n\u2661 right-click to save')
        self.stub._music_now = self.now(paused=True)
        self.assertIn('paused', self.stub.music_tray_tip().splitlines()[1])
        self.stub._music_now = self.now(idle=True, path=None)  # the player is idle: nothing plays
        self.assertEqual(self.stub.music_tray_tip(), '')

    def test_the_tray_tooltip_has_no_heart_line_for_a_radio_or_a_file_and_uses_the_players_title_for_a_radio(self):
        self.sources = [(RADIO, 'Radio One', False, False), (ALBUMS, 'Albums', False, False)]
        self.read(RADIO, [track('r', site='stream')])
        self.read(ALBUMS, [track('x', 'Tune', 'Player', site='local')])
        self.stub._music_started = RADIO
        self.stub._music_now = self.now(title='Band - Live', path='https://media.example/r', index=0, count=1, duration=None)
        self.assertEqual(self.stub.music_tray_tip(), '\u266a Band - Live\nRadio One')
        self.stub._music_started = ALBUMS
        self.stub._music_now = self.now(path='https://media.example/x', index=0, count=1)
        self.assertEqual(self.stub.music_tray_tip(), '\u266a Player - Tune\nAlbums \u00b7 3:20')

    def test_the_song_is_looked_up_once_for_as_long_as_it_plays(self):
        self.read()
        self.stub._music_started = MIX
        self.stub._music_now = self.now()
        with mock.patch.object(self.store, 'tracks', wraps=self.store.tracks) as tracks:
            for _ in range(3):
                self.stub.music_tray_tip()
            self.assertEqual(tracks.call_count, 1)
            self.stub._music_now = self.now(path='https://media.example/c')
            self.stub.music_tray_tip()
            self.assertEqual(tracks.call_count, 2)

    def test_every_look_at_the_player_refreshes_the_tray_tooltip(self):
        self.stub._on_music_status(self.now())
        self.stub.update_tray_tooltip.assert_called_once_with()
        self.stub._on_music_status(None)
        self.assertEqual(self.stub.update_tray_tooltip.call_count, 2)

    def test_the_play_button_of_another_playlist_plays_it_not_stops(self):
        self.sources = [(MIX, None, False, False), (ALBUMS, None, False, False)]
        self.read(ALBUMS, [track('x', site='local')])
        self.stub._music_started = MIX
        self.stub._music_now = self.now()
        self.stub.on_music_play_clicked(ALBUMS)
        ui_music.audio.quit_player.assert_not_called()
        self.play.assert_called_once()

    def test_a_player_that_is_idle_plays_nothing_and_is_quit_after_a_while(self):
        self.stub._music_started = MIX
        self.stub._music_poll = 77
        self.stub._on_music_status(self.now(idle=True, path=None))
        self.assertIsNone(self.stub._music_playing_source())
        ui_music.audio.quit_player.assert_not_called()
        self.stub._music_idle_since = time.monotonic() - rt.AUDIO_IDLE_QUIT_SECONDS - 1
        self.stub._on_music_status(self.now(idle=True, path=None))
        ui_music.audio.quit_player.assert_called_once_with()
        self.stub._on_music_status(self.now())
        self.assertIsNone(self.stub._music_idle_since)

    def test_a_player_that_is_gone_ends_the_asking(self):
        self.stub._music_poll = 77
        self.stub._on_music_status(None)
        self.assertIsNone(self.stub._music_poll)
        rt.GLib.source_remove.assert_called_once_with(77)
        self.assertFalse(self.stub._music_poll_tick())

    def test_the_asking_goes_on_while_a_player_runs_and_never_two_at_once(self):
        self.stub._music_poll = 77
        ui_music.audio.player_status.return_value = self.now()
        self.assertTrue(self.stub._music_poll_tick())
        self.assertEqual(ui_music.audio.player_status.call_count, 1)
        self.stub._music_asking = True
        self.assertTrue(self.stub._music_poll_tick())
        self.assertEqual(ui_music.audio.player_status.call_count, 1)
        self.run_idle()
        self.assertEqual(self.stub._music_now['title'], 'Song b')


class TestSavingSongs(MusicUiCase):
    def setUp(self):
        super().setUp()
        self.read()
        self.stub._rebuild_music = mock.Mock()
        self.control = types.SimpleNamespace(progress=lambda done, total: None, cancelled=lambda: False)
        self.downloads = []

        self.tags = []

        def download(url, base, progress=None, cancelled=None, extra_args=(), tags=()):
            self.tags.append(tags)
            self.downloads.append((url, base, list(extra_args)))
            os.makedirs(os.path.dirname(base), exist_ok=True)
            open(base + '.opus', 'wb').write(b'audio')
            return base + '.opus'

        patcher = mock.patch.object(rt, 'download_ytdlp_audio', side_effect=download)
        self.download = patcher.start()
        self.addCleanup(patcher.stop)

    def heart(self, track_id, source=MIX):
        self.stub.on_music_heart_clicked(source, track_id)
        self.wait_for_queue()

    def test_a_new_save_is_given_the_names_the_popup_shows_as_its_tags(self):
        track = self.stub.music.tracks(MIX)[0]
        self.heart(track['id'])
        self.assertEqual(self.tags, [rt.track_names(track)])

    def test_the_heart_saves_the_song_into_the_folder_of_its_playlist_and_writes_saved_m3u(self):
        self.heart('a')
        base = os.path.join(self.dir, 'My Mix', 'Song a')
        self.assertEqual(self.downloads, [('https://media.example/a', base, ['--x'])])
        self.assertEqual(self.store.saved_paths(), {('youtube', 'a'): base + '.opus'})
        self.assertEqual(open(os.path.join(self.dir, 'Saved.m3u')).read().splitlines(), ['#EXTM3U', '#EXTINF:-1,Song a', 'My Mix/Song a.opus'])
        self.assertEqual(self.store.track_count(rt.SAVED), 1)

    def test_the_song_is_on_the_list_at_once_with_its_playlist_and_a_second_click_while_it_waits_does_not_download_twice(self):
        gate = threading.Event()
        self.download.side_effect = lambda *a, **k: gate.wait(5) and (_ for _ in ()).throw(ValueError('stopped'))
        self.stub.on_music_heart_clicked(MIX, 'a')
        self.assertEqual(self.store.saved_song('youtube', 'a')['playlist'], 'My Mix')
        self.assertEqual(self.stub._saved_state(track('a')), 'waiting')
        self.assertEqual(self.stub._saved_state(track('b')), None)
        gate.set()
        self.wait_for_queue()

    def test_a_failed_download_leaves_the_song_waiting_and_the_heart_tries_again(self):
        self.download.side_effect = ValueError('HTTP 403')
        self.heart('a')
        self.assertEqual(self.stub._saved_state(track('a')), 'waiting')
        self.assertEqual(self.stub.music_queue.state(('music', 'youtube', 'a'))['state'], 'failed')
        self.stub.note_request_failure.assert_called_once_with()
        self.assertEqual(self.store.saved_paths(), {})
        self.download.side_effect = lambda url, base, *a, **k: (os.makedirs(os.path.dirname(base), exist_ok=True),
                                                                 open(base + '.opus', 'wb').write(b'x'), base + '.opus')[2]
        self.heart('a')
        self.assertEqual(self.stub._saved_state(track('a')), 'ready')
        self.assertEqual(self.store.saved_keys(), {('youtube', 'a')})

    def playing(self, track_id='a', **values):
        self.stub._music_started = MIX
        self.stub._music_now = {'title': f'Song {track_id}', 'path': f'https://media.example/{track_id}', 'position': 3.0, 'duration': 200.0,
                                'index': 0, 'count': 3, 'idle': False, 'paused': False, **values}

    def right_click(self):
        self.stub.on_tray_right_click()
        self.wait_for_queue()

    def test_a_right_click_on_the_tray_icon_saves_the_song_that_plays_and_leaves_the_popup_shut(self):
        self.playing('a')
        self.right_click()
        base = os.path.join(self.dir, 'My Mix', 'Song a')
        self.assertEqual(self.store.saved_paths(), {('youtube', 'a'): base + '.opus'})
        self.assertEqual(self.store.saved_song('youtube', 'a')['playlist'], 'My Mix')
        self.stub.toggle_popup.assert_not_called()

    def test_a_right_click_saves_a_paused_song_too(self):
        self.playing('b', paused=True)
        self.right_click()
        self.assertEqual(self.store.saved_keys(), {('youtube', 'b')})

    def test_a_right_click_opens_the_popup_when_nothing_plays(self):
        self.right_click()
        self.stub.toggle_popup.assert_called_once_with()
        self.assertEqual(self.store.saved_keys(), set())
        self.playing('a', idle=True, path=None)  # a player that is idle plays nothing
        self.right_click()
        self.assertEqual(self.stub.toggle_popup.call_count, 2)
        self.assertEqual(self.store.saved_keys(), set())

    def test_a_right_click_opens_the_popup_for_a_radio_or_a_file_which_have_no_heart(self):
        self.sources = [(RADIO, 'Radio', False, False), (ALBUMS, 'Albums', False, False)]
        self.read(RADIO, [track('r', site='stream')])
        self.read(ALBUMS, [track('x', site='local')])
        for source, ident in ((RADIO, 'r'), (ALBUMS, 'x')):
            self.stub._music_started = source
            self.stub._music_now = {'title': 'x', 'path': f'https://media.example/{ident}', 'position': 1.0, 'duration': None, 'index': 0,
                                    'count': 1, 'idle': False, 'paused': False}
            self.right_click()
        self.assertEqual(self.stub.toggle_popup.call_count, 2)
        self.assertEqual(self.store.saved_keys(), set())
        self.download.assert_not_called()

    def test_a_right_click_never_takes_a_saved_song_off_the_list_it_opens_the_popup(self):
        self.heart('a')
        path = self.store.saved_paths()[('youtube', 'a')]
        self.playing('a')
        self.right_click()
        self.playing(self.store.saved()[0]['id'], path=path)  # the player has the file of the saved song
        self.right_click()
        self.assertEqual(self.stub.toggle_popup.call_count, 2)
        self.assertEqual(self.store.saved_keys(), {('youtube', 'a')})
        self.move_to_trash.assert_not_called()
        self.assertEqual(self.download.call_count, 1)

    def test_a_right_click_does_not_queue_a_song_that_is_already_on_its_way(self):
        self.store.save(track('a'), 'My Mix', time.time())  # on the list, its file not there, nothing failed
        self.playing('a')
        self.right_click()
        self.stub.toggle_popup.assert_called_once_with()
        self.download.assert_not_called()

    def test_a_right_click_tries_again_when_saving_the_song_failed(self):
        self.download.side_effect = ValueError('HTTP 403')
        self.playing('a')
        self.right_click()
        self.assertEqual(self.stub.music_queue.state(('music', 'youtube', 'a'))['state'], 'failed')
        self.assertIn('right-click to try again', self.stub.music_tray_tip())
        self.download.side_effect = lambda url, base, *a, **k: (os.makedirs(os.path.dirname(base), exist_ok=True),
                                                                 open(base + '.opus', 'wb').write(b'x'), base + '.opus')[2]
        self.right_click()
        self.stub.toggle_popup.assert_not_called()
        self.assertEqual(self.stub._saved_state(track('a')), 'ready')
        self.assertEqual(self.stub.music_tray_tip().splitlines()[-1], '\u2665 saved')

    def test_a_song_with_a_messy_title_is_saved_under_its_clean_name(self):
        self.read(tracks=[{**track('a', 'Band - Song (Official Music Video)'), 'artist': 'Warner Records Vault'}])
        self.heart('a')
        base = os.path.join(self.dir, 'My Mix', 'Band - Song')
        self.assertEqual(self.downloads, [('https://media.example/a', base, ['--x'])])
        self.assertEqual(open(os.path.join(self.dir, 'Saved.m3u')).read().splitlines(), ['#EXTM3U', '#EXTINF:-1,Band - Song', 'My Mix/Band - Song.opus'])

    def test_the_heart_of_a_saved_song_takes_it_off_the_list_sends_the_file_to_the_trash_and_rewrites_saved_m3u(self):
        self.heart('a')
        self.heart('b')
        path = self.store.saved_paths()[('youtube', 'a')]
        self.stub.on_music_heart_clicked(rt.SAVED, 'a')
        self.assertEqual(self.store.saved_keys(), {('youtube', 'b')})
        self.move_to_trash.assert_called_once_with(path, self.dir)
        self.assertEqual(open(os.path.join(self.dir, 'Saved.m3u')).read().splitlines(), ['#EXTM3U', '#EXTINF:-1,Song b', 'My Mix/Song b.opus'])

    def test_two_songs_with_the_same_name_get_files_of_their_own(self):
        self.read(tracks=[track('a', 'Same'), track('b', 'Same')])
        self.heart('a')
        self.heart('b')
        paths = sorted(self.store.saved_paths().values())
        self.assertEqual([os.path.basename(p) for p in paths], ['Same (2).opus', 'Same.opus'])

    def test_a_file_that_is_already_there_is_kept_not_downloaded_again(self):
        base = os.path.join(self.dir, 'My Mix', 'Song a')
        os.makedirs(os.path.dirname(base))
        open(base + '.opus', 'wb').write(b'from before')
        self.heart('a')
        self.download.assert_not_called()
        self.assertEqual(self.store.saved_paths(), {('youtube', 'a'): base + '.opus'})

    def test_a_download_that_is_cancelled_leaves_no_partial_file(self):
        self.store.save(track('a'), 'My Mix', 1.0)
        base = os.path.join(self.dir, 'My Mix', 'Song a')

        def cut(url, base, *a, **k):
            os.makedirs(os.path.dirname(base), exist_ok=True)
            open(base + '.opus.part', 'wb').write(b'half')
            raise rt.DownloadCancelled()

        self.download.side_effect = cut
        self.control.cancelled = lambda: True
        with self.assertRaises(rt.DownloadCancelled):
            self.stub._download_song('youtube', 'a', self.control)
        self.assertEqual(os.listdir(os.path.dirname(base)), [])

    def test_a_song_taken_off_the_list_while_it_downloaded_does_not_stay_on_disk(self):
        self.store.save(track('a'), 'My Mix', 1.0)

        def download(url, base, *a, **k):
            self.store.unsave('youtube', 'a')
            os.makedirs(os.path.dirname(base), exist_ok=True)
            open(base + '.opus', 'wb').write(b'x')
            return base + '.opus'

        self.download.side_effect = download
        self.stub._download_song('youtube', 'a', self.control)
        self.move_to_trash.assert_called_once()
        self.assertEqual(self.store.saved_paths(), {})

    def test_the_songs_that_wait_are_queued_at_the_start_and_one_with_a_file_is_not(self):
        for ident in ('a', 'b'):
            self.store.save(track(ident), 'My Mix', 1.0)
        self.store.set_saved_file('youtube', 'b', os.path.join(self.dir, 'b.opus'))
        self.stub.plan_music_downloads()
        self.wait_for_queue()
        self.assertEqual([d[0] for d in self.downloads], ['https://media.example/a'])

    def test_a_file_on_this_computer_cannot_be_saved_and_has_no_heart(self):
        self.read(ALBUMS, [track('x', site='local')])
        self.assertEqual(rt.track_row_view(track('x', site='local'), can_save=False)[2], '')


class TestTheRows(MusicUiCase):
    """The accordion is built from these; its tree is in tests/golden/popup_music.json."""

    def test_the_name_of_a_playlist_is_its_line_then_what_the_site_calls_it_then_its_address(self):
        self.read()
        self.assertEqual(self.stub._music_name(MIX), 'My Mix')
        self.sources = [(MIX, None, False, False)]
        self.assertEqual(self.stub._music_name(MIX), 'Site Mix')
        self.store.keep_only([])
        self.assertEqual(self.stub._music_name(MIX), MIX)
        self.assertEqual(self.stub._music_name(rt.SAVED), 'Saved')

    def test_the_options_of_a_line_and_of_saved(self):
        self.sources = [(MIX, None, True, False)]
        self.assertEqual(self.stub._music_options(MIX), (True, False))
        self.assertEqual(self.stub._music_options('nope'), (False, False))
        self.assertEqual(self.stub._music_options(rt.SAVED), (False, False))
        self.stub.online = False
        self.assertEqual(self.stub._music_options(rt.SAVED), (True, False))

    def test_what_needs_a_connection_is_greyed_without_one_and_saved_and_folders_are_not(self):
        self.assertTrue(self.stub._music_online_for(MIX))
        self.stub.online = False
        self.assertFalse(self.stub._music_online_for(MIX))
        self.assertTrue(self.stub._music_online_for(ALBUMS))
        self.assertTrue(self.stub._music_online_for(rt.SAVED))


if __name__ == '__main__':
    unittest.main()
