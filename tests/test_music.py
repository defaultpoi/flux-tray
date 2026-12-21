import os
import shutil
import tempfile
import unittest
from unittest import mock

from facade import rt
from helpers import TmpConfigCase
from test_ytdlp import FakeCase, video


MIX = 'https://www.youtube.com/playlist?list=PLmix'


def track(ident, title=None, artist='', site='youtube', duration=None, url=None):
    return {'id': ident, 'site': site, 'title': title or f'Song {ident}', 'artist': artist, 'duration': duration,
            'url': url or f'https://media.example/{ident}'}


class TestTheConfig(TmpConfigCase):
    def test_a_playlist_is_an_address_a_name_and_options_in_any_column_from_the_third(self):
        self.conf('[music]\n' + MIX + '|My Mix|shuffle|loop\nhttps://a.example/set||shuffle loop\nhttps://b.example/x|B|loop\n'
                  'https://c.example/y\nhttps://d.example/z|D|Shuffle, LOOP\n')
        self.assertEqual(rt.load_music_sources(), [
            (MIX, 'My Mix', True, True), ('https://a.example/set', None, True, True), ('https://b.example/x', 'B', False, True),
            ('https://c.example/y', None, False, False), ('https://d.example/z', 'D', True, True)])

    def test_a_folder_a_file_and_the_prefixes_are_playlists_too(self):
        self.conf('[music]\n~/Music/albums|Albums\n/srv/radio.m3u\nfile:///srv/more\nyt-dlp:https://x.example/a\nstream:http://r.example:8000/live\n')
        self.assertEqual([s[0] for s in rt.load_music_sources()], [
            '~/Music/albums', '/srv/radio.m3u', 'file:///srv/more', 'yt-dlp:https://x.example/a', 'stream:http://r.example:8000/live'])

    def test_a_setting_a_word_and_a_relative_name_are_not_playlists(self):
        self.conf('[music]\npath=~/Music/\nnot a playlist\nrelative/folder\nftp://x.example/a\n' + MIX + '\n')
        self.assertEqual([s[0] for s in rt.load_music_sources()], [MIX])

    def test_the_first_line_of_a_playlist_wins(self):
        self.conf('[music]\n' + MIX + '|First\n' + MIX + '|Second|shuffle\n')
        self.assertEqual(rt.load_music_sources(), [(MIX, 'First', False, False)])

    def test_nothing_is_a_playlist_before_there_is_a_music_section(self):
        self.conf('[podcasts]\nhttps://example.com/pod.xml\n')
        self.assertEqual(rt.load_music_sources(), [])

    def test_the_folder_of_the_saved_songs_is_music_with_the_home_expanded_unless_path_says_otherwise(self):
        self.assertEqual(rt.load_music_settings(), {'path': os.path.expanduser('~/Music/')})
        self.conf('[music]\npath=~/Songs/flux  # where they go\n')
        self.assertEqual(rt.load_music_settings(), {'path': os.path.expanduser('~/Songs/flux')})
        self.conf('[music]\npath=\n')
        self.assertEqual(rt.load_music_settings(), {'path': os.path.expanduser('~/Music/')})


class TestSources(unittest.TestCase):
    def test_what_a_source_is(self):
        for source, kind in ((MIX, 'ytdlp'), ('https://soundcloud.com/a/sets/b', 'ytdlp'), ('yt-dlp:https://x.example/a', 'ytdlp'),
                             ('https://r.example/live.m3u', 'stream'), ('https://r.example/live.PLS?x=1', 'stream'),
                             ('https://r.example/track.mp3', 'stream'), ('stream:http://r.example:8000/live', 'stream'),
                             ('~/Music', 'local'), ('/srv/list.m3u', 'local'), ('file:///srv/a', 'local'),
                             ('ftp://x.example/a', None), ('relative', None)):
            with self.subTest(source=source):
                self.assertEqual(rt.music_source_kind(source), kind)

    def test_what_the_reader_and_the_player_are_given(self):
        self.assertEqual(rt.music_source_target('yt-dlp:https://x.example/a'), 'https://x.example/a')
        self.assertEqual(rt.music_source_target('stream:http://r.example:8000/live'), 'http://r.example:8000/live')
        self.assertEqual(rt.music_source_target(MIX), MIX)
        self.assertEqual(rt.music_source_target('~/Music'), os.path.expanduser('~/Music'))
        self.assertEqual(rt.music_source_target('file:///srv/my%20songs'), '/srv/my songs')

    def test_only_what_is_on_this_computer_does_without_a_connection(self):
        self.assertFalse(rt.needs_network('~/Music'))
        self.assertFalse(rt.needs_network('/srv/list.m3u'))
        self.assertTrue(rt.needs_network(MIX))
        self.assertTrue(rt.needs_network('stream:http://r.example/live'))


class TestWhatATrackSays(unittest.TestCase):
    def test_a_length(self):
        self.assertEqual([rt.track_length_text(s) for s in (215, 59.6, 3725, None, 0, -3, 'x')], ['3:35', '1:00', '1:02:05', '', '', '', ''])

    def test_the_artist_comes_from_the_name_when_there_is_none_or_is_cut_from_it_when_the_name_begins_with_it(self):
        self.assertEqual(rt.split_artist_title('Some Band - Second Song'), ('Some Band', 'Second Song'))
        self.assertEqual(rt.split_artist_title('Some Band - Second Song', 'Some Band'), ('Some Band', 'Second Song'))
        self.assertEqual(rt.split_artist_title('Second Song', 'Some Band'), ('Some Band', 'Second Song'))
        self.assertEqual(rt.split_artist_title('Just a title'), ('', 'Just a title'))
        self.assertEqual(rt.split_artist_title(' - odd'), ('', '- odd'))
        self.assertEqual(rt.split_artist_title('Some Band - ', 'Some Band'), ('Some Band', 'Some Band -'))

    def test_the_label_of_a_track(self):
        self.assertEqual(rt.track_label(track('a', 'First', 'Some Band')), 'Some Band - First')
        self.assertEqual(rt.track_label(track('a', 'First')), 'First')


class TestReadingWhatIsOnThisComputer(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def touch(self, *parts):
        path = os.path.join(self.dir, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, 'wb').write(b'x')
        return path

    def test_a_folder_gives_its_songs_by_path_with_the_folders_in_it_and_without_what_is_not_music_or_hidden(self):
        b = self.touch('Album', '02 Beta.mp3')
        a = self.touch('Album', 'Some Band - 01 Alpha.flac')
        self.touch('Album', 'cover.jpg')
        self.touch('.hidden', 'x.mp3')
        self.touch('Album', '.secret.mp3')
        c = self.touch('Zed', 'z.opus')
        title, tracks = rt.read_local(self.dir)
        self.assertEqual(title, os.path.basename(self.dir))
        self.assertEqual([t['id'] for t in tracks], [b, a, c])
        self.assertEqual([(t['site'], t['url']) for t in tracks], [('local', b), ('local', a), ('local', c)])
        self.assertEqual((tracks[1]['artist'], tracks[1]['title']), ('Some Band', '01 Alpha'))

    def test_an_m3u_gives_the_titles_and_lengths_of_extinf_and_resolves_relative_paths_from_its_folder(self):
        song = self.touch('songs', 'one.mp3')
        playlist = os.path.join(self.dir, 'list.m3u')
        open(playlist, 'w').write('#EXTM3U\n#EXTINF:215,Some Band - One\nsongs/one.mp3\n# a comment\n\n#EXTINF:-1,\nhttp://r.example/live\n'
                                  '/abs/two.mp3\n#EXTINF:abc,Three\nfile:///abs/th%20ree.mp3\n')
        title, tracks = rt.read_local(playlist)
        self.assertEqual(title, 'list')
        self.assertEqual([t['url'] for t in tracks], [song, 'http://r.example/live', '/abs/two.mp3', '/abs/th ree.mp3'])
        self.assertEqual((tracks[0]['artist'], tracks[0]['title'], tracks[0]['duration']), ('Some Band', 'One', 215.0))
        self.assertIsNone(tracks[1]['duration'])
        self.assertEqual(tracks[3]['title'], 'Three')

    def test_a_pls_gives_its_files_in_the_order_of_their_numbers(self):
        playlist = os.path.join(self.dir, 'radio.pls')
        open(playlist, 'w').write('[playlist]\nNumberOfEntries=2\nFile2=http://r.example/two\nTitle2=Two\nLength2=-1\n'
                                  'File1=http://r.example/one\nTitle1=Some Band - One\nLength1=90\nFile3=\nVersion=2\n')
        _title, tracks = rt.read_local(playlist)
        self.assertEqual([t['url'] for t in tracks], ['http://r.example/one', 'http://r.example/two'])
        self.assertEqual((tracks[0]['artist'], tracks[0]['title'], tracks[0]['duration']), ('Some Band', 'One', 90.0))
        self.assertIsNone(tracks[1]['duration'])

    def test_one_song_is_a_playlist_of_one(self):
        path = self.touch('Lone Song.mp3')
        self.assertEqual([t['url'] for t in rt.read_local(path)[1]], [path])

    def test_what_is_not_there_or_not_music_is_an_error(self):
        for path in (os.path.join(self.dir, 'missing'), self.touch('notes.txt')):
            with self.subTest(path=path), self.assertRaises(ValueError):
                rt.read_local(path)

    def test_a_radio_is_one_track_that_is_its_address_and_a_source_nobody_knows_is_an_error(self):
        read = rt.read_playlist('stream:http://r.example:8000/live')
        self.assertEqual(read['tracks'], [{'id': 'http://r.example:8000/live', 'site': 'stream', 'title': 'http://r.example:8000/live',
                                           'artist': '', 'duration': None, 'url': 'http://r.example:8000/live'}])
        with self.assertRaises(ValueError):
            rt.read_playlist('relative/path')

    def test_a_folder_is_read_through_the_same_door_with_tracks_made_safe(self):
        self.touch('a.mp3')
        read = rt.read_playlist(self.dir)
        self.assertEqual([t['title'] for t in read['tracks']], ['a'])

    def test_what_yt_dlp_lists_is_read_with_the_arguments_of_the_config(self):
        with mock.patch.object(rt, 'list_ytdlp_tracks', return_value=('Mix', [track('a')])) as listing:
            read = rt.read_playlist(MIX, ['-S', 'x'])
        listing.assert_called_once_with(MIX, ['-S', 'x'])
        self.assertEqual((read['title'], [t['id'] for t in read['tracks']]), ('Mix', ['a']))


class MusicCase(unittest.TestCase):
    def setUp(self):
        self.db = rt.Db(':memory:', rt.MIGRATIONS + rt.PODCAST_MIGRATIONS + rt.MUSIC_MIGRATIONS)
        self.addCleanup(self.db.close)
        self.store = rt.MusicStore(self.db)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)


class TestTheStore(MusicCase):
    def test_a_playlist_is_kept_with_its_tracks_in_their_order(self):
        self.assertIsNone(self.store.info(MIX))
        self.store.merge(MIX, 'Mix', [track('b'), track('a', 'A', 'Band', duration=60)], 1000.0)
        self.assertEqual(self.store.info(MIX), {'title': 'Mix', 'read': 1000.0})
        self.assertEqual([t['id'] for t in self.store.tracks(MIX)], ['b', 'a'])
        self.assertEqual(self.store.track(MIX, 'a'), {'id': 'a', 'site': 'youtube', 'title': 'A', 'artist': 'Band', 'duration': 60.0,
                                                      'url': 'https://media.example/a'})
        self.assertEqual(self.store.track_count(MIX), 2)
        self.assertIsNone(self.store.track(MIX, 'zzz'))

    def test_reading_it_again_replaces_what_was_there(self):
        self.store.merge(MIX, 'Mix', [track('a'), track('b')], 1.0)
        self.store.merge(MIX, 'Mix 2', [track('c'), track('a')], 2.0)
        self.assertEqual(self.store.info(MIX), {'title': 'Mix 2', 'read': 2.0})
        self.assertEqual([t['id'] for t in self.store.tracks(MIX)], ['c', 'a'])

    def test_a_track_without_an_id_or_an_address_or_one_that_comes_twice_is_not_kept(self):
        self.store.merge(MIX, 'Mix', [track('a'), track('a', 'again'), {'id': '', 'title': 'x', 'url': 'u'}, {'id': 'n', 'title': 'x'},
                                      {'id': 'd', 'title': 'x', 'url': 'u', 'duration': -4}, 'nonsense'], 1.0)
        self.assertEqual([(t['id'], t['title'], t['duration']) for t in self.store.tracks(MIX)], [('a', 'Song a', None), ('d', 'x', None)])

    def test_a_playlist_that_is_not_in_the_config_any_more_is_forgotten_with_its_tracks(self):
        self.store.merge(MIX, 'Mix', [track('a')], 1.0)
        self.store.merge('~/Music', 'Music', [track('x', site='local')], 1.0)
        self.store.keep_only(['~/Music'])
        self.assertIsNone(self.store.info(MIX))
        self.assertEqual(self.store.tracks(MIX), [])
        self.assertEqual(self.db.value('SELECT COUNT(*) FROM music_tracks'), 1)

    def test_a_song_is_saved_once_a_song_being_its_site_and_its_id(self):
        a = track('a', 'A', 'Band')
        self.assertTrue(self.store.save(a, 'Mix', 5.0))
        self.assertFalse(self.store.save(a, 'Other Mix', 6.0))
        self.assertTrue(self.store.save(track('a', site='soundcloud'), 'Mix', 7.0))
        self.assertEqual(self.store.saved_keys(), {('youtube', 'a'), ('soundcloud', 'a')})
        self.assertEqual(self.store.saved_song('youtube', 'a')['playlist'], 'Mix')

    def test_a_saved_song_without_its_file_is_waiting_and_is_not_in_saved(self):
        self.store.save(track('a'), 'Mix', 5.0)
        self.store.save(track('b'), 'Mix', 6.0)
        self.assertEqual([s['id'] for s in self.store.waiting()], ['a', 'b'])
        self.assertEqual(self.store.saved(), [])
        self.assertEqual(self.store.track_count(rt.SAVED), 0)
        self.store.set_saved_file('youtube', 'b', '/music/b.opus')
        self.assertEqual([s['id'] for s in self.store.waiting()], ['a'])
        self.assertEqual(self.store.saved_paths(), {('youtube', 'b'): '/music/b.opus'})
        self.assertEqual(self.store.track_count(rt.SAVED), 1)

    def test_the_playlist_saved_is_the_saved_songs_with_files_in_the_order_they_were_saved_and_plays_the_file(self):
        for ident, when in (('c', 3.0), ('a', 1.0), ('b', 2.0)):
            self.store.save(track(ident, ident.upper(), 'Band'), 'Mix', when)
            self.store.set_saved_file('youtube', ident, f'/music/{ident}.opus')
        self.store.save(track('w'), 'Mix', 0.5)  # still waiting
        songs = self.store.tracks(rt.SAVED)
        self.assertEqual([s['id'] for s in songs], ['a', 'b', 'c'])
        self.assertEqual(songs[0]['url'], '/music/a.opus')
        self.assertEqual(self.store.track(rt.SAVED, 'b')['title'], 'B')

    def test_taking_a_song_off_the_list_gives_the_path_of_its_file_and_nothing_for_one_without(self):
        self.store.save(track('a'), 'Mix', 1.0)
        self.store.save(track('b'), 'Mix', 2.0)
        self.store.set_saved_file('youtube', 'a', '/music/a.opus')
        self.assertEqual(self.store.unsave('youtube', 'a'), '/music/a.opus')
        self.assertIsNone(self.store.unsave('youtube', 'b'))
        self.assertIsNone(self.store.unsave('youtube', 'nope'))
        self.assertEqual(self.store.saved_keys(), set())

    def test_the_saved_songs_stay_when_their_playlist_is_forgotten(self):
        self.store.merge(MIX, 'Mix', [track('a')], 1.0)
        self.store.save(track('a'), 'Mix', 1.0)
        self.store.keep_only([])
        self.assertEqual(self.store.saved_keys(), {('youtube', 'a')})


class TestFilesOnDisk(MusicCase):
    def test_a_saved_song_goes_in_a_folder_of_its_playlist_named_artist_and_title(self):
        base = rt.saved_basepath(self.dir, 'My: Mix?', track('a', 'Song/One', 'Some Band'))
        self.assertEqual(base, os.path.join(self.dir, 'My Mix', 'Some Band - Song One'))

    def test_a_name_that_another_saved_song_has_gets_a_number(self):
        taken = [os.path.join(self.dir, 'Mix', 'Band - Song.opus'), os.path.join(self.dir, 'Mix', 'Band - Song (2).m4a')]
        self.assertEqual(rt.saved_basepath(self.dir, 'Mix', track('a', 'Song', 'Band'), taken), os.path.join(self.dir, 'Mix', 'Band - Song (3)'))

    def test_the_first_name_that_is_taken_gets_the_number_two(self):
        taken = [os.path.join(self.dir, 'Mix', 'Band - Song.opus')]
        self.assertEqual(rt.saved_basepath(self.dir, 'Mix', track('a', 'Song', 'Band'), taken), os.path.join(self.dir, 'Mix', 'Band - Song (2)'))

    def test_the_home_is_expanded_and_a_song_without_a_playlist_goes_in_saved(self):
        self.assertEqual(rt.saved_basepath('~/Music/', '', track('a', 'S')), os.path.join(os.path.expanduser('~/Music'), 'Saved', 'S'))

    def make(self, *parts):
        path = os.path.join(self.dir, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, 'wb').write(b'x')
        return path

    def test_saved_m3u_lists_the_songs_that_have_files_with_paths_from_its_folder_and_is_made_again_every_time(self):
        inside = self.make('Mix', 'Band - One.opus')
        outside = os.path.join(tempfile.mkdtemp(), 'Two.mp3')
        self.addCleanup(shutil.rmtree, os.path.dirname(outside), ignore_errors=True)
        open(outside, 'wb').write(b'x')
        songs = [{'title': 'One', 'artist': 'Band', 'duration': 215.0, 'path': inside}, {'title': 'Two', 'artist': '', 'duration': None, 'path': outside},
                 {'title': 'Gone', 'artist': '', 'duration': None, 'path': os.path.join(self.dir, 'gone.opus')},
                 {'title': 'No file', 'artist': '', 'duration': None, 'path': None}]
        target = rt.write_saved_m3u(self.dir, songs)
        self.assertEqual(target, os.path.join(self.dir, 'Saved.m3u'))
        self.assertEqual(open(target).read().splitlines(), ['#EXTM3U', '#EXTINF:215,Band - One', 'Mix/Band - One.opus', '#EXTINF:-1,Two', outside])
        rt.write_saved_m3u(self.dir, [])
        self.assertEqual(open(target).read().splitlines(), ['#EXTM3U'])
        self.assertEqual(rt.read_m3u(open(target).read(), self.dir), [])

    def test_the_m3u_is_read_back_by_the_reader_of_this_app(self):
        inside = self.make('Mix', 'Band - One.opus')
        target = rt.write_saved_m3u(self.dir, [{'title': 'One', 'artist': 'Band', 'duration': 215.0, 'path': inside}])
        _title, tracks = rt.read_local(target)
        self.assertEqual([(t['url'], t['artist'], t['title'], t['duration']) for t in tracks], [(inside, 'Band', 'One', 215.0)])

    def test_a_finished_file_that_is_already_there_is_found_and_a_partial_or_a_neighbour_is_not(self):
        base = os.path.join(self.dir, 'Mix', 'Band - Song')
        self.make('Mix', 'Band - Song.opus.part')
        self.make('Mix', 'Band - Song (2).opus')
        self.make('Mix', 'Band - Song.jpg')
        self.assertIsNone(rt.downloaded_song(base))
        found = self.make('Mix', 'Band - Song.opus')
        self.assertEqual(rt.downloaded_song(base), found)
        self.assertIsNone(rt.downloaded_song(os.path.join(self.dir, 'nowhere', 'x')))

    def test_a_song_that_is_saved_plays_its_file_and_one_whose_file_is_gone_plays_from_its_address(self):
        file = self.make('Mix', 'a.opus')
        a = track('a')
        self.assertEqual(rt.playable(a, {('youtube', 'a'): file}), file)
        self.assertEqual(rt.playable(a, {('youtube', 'a'): os.path.join(self.dir, 'gone.opus')}), a['url'])
        self.assertEqual(rt.playable(a, {}), a['url'])
        self.assertEqual(rt.playable(track('b'), {('youtube', 'a'): file}), 'https://media.example/b')


class TestRenamingSavedSongs(MusicCase):
    SOURCES = [(MIX, 'New Name', False, False)]

    def saved(self, ident, title, folder='Old Title', ext='.webm', file=True, playlist='Old Title'):
        """A song of the playlist MIX, saved under `playlist`, with its file (named as a song was named before) in `folder`."""
        song = track(ident, title, duration=200)
        self.store.save(song, playlist, 1000 + len(self.store.saved_keys()))
        path = os.path.join(self.dir, folder, f'{title}{ext}')
        if file:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, 'wb').write(b'x')
            self.store.set_saved_file('youtube', ident, path)
        return path

    def read(self, *titles):
        self.store.merge(MIX, 'Old Title', [track(chr(97 + n), title) for n, title in enumerate(titles)], 1000)

    def test_it_shows_the_plan_and_touches_nothing_without_apply(self):
        self.read('Band - Song (Official Music Video)')
        old = self.saved('a', 'Band - Song (Official Music Video)')
        moves = rt.rename_saved_songs(self.store, self.dir, self.SOURCES)
        self.assertEqual(moves, [(old, os.path.join(self.dir, 'New Name', 'Band - Song.webm'))])
        self.assertTrue(os.path.isfile(old))
        self.assertEqual(self.store.saved_paths(), {('youtube', 'a'): old})
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'Saved.m3u')))
        self.assertEqual(self.store.saved_song('youtube', 'a')['playlist'], 'Old Title')

    def test_apply_moves_the_file_tells_the_store_removes_the_emptied_folder_and_writes_saved_m3u_again(self):
        self.read('Band - Song (Official Music Video)', 'Other - Tune')
        old_a = self.saved('a', 'Band - Song (Official Music Video)')
        old_b = self.saved('b', 'Other - Tune')
        moves = rt.rename_saved_songs(self.store, self.dir, self.SOURCES, apply=True)
        new_a, new_b = (os.path.join(self.dir, 'New Name', name) for name in ('Band - Song.webm', 'Other - Tune.webm'))
        self.assertEqual(moves, [(old_a, new_a), (old_b, new_b)])
        self.assertTrue(os.path.isfile(new_a) and os.path.isfile(new_b))
        self.assertFalse(os.path.exists(old_a) or os.path.exists(os.path.dirname(old_a)))
        self.assertEqual(self.store.saved_paths(), {('youtube', 'a'): new_a, ('youtube', 'b'): new_b})
        self.assertEqual({s['playlist'] for s in self.store.saved()}, {'New Name'})
        self.assertEqual(open(os.path.join(self.dir, 'Saved.m3u'), encoding='utf-8').read().splitlines(),
                         ['#EXTM3U', '#EXTINF:200,Band - Song', 'New Name/Band - Song.webm', '#EXTINF:200,Other - Tune', 'New Name/Other - Tune.webm'])
        self.assertEqual(rt.rename_saved_songs(self.store, self.dir, self.SOURCES, apply=True), [])  # nothing is left to do

    def test_a_folder_that_has_other_files_is_not_removed(self):
        self.read('Band - Song (Official Video)')
        old = self.saved('a', 'Band - Song (Official Video)')
        open(os.path.join(os.path.dirname(old), 'cover.jpg'), 'wb').close()
        rt.rename_saved_songs(self.store, self.dir, self.SOURCES, apply=True)
        self.assertTrue(os.path.isfile(os.path.join(self.dir, 'Old Title', 'cover.jpg')))

    def test_a_song_of_a_playlist_that_is_not_in_music_any_more_keeps_the_folder_its_file_is_in_and_gets_the_clean_name(self):
        # the folder of the file, not the playlist the song was saved under: a run before this one may have moved it
        old = self.saved('a', 'Band - Song (Official Video)', folder='Moved Folder', playlist='Gone Playlist')
        moves = rt.rename_saved_songs(self.store, self.dir, self.SOURCES, apply=True)
        self.assertEqual(moves, [(old, os.path.join(self.dir, 'Moved Folder', 'Band - Song.webm'))])
        self.assertEqual(self.store.saved_song('youtube', 'a')['playlist'], 'Gone Playlist')

    def test_a_name_that_another_saved_song_or_a_file_has_gets_a_number(self):
        self.read('Band - Song (Official Video)', 'Band - Song (Official Music Video)', 'Band - Other')
        self.saved('a', 'Band - Song (Official Video)')
        self.saved('b', 'Band - Song (Official Music Video)')
        self.saved('c', 'Band - Other')
        os.makedirs(os.path.join(self.dir, 'New Name'))
        open(os.path.join(self.dir, 'New Name', 'Band - Other.webm'), 'wb').close()  # a file of the owner's, not a saved song
        names = [os.path.basename(new) for _old, new in rt.rename_saved_songs(self.store, self.dir, self.SOURCES, apply=True)]
        self.assertEqual(names, ['Band - Song.webm', 'Band - Song (2).webm', 'Band - Other (2).webm'])

    def test_a_file_that_is_not_there_and_one_that_is_named_right_are_left_out(self):
        self.read('Band - Song', 'Gone - File')
        right = self.saved('a', 'Band - Song', folder='New Name', playlist='New Name')
        self.saved('b', 'Gone - File', file=False)
        self.store.set_saved_file('youtube', 'b', os.path.join(self.dir, 'Old Title', 'missing.webm'))
        self.assertEqual(rt.rename_saved_songs(self.store, self.dir, self.SOURCES, apply=True), [])
        self.assertTrue(os.path.isfile(right))

    def test_a_song_still_waiting_for_its_file_is_filed_under_the_new_folder_for_when_it_is_downloaded(self):
        self.read('Band - Song')
        self.saved('a', 'Band - Song', file=False)
        self.assertEqual(rt.rename_saved_songs(self.store, self.dir, self.SOURCES, apply=True), [])
        self.assertEqual(self.store.saved_song('youtube', 'a')['playlist'], 'New Name')

    def test_the_folder_is_the_name_given_after_the_address_else_the_title_of_the_playlist(self):
        self.read('Band - Song')
        self.saved('a', 'Band - Song')
        self.assertEqual(rt.saved_song_folders(self.store, self.SOURCES), {('youtube', 'a'): 'New Name'})
        self.assertEqual(rt.saved_song_folders(self.store, [(MIX, None, False, False)]), {('youtube', 'a'): 'Old Title'})
        self.assertEqual(rt.saved_song_folders(self.store, []), {})  # no playlist has it

    def test_a_song_that_is_in_two_playlists_goes_to_the_one_it_was_saved_under_else_to_the_first(self):
        other = 'https://www.youtube.com/playlist?list=PLother'
        self.read('Band - Song')
        self.store.merge(other, 'Other Title', [track('a', 'Band - Song')], 1000)
        self.saved('a', 'Band - Song', playlist='Other Title')
        sources = [(MIX, 'First', False, False), (other, 'Second', False, False)]
        self.assertEqual(rt.saved_song_folders(self.store, sources), {('youtube', 'a'): 'Second'})
        self.store.set_saved_playlist('youtube', 'a', 'Never Heard Of')
        self.assertEqual(rt.saved_song_folders(self.store, sources), {('youtube', 'a'): 'First'})


class TestTheNameOfASong(unittest.TestCase):
    def label(self, title, artist='', site='youtube'):
        return rt.track_label({'title': title, 'artist': artist, 'site': site})

    def test_the_titles_of_the_owners_saved_songs_lose_what_the_video_adds(self):
        for title, name in (
                ('Radiohead - Creep', 'Radiohead - Creep'),
                ("4 Non Blondes - What's Up (Official Music Video)", "4 Non Blondes - What's Up"),
                ('Nirvana - Smells Like Teen Spirit (Official Music Video)', 'Nirvana - Smells Like Teen Spirit'),
                ("Coolio - Gangsta's Paradise (feat. L.V.) [Official 4K Music Video]", "Coolio - Gangsta's Paradise (feat. L.V.)"),
                ('Fugees - Killing Me Softly With His Song (Official Video)', 'Fugees - Killing Me Softly With His Song'),
                ('Metallica - Nothing Else Matters (Official Music Video)', 'Metallica - Nothing Else Matters'),
                ("No Doubt - Don't Speak (Official 4K Music Video)", "No Doubt - Don't Speak")):
            with self.subTest(title):
                self.assertEqual(self.label(title), name)  # the title alone, as a list gives it
                self.assertEqual(self.label(title, title.split(' - ')[0]), name)  # with the channel, which is the singer's

    def test_a_group_that_says_which_recording_it_is_stays(self):
        for title in ('Band - Song (feat. Guest)', 'Band - Song (Live)', 'Band - Song (Remastered 2011)', 'Band - Song [Acoustic]',
                      'Band - Song (Live Music Video)'):
            with self.subTest(title):
                self.assertEqual(self.label(title), title)

    def test_the_groups_at_the_end_go_one_by_one_and_only_at_the_end(self):
        self.assertEqual(self.label('Band - Song (Official Video) [HD]'), 'Band - Song')
        self.assertEqual(self.label('Band - Song (Live) [Official Video] (HD)'), 'Band - Song (Live)')
        self.assertEqual(self.label('Band - Song [Official Lyric Video]'), 'Band - Song')
        self.assertEqual(self.label('Band - Song (Official Video) Remix'), 'Band - Song (Official Video) Remix')

    def test_a_title_of_nothing_but_noise_stays_as_it_is(self):
        self.assertEqual(self.label('(Official Video)'), '(Official Video)')
        self.assertEqual(self.label('Song ()'), 'Song ()')

    def test_a_channel_that_is_not_the_singer_is_not_put_in_front_of_a_title_that_names_the_singer(self):
        # yt-dlp has no artist for a video of a list: the app takes the channel, and a label, a VEVO channel or a
        # fan's channel is in front of `Artist - Title` (the owner's `Warner Records Vault - Metallica - Nothing Else Matters`)
        self.assertEqual(self.label('Metallica - Nothing Else Matters (Official Music Video)', 'Warner Records Vault'),
                         'Metallica - Nothing Else Matters')
        self.assertEqual(self.label('Nirvana - Smells Like Teen Spirit (Official Music Video)', 'NirvanaVEVO'),
                         'Nirvana - Smells Like Teen Spirit')
        self.assertEqual(self.label('Guns N\' Roses - Welcome To The Jungle', 'Guns N\u2019 Roses'), 'Guns N\' Roses - Welcome To The Jungle')

    def test_the_artist_stays_in_front_of_a_title_that_has_no_singer_in_it(self):
        self.assertEqual(self.label('Creep', 'Radiohead'), 'Radiohead - Creep')
        self.assertEqual(self.label('Creep (Official Video)', 'Radiohead'), 'Radiohead - Creep')
        self.assertEqual(self.label('Radiohead - Creep', 'Radiohead'), 'Radiohead - Creep')  # not said twice

    def test_the_artist_stays_when_the_dash_of_the_title_is_the_titles_own(self):
        self.assertEqual(self.label('Wish You Were Here - 2011 Remastered Version', 'Pink Floyd'), 'Pink Floyd - Wish You Were Here - 2011 Remastered Version')
        self.assertEqual(self.label('Song - Live at Wembley', 'Band'), 'Band - Song - Live at Wembley')
        self.assertEqual(self.label('Song - Radio Edit', 'Band'), 'Band - Song - Radio Edit')

    def test_a_file_on_this_computer_keeps_the_artist_it_was_read_with(self):
        # read_local split `Artist - Title - Something` at the first dash: the title that is kept has the dash in it
        self.assertEqual(self.label('Title - Something Else', 'Artist', site='local'), 'Artist - Title - Something Else')

    def test_a_title_of_three_parts_is_left_alone(self):
        self.assertEqual(self.label('A - B - C'), 'A - B - C')
        self.assertEqual(self.label('Band - Song - Live at X'), 'Band - Song - Live at X')
        self.assertEqual(self.label('A - B - C - D'), 'A - B - C - D')

    def test_only_a_plain_dash_divides_a_title(self):
        self.assertEqual(self.label('Artist \u2013 Title (Official Video)'), 'Artist \u2013 Title')
        self.assertEqual(self.label('Artist | Title | More'), 'Artist | Title | More')

    def test_the_clean_name_is_the_file_name_and_the_line_of_saved_m3u_while_a_file_that_is_there_keeps_its_name(self):
        song = {**track('a', 'Band - Song (Official Music Video)', duration=215), 'artist': 'Warner Records Vault'}
        self.assertEqual(rt.saved_basepath('/music', 'My Mix', song), os.path.join('/music', 'My Mix', 'Band - Song'))
        with tempfile.TemporaryDirectory() as root:
            old = os.path.join(root, 'My Mix', 'Warner Records Vault - Band - Song (Official Music Video).webm')
            os.makedirs(os.path.dirname(old))
            open(old, 'wb').close()
            rt.write_saved_m3u(root, [{**song, 'path': old}])
            lines = open(os.path.join(root, 'Saved.m3u'), encoding='utf-8').read().splitlines()
        self.assertEqual(lines, ['#EXTM3U', '#EXTINF:215,Band - Song', 'My Mix/Warner Records Vault - Band - Song (Official Music Video).webm'])


class TestTheTrayTooltip(unittest.TestCase):
    def now(self, **values):
        status = {'title': 'Song b', 'path': 'https://media.example/b', 'position': 3.0, 'duration': 200.0, 'index': 1, 'count': 3,
                  'idle': False, 'paused': False}
        status.update(values)
        return status

    def test_it_names_the_song_says_where_it_is_and_what_a_right_click_does(self):
        self.assertEqual(rt.playing_tip(track('b', 'Song b', 'Band', duration=215), 'My Mix', self.now()),
                         '\u266a Band - Song b\nMy Mix \u00b7 2 of 3 \u00b7 3:35\n\u2661 right-click to save')

    def test_a_paused_song_says_so_and_a_playlist_of_one_has_no_place_in_it(self):
        tip = rt.playing_tip(track('b'), 'My Mix', self.now(paused=True, index=0, count=1))
        self.assertEqual(tip.splitlines()[1], 'My Mix \u00b7 3:20 \u00b7 paused')

    def test_a_song_the_playlist_does_not_have_is_named_by_the_player_and_has_no_heart_line(self):
        self.assertEqual(rt.playing_tip(None, 'Radio One', self.now(title='Band - Live', index=0, count=1, duration=None)),
                         '\u266a Band - Live\nRadio One')
        self.assertEqual(rt.playing_tip(None, 'Radio One', self.now(title='Radio One', index=0, count=1, duration=None)), '\u266a Radio One')
        self.assertEqual(rt.playing_tip(None, 'Mix', self.now(title=None)), '')

    def test_a_song_that_cannot_be_saved_has_no_heart_line(self):
        self.assertEqual(len(rt.playing_tip(track('b', site='local'), 'Albums', self.now(), can_save=False).splitlines()), 2)

    def test_the_heart_line_follows_the_saving(self):
        self.assertEqual(rt.tray_heart_line(None), '\u2661 right-click to save')
        self.assertEqual(rt.tray_heart_line('ready'), '\u2665 saved')
        self.assertEqual(rt.tray_heart_line('waiting'), '\u2665\u2026 waiting to be saved')
        self.assertEqual(rt.tray_heart_line('waiting', {'state': 'queued'}), '\u2665\u2026 waiting to be saved')
        self.assertEqual(rt.tray_heart_line('waiting', {'state': 'downloading', 'percent': 41}), '\u2665\u2026 saving 41%')
        self.assertIn('right-click to try again', rt.tray_heart_line('waiting', {'state': 'failed', 'error': 'HTTP 403'}))

    def test_the_song_that_plays_is_found_by_its_address_or_by_its_file(self):
        tracks = [track('a'), track('b')]
        self.assertEqual(rt.find_playing_track(tracks, {}, 'https://media.example/b')['id'], 'b')
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'Song a.opus')
            open(path, 'wb').close()
            self.assertEqual(rt.find_playing_track(tracks, {('youtube', 'a'): path}, path)['id'], 'a')
            self.assertIsNone(rt.find_playing_track(tracks, {('youtube', 'a'): path + '.gone'}, path))
        self.assertIsNone(rt.find_playing_track(tracks, {}, None))
        self.assertIsNone(rt.find_playing_track(tracks, {}, 'https://elsewhere.example/x'))

    def test_a_file_on_this_computer_and_a_radio_have_no_heart(self):
        self.assertTrue(rt.track_can_be_saved(track('a')))
        self.assertFalse(rt.track_can_be_saved(track('a', site='local')))
        self.assertFalse(rt.track_can_be_saved(track('a', site='stream')))
        self.assertFalse(rt.track_can_be_saved(track('a', site='')))


class TestWhatARowSays(unittest.TestCase):
    def test_a_playlist_that_was_read_says_how_many_songs_it_has(self):
        self.assertEqual(rt.playlist_row_view('Mix', 'Mix (site)', 3, 'ytdlp'), ('Mix', '3 songs', '', 'idle'))
        self.assertEqual(rt.playlist_row_view('', 'Site name', 1, 'ytdlp')[:2], ('Site name', '1 song'))
        self.assertEqual(rt.playlist_row_view('Radio', '', 1, 'stream')[1], 'radio')

    def test_one_that_is_playing_says_so(self):
        self.assertEqual(rt.playlist_row_view('Mix', '', 3, 'ytdlp', playing=True)[2:], ('Playing', 'playing'))

    def test_one_that_was_never_read_is_being_read_or_cannot_be_and_says_why(self):
        self.assertEqual(rt.playlist_row_view('Mix', '', 0, 'ytdlp', read=False), ('Mix', 'reading', 'Reading the playlist', 'busy'))
        name, stats, tip, color = rt.playlist_row_view('Mix', '', 0, 'ytdlp', read=False, error='Video unavailable')
        self.assertEqual((stats, color), ('cannot be read', 'failed'))
        self.assertEqual(tip, 'Video unavailable\nClick to try again')

    def test_one_that_was_read_before_keeps_its_songs_when_the_last_reading_failed(self):
        view = rt.playlist_row_view('Mix', '', 3, 'ytdlp', error='timed out')
        self.assertEqual((view[1], view[3]), ('3 songs', 'idle'))
        self.assertIn('Last reading failed: timed out', view[2])

    def test_without_a_connection_what_needs_one_says_that_only_saved_plays(self):
        self.assertIn('Offline: only Saved can be played', rt.playlist_row_view('Mix', '', 3, 'ytdlp', online=False)[2])
        self.assertEqual(rt.playlist_row_view('Albums', '', 3, 'local', online=False)[2], '')
        self.assertEqual(rt.playlist_row_view('Saved', '', 3, rt.SAVED, saved=True, online=False)[2], '')

    def test_a_track_that_is_not_saved_offers_the_heart(self):
        self.assertEqual(rt.track_row_view(track('a', 'First', 'Band', duration=215)),
                         ('Band - First', '3:35', '\u2661', 'Click the heart to save this song', 'idle'))

    def test_a_saved_one_offers_to_remove_it_a_waiting_one_says_so_and_a_downloading_one_says_how_far(self):
        t = track('a')
        self.assertEqual(rt.track_row_view(t, saved='ready')[2], '\u2665')
        self.assertIn('Trash', rt.track_row_view(t, saved='ready')[3])
        self.assertEqual(rt.track_row_view(t, saved='waiting')[2:4], ('\u2665\u2026', 'Waiting to be saved'))
        self.assertEqual(rt.track_row_view(t, saved='waiting', status={'state': 'queued'})[2], '\u2665\u2026')
        self.assertEqual(rt.track_row_view(t, saved='waiting', status={'state': 'downloading', 'percent': 41})[2:4], ('41%', 'Saving'))

    def test_a_failed_save_says_why_and_that_the_heart_tries_again(self):
        heart, tip = rt.track_row_view(track('a'), saved='waiting', status={'state': 'failed', 'error': 'HTTP 403'})[2:4]
        self.assertEqual(heart, '\u2665!')
        self.assertIn('HTTP 403', tip)
        self.assertIn('try again', tip)

    def test_a_file_on_this_computer_and_a_radio_have_no_heart_and_the_playing_one_is_marked(self):
        self.assertEqual(rt.track_row_view(track('a'), can_save=False)[2:4], ('', ''))
        self.assertEqual(rt.track_row_view(track('a'), playing=True)[4], 'playing')


class TestListingWithYtDlp(FakeCase):
    def test_the_tracks_of_a_playlist_come_in_its_own_order_with_site_artist_and_length(self):
        self.answer(MIX, {'title': 'My Mix', 'entries': [
            video('a', 'First', duration=215, channel='Some Band - Topic', ie_key='Youtube'),
            video('b', 'Band - Second', duration=61.5, uploader='Uploader', artist='Band', artists=['Ignored']),
            video('c', 'Third', ie_key='SoundcloudTrack', url='https://soundcloud.com/x/third', duration=0)]})
        title, tracks = rt.list_ytdlp_tracks(MIX)
        self.assertEqual(title, 'My Mix')
        self.assertEqual([(t['id'], t['site'], t['artist'], t['title'], t['duration']) for t in tracks], [
            ('a', 'youtube', 'Some Band', 'First', 215.0), ('b', 'youtube', 'Band', 'Band - Second', 61.5),
            ('c', 'soundcloudtrack', '', 'Third', None)])
        self.assertEqual(tracks[2]['url'], 'https://soundcloud.com/x/third')

    def test_one_that_cannot_be_played_a_playlist_inside_and_a_repeat_are_left_out(self):
        self.answer(MIX, {'title': 'Mix', 'entries': [
            video('a'), video('a', 'again'), video('p', 'private', availability='private'), video('l', 'live', live_status='is_live'),
            {'_type': 'playlist', 'ie_key': 'YoutubeTab', 'id': 'PLx', 'url': 'https://www.youtube.com/playlist?list=PLx', 'title': 'inner'},
            video('d', '[Deleted video]'), video('z', 'Kept')]})
        self.assertEqual([t['id'] for t in rt.list_ytdlp_tracks(MIX)[1]], ['a', 'z'])

    def test_a_youtube_track_with_no_title_yet_is_left_out(self):
        hidden = video('h')
        del hidden['title']
        self.answer(MIX, {'title': 'Mix', 'entries': [video('a'), hidden, {'id': 'v', 'url': 'https://soundcloud.com/x/v'}]})
        self.assertEqual([(t['id'], t['title']) for t in rt.list_ytdlp_tracks(MIX)[1]], [('a', 'Video a'), ('v', 'v')])

    def test_one_song_is_a_playlist_of_one_and_the_site_falls_back_to_the_host(self):
        song = 'https://music.example/track/1'
        self.answer(song, {'id': 'one', 'title': 'Lone', 'webpage_url': song, 'uploader': 'Someone', 'duration': 90})
        _title, tracks = rt.list_ytdlp_tracks(song)
        self.assertEqual([(t['id'], t['site'], t['artist'], t['url']) for t in tracks], [('one', 'music.example', 'Someone', song)])

    def test_a_source_that_cannot_be_read_says_why(self):
        with self.assertRaises(ValueError) as caught:
            rt.list_ytdlp_tracks('https://nowhere.example/x')
        self.assertIn('Unsupported URL', str(caught.exception))

    def test_the_arguments_of_the_config_come_before_the_address(self):
        self.answer(MIX, {'title': 'Mix', 'entries': [video('a')]})
        rt.list_ytdlp_tracks(MIX, ['--cookies-from-browser', 'firefox'])
        command = self.calls()[0]
        self.assertLess(command.index('--cookies-from-browser'), command.index('--'))
        self.assertEqual(command[-1], MIX)


if __name__ == '__main__':
    unittest.main()
