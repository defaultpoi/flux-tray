import http.server
import hashlib
import os
import shutil
import subprocess
import tempfile
import threading
import time
import types
import unittest
import urllib.error
from unittest import mock

from facade import rt
from fakes_tmdb import result
from helpers import isolate_media_caches
import test_playback  # (its real-mpv class is borrowed below, not imported by name: the loader would run it twice)
from test_browsercatch import chromium_available, press_play
from test_playback import wait_until
from test_ui_podcasts import FileSite

TOKEN = 'tmdb-read-access-token'
ECHO_PAGE = 'https://site.example/serial/echo-2020/'
ZULU_PAGE = 'https://site.example/serial/zulu-2021/'
FILM_PAGE = 'https://site.example/film/delta-2022/'
OTHER_PAGE = 'https://two.example/delta'  # the same film on a second site


def site_episode(season, number, title=None, **more):
    """An episode as a provider lists it (what `normalize_episodes` makes of it)."""
    ident = f'https://site.example/e/s{season}-e{number}'
    return {'id': ident, 'title': title or f'Episode {number}', 'season': season, 'episode': number, 'date': '', 'ref': ident,
            'driver': 'one', 'subs': [], **more}


def film_episode(title='Delta'):
    return {'id': FILM_PAGE, 'title': title, 'date': '', 'ref': FILM_PAGE, 'driver': 'one', 'subs': []}


class FakeRegistry:
    """The plugin registry: providers by name, whatever they do being a function of the test's."""

    def __init__(self):
        self.providers, self.refreshed, self.asked = {}, 0, []

    def add(self, name, pages=None, episodes=None, resolve=None, download=None, find=None):
        """A provider that has the titles in `pages` ({title: address}) and the episodes in `episodes` ({address: (title, [..])})."""
        pages, episodes = pages if pages is not None else {}, episodes if episodes is not None else {}

        def listed(page):
            self.asked.append(('list', name, page))
            value = episodes[page]
            if isinstance(value, Exception):
                raise value
            return value

        def found(title, year=None, imdb_id=None, kind='movie', tmdb_id=None):
            self.asked.append(('find', name, title, year, imdb_id, kind, tmdb_id))
            return pages.get(title)
        module = types.SimpleNamespace(find=find or found)
        driver = types.SimpleNamespace(name=name, module=module, list_episodes=listed, resolve=resolve, download=download,
                                       order='oldest')
        self.providers[name] = driver
        return driver

    def refresh(self):
        self.refreshed += 1

    def finders(self):
        return list(self.providers.values())

    def by_name(self, name):
        return self.providers.get(name)

    def provider_of(self, episode):
        driver = self.by_name(episode.get('driver'))
        if driver is None:
            raise rt.NoProvider(f'the {episode.get("driver")} source plugin is not loaded')
        return driver

    def problems(self):
        return ''


class Stub(rt.LibraryMixin):
    """What the library mixin needs of the rest of the app; the Trash, the connectivity probe and the popover are mocks."""

    def __init__(self, db, registry):
        self.init_library(rt.LibraryStore(db))
        self.media_registry = registry
        self.popup = mock.MagicMock()
        self.popup.get_visible.return_value = False
        self.note_request_failure = mock.Mock()
        self._trash_episode_files = mock.Mock(return_value=True)
        self._show_row_menu = mock.Mock()


class FollowingCase(unittest.TestCase):
    def setUp(self):
        isolate_media_caches(self)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.db = rt.Db(':memory:', rt.MIGRATIONS + rt.LIBRARY_MIGRATIONS)
        self.addCleanup(self.db.close)
        self.settings = {'path': self.dir, 'interval': 3600, 'ahead': 0, 'behind': None, 'sleep': 0, 'ytdlp': [],
                         'screen': None, 'omdb_key': None}
        self.token, self.idle, self.logs = TOKEN, [], []
        self.read_follow = mock.Mock(return_value=None)
        for name, value in (('load_media_settings', mock.Mock(side_effect=lambda: dict(self.settings))),
                            ('tmdb_key', mock.Mock(side_effect=lambda: self.token)),
                            ('read_follow', self.read_follow), ('media_target_size', mock.Mock(return_value=None)),
                            ('_log', mock.Mock(side_effect=self.logs.append))):
            patcher = mock.patch.object(rt, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(rt.GLib, 'idle_add', side_effect=lambda f, *a: self.idle.append((f, a)))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.registry = FakeRegistry()
        self.stub = Stub(self.db, self.registry)
        self.stub._library_load_details = mock.Mock()  # its thread outlives the test and asks the real TMDb
        self.store = self.stub.library
        self.queue = self.stub.library_queue  # (a test may put a mock in its place)
        self.addCleanup(self.cancel_downloads)

    def cancel_downloads(self):
        for key in {k[0] for k in self.queue.states()} | {'tv:5', 'movie:4', 'tv:6'}:
            self.queue.cancel_group(key, wait=5)

    def track(self, kind, ident, name, start=None, date='2020-01-01', when=5.0):
        self.store.upsert_titles([rt.parse_result(result(kind, ident, name, date=date))], 1.0)
        self.store.mark(f'{kind}:{ident}', 'track', when, start)
        return f'{kind}:{ident}'

    def favourite(self, key):
        """A heart put straight into the table: nothing is planned or looked for by it."""
        self.db.run('INSERT INTO lib_favourites (key, added) VALUES (?, 1.0)', (key,))

    def info(self, **more):
        return {'imdb_id': 'tt500', 'status': 'Returning Series', 'next_air': '', 'seasons': [[1, 3], [2, 8]], **more}

    def settle(self):
        self.assertTrue(self.stub.library_queue.wait_idle(15))

    def run_idle(self):
        pending, self.idle[:] = list(self.idle), []
        for function, args in pending:
            function(*args)

    def follow(self):
        self.stub._library_follow()

    def force(self, key):
        """Makes the site due: asked a long time ago."""
        self.store.set_looked(key, 0.0)


class TestFollowing(FollowingCase):
    def setUp(self):
        super().setUp()
        self.echo = self.track('tv', 5, 'Echo')
        self.registry.add('one', {'Echo': ECHO_PAGE}, {ECHO_PAGE: ('Echo (the site)', [site_episode(1, 1), site_episode(1, 2), site_episode(1, 3)])})

    def test_a_tracked_show_is_looked_for_and_its_episodes_are_read(self):
        self.follow()
        found = self.store.follow(self.echo)
        self.assertEqual((found['provider'], found['page'], found['page_title']), ('one', ECHO_PAGE, 'Echo (the site)'))
        self.assertEqual(self.store.counts(self.echo), (3, 0, 3))  # the first reading sets what there is: nothing is new
        self.assertEqual(self.registry.refreshed, 1)  # the plugins are looked at again at every pass
        self.assertEqual(self.stub.library_errors, {})

    def test_the_provider_is_given_what_is_known_of_the_title_and_the_show_is_asked_for_as_a_series(self):
        self.read_follow.return_value = self.info()
        self.follow()
        self.assertEqual(self.registry.asked[0], ('find', 'one', 'Echo', '2020', 'tt500', 'series', 5))

    def test_a_title_no_site_has_is_no_error_and_is_asked_again_at_the_next_check_not_before(self):
        self.track('movie', 4, 'Delta')
        self.follow()
        self.assertEqual(self.stub.library_errors, {})
        self.assertIsNone(self.store.follow('movie:4')['page'])
        self.follow()
        self.assertEqual([a for a in self.registry.asked if a[:3] == ('find', 'one', 'Delta')].__len__(), 1)
        self.force('movie:4')
        self.follow()
        self.assertEqual([a for a in self.registry.asked if a[:3] == ('find', 'one', 'Delta')].__len__(), 2)

    def test_a_show_a_site_has_is_read_again_by_the_rhythm_and_not_before(self):
        self.follow()
        self.follow()
        self.assertEqual([a for a in self.registry.asked if a[0] == 'list'].__len__(), 1)
        self.store.set_looked(self.echo, time.time() - 2 * rt.DAY)
        self.follow()
        self.assertEqual([a for a in self.registry.asked if a[0] == 'list'].__len__(), 2)

    def test_the_last_episode_of_a_show_tmdb_already_calls_ended_is_read_within_a_day(self):
        self.read_follow.return_value = self.info(status='Ended', seasons=[[1, 4]])
        special = site_episode(0, 1)  # not in TMDb's count, so it does not stand in for the missing episode
        first = [site_episode(1, n) for n in (1, 2, 3)]
        self.registry.add('one', {'Echo': ECHO_PAGE}, {ECHO_PAGE: ('Echo', [special] + first)})
        self.follow()
        self.registry.add('one', {'Echo': ECHO_PAGE}, {ECHO_PAGE: ('Echo', [special] + first + [site_episode(1, 4)])})
        self.store.set_looked(self.echo, time.time() - rt.DAY - 60)
        self.follow()
        self.assertEqual(self.store.counts(self.echo), (5, 1, 5))

    def test_near_the_air_date_it_is_read_at_every_check(self):
        self.read_follow.return_value = self.info(next_air=rt.today())
        self.follow()
        self.store.set_looked(self.echo, time.time() - 2 * 3600)  # an interval ago, not a day
        self.follow()
        self.assertEqual([a for a in self.registry.asked if a[0] == 'list'].__len__(), 2)

    def test_an_episode_that_appears_later_is_new(self):
        self.follow()
        self.registry.providers['one'].list_episodes.__closure__  # (the listing is a closure over this dict)
        episodes = {ECHO_PAGE: ('Echo', [site_episode(1, n) for n in (1, 2, 3, 4)])}
        self.registry.add('one', {'Echo': ECHO_PAGE}, episodes)
        self.force(self.echo)
        self.follow()
        self.assertEqual(self.store.counts(self.echo), (4, 1, 4))

    def test_tmdb_is_asked_once_for_what_it_says_and_again_a_day_later(self):
        self.read_follow.return_value = self.info()
        self.follow()
        self.follow()
        self.assertEqual(self.read_follow.call_args_list, [mock.call(TOKEN, 'tv', 5)])
        found = self.store.follow(self.echo)
        self.assertEqual((found['status'], found['seasons'], found['asked'] > 0), ('Returning Series', [[1, 3], [2, 8]], True))
        self.assertEqual(self.store.title(self.echo)['imdb_id'], 'tt500')
        self.store.set_follow(self.echo, self.info(), time.time() - 2 * rt.DAY)
        self.follow()
        self.assertEqual(self.read_follow.call_count, 2)

    def test_without_a_key_tmdb_is_not_asked_and_the_site_still_is(self):
        self.token = None
        self.follow()
        self.read_follow.assert_not_called()
        self.assertEqual(self.store.counts(self.echo), (3, 0, 3))

    def test_a_tmdb_that_fails_is_logged_and_the_site_is_still_asked(self):
        self.read_follow.side_effect = rt.TmdbError('TMDb said no')
        self.follow()
        self.assertTrue(any('TMDb said no' in line for line in self.logs))
        self.stub.note_request_failure.assert_called_once_with()
        self.assertEqual(self.stub.library_errors, {})
        self.assertEqual(self.store.counts(self.echo), (3, 0, 3))

    def test_a_title_that_is_not_out_yet_is_not_looked_for_but_tmdb_is_asked(self):
        later = self.track('tv', 6, 'Zulu', date='2999-01-01')
        self.registry.add('one', {'Echo': ECHO_PAGE, 'Zulu': ZULU_PAGE})
        self.follow()
        self.assertFalse([a for a in self.registry.asked if a[:3] == ('find', 'one', 'Zulu')])
        self.assertIn(mock.call(TOKEN, 'tv', 6), self.read_follow.call_args_list)
        self.assertIsNone(self.store.follow(later)['page'])

    def test_where_to_start_skips_what_comes_before(self):
        self.store.mark(self.echo, 'track', 6.0, (1, 2))
        self.follow()
        self.assertEqual([e['episode'] for e in self.store.next_unwatched(self.echo, 9)], [2, 3])
        self.assertEqual(self.store.counts(self.echo)[1], 0)

    def test_a_film_a_site_has_without_an_hd_copy_stays_in_track_and_one_with_a_copy_leaves_it(self):
        film = self.track('movie', 4, 'Delta')
        self.registry.add('one', {'Echo': ECHO_PAGE, 'Delta': FILM_PAGE}, {ECHO_PAGE: ('Echo', []), FILM_PAGE: ('Delta', [])})
        self.follow()
        self.assertEqual((self.store.follow(film)['page'], self.store.watch_keys(), self.store.track_count()), (FILM_PAGE, [], 2))
        self.registry.add('one', {'Echo': ECHO_PAGE, 'Delta': FILM_PAGE},
                          {ECHO_PAGE: ('Echo', []), FILM_PAGE: ('Delta', [film_episode()])})
        self.force(film)
        self.follow()
        self.assertEqual((self.store.watch_keys(), self.store.track_count()), ([film], 1))

    def test_a_film_without_an_hd_copy_is_read_again_after_six_hours_and_one_with_a_copy_after_a_day(self):
        film = self.track('movie', 4, 'Delta')
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta', [])})
        self.follow()  # found, no copy
        reads = lambda: [a for a in self.registry.asked if a[0] == 'list']
        self.assertEqual(len(reads()), 1)
        self.store.set_looked(film, time.time() - 5 * 3600)
        self.follow()
        self.assertEqual(len(reads()), 1)  # five hours: not yet
        self.store.set_looked(film, time.time() - 7 * 3600)
        self.follow()
        self.assertEqual(len(reads()), 2)  # seven hours: asked again
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta', [film_episode()])})
        self.store.set_looked(film, time.time() - 7 * 3600)
        self.follow()
        self.assertEqual(self.store.counts(film)[2], 1)  # the copy came
        self.store.set_looked(film, time.time() - 7 * 3600)
        before = len(reads())
        self.follow()
        self.assertEqual(len(reads()), before)  # with a copy it is a day apart again, not six hours

    def test_a_site_that_cannot_be_read_says_why_keeps_what_is_known_and_the_others_go_on(self):
        film = self.track('movie', 4, 'Delta', when=6.0)
        self.registry.add('one', {'Echo': ECHO_PAGE, 'Delta': FILM_PAGE},
                          {ECHO_PAGE: OSError('connection reset'), FILM_PAGE: ('Delta', [film_episode()])})
        self.follow()
        self.assertEqual(self.stub.library_errors[self.echo], 'OSError: connection reset')
        self.stub.note_request_failure.assert_called_once_with()
        self.assertEqual(self.store.counts(film), (1, 0, 1))
        self.assertIsNone(self.store.follow(self.echo)['looked'])  # asked again at the next check, not tomorrow

    def test_a_readers_own_complaint_is_shown_as_it_is_and_checks_the_network_like_any_failed_read(self):
        self.registry.add('one', {'Echo': ECHO_PAGE}, {ECHO_PAGE: ValueError('the page has no episodes')})
        self.follow()
        self.assertEqual(self.stub.library_errors[self.echo], 'the page has no episodes')
        self.stub.note_request_failure.assert_called_once_with()

    def test_a_provider_that_is_gone_is_said_to_be(self):
        self.follow()
        del self.registry.providers['one']
        self.force(self.echo)
        self.follow()
        self.assertEqual(self.stub.library_errors[self.echo], 'the one source plugin is not loaded')
        self.stub.note_request_failure.assert_not_called()

    def test_a_title_that_reads_again_loses_its_error(self):
        self.stub.library_errors[self.echo] = 'old'
        self.follow()
        self.assertEqual(self.stub.library_errors, {})

    def test_what_a_title_that_is_no_longer_tracked_was_downloading_is_stopped(self):
        self.store.mark(self.echo, 'seen', 9.0)  # (what the queue list does when the title leaves it)
        with mock.patch.object(self.stub.library_queue, 'states', return_value={(self.echo, 'x'): {'state': 'queued'}}), \
                mock.patch.object(self.stub.library_queue, 'cancel_group') as cancel:
            self.follow()
        cancel.assert_called_once_with(self.echo)

    def test_a_title_that_is_still_tracked_is_not_stopped(self):
        with mock.patch.object(self.stub.library_queue, 'states', return_value={(self.echo, 'x'): {'state': 'queued'}}), \
                mock.patch.object(self.stub.library_queue, 'cancel_group') as cancel:
            self.follow()
        cancel.assert_not_called()

    def test_a_pass_is_followed_by_the_rows_being_made_again_and_the_downloads_planned(self):
        self.stub._plan_library_downloads = mock.Mock()
        self.follow()
        self.stub._plan_library_downloads.assert_called_once_with()
        self.assertIn((self.stub._refresh_library_rows, (True,)), self.idle)


class TestAFilmASiteHasNoCopyOf(FollowingCase):
    """A film a site has a page for but lists no HD copy of is looked for on the other sites (docs: F69)."""

    def two_sites(self, one, two):
        """A Track film that site `one` has a page for (listing `one`) and site `two` too (listing `two`: episodes, or the
        error its reading raises; None: no page there)."""
        film = self.track('movie', 4, 'Delta')
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta', one)})
        listing = two if isinstance(two, Exception) else ('Delta', two)
        self.registry.add('two', {} if two is None else {'Delta': OTHER_PAGE}, {} if two is None else {OTHER_PAGE: listing})
        return film

    def test_a_film_one_site_has_no_copy_of_is_followed_where_another_has_one(self):
        film = self.two_sites([], [{**film_episode(), 'id': OTHER_PAGE, 'ref': OTHER_PAGE, 'driver': 'two'}])
        self.follow()
        row = self.store.follow(film)
        self.assertEqual((row['provider'], row['page'], self.store.counts(film)[2]), ('two', OTHER_PAGE, 1))
        self.assertEqual((self.store.watch_keys(), self.store.track_count()), ([film], 0))

    def test_a_film_no_site_has_a_copy_of_stays_where_it_was_found_and_is_asked_everywhere_again_later(self):
        film = self.two_sites([], [])
        self.follow()
        self.assertEqual((self.store.follow(film)['provider'], self.store.follow(film)['page']), ('one', FILM_PAGE))
        self.assertEqual((self.store.watch_keys(), self.store.track_count()), ([], 1))
        self.registry.asked.clear()
        self.store.set_looked(film, time.time() - 7 * 3600)
        self.follow()
        self.assertEqual([a[:2] for a in self.registry.asked], [('list', 'one'), ('find', 'two'), ('list', 'two')])

    def test_a_film_with_a_copy_is_not_asked_for_on_the_other_sites(self):
        film = self.two_sites([film_episode()], [{**film_episode(), 'driver': 'two'}])
        self.follow()
        self.assertEqual(self.store.follow(film)['provider'], 'one')
        self.assertNotIn('two', [a[1] for a in self.registry.asked])

    def test_a_show_with_no_episodes_is_not_looked_for_on_the_other_sites(self):
        show = self.track('tv', 5, 'Echo')
        self.registry.add('one', {'Echo': ECHO_PAGE}, {ECHO_PAGE: ('Echo', [])})
        self.registry.add('two', {'Echo': 'https://two.example/echo'}, {'https://two.example/echo': ('Echo', [site_episode(1, 1)])})
        self.follow()
        self.assertEqual(self.store.follow(show)['provider'], 'one')
        self.assertNotIn('two', [a[1] for a in self.registry.asked])

    def test_another_site_that_fails_is_no_failure_of_the_film(self):
        film = self.two_sites([], OSError('connection reset'))
        self.follow()
        self.assertEqual((self.store.follow(film)['provider'], self.stub.library_errors), ('one', {}))
        self.stub.note_request_failure.assert_not_called()


class TestATitleWithoutSubtitles(FollowingCase):
    """A film, or a new episode, the site has no subtitles for is not listed in Watch until there are some."""

    def film(self, **extra):
        key = self.track('movie', 4, 'Delta')
        self.listing = {FILM_PAGE: ('Delta', [{**film_episode(), **extra}])}
        self.registry.add('one', {'Delta': FILM_PAGE}, self.listing)
        return key

    def line(self, key):
        row = next(f for f in self.store.following() if f['key'] == key)
        return rt.track_line(row, self.store.counts(key)[2], '2030-01-01')

    def test_it_waits_in_track_and_comes_to_watch_when_they_are_there(self):
        film = self.film(no_subs=True)
        self.follow()
        self.assertEqual((self.store.watch_keys(), self.line(film)), ([], 'On one - no subs yet'))
        self.listing[FILM_PAGE] = ('Delta', [film_episode()])
        self.store.set_looked(film, time.time() - 7 * 3600)  # asked again after hours, not a day
        self.follow()
        self.assertEqual((self.store.watch_keys(), self.line(film)), ([film], 'On one - ready'))

    def test_a_romanian_film_needs_none(self):
        film = self.film(no_subs=True)
        self.store.db.run("UPDATE lib_titles SET lang = 'ro' WHERE key = ?", (film,))
        self.follow()
        self.assertEqual(self.store.watch_keys(), [film])


class TestPassesOfTheFollowing(FollowingCase):
    def test_a_pass_asked_for_while_one_runs_is_not_lost(self):
        started, release, calls = threading.Event(), threading.Event(), []

        def one_pass():
            calls.append(len(calls))
            if len(calls) == 1:
                started.set()
                release.wait(10)
        self.stub._library_follow = one_pass
        self.stub.start_library_follow()
        self.assertTrue(started.wait(10))
        self.stub.start_library_follow()  # asked while it runs: one more pass follows it, not two
        self.stub.start_library_follow()
        release.set()
        deadline = time.time() + 10
        while self.stub._library_follow_running and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(calls, [0, 1])

    def test_a_pass_that_dies_lets_the_next_one_start(self):
        self.stub._library_follow = mock.Mock(side_effect=[RuntimeError('boom'), None])
        self.stub.start_library_follow()
        deadline = time.time() + 10
        while self.stub._library_follow_running and time.time() < deadline:
            time.sleep(0.01)
        self.assertTrue(any('boom' in line for line in self.logs))
        self.stub.start_library_follow()
        deadline = time.time() + 10
        while self.stub._library_follow_running and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.stub._library_follow.call_count, 2)


class Episodes(FollowingCase):
    """A tracked show with three episodes read, on a site that can be downloaded from."""

    def setUp(self):
        super().setUp()
        self.site = FileSite({'/1.mp4': b'video-1', '/2.mp4': b'video-2', '/3.mp4': b'video-3'})
        self.addCleanup(self.site.close)
        self.echo = self.track('tv', 5, 'Echo')

        def resolve(episode):
            return {'video': {'url': self.site.base + '/' + str(episode['episode']) + '.mp4', 'ext': '.mp4'}, 'subs': []}
        self.registry.add('one', {'Echo': ECHO_PAGE},
                          {ECHO_PAGE: ('Echo (the site)', [site_episode(1, n, f'Echo (the site) S01E0{n} Name {n}') for n in (1, 2, 3)])},
                          resolve=resolve)
        self.favourite(self.echo)
        with mock.patch.object(self.stub, '_plan_library_downloads'):
            self.follow()

    def ident(self, number):
        return f'https://site.example/e/s1-e{number}'

    def path(self, number):
        return os.path.join(self.dir, 'Echo', f'Echo - S01E0{number} - Name {number}.mp4')

    def run_job(self, number):
        self.stub.library_queue.enqueue([self.stub._library_job(self.echo, self.ident(number))])
        self.settle()

    def have(self, *numbers):
        for number in numbers:
            path = os.path.join(self.dir, f'{number}.mp4')
            open(path, 'wb').close()
            self.store.set_file(self.echo, self.ident(number), path)


class TestPlanning(Episodes):
    def wanted(self):
        return [key for key in self.stub.library_queue.states()]

    def test_only_a_favourite_is_downloaded(self):
        self.store.clear_favourite(self.echo)
        with mock.patch.object(self.stub.library_queue, 'enqueue') as enqueue:
            self.stub._plan_library_downloads()
        enqueue.assert_not_called()

    def test_one_episode_of_a_favourite_is_wanted_whatever_ahead_says(self):
        for ahead in (0, 2):
            self.settings['ahead'] = ahead
            with mock.patch.object(self.stub.library_queue, 'enqueue') as enqueue:
                self.stub._plan_library_downloads()
            (jobs,), _kwargs = enqueue.call_args
            self.assertEqual([job.key for job in jobs], [(self.echo, self.ident(1))])
            self.assertEqual(jobs[0].group, self.echo)  # of the title, so that all can be cancelled at once

    def test_watched_ones_are_not_wanted_and_the_next_ones_are(self):
        self.settings['ahead'] = 1
        self.store.mark_watched(self.echo, self.ident(1), 1.0)
        with mock.patch.object(self.stub.library_queue, 'enqueue') as enqueue:
            self.stub._plan_library_downloads()
        self.assertEqual([job.key for job in enqueue.call_args.args[0]], [(self.echo, self.ident(2))])

    def test_ones_before_the_start_are_not_wanted(self):
        self.settings['ahead'] = 1
        self.store.set_start(self.echo, (1, 3))
        with mock.patch.object(self.stub.library_queue, 'enqueue') as enqueue:
            self.stub._plan_library_downloads()
        self.assertEqual([job.key for job in enqueue.call_args.args[0]], [(self.echo, self.ident(3))])

    def test_an_episode_on_disk_is_not_queued_and_one_whose_file_was_taken_away_is(self):
        self.settings['ahead'] = 1
        self.have(1)
        with mock.patch.object(self.stub.library_queue, 'enqueue') as enqueue:
            self.stub._plan_library_downloads()
        enqueue.assert_not_called()
        os.remove(os.path.join(self.dir, '1.mp4'))
        with mock.patch.object(self.stub.library_queue, 'enqueue') as enqueue:
            self.stub._plan_library_downloads()
        self.assertEqual([job.key for job in enqueue.call_args.args[0]], [(self.echo, self.ident(1))])

    def test_a_title_that_is_no_longer_tracked_is_not_wanted(self):
        self.settings['ahead'] = 2
        self.store.mark(self.echo, 'seen', 9.0)
        with mock.patch.object(self.stub.library_queue, 'enqueue') as enqueue:
            self.stub._plan_library_downloads()
        enqueue.assert_not_called()

    def test_a_failed_one_is_tried_again_by_the_next_plan(self):
        self.settings['ahead'] = 1
        self.site.files.pop('/1.mp4')
        self.stub._plan_library_downloads()
        self.settle()
        self.assertEqual(self.stub.library_queue.state((self.echo, self.ident(1)))['state'], 'failed')
        self.site.files['/1.mp4'] = b'video-1'
        self.stub._plan_library_downloads()
        self.settle()
        self.assertIsNone(self.stub.library_queue.state((self.echo, self.ident(1))))
        self.assertTrue(os.path.exists(self.store.episode(self.echo, self.ident(1))['video']))


class TestDownloading(Episodes):
    def test_an_episode_is_saved_in_a_folder_of_the_title_under_its_number_and_its_own_name(self):
        self.run_job(1)
        with open(self.path(1), 'rb') as f:
            self.assertEqual(f.read(), b'video-1')
        self.assertEqual(self.store.episode(self.echo, self.ident(1))['video'], self.path(1))
        self.assertEqual(self.stub.library_queue.states(), {})
        self.assertEqual(os.listdir(os.path.join(self.dir, 'Echo')), [os.path.basename(self.path(1))])

    def test_two_episodes_with_one_name_do_not_share_a_file(self):
        self.registry.add('one', {'Echo': ECHO_PAGE},
                          {ECHO_PAGE: ('Echo', [site_episode(1, 1, 'Same'), site_episode(1, 2, 'Same')])},
                          resolve=lambda e: {'video': {'url': self.site.base + '/1.mp4', 'ext': '.mp4'}, 'subs': []})
        self.force(self.echo)
        self.follow()
        self.stub.library_queue.enqueue([self.stub._library_job(self.echo, self.ident(1)),
                                         self.stub._library_job(self.echo, self.ident(2))])
        self.settle()
        videos = {self.store.episode(self.echo, self.ident(n))['video'] for n in (1, 2)}
        self.assertEqual(len(videos), 2)
        self.assertTrue(all(os.path.exists(v) for v in videos))

    def test_the_subtitles_come_with_it(self):
        self.site.files['/1.srt'] = b'1\n00:00:01,000 --> 00:00:02,000\nHi\n'
        self.registry.providers['one'].resolve = lambda e: {
            'video': {'url': self.site.base + '/1.mp4', 'ext': '.mp4'}, 'subs': [{'url': self.site.base + '/1.srt', 'ext': '.srt', 'lang': 'ro'}]}
        self.run_job(1)
        got = self.store.episode(self.echo, self.ident(1))
        self.assertEqual(got['subs_files'], [self.path(1)[:-4] + '.ro.srt'])
        self.assertTrue(os.path.exists(got['subs_files'][0]))

    def test_a_provider_that_downloads_itself_is_given_where_to_put_the_file_and_the_means_to_stop(self):
        calls = []

        def download(episode, base, progress, cancelled):
            calls.append((episode['id'], base, callable(progress), callable(cancelled)))
            os.makedirs(os.path.dirname(base), exist_ok=True)  # the provider makes the folder, as yt-dlp does
            with open(base + '.mkv', 'wb') as f:
                f.write(b'own')
            return {'video': base + '.mkv', 'subs': []}
        self.registry.providers['one'].download = download
        self.run_job(2)
        self.assertEqual(calls, [(self.ident(2), self.path(2)[:-4], True, True)])
        self.assertEqual(self.store.episode(self.echo, self.ident(2))['video'], self.path(2)[:-4] + '.mkv')

    def test_a_download_that_fails_says_why_keeps_the_partial_file_and_does_not_stop_the_next(self):
        self.site.files.pop('/1.mp4')
        self.stub.library_queue.enqueue([self.stub._library_job(self.echo, self.ident(1)),
                                         self.stub._library_job(self.echo, self.ident(2))])
        self.settle()
        state = self.stub.library_queue.state((self.echo, self.ident(1)))
        self.assertEqual(state['state'], 'failed')
        self.assertIn('404', state['error'])
        self.stub.note_request_failure.assert_called_once_with()
        self.assertIsNone(self.store.episode(self.echo, self.ident(1))['video'])
        self.assertTrue(self.store.episode(self.echo, self.ident(2))['video'])

    def test_a_cancelled_download_leaves_no_partial_file_behind_and_is_no_failure(self):
        started, folder = threading.Event(), os.path.join(self.dir, 'Echo')

        def download(paths, files, progress=None, cancelled=None, screen=None):
            os.makedirs(folder, exist_ok=True)
            open(paths['video'] + '.part', 'wb').write(b'half')
            started.set()
            while not cancelled():
                threading.Event().wait(0.01)
            raise rt.DownloadCancelled()
        with mock.patch.object(rt, 'download_episode', side_effect=download):
            self.stub.library_queue.enqueue([self.stub._library_job(self.echo, self.ident(1))])
            self.assertTrue(started.wait(10))
            self.assertTrue(self.stub.library_queue.cancel_group(self.echo, wait=10))
        self.assertEqual(os.listdir(folder), [])
        self.assertIsNone(self.stub.library_queue.state((self.echo, self.ident(1))))

    def test_an_episode_that_left_the_site_before_its_turn_is_skipped_quietly(self):
        self.stub.library_queue.enqueue([self.stub._library_job(self.echo, 'gone')])
        self.settle()
        self.assertEqual(self.stub.library_queue.states(), {})

    def test_a_finished_download_does_not_touch_mpvs_list_the_window_has_the_episode(self):
        rt.set_media_playing(self.echo, self.ident(1))
        self.addCleanup(rt.clear_media_playing, self.echo, self.ident(1))
        with mock.patch.object(rt, 'mpv_append_playlist') as append:
            self.run_job(2)
        append.assert_not_called()

    def test_the_queue_tells_the_main_loop_to_redraw_the_rows(self):
        self.run_job(1)
        self.assertIn((self.stub._refresh_library_rows, ()), self.idle)


class TestPlaying(Episodes):
    def setUp(self):
        super().setUp()
        self.mocks = {}
        for name in ('play_media_file', 'mpv_append_playlist'):
            patcher = mock.patch.object(rt, name)
            self.mocks[name] = patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(rt.clear_media_playing, self.echo, self.ident(1))
        # (the window itself: TestTheStreamWindow. Here it puts every downloaded episode to watch in the session, as it would)
        self.stub._stream_window_start = mock.Mock(side_effect=lambda session: [
            session.add(e['video'], e['id']) for e in self.store.next_unwatched(self.echo, 9) if e['video']])
        self.stub._stream_title = mock.Mock()

    def play(self):
        return self.mocks['play_media_file']

    def test_a_click_plays_the_file_of_the_next_episode_and_starts_the_window_behind_it(self):
        self.have(1, 2, 3)
        self.stub.on_library_row_clicked(self.echo)
        self.assertEqual(self.play().call_args.args, (os.path.join(self.dir, '1.mp4'), 'Echo \u00b7 S01E01 Name 1'))
        self.assertIsNone(self.play().call_args.kwargs['start'])
        self.assertTrue(self.play().call_args.kwargs['stop_at_end'])  # no episode rolls into the next by itself
        session = self.stub._library_session
        self.assertEqual(session.addresses[os.path.join(self.dir, '1.mp4')], self.ident(1))
        self.stub._stream_window_start.assert_called_once_with(session)
        self.stub._stream_title.assert_not_called()
        self.stub.popup.hide.assert_called_once_with()
        self.assertTrue(rt.is_media_playing(self.echo))

    def test_a_player_that_does_not_take_the_file_leaves_nothing_playing(self):
        self.have(1)
        self.play().return_value = False
        self.stub.on_library_row_clicked(self.echo)
        self.assertFalse(rt.is_media_playing(self.echo))
        self.stub._stream_window_start.assert_not_called()

    def test_the_number_of_episodes_tmdb_gave_follows_the_number(self):
        self.store.set_details(self.echo, {'total_episodes': 73}, 1.0)
        self.have(1)
        self.stub.on_library_row_clicked(self.echo)
        self.assertEqual(self.play().call_args.args[1], 'Echo \u00b7 S01E01/73 Name 1')

    def test_a_watched_episode_is_not_played_again(self):
        self.have(1, 2, 3)
        self.store.mark_watched(self.echo, self.ident(1), 1.0)
        self.stub.on_library_row_clicked(self.echo)
        self.assertEqual(self.play().call_args.args[0], os.path.join(self.dir, '2.mp4'))

    def test_it_carries_on_from_where_it_stopped_and_the_sleep_setting_goes_with_it(self):
        self.settings['sleep'] = 1800
        self.have(1)
        self.store.set_resume(self.echo, self.ident(1), 125.5)
        self.stub.on_library_row_clicked(self.echo)
        kwargs = self.play().call_args.kwargs
        self.assertEqual((kwargs['start'], kwargs['sleep_seconds']), (125.5, 1800))

    def test_an_episode_not_on_disk_is_played_from_its_site_whatever_its_download_is_at(self):
        self.stub.library_queue = mock.Mock()
        for state in (None, {'state': 'queued'}, {'state': 'downloading', 'percent': 9}, {'state': 'failed', 'error': 'x'}):
            self.stub.library_queue.state.return_value = state
            self.stub._stream_title.reset_mock()
            self.stub.on_library_row_clicked(self.echo)
            self.assertEqual(self.stub._stream_title.call_args.args[0], self.echo, state)
        self.play().assert_not_called()
        self.stub.library_queue.enqueue.assert_not_called()

    def test_a_download_with_a_browser_window_up_gets_no_second_window_from_a_click(self):
        self.stub.library_queue = mock.Mock()
        self.stub.library_queue.state.return_value = {'state': 'downloading', 'browser': 'waiting'}
        self.stub.on_library_row_clicked(self.echo)
        self.stub._stream_title.assert_not_called()

    def test_a_title_with_nothing_left_does_nothing_and_one_that_failed_to_read_is_read_again(self):
        for number in (1, 2, 3):
            self.store.mark_watched(self.echo, self.ident(number), 1.0)
        self.stub.start_library_follow = mock.Mock()
        self.stub.on_library_row_clicked(self.echo)
        self.play().assert_not_called()
        self.stub.start_library_follow.assert_not_called()  # it was read, so nothing is wrong
        fresh = self.track('tv', 6, 'Zulu')
        self.stub.library_errors[fresh] = 'down'
        self.store.merge_episodes(fresh, [])
        self.stub.on_library_row_clicked(fresh)  # nothing to watch and nothing read, with an error: this is the retry
        self.stub.start_library_follow.assert_called_once_with()

    def test_a_film_has_no_playlist(self):
        film = self.track('movie', 4, 'Delta')
        self.store.merge_episodes(film, rt.episode_rows([film_episode()]))
        path = os.path.join(self.dir, 'delta.mp4')
        open(path, 'wb').close()
        self.store.set_file(film, FILM_PAGE, path)
        self.stub.on_library_row_clicked(film)
        self.assertEqual(self.play().call_args.args, (path, 'Delta'))
        self.assertTrue(rt.is_media_playing(film))
        rt.clear_media_playing(film, FILM_PAGE)

    def test_watching_an_episode_through_marks_it_and_keeps_the_next_ones_ready(self):
        self.settings['ahead'] = 1
        self.have(1)
        self.stub.library_queue = mock.Mock()
        self.stub.library_queue.states.return_value = {}
        self.stub._on_library_played(self.echo, self.ident(1), 100.0, 0.0)
        self.assertEqual([e['episode'] for e in self.store.next_unwatched(self.echo, 9)], [2, 3])
        self.assertEqual([job.key for job in self.stub.library_queue.enqueue.call_args.args[0]], [(self.echo, self.ident(2))])

    def test_stopping_part_of_the_way_remembers_the_place_and_marks_nothing(self):
        self.stub._on_library_played(self.echo, self.ident(1), 30.0, 600.0, {'position': 300.0, 'played': 300.0, 'duration': 1000.0})
        episode = self.store.episode(self.echo, self.ident(1))
        self.assertEqual((episode['resume'], episode['played']), (rt.resume_point(300.0, watched=False), None))

    def test_where_it_carried_on_from_counts_as_seen(self):
        """40 s played of a 100 s file is not half of it, unless it carried on from 55 s: then 95 % of it was seen."""
        info = {'played': 40.0, 'duration': 100.0, 'position': 99.0}
        self.stub._on_library_played(self.echo, self.ident(1), 99.0, 1, dict(info), None)
        self.assertIsNone(self.store.episode(self.echo, self.ident(1))['played'])  # only 40 % of it was played
        self.stub._on_library_played(self.echo, self.ident(1), 99.0, 1, dict(info), 55.0)
        self.assertIsNotNone(self.store.episode(self.echo, self.ident(1))['played'])

    def test_nothing_seen_changes_nothing(self):
        self.store.set_resume(self.echo, self.ident(1), 50.0)
        self.stub._on_library_played(self.echo, self.ident(1), 0.0, 900.0, {})
        self.assertEqual(self.store.episode(self.echo, self.ident(1))['resume'], 50.0)

    def test_when_playback_ends_the_row_stops_saying_playing(self):
        rt.set_media_playing(self.echo, self.ident(1))
        self.stub._on_library_played(self.echo, self.ident(1), 0.0, 900.0, {})
        self.assertFalse(rt.is_media_playing(self.echo))

    def test_mark_unwatched_puts_it_back_and_replans(self):
        self.store.mark_watched(self.echo, self.ident(1), 1.0)
        self.stub._plan_library_downloads = mock.Mock()
        self.assertTrue(self.stub.mark_library_unwatched(self.echo, self.ident(1)))
        self.assertFalse(self.stub.mark_library_unwatched(self.echo, self.ident(1)))
        self.assertEqual(self.store.counts(self.echo)[0], 3)
        self.stub._plan_library_downloads.assert_called_once_with()

    def test_the_watcher_follows_mpv_on_to_the_next_episode_of_the_title(self):
        self.have(1, 2)
        self.stub.on_library_row_clicked(self.echo)
        session = self.stub._library_session
        got = self.stub._follow_library_playback(self.echo, session, os.path.join(self.dir, '2.mp4'))
        self.assertEqual(set(got), {'on_stopped', 'on_finished'})
        self.assertIsNone(self.stub._follow_library_playback(self.echo, session, '/somewhere/else.mp4'))
        self.assertIsNone(self.stub._follow_library_playback(self.echo, object(), os.path.join(self.dir, '2.mp4')))

    def test_going_on_to_the_next_episode_with_mpvs_next_counts_the_downloads_from_it_and_the_row_says_it(self):
        """ep 1 is on disk and ep 2 in mpv's list from the site, and mpv's next goes to ep 2: ep 1 is not watched (it keeps
        its place) but it is behind: ep 2 is downloaded, and the row says it is playing, not ep 1."""
        self.have(1)
        self.stub.on_library_row_clicked(self.echo)
        address = 'https://cdn.example/2.m3u8'
        self.stub._library_session.add(address, self.ident(2))
        with mock.patch.object(self.stub.library_queue, 'enqueue') as enqueue:
            self.stub._plan_library_downloads()
            enqueue.assert_not_called()  # while ep 1 is the one: it is there
            self.assertEqual(self.stub.library_row_view(self.echo, self.store.watch_counts()[self.echo])[1:3],
                             ('S01E01 Name 1', 'playing'))
            got = self.stub._follow_library_playback(self.echo, self.stub._library_session, address)
            self.assertIsNotNone(got)
            self.assertIn((self.stub._library_moved_on, (self.stub._library_session,)), self.idle)  # the watcher thread asks the main loop to do it
            self.run_idle()
        self.assertEqual([job.key for job in enqueue.call_args.args[0]], [(self.echo, self.ident(2))])
        self.assertEqual(self.stub.library_row_view(self.echo, self.store.watch_counts()[self.echo])[1:3], ('S01E02 Name 2', 'playing'))
        self.assertIsNone(self.store.episode(self.echo, self.ident(1))['played'])  # skipped, not watched

    def test_when_nothing_is_playing_the_row_and_the_plan_start_at_the_first_episode_to_watch(self):
        self.settings['ahead'] = 2
        self.have(1, 2)
        self.assertEqual(self.stub.library_row_view(self.echo, self.store.watch_counts()[self.echo])[1:3], ('S01E01 Name 1', 'ready'))
        with mock.patch.object(self.stub.library_queue, 'enqueue') as enqueue:
            self.stub._plan_library_downloads()
        enqueue.assert_not_called()

    def test_when_the_playing_ends_the_row_goes_back_to_what_is_next_to_watch(self):
        self.have(1, 2)
        self.stub.on_library_row_clicked(self.echo)
        self.stub._follow_library_playback(self.echo, self.stub._library_session, os.path.join(self.dir, '2.mp4'))
        self.stub._on_library_played(self.echo, self.ident(2), 100.0, 0.0)
        self.assertEqual(self.stub.library_row_view(self.echo, self.store.watch_counts()[self.echo])[1:3], ('S01E01 Name 1', 'ready'))

    def info(self, went_on_to=None, **more):
        return {'position': 300.0, 'played': 120.0, 'duration': 1000.0, 'went_on_to': went_on_to, **more}

    def files_in_session(self):
        session = rt.StreamSession(self.echo)
        for number in (1, 2):
            session.add(os.path.join(self.dir, f'{number}.mp4'), self.ident(number))
        return session

    def test_an_episode_left_with_next_for_a_later_one_counts_as_watched(self):
        self.have(1, 2)
        self.store.set_resume(self.echo, self.ident(1), 50.0)
        self.stub._on_library_played(self.echo, self.ident(1), 12.0, 880.0, self.info(os.path.join(self.dir, '2.mp4')), None, self.files_in_session())
        episode = self.store.episode(self.echo, self.ident(1))
        self.assertIsNotNone(episode['played'])
        self.assertIsNone(episode['resume'])  # watched: nowhere to carry on from
        self.assertEqual([e['episode'] for e in self.store.next_unwatched(self.echo, 9)], [2, 3])

    def test_even_a_few_seconds_of_it_count_when_next_is_pressed(self):
        self.have(1, 2)
        self.stub._on_library_played(self.echo, self.ident(1), 0.2, 995.0, self.info(os.path.join(self.dir, '2.mp4'), played=2.0, position=2.0), None, self.files_in_session())
        self.assertIsNotNone(self.store.episode(self.echo, self.ident(1))['played'])

    def test_going_back_to_an_earlier_episode_does_not_count_the_one_left(self):
        self.have(1, 2)
        self.stub._on_library_played(self.echo, self.ident(2), 12.0, 880.0, self.info(os.path.join(self.dir, '1.mp4')), None, self.files_in_session())
        self.assertIsNone(self.store.episode(self.echo, self.ident(2))['played'])
        self.assertEqual(self.store.episode(self.echo, self.ident(2))['resume'], rt.resume_point(300.0, watched=False))

    def test_an_episode_that_mpv_could_not_load_is_not_counted_when_it_goes_on_to_the_next(self):
        self.have(1, 2)
        session = self.files_in_session()
        unplayed = self.info(os.path.join(self.dir, '2.mp4'), position=None, played=None, duration=None)
        self.stub._on_library_played(self.echo, self.ident(1), None, None, unplayed, None, session)
        self.assertIsNone(self.store.episode(self.echo, self.ident(1))['played'])

    def test_playing_something_else_or_another_title_does_not_count_it(self):
        self.have(1, 2)
        for went_on_to in ('/somewhere/else.mp4', None, ''):
            self.stub._on_library_played(self.echo, self.ident(1), 12.0, 880.0, self.info(went_on_to), None, self.files_in_session())
            self.assertIsNone(self.store.episode(self.echo, self.ident(1))['played'], went_on_to)

    def test_moving_to_a_later_episode_whose_file_is_not_this_titles_is_not_next(self):
        other = self.track('tv', 6, 'Zulu')
        self.store.merge_episodes(other, rt.episode_rows([site_episode(1, 1)]))
        self.store.set_file(other, site_episode(1, 1)['id'], '/other/z1.mp4')
        self.stub._on_library_played(self.echo, self.ident(1), 12.0, 880.0, self.info('/other/z1.mp4'), None, self.files_in_session())
        self.assertIsNone(self.store.episode(self.echo, self.ident(1))['played'])

    def test_closing_mpv_part_way_still_keeps_the_place_and_marks_nothing(self):
        self.have(1, 2)
        self.stub._on_library_played(self.echo, self.ident(1), 30.0, 700.0, self.info(None), None, self.files_in_session())
        episode = self.store.episode(self.echo, self.ident(1))
        self.assertEqual((episode['played'], episode['resume']), (None, rt.resume_point(300.0, watched=False)))

    def test_the_whole_way_press_next_on_episode_1_and_episode_2_plays_with_1_watched_and_2_the_one_kept(self):
        self.settings['ahead'] = 2
        self.have(1, 2)
        self.stub.on_library_row_clicked(self.echo)
        second = os.path.join(self.dir, '2.mp4')
        got = self.stub._follow_library_playback(self.echo, self.stub._library_session, second)
        got['on_stopped']({})
        with mock.patch.object(self.stub.library_queue, 'enqueue') as enqueue:
            self.stub._on_library_played(self.echo, self.ident(1), 8.0, 900.0, self.info(second), None, self.stub._library_session)
            self.run_idle()
        self.assertIsNotNone(self.store.episode(self.echo, self.ident(1))['played'])
        self.assertEqual(self.stub.library_row_view(self.echo, self.store.watch_counts()[self.echo])[1:3], ('S01E02 Name 2', 'playing'))
        enqueue.assert_not_called()  # 2 is on disk: 3 waits until 2 is watched

    def test_a_followed_episode_is_marked_when_it_is_watched_through(self):
        self.have(1, 2)
        self.stub.on_library_row_clicked(self.echo)
        got = self.stub._follow_library_playback(self.echo, self.stub._library_session, os.path.join(self.dir, '2.mp4'))
        got['on_finished'](100.0, 0.0)
        self.run_idle()
        self.assertIsNotNone(self.store.episode(self.echo, self.ident(2))['played'])


class TestPruning(Episodes):
    def setUp(self):
        super().setUp()
        self.have(1, 2, 3)
        for number in (1, 2, 3):
            self.store.mark_watched(self.echo, self.ident(number), float(number))

    def test_without_behind_every_file_stays(self):
        self.stub._prune_library_files(self.echo)
        self.stub._trash_episode_files.assert_not_called()

    def test_with_behind_only_the_latest_watched_keep_their_files(self):
        self.settings['behind'] = 1
        self.stub._prune_library_files(self.echo)
        self.assertEqual([c.args[0]['video'] for c in self.stub._trash_episode_files.call_args_list],
                         [os.path.join(self.dir, '1.mp4'), os.path.join(self.dir, '2.mp4')])
        self.assertEqual([e['video'] is None for e in self.store.episodes(self.echo)], [True, True, False])

    def test_behind_zero_sends_every_watched_file_to_the_trash(self):
        self.settings['behind'] = 0
        self.stub._prune_library_files(self.echo)
        self.assertEqual(self.stub._trash_episode_files.call_count, 3)

    def test_a_file_that_cannot_be_trashed_stays_known(self):
        self.settings['behind'] = 0
        self.stub._trash_episode_files.return_value = False
        self.stub._prune_library_files(self.echo)
        self.assertTrue(all(e['video'] for e in self.store.episodes(self.echo)))

    def test_a_film_is_not_pruned_this_way(self):
        film = self.track('movie', 4, 'Delta')
        self.store.merge_episodes(film, rt.episode_rows([film_episode()]))
        self.store.set_file(film, FILM_PAGE, '/x.mp4')
        self.store.mark_watched(film, FILM_PAGE, 1.0)
        self.settings['behind'] = 0
        self.stub._trash_episode_files.reset_mock()
        self.stub._prune_library_files(film)
        self.stub._trash_episode_files.assert_not_called()


class TestFilms(FollowingCase):
    """docs/FAVOURITE-SAVE-PLAN.md, 2: a film watched through goes to Seen at once. No file is trashed."""

    def setUp(self):
        super().setUp()
        self.film = self.track('movie', 4, 'Delta')
        self.store.merge_episodes(self.film, rt.episode_rows([film_episode()]))
        self.path = os.path.join(self.dir, 'delta.mp4')
        open(self.path, 'wb').close()
        self.store.set_file(self.film, FILM_PAGE, self.path, ['/delta.srt'])
        self.store.set_page(self.film, 'one', FILM_PAGE, 'Delta (the site)', 2.0)

    def watch(self):
        self.stub._on_library_played(self.film, FILM_PAGE, 100.0, 0.0)

    def test_a_film_is_named_once_in_watch_and_in_mpv_whatever_the_site_calls_it(self):
        site = 'Delta - Delta Partea III'
        self.store.merge_episodes(self.film, rt.episode_rows([film_episode(site)]))
        self.store.set_page(self.film, 'one', FILM_PAGE, site, 3.0)
        name, text, *_rest = self.stub.library_row_view(self.film, (1, 0, 1))
        self.assertEqual((name, text), ('Delta', ''))
        self.assertEqual(self.stub._library_play_title(self.film, self.store.episode(self.film, FILM_PAGE)), 'Delta')

    def test_a_film_watched_through_goes_to_seen_at_once_and_its_file_stays(self):
        self.watch()
        self.assertEqual(self.store.mark_of(self.film)['state'], 'seen')
        self.assertEqual((self.store.episodes(self.film), self.store.watch_keys()), ([], []))
        self.assertIsNone(self.store.follow(self.film))
        self.stub._trash_episode_files.assert_not_called()
        self.assertTrue(os.path.exists(self.path))

    def test_a_favourite_keeps_its_page_its_episode_and_its_file(self):
        self.favourite(self.film)
        self.watch()
        self.assertEqual(self.store.mark_of(self.film)['state'], 'seen')
        episode, = self.store.episodes(self.film)
        self.assertEqual((episode['video'], self.store.page_title(self.film)), (self.path, 'Delta (the site)'))
        self.assertIsNotNone(episode['played'])
        self.stub._trash_episode_files.assert_not_called()

    def test_a_download_of_a_favourite_watched_before_it_came_is_not_dropped(self):
        self.favourite(self.film)
        with mock.patch.object(self.stub.library_queue, 'cancel_group') as cancel, \
                mock.patch.object(self.stub.library_queue, 'states', return_value={(self.film, FILM_PAGE): {'state': 'queued'}}):
            self.watch()
            self.follow()
        cancel.assert_not_called()

    def test_a_show_stays_tracked(self):
        show = self.track('tv', 5, 'Echo')
        self.store.merge_episodes(show, rt.episode_rows([site_episode(1, 1)]))
        self.stub._on_library_played(show, site_episode(1, 1)['id'], 100.0, 0.0)
        self.assertEqual(self.store.mark_of(show)['state'], 'track')


class TestTheHeartOfAFilm(FollowingCase):
    """docs/FAVOURITE-SAVE-PLAN.md, S2: the heart downloads the film at the click; taking it off stops that and trashes it."""

    def setUp(self):
        super().setUp()
        self.site = FileSite({'/d.mp4': b'the film'})
        self.addCleanup(self.site.close)
        self.film = self.track('movie', 4, 'Delta')
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta', [film_episode()])},
                          resolve=lambda e: {'video': {'url': self.site.base + '/d.mp4', 'ext': '.mp4'}, 'subs': []})
        with mock.patch.object(self.stub, '_plan_library_downloads'):
            self.follow()
        self.stub._trash_episode_files = mock.Mock(side_effect=self.trash)
        self.path = os.path.join(self.dir, 'Delta', 'Delta.mp4')

    def trash(self, files):
        if os.path.exists(files['video']):
            os.remove(files['video'])
        return True

    def heart(self, on):
        self.stub.library_set_favourite(self.film, on)
        self.settle()

    def video(self):
        return self.store.episode(self.film, FILM_PAGE)['video']

    def test_the_click_downloads_it_and_a_second_takes_the_file_away(self):
        self.heart(True)
        self.assertEqual(self.video(), self.path)
        self.assertTrue(os.path.exists(self.path))
        self.heart(False)
        self.assertIsNone(self.video())
        self.assertFalse(os.path.exists(self.path))

    def test_a_video_already_in_the_folder_under_that_name_is_not_written_over(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, 'wb') as other:
            other.write(b'another film of that name')
        self.heart(True)
        self.assertEqual(self.video(), os.path.join(self.dir, 'Delta', 'Delta (2).mp4'))
        with open(self.path, 'rb') as other:
            self.assertEqual(other.read(), b'another film of that name')

    def test_the_heart_taken_off_leaves_the_partial_file_of_another_film_of_that_name(self):
        self.heart(True)
        other = os.path.join(self.dir, 'Delta', 'Delta (2).mp4.part')
        for path in (self.path + '.part', other):
            open(path, 'wb').close()
        self.heart(False)
        self.assertEqual((os.path.exists(self.path + '.part'), os.path.exists(other)), (False, True))

    def test_the_heart_taken_off_stops_the_job_drops_the_partial_file_and_forgets_the_browser_window(self):
        os.makedirs(os.path.dirname(self.path))
        open(self.path + '.part', 'wb').close()
        self.favourite(self.film)
        self.stub._library_by_hand.add((self.film, FILM_PAGE))
        with mock.patch.object(self.stub.library_queue, 'cancel_group') as cancel:
            self.stub.library_set_favourite(self.film, False)
        cancel.assert_called_once_with(self.film)
        self.assertFalse(os.path.exists(self.path + '.part'))
        self.assertEqual(self.stub._library_by_hand, set())

    def test_a_download_that_ends_after_the_heart_came_off_leaves_no_file(self):
        self.stub.library_queue.enqueue([self.stub._library_job(self.film, FILM_PAGE)])  # (no heart: as one that just lost it)
        self.settle()
        self.assertIsNone(self.video())
        self.assertFalse(os.path.exists(self.path))

    def test_a_favourite_in_seen_with_nothing_kept_is_found_and_downloaded_by_the_check(self):
        self.favourite(self.film)
        self.store.mark(self.film, 'seen', 9.0)
        self.store.forget(self.film)
        self.follow()
        self.settle()
        self.assertEqual(self.video(), self.path)

    def test_stopping_to_track_a_favourite_film_keeps_its_download(self):
        self.favourite(self.film)
        with mock.patch.object(self.stub.library_queue, 'cancel_group') as cancel:
            self.stub.library_stop(self.film)
        cancel.assert_not_called()

    def test_a_replay_does_not_open_a_second_browser_window(self):
        with mock.patch.object(self.stub.library_queue, 'states', return_value={(self.film, FILM_PAGE): {'browser': 'waiting'}}):
            self.assertFalse(self.stub.replay_favourite(self.film))

    def test_the_row_of_a_film_that_is_no_favourite_says_nothing_of_a_job_that_is_winding_down(self):
        with mock.patch.object(self.stub.library_queue, 'state', return_value={'state': 'downloading', 'percent': 42}):
            self.assertEqual(self.stub.library_row_view(self.film, (1, 0, 1))[2], '')
            self.favourite(self.film)
            self.assertEqual(self.stub.library_row_view(self.film, (1, 0, 1))[2], '42%')


class TestTheHeartOfAShow(Episodes):
    """docs/FAVOURITE-SAVE-PLAN.md, S3: a favourite show keeps its next episode to watch on disk."""

    def setUp(self):
        super().setUp()
        self.stub._trash_episode_files = mock.Mock(return_value=True)

    def heart(self, on=True):
        self.assertTrue(self.stub.library_set_favourite(self.echo, on))
        self.settle()

    def saved(self):
        return sorted(e['episode'] for e in self.store.episodes(self.echo) if e['video'])

    def ids(self):
        return [e['id'] for e in self.store.episodes(self.echo)]

    def test_the_click_downloads_the_next_episode_and_no_other(self):
        self.heart()
        self.assertEqual(self.saved(), [1])

    def test_the_heart_taken_off_trashes_its_files(self):
        self.heart()
        self.heart(False)
        self.assertEqual(self.saved(), [])
        self.stub._trash_episode_files.assert_called_once()

    def test_stopping_to_track_takes_the_heart_off_and_trashes_the_files(self):
        self.heart()
        self.stub.library_stop(self.echo)
        self.assertEqual((self.store.is_favourite(self.echo), self.saved()), (False, []))

    def test_a_show_the_queue_list_stopped_loses_its_heart_at_the_next_pass(self):
        self.heart()
        self.store.mark(self.echo, 'seen', 50.0)
        self.follow()
        self.settle()
        self.assertEqual((self.store.is_favourite(self.echo), self.saved()), (False, []))

    def test_a_download_of_an_episode_that_was_passed_stops(self):
        first, second = self.ids()[:2]
        self.store.mark_watched(self.echo, first, 9.0)
        waiting = {(self.echo, first): {'state': 'downloading'}, ('movie:4', 'x'): {'state': 'queued'}}
        with mock.patch.object(self.stub.library_queue, 'states', return_value=waiting), \
                mock.patch.object(self.stub.library_queue, 'cancel_keys') as cancel, \
                mock.patch.object(self.stub.library_queue, 'enqueue') as enqueue:
            self.stub._plan_library_downloads()
        cancel.assert_called_once_with([(self.echo, first)])
        self.assertEqual([job.key for job in enqueue.call_args[0][0]], [(self.echo, second)])


class TestReplayingAFavourite(FollowingCase):
    """docs/FAVOURITES-PLAN.md, F2: a favourite film in Seen is played again from its site, as a stream, from what is kept of its
    way there. `play_stream` and the version pick are mocks here (their real runs are in test_playback and test_hls)."""

    URL = 'https://cdn.example/delta/master.m3u8'
    HEADERS = {'Referer': 'https://embed.example/', 'User-Agent': 'UA'}
    SUBS = [{'url': 'https://cdn.example/ro.vtt', 'ext': '.vtt', 'lang': 'ro'}]

    def setUp(self):
        super().setUp()
        self.resolved, self.picked = [], []
        self.film = self.track('movie', 4, 'Delta')
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [film_episode()])}, resolve=self.resolve)
        self.store.merge_episodes(self.film, rt.episode_rows([film_episode()]))
        self.store.set_page(self.film, 'one', FILM_PAGE, 'Delta (the site)', 2.0)
        self.store.mark_watched(self.film, FILM_PAGE, 10.0)
        self.store.mark(self.film, 'seen', 20.0)
        self.assertTrue(self.store.set_favourite(self.film, 30.0))
        self.play = self.patch('play_stream', mock.Mock(return_value=True))
        self.play_file = self.patch('play_media_file', mock.Mock(return_value=True))
        self.patch('variant_to_play', mock.Mock(side_effect=self.pick))

    def patch(self, name, value):
        patcher = mock.patch.object(rt, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def resolve(self, episode):
        self.resolved.append(episode['id'])
        return {'video': {'url': self.URL, 'headers': dict(self.HEADERS)}, 'subs': list(self.SUBS)}

    def pick(self, url, headers=None, screen=None):
        self.picked.append((url, headers, screen))
        return url.replace('master', 'best')

    def row(self):
        return next(r for r in self.store.favourites('seen') if r['key'] == self.film)

    def kept(self):
        return tuple(self.store.db.one('SELECT provider, page, page_title FROM lib_follow WHERE key = ?', (self.film,)))

    def forgotten(self):
        """A film that was removed before it was favourited: nothing of its way to the site is kept."""
        self.store.forget(self.film)

    def finish(self):
        """The thread's end (it is handed to the main loop, which here is `run_idle`)."""
        end = time.time() + 5
        while time.time() < end and not any(function == self.stub._replay_ended for function, _args in self.idle):
            time.sleep(0.01)
        self.assertTrue(any(function == self.stub._replay_ended for function, _args in self.idle), 'the thread did not end')
        self.run_idle()

    def test_it_is_played_from_the_site_from_what_the_provider_gives_now(self):
        self.assertIsNone(self.stub._replay(self.film))
        self.play.assert_called_once_with(self.URL.replace('master', 'best'), 'Delta', headers=self.HEADERS, subs=self.SUBS)
        self.assertEqual(self.resolved, [FILM_PAGE])
        self.play_file.assert_not_called()

    def test_the_version_that_suits_the_screen_is_asked_for_with_the_headers(self):
        self.patch('media_target_size', mock.Mock(return_value=(1366, 768)))
        self.stub._replay(self.film)
        self.assertEqual(self.picked, [(self.URL, self.HEADERS, (1366, 768))])

    def test_the_play_is_noted_and_nothing_else_is_kept_no_file_no_mark_no_new_episode(self):
        self.assertEqual((self.row()['plays'], self.row()['last_played']), (0, None))
        before = time.time()
        self.stub._replay(self.film)
        self.assertEqual(self.row()['plays'], 1)
        self.assertGreaterEqual(self.row()['last_played'], before)
        self.assertEqual(self.store.mark_of(self.film)['state'], 'seen')
        self.assertEqual(self.store.files_of(self.film), [])
        self.assertEqual(os.listdir(self.dir), [])
        self.assertEqual(len(self.store.episodes(self.film)), 1)

    def test_a_kept_way_is_not_searched_again(self):
        self.stub._replay(self.film)
        self.assertEqual(self.registry.asked, [])
        self.assertEqual(self.registry.refreshed, 0)

    def test_a_film_that_was_favourited_after_it_was_removed_is_found_on_the_providers_and_what_was_found_is_kept(self):
        self.forgotten()
        self.assertEqual(self.store.episodes(self.film), [])
        self.assertIsNone(self.stub._replay(self.film))
        self.assertEqual([a[:3] for a in self.registry.asked], [('find', 'one', 'Delta'), ('list', 'one', FILM_PAGE)])
        self.assertEqual(self.registry.refreshed, 1)  # plugins that were added or edited since the last pass are picked up
        self.assertEqual(self.kept(), ('one', FILM_PAGE, 'Delta (the site)'))
        episode, = self.store.episodes(self.film)
        self.assertIsNotNone(episode['played'])  # a film in Seen has been watched: tracked again it is not downloaded again
        self.assertEqual(self.resolved, [FILM_PAGE])
        self.assertEqual(self.row()['plays'], 1)
        self.assertEqual(self.store.mark_of(self.film)['state'], 'seen')

    def test_the_second_play_does_not_search_again(self):
        self.forgotten()
        self.stub._replay(self.film)
        self.registry.asked.clear()
        self.stub._replay(self.film)
        self.assertEqual(self.registry.asked, [])
        self.assertEqual(self.row()['plays'], 2)

    def test_a_film_no_source_has_says_so_and_is_not_played(self):
        self.forgotten()
        self.registry.providers['one'].module.find = lambda *a, **k: None
        with self.assertRaises(rt.NoProvider) as caught:
            self.stub._replay(self.film)
        self.assertEqual(str(caught.exception), 'No source has this film.')
        self.play.assert_not_called()
        self.assertEqual(self.row()['plays'], 0)

    def test_a_site_that_lists_nothing_for_it_says_so(self):
        self.forgotten()
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [])}, resolve=self.resolve)
        with self.assertRaises(rt.NoProvider) as caught:
            self.stub._replay(self.film)
        self.assertEqual(str(caught.exception), 'one lists nothing to play for this film.')

    def gone(self, how):
        if how == 'requests':
            error = Exception('404 Client Error: Not Found for url: https://site.example/x')
            error.response = types.SimpleNamespace(status_code=404)
            return error
        return urllib.error.HTTPError('https://site.example/x', 410 if how == 'urllib 410' else 404, 'Gone', {}, None)

    def check_the_page_is_found_again(self, how):
        moved = 'https://site.example/film/delta-2022-new/'
        answers = [self.gone(how), None]

        def resolve(episode):
            self.resolved.append(episode['id'])
            error = answers.pop(0)
            if error:
                raise error
            return {'video': {'url': self.URL, 'headers': dict(self.HEADERS)}, 'subs': []}
        self.registry.add('one', {'Delta': moved}, {moved: ('Delta (moved)', [dict(film_episode(), id=moved, ref=moved)])}, resolve=resolve)
        self.assertIsNone(self.stub._replay(self.film))
        self.assertEqual(self.resolved, [FILM_PAGE, moved])
        self.assertEqual(self.kept(), ('one', moved, 'Delta (moved)'))
        self.assertEqual([e['id'] for e in self.store.episodes(self.film)], [moved])
        self.assertEqual(self.play.call_count, 1)

    def test_a_page_the_site_no_longer_has_is_dropped_and_the_film_found_again_once_requests_404(self):
        self.check_the_page_is_found_again('requests')

    def test_a_page_the_site_no_longer_has_is_dropped_and_the_film_found_again_once_urllib_404(self):
        self.check_the_page_is_found_again('urllib 404')

    def test_a_page_the_site_no_longer_has_is_dropped_and_the_film_found_again_once_urllib_410(self):
        self.check_the_page_is_found_again('urllib 410')

    def test_a_site_that_says_it_is_gone_twice_is_asked_no_more_the_page_stays_dropped(self):
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [film_episode()])},
                          resolve=lambda e: (_ for _ in ()).throw(self.gone('urllib 404')))
        with self.assertRaises(urllib.error.HTTPError):
            self.stub._replay(self.film)
        self.assertEqual([a[0] for a in self.registry.asked], ['find', 'list'])  # found once, not again
        self.play.assert_not_called()

    def test_a_film_the_providers_cannot_find_again_leaves_the_page_dropped(self):
        self.registry.add('one', {}, {}, resolve=lambda e: (_ for _ in ()).throw(self.gone('urllib 404')))
        with self.assertRaises(rt.NoProvider):
            self.stub._replay(self.film)
        self.assertIsNone(self.store.db.one('SELECT page FROM lib_follow WHERE key = ?', (self.film,))['page'])

    def test_a_site_that_is_down_or_refuses_is_not_a_site_that_no_longer_has_the_page(self):
        for error in (urllib.error.HTTPError('https://site.example/x', 503, 'Down', {}, None),
                      urllib.error.HTTPError('https://site.example/x', 403, 'No', {}, None), ValueError('bad answer'), OSError('offline')):
            with self.subTest(error=repr(error)):
                self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [film_episode()])},
                                  resolve=lambda e, error=error: (_ for _ in ()).throw(error))
                self.registry.asked.clear()
                with self.assertRaises(type(error)):
                    self.stub._replay(self.film)
                self.assertEqual(self.registry.asked, [])
                self.assertEqual(self.kept(), ('one', FILM_PAGE, 'Delta (the site)'))
        self.play.assert_not_called()

    def test_a_source_that_only_downloads_cannot_play_a_film_from_the_site(self):
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [film_episode()])}, download=lambda *a: None)
        with self.assertRaises(ValueError) as caught:
            self.stub._replay(self.film)
        self.assertIn('cannot play one from the site', str(caught.exception))

    def test_a_source_that_is_gone_says_so(self):
        del self.registry.providers['one']
        with self.assertRaises(rt.NoProvider):
            self.stub._replay(self.film)

    def test_when_mpv_does_not_take_it_the_row_says_so_and_it_is_not_counted_as_played(self):
        self.play.return_value = False
        self.assertEqual(self.stub._replay(self.film), 'mpv would not play it (is it installed?)')
        self.assertEqual(self.row()['plays'], 0)

    def test_an_address_that_is_not_http_is_not_handed_to_mpv(self):
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [film_episode()])},
                          resolve=lambda e: {'video': {'url': 'file:///etc/passwd'}})
        self.assertEqual(self.stub._replay(self.film), 'The source gave an address that is not an http or https one.')
        self.play.assert_not_called()

    def test_a_title_that_is_no_favourite_or_not_known_is_not_played(self):
        self.store.clear_favourite(self.film)
        self.assertFalse(self.store.is_favourite(self.film))
        self.assertEqual(self.stub._replay(self.film), 'This film is not a favourite any more.')
        self.assertEqual(self.stub._replay('movie:99'), 'This film is not a favourite any more.')
        self.play.assert_not_called()

    def test_a_film_that_is_still_on_disk_is_played_from_the_file(self):
        path = os.path.join(self.dir, 'delta.mp4')
        open(path, 'wb').close()
        self.store.set_file(self.film, FILM_PAGE, path, [])
        self.assertIsNone(self.stub._replay(self.film))
        self.play_file.assert_called_once_with(path, 'Delta', stop_at_end=True)
        self.play.assert_not_called()
        self.assertEqual(self.resolved, [])
        self.assertEqual(self.row()['plays'], 1)

    def test_when_mpv_does_not_take_the_file_the_row_says_so_and_the_play_is_not_counted(self):
        path = os.path.join(self.dir, 'delta.mp4')
        open(path, 'wb').close()
        self.store.set_file(self.film, FILM_PAGE, path, [])
        self.play_file.return_value = False
        self.assertEqual(self.stub._replay(self.film), 'mpv would not play it (is it installed?)')
        self.assertEqual(self.row()['plays'], 0)

    def test_a_file_that_is_gone_from_the_disk_is_not_played_the_site_is(self):
        self.store.set_file(self.film, FILM_PAGE, os.path.join(self.dir, 'missing.mp4'), [])
        self.assertIsNone(self.stub._replay(self.film))
        self.play_file.assert_not_called()
        self.assertEqual(self.play.call_count, 1)

    # -- a provider that wants a browser window

    PLAYER = 'https://player.example/embed/abc'

    def browser(self, behave):
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [film_episode()])},
                          resolve=lambda e: {'browser': {'page': self.PLAYER, 'referer': FILM_PAGE}, 'subs': list(self.SUBS)})
        self.window = []

        def fake(request, cancelled=None, state=None, timeout=300, skip=None):
            self.window.append((request, cancelled))
            return behave(state)
        self.patch('catch_stream', fake)

    def test_a_player_that_needs_a_browser_gets_a_window_and_the_stream_it_asked_for_is_played(self):
        said = []

        def behave(state):
            for stage in ('starting', 'waiting'):
                state(stage)
                said.append(self.stub.library_replays[self.film])
            return {'url': self.URL, 'headers': {'Referer': self.PLAYER, 'User-Agent': 'UA of the window'}}
        self.browser(behave)
        self.assertIsNone(self.stub._replay(self.film))
        self.assertEqual(said, ['Opening the browser window\u2026', 'Waiting for you: press play in the browser window'])
        self.assertEqual(self.window[0][0]['page'], self.PLAYER)
        self.play.assert_called_once_with(self.URL.replace('master', 'best'), 'Delta',
                                          headers={'Referer': self.PLAYER, 'User-Agent': 'UA of the window'}, subs=self.SUBS)
        self.assertEqual(self.stub.library_replays[self.film], 'Looking\u2026')

    def test_a_window_that_is_closed_before_the_stream_appears_says_so_and_nothing_plays(self):
        def behave(_state):
            raise ValueError('The browser window was closed before the stream appeared.')
        self.browser(behave)
        with self.assertRaises(ValueError):
            self.stub._replay(self.film)
        self.play.assert_not_called()

    # -- the click: the thread and the row

    def click(self):
        self.assertTrue(self.stub.replay_favourite(self.film))

    def test_a_click_says_looking_at_once_and_the_row_is_remade(self):
        gate = threading.Event()
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [film_episode()])},
                          resolve=lambda e: gate.wait(5) and self.resolve(e))
        self.click()
        self.assertEqual(self.stub.library_replays[self.film], 'Looking\u2026')
        self.assertIn((self.stub._show_replay, (self.film,)), self.idle)
        gate.set()
        self.finish()

    def test_a_second_click_while_it_works_is_ignored(self):
        gate = threading.Event()
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [film_episode()])},
                          resolve=lambda e: gate.wait(5) and self.resolve(e))
        self.click()
        self.assertFalse(self.stub.replay_favourite(self.film))
        self.assertFalse(self.stub.replay_favourite(self.film))
        gate.set()
        self.finish()
        self.assertEqual(self.play.call_count, 1)

    def clicked_then_something_else(self, again):
        gate = threading.Event()
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [film_episode()])},
                          resolve=lambda e: gate.wait(5) and self.resolve(e))
        self.click()
        rt.PlayRequest()  # something else is played while the film is looked for
        if again:
            self.assertFalse(self.stub.replay_favourite(self.film))
        gate.set()
        self.finish()

    def test_it_is_not_played_over_something_clicked_after_it(self):
        self.clicked_then_something_else(again=False)
        self.play.assert_not_called()
        self.assertNotIn(self.film, self.stub.library_replays)
        self.stub.popup.hide.assert_not_called()
        self.assertEqual(self.row()['plays'], 0)

    def test_clicked_again_it_is_played_after_all(self):
        self.clicked_then_something_else(again=True)
        self.assertEqual(self.play.call_count, 1)
        self.assertEqual(self.row()['plays'], 1)

    def test_when_it_played_the_row_says_nothing_more_the_popup_goes_and_the_list_is_made_again(self):
        accordion = mock.Mock(dismissed_listbox=object())
        self.stub._media_accordion = accordion
        self.stub.popup.get_visible.return_value = True
        self.click()
        self.finish()
        self.assertNotIn(self.film, self.stub.library_replays)
        self.stub.popup.hide.assert_called_once_with()
        accordion.refresh_seen.assert_called_once_with()

    def test_when_it_failed_the_row_says_why_the_popup_stays_and_only_that_row_is_made_again(self):
        accordion = mock.Mock(dismissed_listbox=object())
        self.stub._media_accordion = accordion
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [film_episode()])},
                          resolve=lambda e: (_ for _ in ()).throw(ValueError('the site answered nonsense')))
        self.click()
        self.finish()
        self.assertEqual(self.stub.library_replays[self.film], 'the site answered nonsense')
        self.stub.popup.hide.assert_not_called()
        accordion.refresh_seen.assert_not_called()
        accordion.refresh_seen_row.assert_called_with(self.film)
        self.assertNotIn(self.film, self.stub._library_replaying)  # a click can try again
        self.assertEqual(self.row()['plays'], 0)

    def test_a_failure_logs_the_kind_of_error_and_nothing_of_the_address(self):
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [film_episode()])},
                          resolve=lambda e: (_ for _ in ()).throw(urllib.error.HTTPError('https://secret.example/tok?x=1', 503, 'Down', {}, None)))
        self.click()
        self.finish()
        self.assertTrue(any('HTTPError' in str(line) for line in self.logs), self.logs)
        self.assertFalse(any('secret.example' in str(line) for line in self.logs), self.logs)
        self.stub.note_request_failure.assert_called_once_with()

    def test_the_next_click_after_a_failure_tries_again_and_a_success_clears_the_sentence(self):
        answers = [ValueError('first it fails'), None]

        def resolve(episode):
            error = answers.pop(0)
            if error:
                raise error
            return self.resolve(episode)
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [film_episode()])}, resolve=resolve)
        self.click()
        self.finish()
        self.assertEqual(self.stub.library_replays[self.film], 'first it fails')
        self.click()
        self.assertEqual(self.stub.library_replays[self.film], 'Looking\u2026')
        self.finish()
        self.assertNotIn(self.film, self.stub.library_replays)
        self.assertEqual(self.play.call_count, 1)

    def test_a_bug_in_a_plugin_is_one_sentence_on_the_row_not_a_crash(self):
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [film_episode()])},
                          resolve=lambda e: 1 / 0)
        self.click()
        self.finish()
        self.assertIn('ZeroDivisionError', self.stub.library_replays[self.film])


class TestWatchingNow(FollowingCase):
    """docs/FAVOURITES-PLAN.md, F3: a middle click on a title of Find plays it from its site without tracking it: a film, or the
    first episode of a show as a preview. `play_stream` and the version pick are mocks here (their real runs are in test_playback
    and `TestWatchingNowInARealMpv`)."""

    URL = 'https://cdn.example/delta/master.m3u8'
    HEADERS = {'Referer': 'https://embed.example/', 'User-Agent': 'UA'}
    SUBS = [{'url': 'https://cdn.example/ro.vtt', 'ext': '.vtt', 'lang': 'ro'}]
    ECHO = [site_episode(2, 1), site_episode(1, 3), site_episode(0, 1, 'A special'), site_episode(1, 2), site_episode(1, 10)]

    def setUp(self):
        super().setUp()
        self.resolved = []
        self.film = self.in_find('movie', 4, 'Delta')
        self.show = self.in_find('tv', 5, 'Echo')
        self.registry.add('one', {'Delta': FILM_PAGE, 'Echo': ECHO_PAGE},
                          {FILM_PAGE: ('Delta (the site)', [film_episode()]), ECHO_PAGE: ('Echo (the site)', list(self.ECHO))},
                          resolve=self.resolve)
        self.play = self.patch('play_stream', mock.Mock(return_value=True))
        self.patch('variant_to_play', mock.Mock(side_effect=lambda url, headers=None, screen=None: url.replace('master', 'best')))
        self.registry.asked.clear()
        self.before = self.snapshot()

    def patch(self, name, value):
        patcher = mock.patch.object(rt, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def in_find(self, kind, ident, name):
        """A title that is listed in Find: in a catalog, with no mark."""
        parsed = rt.parse_result(result(kind, ident, name, date='2020-01-01'))
        self.store.upsert_titles([parsed], 1.0)
        self.store.replace_catalog(f'list:{ident}', 'A list', [parsed], 1.0)
        return f'{kind}:{ident}'

    def snapshot(self):
        """Every row of every table of the library: what a watch now must leave as it found it."""
        tables = [r['name'] for r in self.db.all("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        return {name: [tuple(r) for r in self.db.all(f'SELECT * FROM {name}')] for name in tables}

    def resolve(self, episode):
        self.resolved.append(episode['id'])
        return {'video': {'url': self.URL, 'headers': dict(self.HEADERS)}, 'subs': list(self.SUBS)}

    def still_in_find(self, key):
        return key in [row['key'] for row in self.store.discover([f'list:{key.split(":")[1]}'])]

    def finish(self):
        """The thread's end (it is handed to the main loop, which here is `run_idle`)."""
        end = time.time() + 5
        while time.time() < end and not any(function == self.stub._watch_now_ended for function, _args in self.idle):
            time.sleep(0.01)
        self.assertTrue(any(function == self.stub._watch_now_ended for function, _args in self.idle), 'the thread did not end')
        self.run_idle()

    # -- what is played

    def test_a_film_is_played_from_the_site_from_what_the_provider_gives_now(self):
        self.assertIsNone(self.stub._watch_now_play(self.film))
        self.play.assert_called_once_with(self.URL.replace('master', 'best'), 'Delta', headers=self.HEADERS, subs=self.SUBS)
        self.assertEqual(self.resolved, [FILM_PAGE])
        self.assertEqual(self.registry.asked, [('find', 'one', 'Delta', '2020', None, 'movie', 4), ('list', 'one', FILM_PAGE)])

    def test_a_show_plays_its_first_episode_whatever_order_the_site_lists_them_in_and_no_special(self):
        self.assertIsNone(self.stub._watch_now_play(self.show))
        self.assertEqual(self.resolved, [self.ECHO[3]['id']])  # season 1, episode 2: season 0 is a special, and 1x3 and 1x10 are later
        self.play.assert_called_once_with(self.URL.replace('master', 'best'), 'Echo \u00b7 S01E02 Episode 2', headers=self.HEADERS, subs=self.SUBS)
        self.assertEqual(self.play.call_count, 1)  # one episode alone, no playlist

    def test_the_same_episode_is_chosen_whichever_way_round_the_site_lists_them(self):
        for listed in (self.ECHO, list(reversed(self.ECHO))):
            self.resolved.clear()
            self.registry.add('one', {'Echo': ECHO_PAGE}, {ECHO_PAGE: ('Echo (the site)', listed)}, resolve=self.resolve)
            self.stub._watch_now_play(self.show)
            self.assertEqual(self.resolved, [self.ECHO[3]['id']])

    def test_a_film_is_named_by_its_name_alone_even_when_the_site_gives_its_episode_a_date(self):
        dated = {**film_episode(), 'date': '2022-05-01'}
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [dated])}, resolve=self.resolve)
        self.stub._watch_now_play(self.film)
        self.assertEqual(self.play.call_args.args[1], 'Delta')

    def test_the_version_that_suits_the_screen_is_asked_for_with_the_headers(self):
        picked = self.patch('variant_to_play', mock.Mock(return_value='https://cdn.example/delta/best.m3u8'))
        self.patch('media_target_size', mock.Mock(return_value=(1366, 768)))
        self.stub._watch_now_play(self.film)
        picked.assert_called_once_with(self.URL, self.HEADERS, (1366, 768))

    def test_nothing_is_marked_stored_or_downloaded_and_the_title_stays_in_find(self):
        for key in (self.film, self.show):
            self.stub._watch_now_play(key)
            self.assertIsNone(self.store.mark_of(key))
            self.assertEqual(self.store.episodes(key), [])
            self.assertFalse(self.store.page_title(key))
            self.assertTrue(self.still_in_find(key), key)
        self.assertEqual(self.snapshot(), self.before)
        self.assertEqual(os.listdir(self.dir), [])
        self.assertEqual(self.queue.states(), {})

    def test_what_the_site_lists_is_not_kept_for_a_later_play_it_is_asked_again(self):
        self.stub._watch_now_play(self.film)
        self.stub._watch_now_play(self.film)
        self.assertEqual([a[0] for a in self.registry.asked], ['find', 'list', 'find', 'list'])
        self.assertEqual(self.resolved, [FILM_PAGE, FILM_PAGE])

    # -- when it cannot be played

    def test_a_film_no_source_has_says_so_and_is_not_played(self):
        self.registry.providers['one'].module.find = lambda *a, **k: None
        with self.assertRaises(rt.NoProvider) as caught:
            self.stub._watch_now_play(self.film)
        self.assertEqual(str(caught.exception), 'No source has this film.')
        self.play.assert_not_called()

    def test_a_show_no_source_has_says_so(self):
        self.registry.providers['one'].module.find = lambda *a, **k: None
        with self.assertRaises(rt.NoProvider) as caught:
            self.stub._watch_now_play(self.show)
        self.assertEqual(str(caught.exception), 'No source has this series.')

    def test_a_site_that_lists_nothing_to_play_says_so(self):
        self.registry.add('one', {'Delta': FILM_PAGE, 'Echo': ECHO_PAGE}, {FILM_PAGE: ('Delta', []), ECHO_PAGE: ('Echo', [site_episode(0, 1)])},
                          resolve=self.resolve)
        for key, words in ((self.film, 'film'), (self.show, 'series')):  # (a show that has only specials has nothing to preview)
            with self.assertRaises(rt.NoProvider) as caught:
                self.stub._watch_now_play(key)
            self.assertEqual(str(caught.exception), f'one lists nothing to play for this {words}.')
        self.play.assert_not_called()

    def test_a_source_that_only_downloads_cannot_play_from_the_site(self):
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta', [film_episode()])}, download=lambda *a: None)
        with self.assertRaises(ValueError) as caught:
            self.stub._watch_now_play(self.film)
        self.assertIn('cannot play one from the site', str(caught.exception))

    def test_when_mpv_does_not_take_it_the_row_says_so(self):
        self.play.return_value = False
        self.assertEqual(self.stub._watch_now_play(self.film), 'mpv would not play it (is it installed?)')

    def test_an_address_that_is_not_http_is_not_handed_to_mpv(self):
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta', [film_episode()])},
                          resolve=lambda e: {'video': {'url': 'file:///etc/passwd'}})
        self.assertEqual(self.stub._watch_now_play(self.film), 'The source gave an address that is not an http or https one.')
        self.play.assert_not_called()

    def test_a_title_that_is_not_known_is_not_played(self):
        self.assertEqual(self.stub._watch_now_play('movie:999'), 'This title is not on the list any more.')
        self.play.assert_not_called()

    # -- a provider that wants a browser window

    PLAYER = 'https://player.example/embed/abc'

    def browser(self, behave):
        self.registry.add('one', {'Delta': FILM_PAGE, 'Echo': ECHO_PAGE},
                          {FILM_PAGE: ('Delta', [film_episode()]), ECHO_PAGE: ('Echo', list(self.ECHO))},
                          resolve=lambda e: {'browser': {'page': self.PLAYER, 'referer': FILM_PAGE}, 'subs': list(self.SUBS)})
        self.window = []

        def fake(request, cancelled=None, state=None, timeout=300, skip=None):
            self.window.append((request, cancelled))
            return behave(state)
        self.patch('catch_stream', fake)

    def test_a_player_that_needs_a_browser_gets_a_window_and_the_stream_it_asked_for_is_played_and_nothing_is_kept(self):
        said = []

        def behave(state):
            for stage in ('starting', 'waiting'):
                state(stage)
                said.append(self.stub.library_watch_now[self.show])
            return {'url': self.URL, 'headers': {'Referer': self.PLAYER, 'User-Agent': 'UA of the window'}}
        self.browser(behave)
        self.assertIsNone(self.stub._watch_now_play(self.show))
        self.assertEqual(said, ['Opening the browser window\u2026', 'Waiting for you: press play in the browser window'])
        self.assertEqual(self.window[0][0]['page'], self.PLAYER)
        self.play.assert_called_once_with(self.URL.replace('master', 'best'), 'Echo \u00b7 S01E02 Episode 2',
                                          headers={'Referer': self.PLAYER, 'User-Agent': 'UA of the window'}, subs=self.SUBS)
        self.assertEqual(self.stub.library_watch_now[self.show], 'Looking\u2026')
        self.assertEqual(self.snapshot(), self.before)

    def test_a_window_that_is_closed_before_the_stream_appears_says_so_and_nothing_plays(self):
        def behave(_state):
            raise ValueError('The browser window was closed before the stream appeared.')
        self.browser(behave)
        with self.assertRaises(ValueError):
            self.stub._watch_now_play(self.film)
        self.play.assert_not_called()

    # -- the middle click: the thread and the row

    def click(self, key=None):
        self.assertTrue(self.stub.watch_now(key or self.film))

    def test_a_click_says_looking_at_once_and_the_row_is_remade(self):
        gate = threading.Event()
        self.registry.providers['one'].resolve = lambda e: gate.wait(5) and self.resolve(e)
        self.click()
        self.assertEqual(self.stub.library_watch_now[self.film], 'Looking\u2026')
        self.assertIn((self.stub._show_watch_now, (self.film,)), self.idle)
        gate.set()
        self.finish()

    def two_titles_looked_for(self, *clicks):
        gate = threading.Event()
        self.registry.providers['one'].resolve = lambda e: gate.wait(5) and self.resolve(e)
        answers = [self.stub.watch_now(key) for key in clicks]
        gate.set()
        end = time.time() + 5
        while time.time() < end and sum(f == self.stub._watch_now_ended for f, _a in self.idle) < 2:
            time.sleep(0.01)
        self.run_idle()
        return answers

    def test_a_second_click_while_it_works_is_ignored_and_the_title_clicked_last_is_the_one_played(self):
        self.assertEqual(self.two_titles_looked_for(self.film, self.film, self.show), [True, False, True])  # (each title has its own thread)
        self.assertEqual(sorted(a[2] for a in self.registry.asked if a[0] == 'find'), ['Delta', 'Echo'])
        self.assertEqual(self.play.call_count, 1)
        self.assertTrue(self.play.call_args.args[1].startswith('Echo'))
        self.assertEqual(self.stub.library_watch_now, {})

    def test_a_title_clicked_again_is_the_latest_click_again(self):
        self.two_titles_looked_for(self.film, self.show, self.film)
        self.assertEqual(self.play.call_count, 1)
        self.assertTrue(self.play.call_args.args[1].startswith('Delta'))

    def test_when_it_played_the_row_says_nothing_more_and_the_popup_goes(self):
        accordion = mock.Mock(discover_listbox=object())
        self.stub._media_accordion = accordion
        self.click()
        self.finish()
        self.assertNotIn(self.film, self.stub.library_watch_now)
        self.assertNotIn(self.film, self.stub._library_watching_now)
        self.stub.popup.hide.assert_called_once_with()
        accordion.refresh_find_row.assert_called_with(self.film)
        self.assertEqual(self.snapshot(), self.before)

    def test_when_it_failed_the_row_says_why_the_popup_stays_and_a_click_can_try_again(self):
        accordion = mock.Mock(discover_listbox=object())
        self.stub._media_accordion = accordion
        self.registry.providers['one'].module.find = lambda *a, **k: None
        self.click()
        self.finish()
        self.assertEqual(self.stub.library_watch_now[self.film], 'No source has this film.')
        self.stub.popup.hide.assert_not_called()
        accordion.refresh_find_row.assert_called_with(self.film)
        self.assertNotIn(self.film, self.stub._library_watching_now)
        self.assertEqual(self.snapshot(), self.before)

    def test_a_failure_logs_the_kind_of_error_and_nothing_of_the_address(self):
        self.registry.providers['one'].resolve = lambda e: (_ for _ in ()).throw(RuntimeError('GET https://secret.example/tok?x=1 failed'))
        self.click()
        self.finish()
        self.assertTrue(any('RuntimeError' in str(line) for line in self.logs), self.logs)
        self.assertFalse(any('secret.example' in str(line) for line in self.logs), self.logs)
        self.stub.note_request_failure.assert_called_once_with()

    def test_the_next_click_after_a_failure_tries_again_and_a_success_clears_the_sentence(self):
        answers = [ValueError('first it fails'), None]

        def resolve(episode):
            error = answers.pop(0)
            if error:
                raise error
            return self.resolve(episode)
        self.registry.providers['one'].resolve = resolve
        self.click()
        self.finish()
        self.assertEqual(self.stub.library_watch_now[self.film], 'first it fails')
        self.click()
        self.assertEqual(self.stub.library_watch_now[self.film], 'Looking\u2026')
        self.finish()
        self.assertNotIn(self.film, self.stub.library_watch_now)
        self.assertEqual(self.play.call_count, 1)

    def test_a_bug_in_a_plugin_is_one_sentence_on_the_row_not_a_crash(self):
        self.registry.providers['one'].resolve = lambda e: 1 / 0
        self.click()
        self.finish()
        self.assertIn('ZeroDivisionError', self.stub.library_watch_now[self.film])

    def test_a_failure_sentence_is_forgotten_when_the_popup_is_built_again_and_a_title_still_being_looked_for_keeps_its_words(self):
        self.stub.library_watch_now.update({self.film: 'No source has this film.', self.show: 'Looking\u2026'})
        self.stub._library_watching_now.add(self.show)
        self.stub.forget_watch_now_failures()
        self.assertEqual(self.stub.library_watch_now, {self.show: 'Looking\u2026'})

    def test_the_words_of_a_favourites_replay_and_of_a_watch_now_are_kept_apart(self):
        self.click()
        self.finish()
        self.assertEqual(self.stub.library_replays, {})
        self.assertEqual(self.stub._library_replaying, set())


@unittest.skipUnless(shutil.which('mpv') and shutil.which('ffmpeg'), 'mpv and ffmpeg are not installed')
class TestReplayingInARealMpv(FollowingCase):
    """The whole way with nothing of it mocked but the provider: a favourite whose provider gives a master playlist that is
    served only to the right headers is played in a real mpv, the version the screen needs, with its subtitle."""

    REFERER, AGENT, TOKEN = (test_playback.TestPlayStreamInARealMpv.REFERER, test_playback.TestPlayStreamInARealMpv.AGENT,
                             test_playback.TestPlayStreamInARealMpv.TOKEN)
    property = test_playback.TestPlayStreamInARealMpv.property
    subtitle_addresses = test_playback.TestPlayStreamInARealMpv.subtitle_addresses

    @classmethod
    def setUpClass(cls):
        test_playback.TestPlayStreamInARealMpv.setUpClass.__func__(cls)

    def setUp(self):
        super().setUp()
        test_playback.TestPlayStreamInARealMpv.setUp(self)  # the mpv, the socket, the requests the server has seen
        self.film = self.track('movie', 4, 'Delta')
        headers = {'Referer': self.REFERER, 'User-Agent': self.AGENT, 'X-Token': self.TOKEN}
        self.registry.add('one', {'Delta': FILM_PAGE}, {FILM_PAGE: ('Delta (the site)', [film_episode()])},
                          resolve=lambda e: {'video': {'url': self.base + '/master.m3u8', 'headers': headers},
                                             'subs': [{'url': self.base + '/ro.vtt', 'ext': '.vtt', 'lang': 'ro'}]})
        self.store.merge_episodes(self.film, rt.episode_rows([film_episode()]))
        self.store.mark_watched(self.film, FILM_PAGE, 10.0)
        self.store.mark(self.film, 'seen', 20.0)
        self.store.set_favourite(self.film, 30.0)

    def test_a_favourite_is_played_from_the_site_in_mpv(self):
        self.assertIsNone(self.stub._replay(self.film))
        self.assertTrue(wait_until(lambda: self.property('duration'), 8), self.requests)
        self.assertAlmostEqual(self.property('duration'), 4, delta=1)
        self.assertEqual(self.property('media-title'), 'Delta')
        self.assertEqual(self.property('file-local-options/keep-open'), 'always')
        self.assertTrue(wait_until(lambda: self.subtitle_addresses(), 8))  # (mpv adds the track a moment after the duration is known)
        self.assertEqual(self.subtitle_addresses(), [self.base + '/ro.vtt'])
        paths = [path for path, _headers in self.requests]
        self.assertEqual(paths.count('/master.m3u8'), 1)  # read by us for the version: mpv is given the version's address
        self.assertIn('/index.m3u8', paths)
        for path, headers in self.requests:
            self.assertEqual((headers.get('Referer'), headers.get('User-Agent'), headers.get('X-Token')),
                             (self.REFERER, self.AGENT, self.TOKEN), path)
        self.assertEqual(self.store.favourites('seen')[0]['plays'], 1)
        self.assertEqual(self.store.mark_of(self.film)['state'], 'seen')
        self.assertEqual(os.listdir(self.dir), [])  # nothing was saved


@unittest.skipUnless(shutil.which('mpv') and shutil.which('ffmpeg'), 'mpv and ffmpeg are not installed')
class TestWatchingNowInARealMpv(FollowingCase):
    """F3 with nothing mocked but the provider: a show of Find, whose provider lists its episodes in no order and gives a master
    playlist that is served only to the right headers, plays its first episode in a real mpv, with its subtitle, and nothing
    of it is kept."""

    REFERER, AGENT, TOKEN = (test_playback.TestPlayStreamInARealMpv.REFERER, test_playback.TestPlayStreamInARealMpv.AGENT,
                             test_playback.TestPlayStreamInARealMpv.TOKEN)
    property = test_playback.TestPlayStreamInARealMpv.property
    subtitle_addresses = test_playback.TestPlayStreamInARealMpv.subtitle_addresses

    @classmethod
    def setUpClass(cls):
        test_playback.TestPlayStreamInARealMpv.setUpClass.__func__(cls)

    def setUp(self):
        super().setUp()
        test_playback.TestPlayStreamInARealMpv.setUp(self)  # the mpv, the socket, the requests the server has seen
        parsed = rt.parse_result(result('tv', 5, 'Echo', date='2020-01-01'))
        self.store.upsert_titles([parsed], 1.0)
        self.store.replace_catalog('trending', 'Trending', [parsed], 1.0)
        headers = {'Referer': self.REFERER, 'User-Agent': self.AGENT, 'X-Token': self.TOKEN}
        episodes = [site_episode(2, 1), site_episode(1, 2), site_episode(0, 1), site_episode(1, 1)]
        self.first = episodes[3]['id']
        self.asked = []

        def resolve(episode):
            self.asked.append(episode['id'])
            return {'video': {'url': self.base + ('/master.m3u8' if episode['id'] == self.first else '/not-this-one.m3u8'),
                              'headers': headers},
                    'subs': [{'url': self.base + '/ro.vtt', 'ext': '.vtt', 'lang': 'ro'}]}
        self.registry.add('one', {'Echo': ECHO_PAGE}, {ECHO_PAGE: ('Echo (the site)', episodes)}, resolve=resolve)
        self.before = {name: [tuple(r) for r in self.db.all(f'SELECT * FROM {name}')]
                       for name in ('lib_titles', 'lib_marks', 'lib_follow', 'lib_episodes', 'lib_favourites')}

    def test_the_first_episode_of_a_show_is_previewed_from_the_site_in_mpv_and_nothing_is_kept(self):
        self.assertIsNone(self.stub._watch_now_play('tv:5'))
        self.assertTrue(wait_until(lambda: self.property('duration'), 8), self.requests)
        self.assertAlmostEqual(self.property('duration'), 4, delta=1)
        self.assertEqual(self.property('media-title'), 'Echo \u00b7 S01E01 Episode 1')
        self.assertEqual(self.property('file-local-options/keep-open'), 'always')
        self.assertTrue(wait_until(lambda: self.subtitle_addresses(), 8))
        self.assertEqual(self.subtitle_addresses(), [self.base + '/ro.vtt'])
        self.assertEqual(self.asked, [self.first])  # one episode asked of the provider
        for path, headers in self.requests:
            self.assertEqual((headers.get('Referer'), headers.get('User-Agent'), headers.get('X-Token')),
                             (self.REFERER, self.AGENT, self.TOKEN), path)
        self.assertEqual(self.property('playlist-count'), 1)  # no playlist behind it
        after = {name: [tuple(r) for r in self.db.all(f'SELECT * FROM {name}')] for name in self.before}
        self.assertEqual(after, self.before)
        self.assertEqual(os.listdir(self.dir), [])  # nothing was saved


class TestStopAndStart(Episodes):
    def test_stopping_sends_the_title_to_seen_stops_its_downloads_and_keeps_its_episodes_and_files(self):
        self.store.clear_favourite(self.echo)  # (a favourite loses its files, see TestTheHeartOfAShow)
        self.have(1)
        with mock.patch.object(self.stub.library_queue, 'cancel_group') as cancel:
            self.stub.library_stop(self.echo)
        cancel.assert_called_once_with(self.echo)
        self.assertEqual(self.store.mark_of(self.echo)['state'], 'seen')
        self.assertEqual(len(self.store.episodes(self.echo)), 3)
        self.assertTrue(self.store.episode(self.echo, self.ident(1))['video'])

    def test_tracking_it_again_goes_on_where_it_was(self):
        self.store.mark_watched(self.echo, self.ident(1), 1.0)
        self.stub.library_stop(self.echo)
        self.stub.library_choose(self.echo)
        self.assertEqual(self.store.counts(self.echo), (2, 0, 3))

    def test_choosing_a_title_looks_for_it_at_once(self):
        self.stub.start_library_follow = mock.Mock()
        self.stub.library_choose(self.echo)
        self.stub.start_library_follow.assert_called_once_with()

    def test_a_start_skips_what_is_before_it_and_replans_the_downloads(self):
        self.settings['ahead'] = 1
        with mock.patch.object(self.stub.library_queue, 'enqueue') as enqueue:
            self.assertTrue(self.stub.library_set_start(self.echo, (1, 3)))
            deadline = time.time() + 10
            while not enqueue.called and time.time() < deadline:
                time.sleep(0.01)
        self.assertEqual([job.key for job in enqueue.call_args.args[0]], [(self.echo, self.ident(3))])
        self.assertEqual(self.store.mark_of(self.echo)['start'], (1, 3))
        self.assertIn((self.stub._refresh_library_rows, (True,)), self.idle)

    def test_the_beginning_gives_back_what_was_skipped(self):
        self.stub.library_set_start(self.echo, (1, 3))
        self.stub.library_set_start(self.echo, None)
        self.assertEqual(self.store.counts(self.echo)[0], 3)

    def test_a_start_on_a_title_that_is_not_tracked_is_refused(self):
        self.stub.library_stop(self.echo)
        self.assertFalse(self.stub.library_set_start(self.echo, (1, 3)))


class TestAPlayerThatNeedsABrowser(Episodes):
    """A provider answers resolve() with a request for a browser window (BROWSER-STREAM-PLAN.md, S4); `catch_stream` is the
    window's stand-in here (its real run, in a real browser, is test_browsercatch)."""

    PLAYER = 'https://player.example/embed/abc'
    FILM = 'https://site.example/film/echo/'

    def setUp(self):
        super().setUp()
        self.window = []  # what each call to catch_stream was given
        self.registry.providers['one'].resolve = lambda e: {'browser': {'page': self.PLAYER, 'referer': self.FILM},
                                                            'subs': [{'url': self.site.base + '/1.srt', 'ext': '.srt', 'lang': 'ro'}]}
        self.site.files['/1.srt'] = b'1\n00:00:01,000 --> 00:00:02,000\nHi\n'
        self.sent = {'User-Agent': 'UA of the window', 'Referer': self.PLAYER}

    def catch_with(self, behave):
        def fake(request, cancelled=None, state=None, timeout=300, skip=None):
            self.window.append((request, cancelled, state))
            return behave(request, cancelled, state)
        patcher = mock.patch.object(rt, 'catch_stream', fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def stream(self, number=1):
        return lambda request, cancelled, state: {'url': self.site.base + f'/{number}.mp4', 'headers': dict(self.sent)}

    def row(self):
        return self.stub.library_row_view(self.echo, self.store.watch_counts()[self.echo])

    def test_the_stream_the_window_got_is_downloaded_like_any_other(self):
        self.catch_with(self.stream())
        self.run_job(1)
        request = self.window[0][0]
        self.assertEqual((request['page'], request['referer'], request['match']), (self.PLAYER, self.FILM, r'\.m3u8'))
        self.assertEqual(self.stub.library_queue.states(), {})
        got = self.store.episode(self.echo, self.ident(1))
        self.assertEqual(got['video'], self.path(1))
        with open(self.path(1), 'rb') as f:
            self.assertEqual(f.read(), b'video-1')
        self.assertEqual(got['subs_files'], [self.path(1)[:-4] + '.ro.srt'])  # the subtitles the provider named came with it

    def test_the_headers_the_window_sent_go_with_the_download(self):
        self.catch_with(self.stream())
        with mock.patch.object(rt, 'download_episode', wraps=rt.download_episode) as download:
            self.run_job(1)
        files = download.call_args.args[1]
        self.assertEqual(files['video']['headers'], self.sent)
        self.assertEqual(files['video']['url'], self.site.base + '/1.mp4')

    def test_the_extension_the_provider_asks_for_is_the_one_the_download_is_made_with(self):
        self.registry.providers['one'].resolve = lambda e: {'browser': {'page': self.PLAYER, 'ext': '.ts'}, 'subs': []}
        self.catch_with(lambda request, cancelled, state: {'url': 'https://cdn.example/a.m3u8', 'headers': dict(self.sent)})
        with mock.patch.object(rt, 'download_episode', side_effect=ValueError('stop here')) as download:
            self.run_job(1)
        self.assertEqual(download.call_args.args[1]['video']['ext'], '.ts')
        self.assertTrue(download.call_args.args[0]['video'].endswith('.ts'))  # and the file it is to be saved as
        self.registry.providers['one'].resolve = lambda e: {'browser': {'page': self.PLAYER}, 'subs': []}  # asking for nothing: HLS's default
        with mock.patch.object(rt, 'download_episode', side_effect=ValueError('stop here')) as download:
            self.run_job(1)
        self.assertEqual(download.call_args.args[1]['video']['ext'], '.mkv')

    def test_the_row_says_what_the_window_waits_for_and_goes_back_to_the_percent_after(self):
        reached, release, seen = threading.Event(), threading.Event(), {}

        def behave(request, cancelled, state):
            state('starting')
            seen['starting'] = self.row()[2]
            state('waiting')
            reached.set()
            self.assertTrue(release.wait(15))
            return {'url': self.site.base + '/1.mp4', 'headers': dict(self.sent)}
        self.catch_with(behave)
        self.stub.library_queue.enqueue([self.stub._library_job(self.echo, self.ident(1))])
        self.assertTrue(reached.wait(15))
        name, text, stats, tooltip, color = self.row()
        self.assertEqual((seen['starting'], stats, color), ('opening browser', 'press play', 'busy'))
        self.assertIn('Waiting for the browser: press play in its window', tooltip)
        self.assertEqual(self.stub.library_queue.state((self.echo, self.ident(1)))['browser'], 'waiting')
        release.set()
        self.settle()
        self.assertEqual(self.stub.library_queue.states(), {})
        self.assertEqual(self.row()[2], 'ready')

    def test_cancelling_while_the_window_waits_closes_it_and_leaves_nothing_behind(self):
        waiting, closed = threading.Event(), threading.Event()

        def behave(request, cancelled, state):
            state('waiting')
            waiting.set()
            for _ in range(300):
                if cancelled():
                    closed.set()
                    raise ValueError('The download was cancelled while the browser waited for the stream.')
                time.sleep(0.05)
            raise AssertionError('never cancelled')
        self.catch_with(behave)
        self.stub.library_queue.enqueue([self.stub._library_job(self.echo, self.ident(1))])
        self.assertTrue(waiting.wait(15))
        self.assertTrue(self.stub.library_queue.cancel_group(self.echo, wait=10))
        self.assertTrue(closed.is_set())
        self.assertEqual(self.stub.library_queue.states(), {})  # a cancel is no failure
        self.assertIsNone(self.store.episode(self.echo, self.ident(1))['video'])
        self.assertEqual(os.listdir(self.dir), [])  # no file, no folder
        self.assertEqual(self.stub._library_by_hand, set())  # and nothing waits for a click

    def test_a_window_that_was_not_used_fails_in_a_sentence_and_the_next_plan_does_not_open_it_again(self):
        def closed(request, cancelled, state):
            raise ValueError('The browser window was closed before the stream appeared.')
        self.catch_with(closed)
        self.run_job(1)
        state = self.stub.library_queue.state((self.echo, self.ident(1)))
        self.assertEqual((state['state'], state['error']), ('failed', 'The browser window was closed before the stream appeared.'))
        self.assertIsNone(self.store.episode(self.echo, self.ident(1))['video'])
        self.settings['ahead'] = 1
        with mock.patch.object(self.stub.library_queue, 'enqueue') as enqueue:
            self.stub._plan_library_downloads()
        enqueue.assert_not_called()  # the plan runs at every check: it would open a window every time
        tooltip = self.row()[3]
        self.assertIn('Download failed: The browser window was closed before the stream appeared. (not tried again by itself; a click plays it from the site)', tooltip)
        self.assertEqual(len(self.window), 1)

    def test_a_download_that_works_later_leaves_nothing_waiting_for_a_click(self):
        def behave(request, cancelled, state):
            if not self.stub._library_by_hand and not marks:
                marks.append(1)
                raise ValueError('Nothing played within 5 minutes, so the browser window was closed.')
            return {'url': self.site.base + '/1.mp4', 'headers': dict(self.sent)}
        marks = []
        self.catch_with(behave)
        self.run_job(1)
        self.assertEqual(self.stub._library_by_hand, {(self.echo, self.ident(1))})
        self.run_job(1)
        self.assertEqual(self.stub._library_by_hand, set())
        self.assertTrue(os.path.exists(self.path(1)))
        self.assertEqual(self.stub.library_queue.states(), {})

    def test_the_job_says_the_window_is_over_whatever_came_of_it(self):
        for behave in (lambda request, cancelled, state: {'url': 'https://cdn.example/a.m3u8', 'headers': {}},
                       mock.Mock(side_effect=ValueError('The browser window was closed before the stream appeared.'))):
            self.catch_with(behave)
            control = mock.Mock()
            control.cancelled.return_value = False
            try:
                self.stub._library_files_from_browser(self.echo, self.ident(1), {'page': self.PLAYER, 'match': r'\.m3u8', 'subs': []}, control)
            except ValueError:
                pass
            self.assertEqual(control.set.call_args_list[-1], mock.call(browser=None))  # the row shows the percent again

    def test_the_other_episodes_wait_their_turn_and_are_not_held_back_for_good(self):
        def closed_then_stream(request, cancelled, state):
            if len(self.window) == 1:
                raise ValueError('The browser window was closed before the stream appeared.')
            return {'url': self.site.base + '/2.mp4', 'headers': dict(self.sent)}
        self.catch_with(closed_then_stream)
        self.stub.library_queue.enqueue([self.stub._library_job(self.echo, self.ident(1)), self.stub._library_job(self.echo, self.ident(2))])
        self.settle()
        self.assertEqual(self.stub.library_queue.state((self.echo, self.ident(1)))['state'], 'failed')
        self.assertIsNone(self.stub.library_queue.state((self.echo, self.ident(2))))
        self.assertTrue(self.store.episode(self.echo, self.ident(2))['video'])

    def test_stopping_to_track_the_title_forgets_what_waited_for_a_click(self):
        self.stub._library_by_hand.update({(self.echo, self.ident(1)), ('movie:4', 'x')})
        self.stub.library_stop(self.echo)
        self.assertEqual(self.stub._library_by_hand, {('movie:4', 'x')})

    def test_a_download_that_fails_for_any_other_reason_is_retried_by_the_next_plan_as_before(self):
        self.registry.providers['one'].resolve = lambda e: {'video': {'url': self.site.base + '/missing.mp4', 'ext': '.mp4'}, 'subs': []}
        self.run_job(1)
        self.assertEqual(self.stub.library_queue.state((self.echo, self.ident(1)))['state'], 'failed')
        self.assertEqual(self.stub._library_by_hand, set())
        self.settings['ahead'] = 1
        with mock.patch.object(self.stub.library_queue, 'enqueue') as enqueue:
            self.stub._plan_library_downloads()
        self.assertEqual([job.key for job in enqueue.call_args.args[0]], [(self.echo, self.ident(1))])
        self.assertNotIn('click to try again', self.row()[3])

    def test_a_provider_that_gives_neither_a_video_nor_a_browser_fails_the_download_with_its_own_sentence(self):
        self.registry.providers['one'].resolve = lambda e: {'subs': []}
        self.run_job(1)
        error = self.stub.library_queue.state((self.echo, self.ident(1)))['error']
        self.assertIn("'video'", error)
        self.assertIn("'browser'", error)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg is not installed')
class TestTheWholeWayWithARealWindow(Episodes):
    """The provider's request, a real headless Chromium that presses play on a player page, and a real ffmpeg download of an HLS
    stream that is served only to a client that sends what the window sent (its Referer, its Origin and its User-Agent)."""

    def setUp(self):
        if not chromium_available():
            self.skipTest('Playwright and its Chromium are needed for a real window')
        super().setUp()
        self.hls = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.hls, ignore_errors=True)
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=duration=4:size=160x90:rate=10',
                        '-f', 'lavfi', '-i', 'sine=frequency=440:duration=4', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
                        '-g', '10', '-c:a', 'aac', '-shortest', '-f', 'hls', '-hls_time', '2', '-hls_list_size', '0',
                        '-hls_playlist_type', 'vod', os.path.join(self.hls, 'index.m3u8')], check=True)
        self.asked = []  # (path, referer, origin, user agent) of what the stream's server was asked for
        case = self

        class Stream(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                referer, origin, agent = (self.headers.get(name) or '' for name in ('Referer', 'Origin', 'User-Agent'))
                case.asked.append((self.path.split('?')[0], referer, origin, agent))
                name = os.path.basename(self.path.split('?')[0])
                path = os.path.join(case.hls, name)
                if not (referer.startswith(case.player_base) and origin == case.player_base and os.path.isfile(path)):
                    self.send_error(403)
                    return
                with open(path, 'rb') as f:
                    body = f.read()
                self.send_response(200)
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.stream = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Stream)
        self.stream.daemon_threads = True
        threading.Thread(target=lambda: self.stream.serve_forever(poll_interval=0.01), daemon=True).start()
        self.addCleanup(lambda: (self.stream.shutdown(), self.stream.server_close()))
        stream_base = f'http://127.0.0.1:{self.stream.server_port}'
        page = ('<html><body><button id="play">play</button><script>document.getElementById("play").onclick = () => '
                f'fetch("{stream_base}/index.m3u8?t=1&e=10800");</script></body></html>').encode()
        self.player = FileSite({'/player': page})
        self.addCleanup(self.player.close)
        self.player_base = self.player.base
        self.registry.providers['one'].resolve = lambda e: {'browser': {'page': self.player.base + '/player', 'referer': 'https://site.example/film/echo/', 'ext': '.ts'}, 'subs': []}
        self.profile = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.profile, ignore_errors=True)
        real = rt.catch_stream

        def in_a_headless_window(request, cancelled=None, state=None, timeout=300, skip=None):
            return real(request, cancelled=cancelled, state=state, timeout=60, profile=self.profile, _headless=True, _on_open=press_play)
        patcher = mock.patch.object(rt, 'catch_stream', in_a_headless_window)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_window_gets_the_stream_and_ffmpeg_downloads_it_with_what_the_window_sent(self):
        self.stub.library_queue.enqueue([self.stub._library_job(self.echo, self.ident(1))])
        self.assertTrue(self.stub.library_queue.wait_idle(120))
        self.assertEqual(self.stub.library_queue.states(), {})
        video = self.store.episode(self.echo, self.ident(1))['video']
        self.assertEqual(video, os.path.join(self.dir, 'Echo', 'Echo - S01E01 - Name 1.ts'))
        length = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', video],
                                      capture_output=True, text=True).stdout)
        self.assertAlmostEqual(length, 4.0, delta=0.6)
        by_ffmpeg = [entry for entry in self.asked if entry[0].endswith('.ts')]  # the segments are only fetched by ffmpeg
        self.assertTrue(by_ffmpeg)
        for _path, referer, origin, agent in by_ffmpeg:
            self.assertEqual((referer, origin), (self.player_base + '/', self.player_base))
            self.assertIn('Chrome', agent)  # the window's User-Agent, not ffmpeg's own
        self.assertEqual(self.stub._library_by_hand, set())


class TestWhatWatchLists(Episodes):
    def counts(self):
        return self.store.watch_counts()

    def test_a_title_with_something_to_watch_is_listed(self):
        self.assertEqual(self.stub.library_watch_keys(self.counts()), [self.echo])

    def test_one_with_everything_watched_is_not_until_something_downloads(self):
        for number in (1, 2, 3):
            self.store.mark_watched(self.echo, self.ident(number), 1.0)
        self.assertEqual(self.stub.library_watch_keys(self.counts()), [])
        with mock.patch.object(self.stub.library_queue, 'states', return_value={(self.echo, 'x'): {'state': 'queued'}}):
            self.assertEqual(self.stub.library_watch_keys(self.counts()), [self.echo])

    def test_a_title_that_is_not_tracked_is_not_listed(self):
        self.stub.library_stop(self.echo)
        self.assertEqual(self.stub.library_watch_keys(self.counts()), [])

    def test_the_view_of_a_row_is_the_one_the_words_make_of_what_is_kept(self):
        self.store.mark_watched(self.echo, self.ident(1), 1.0)
        name, text, stats, tooltip, color = self.stub.library_row_view(self.echo, self.counts()[self.echo])
        self.assertEqual((name, text, stats, color), ('Echo', 'S01E02 Name 2', '', 'ready'))
        self.assertIn('Last watched: S01E01 Name 1', tooltip)
        self.stub.library_errors[self.echo] = 'site down'
        self.assertIn('Last check failed: site down', self.stub.library_row_view(self.echo, self.counts()[self.echo])[3])

@unittest.skipUnless(shutil.which('mpv') and shutil.which('ffmpeg'), 'mpv and ffmpeg are not installed')
class TestPlayingFromTheSiteInARealMpv(FollowingCase):
    """M2 with nothing mocked but the provider and the clock of the watcher: a tracked show whose provider gives a master
    playlist that is served only to the right headers is played by a click in a real mpv, from where it stopped, and what
    happened to it is kept when it ends or is closed."""

    REFERER, AGENT, TOKEN = (test_playback.TestPlayStreamInARealMpv.REFERER, test_playback.TestPlayStreamInARealMpv.AGENT,
                             test_playback.TestPlayStreamInARealMpv.TOKEN)
    property = test_playback.TestPlayStreamInARealMpv.property
    subtitle_addresses = test_playback.TestPlayStreamInARealMpv.subtitle_addresses

    @classmethod
    def setUpClass(cls):
        test_playback.TestPlayStreamInARealMpv.setUpClass.__func__(cls)

    def setUp(self):
        super().setUp()
        test_playback.TestPlayStreamInARealMpv.setUp(self)  # the mpv, the socket, the requests the server has seen
        self.echo = self.track('tv', 5, 'Echo')
        headers = {'Referer': self.REFERER, 'User-Agent': self.AGENT, 'X-Token': self.TOKEN}
        self.asked = []

        def resolve(episode):
            self.asked.append(episode['id'])
            return {'video': {'url': self.base + '/master.m3u8', 'headers': headers},  # (one address for all: only the first is listed)
                    'subs': [{'url': self.base + '/ro.vtt', 'ext': '.vtt', 'lang': 'ro'}]}
        self.registry.add('one', {'Echo': ECHO_PAGE},
                          {ECHO_PAGE: ('Echo (the site)', [site_episode(1, n, f'Echo (the site) S01E0{n} Name {n}') for n in (1, 2, 3)])},
                          resolve=resolve)
        self.follow()
        self.first = site_episode(1, 1)['id']
        self.addCleanup(rt.clear_media_playing, self.echo, self.first)
        self.watchers = []
        original = rt._watch_local_playback  # (the watcher looks every 0.2 s here, not every 2)

        def quick(*args, **kwargs):
            self.watchers.append(threading.current_thread())
            return original(*args, poll=0.2, **kwargs)
        patcher = mock.patch.object(rt, '_watch_local_playback', side_effect=quick)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.end_the_watchers)  # (first of the cleanups: a watcher that outlived its test would report to the next one)

    def end_the_watchers(self):
        try:
            rt._mpv_ipc([['quit']])
        except Exception:
            pass  # mpv is gone already
        for thread in self.watchers:
            thread.join(10)

    def click(self):
        self.stub.on_library_row_clicked(self.echo)
        end = time.time() + 10
        while time.time() < end and not any(function == self.stub._stream_ended for function, _args in self.idle):
            time.sleep(0.01)
        self.run_idle()

    def played(self, timeout=25):
        """The watcher's report, handed to the main loop and run here."""
        end = time.time() + timeout
        while time.time() < end and not any(function == self.stub._on_library_played for function, _args in self.idle):
            time.sleep(0.05)
        self.assertTrue(any(function == self.stub._on_library_played for function, _args in self.idle), 'the watcher did not report')
        self.run_idle()

    def test_a_click_plays_the_next_episode_in_mpv_from_the_site_and_nothing_is_saved(self):
        self.click()
        self.assertTrue(wait_until(lambda: self.property('duration'), 8), self.requests)
        self.assertAlmostEqual(self.property('duration'), 4, delta=1)
        self.assertEqual(self.property('media-title'), 'Echo \u00b7 S01E01 Name 1')
        self.assertTrue(wait_until(lambda: self.subtitle_addresses(), 8))
        self.assertEqual(self.subtitle_addresses(), [self.base + '/ro.vtt'])
        self.assertEqual(self.asked[0], self.first)
        for path, headers in self.requests:
            self.assertEqual((headers.get('Referer'), headers.get('User-Agent'), headers.get('X-Token')), (self.REFERER, self.AGENT, self.TOKEN), path)
        self.assertEqual(os.listdir(self.dir), [])
        self.assertEqual(self.stub.library_queue.states(), {})
        self.stub.popup.hide.assert_called_once_with()
        self.assertEqual(self.stub.library_row_view(self.echo, self.store.watch_counts()[self.echo])[2], 'playing')

    def test_it_carries_on_from_where_it_stopped(self):
        self.store.set_resume(self.echo, self.first, 2.0)
        self.click()
        self.assertTrue(wait_until(lambda: self.property('time-pos'), 8), self.requests)
        self.assertGreaterEqual(self.property('time-pos'), 1.9)

    def test_an_episode_played_to_its_end_is_watched_and_the_next_comes_next(self):
        self.store.set_resume(self.echo, self.first, 1.0)
        self.click()
        self.played()
        episode = self.store.episode(self.echo, self.first)
        self.assertIsNotNone(episode['played'])
        self.assertIsNone(episode['resume'])
        self.assertFalse(rt.is_media_playing(self.echo))
        row = self.stub.library_row_view(self.echo, self.store.watch_counts()[self.echo])
        self.assertEqual((row[1], row[2]), ('S01E02 Name 2', ''))

    def test_an_episode_closed_part_way_keeps_its_place_and_is_not_watched(self):
        for name, value in (('RESUME_MIN_SECONDS', 1), ('RESUME_REWIND_SECONDS', 0.5)):  # (the clip is 4 s long; a place is kept after 20)
            patcher = mock.patch.object(rt, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.click()
        self.assertTrue(wait_until(lambda: (self.property('time-pos') or 0) >= 1.5, 8))
        rt._mpv_ipc([['quit']])
        self.played()
        episode = self.store.episode(self.echo, self.first)
        self.assertIsNone(episode['played'])
        self.assertIsNotNone(episode['resume'])
        self.assertGreater(episode['resume'], 0.9)
        self.assertLess(episode['resume'], 4.0)
        self.assertFalse(rt.is_media_playing(self.echo))


class TestPlayingFromTheSite(Episodes):
    """docs/STREAM-PLAN.md, M2: a click on a title of Watch whose episode has no file plays it from its site, from where it
    stopped, and downloads nothing. `play_stream` and the version pick are mocks here (the real run is
    `TestPlayingFromTheSiteInARealMpv`, and the watcher's own is in test_playback)."""

    def setUp(self):
        super().setUp()
        self.resolved, self.gate = [], None
        self.play = self.patch('play_stream', mock.Mock(return_value=True))
        self.patch('variant_to_play', mock.Mock(side_effect=lambda url, headers=None, screen=None: url))
        self.addCleanup(rt.clear_media_playing, self.echo, self.ident(1))
        self.addCleanup(rt.clear_media_playing, self.echo, self.ident(2))
        self.use(lambda episode: {'video': {'url': f'https://cdn.example/{episode["episode"]}/master.m3u8', 'headers': {'Referer': 'https://embed.example/'}},
                                  'subs': [{'url': 'https://cdn.example/ro.vtt', 'ext': '.vtt', 'lang': 'ro'}]})

    def patch(self, name, value):
        patcher = mock.patch.object(rt, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def use(self, resolve):
        """What the provider gives for an episode; it is asked what `self.resolved` says, and waits for `self.gate` if there is one."""
        def resolved(episode):
            self.resolved.append(episode['id'])
            if self.gate is not None:
                self.assertTrue(self.gate.wait(10), 'the test did not let the provider answer')
            return resolve(episode)
        self.registry.providers['one'].resolve = resolved

    def finish(self):
        """The thread's end (it is handed to the main loop, which here is `run_idle`)."""
        end = time.time() + 5
        while time.time() < end and not any(function == self.stub._stream_ended for function, _args in self.idle):
            time.sleep(0.01)
        self.assertTrue(any(function == self.stub._stream_ended for function, _args in self.idle), 'the thread did not end')
        self.run_idle()

    def click(self):
        self.stub.on_library_row_clicked(self.echo)
        self.finish()

    def row(self):
        return self.stub.library_row_view(self.echo, self.store.watch_counts()[self.echo])

    def watcher(self):
        kwargs = self.play.call_args.kwargs
        return kwargs['on_stopped'], kwargs['on_finished']

    def end_of_playing(self, percent, remaining, **info):
        stopped, finished = self.watcher()
        stopped({'went_on_to': None, **info})
        finished(percent, remaining)
        self.run_idle()

    # -- what is played

    def test_a_click_plays_the_next_episode_from_its_site_named_as_a_file_is_and_nothing_is_downloaded(self):
        self.click()
        self.assertEqual(self.resolved, [self.ident(1)])
        self.assertEqual(self.play.call_args.args, ('https://cdn.example/1/master.m3u8', 'Echo \u00b7 S01E01 Name 1'))
        kwargs = self.play.call_args.kwargs
        self.assertEqual((kwargs['headers'], kwargs['subs']), ({'Referer': 'https://embed.example/'}, [{'url': 'https://cdn.example/ro.vtt', 'ext': '.vtt', 'lang': 'ro'}]))
        self.assertIsNone(kwargs.get('start'))
        self.assertEqual(kwargs['sleep_seconds'], 0)
        self.assertTrue(callable(kwargs['on_finished']) and callable(kwargs['on_stopped']))
        self.assertEqual(self.stub.library_queue.states(), {})
        self.assertEqual([e['video'] for e in self.store.episodes(self.echo)], [None] * 3)  # (no file was asked for or made)
        self.assertEqual(os.listdir(self.dir), [])

    def test_the_sleep_time_is_told_to_the_watcher(self):
        self.settings['sleep'] = 1800
        self.click()
        self.assertEqual(self.play.call_args.kwargs['sleep_seconds'], 1800)

    def test_it_carries_on_from_where_it_stopped(self):
        self.store.set_resume(self.echo, self.ident(1), 125.5)
        self.click()
        self.assertEqual(self.play.call_args.kwargs['start'], 125.5)

    def test_the_version_that_suits_the_screen_is_asked_for(self):
        picked = self.patch('variant_to_play', mock.Mock(return_value='https://cdn.example/1/best.m3u8'))
        self.patch('media_target_size', mock.Mock(return_value=(1366, 768)))
        self.click()
        picked.assert_called_once_with('https://cdn.example/1/master.m3u8', {'Referer': 'https://embed.example/'}, (1366, 768))
        self.assertEqual(self.play.call_args.args[0], 'https://cdn.example/1/best.m3u8')

    def test_the_popup_closes_when_mpv_has_it_and_the_row_says_playing_until_the_playing_ends(self):
        self.stub.on_library_row_clicked(self.echo)
        self.stub.popup.hide.assert_not_called()  # (the site is being asked)
        self.finish()
        self.stub.popup.hide.assert_called_once_with()
        self.assertTrue(rt.is_media_playing(self.echo))
        self.assertEqual(self.row()[1:3], ('S01E01 Name 1', 'playing'))
        self.end_of_playing(10.0, 1000.0, position=100.0, duration=1100.0, played=100.0)
        self.assertEqual(self.row()[1:3], ('S01E01 Name 1', ''))
        self.assertFalse(rt.is_media_playing(self.echo))

    def test_the_row_says_stream_without_a_file_and_ready_with_one(self):
        self.assertEqual(self.row()[1:3], ('S01E01 Name 1', ''))
        self.assertEqual(self.row()[3:5][1], 'ready')
        self.assertIn('Click to play from the site', self.row()[3])
        self.have(1)
        self.assertEqual(self.row()[2], 'ready')

    def test_while_the_site_is_asked_the_row_says_looking_and_a_second_click_is_ignored(self):
        import threading
        self.gate = threading.Event()
        self.stub.on_library_row_clicked(self.echo)
        self.assertEqual(self.row()[2:5:2], ('Looking\u2026', 'busy'))
        self.assertIn((self.stub._refresh_library_rows, ()), self.idle)  # the row is redrawn at once, not at the next tick
        self.stub.on_library_row_clicked(self.echo)
        self.stub.on_library_row_clicked(self.echo)
        self.gate.set()
        self.finish()
        self.assertEqual(self.resolved, [self.ident(1)])
        self.assertEqual(self.play.call_count, 1)
        self.assertEqual(self.row()[2], 'playing')
        self.stub.on_library_row_clicked(self.echo)  # (not being got any more: a click is taken again)
        self.finish()
        self.assertEqual(self.play.call_count, 2)

    def two_titles(self):
        """A second tracked title, Zulu, and a provider that waits for `self.gate`."""
        import threading
        self.gate = threading.Event()
        zulu = self.track('tv', 6, 'Zulu')
        self.registry.add('one', {'Echo': ECHO_PAGE, 'Zulu': 'https://site.example/zulu/'},
                          {ECHO_PAGE: ('Echo', [site_episode(1, 1)]), 'https://site.example/zulu/': ('Zulu', [site_episode(1, 1)])}, resolve=lambda e: None)
        self.store.set_page(zulu, 'one', 'https://site.example/zulu/', 'Zulu', 1.0)
        self.store.merge_episodes(zulu, rt.episode_rows([{**site_episode(1, 1), 'id': 'https://site.example/z1', 'ref': 'https://site.example/z1'}]))
        self.use(lambda episode: {'video': {'url': 'https://cdn.example/x.m3u8'}, 'subs': []})
        self.addCleanup(rt.clear_media_playing, zulu, 'https://site.example/z1')
        return zulu

    def both_ended(self):
        self.gate.set()
        end = time.time() + 5
        while time.time() < end and sum(f == self.stub._stream_ended for f, _a in self.idle) < 2:
            time.sleep(0.01)
        self.run_idle()

    def test_only_the_latest_click_is_played_when_an_earlier_lookup_ends_after_it(self):
        zulu = self.two_titles()
        self.stub.on_library_row_clicked(self.echo)
        self.stub.on_library_row_clicked(zulu)
        self.assertEqual(self.stub._library_streaming, {self.echo, zulu})  # both are looked up
        self.both_ended()
        self.assertEqual(self.play.call_count, 1)
        self.assertTrue(self.play.call_args.args[1].startswith('Zulu'))
        self.assertEqual(self.stub.library_streams, {})  # the earlier row says nothing
        self.assertFalse(rt.is_media_playing(self.echo))
        self.stub.popup.hide.assert_called_once_with()

    def test_a_row_clicked_again_while_it_is_looked_for_is_the_latest_click_again(self):
        zulu = self.two_titles()
        self.stub.on_library_row_clicked(self.echo)
        self.stub.on_library_row_clicked(zulu)
        self.stub.on_library_row_clicked(self.echo)
        self.both_ended()
        self.assertEqual(self.play.call_count, 1)
        self.assertTrue(self.play.call_args.args[1].startswith('Echo'))

    def test_no_browser_window_is_opened_for_a_click_that_something_else_followed(self):
        import threading
        self.gate = threading.Event()
        window = self.patch('catch_stream', mock.Mock())
        self.use(lambda episode: {'browser': {'page': 'https://player.example/embed/abc', 'referer': 'https://site.example/film/echo/'}, 'subs': []})
        self.stub.on_library_row_clicked(self.echo)
        rt.PlayRequest()  # something else is clicked while the site is asked
        self.gate.set()
        self.finish()
        window.assert_not_called()
        self.play.assert_not_called()
        self.assertEqual(self.stub.library_streams, {})
        self.stub.popup.hide.assert_not_called()

    def test_pressing_play_in_the_browser_window_is_the_latest_click(self):
        def window(request, cancelled=None, state=None, timeout=300, skip=None):
            rt.PlayRequest()  # something else was clicked while the window was up
            return {'url': 'https://cdn.example/c.m3u8', 'headers': {}}
        self.patch('catch_stream', window)
        self.use(lambda episode: {'browser': {'page': 'https://player.example/embed/abc', 'referer': 'https://site.example/film/echo/'}, 'subs': []})
        self.click()
        self.assertEqual(self.play.call_args.args[0], 'https://cdn.example/c.m3u8')

    def test_a_browser_window_is_told_on_the_row_in_its_short_words_and_the_stream_it_got_is_played(self):
        said, got = [], {'url': 'https://cdn.example/c.m3u8', 'headers': {'User-Agent': 'UA of the window', 'Referer': 'https://player.example/embed/abc'}}

        def window(request, cancelled=None, state=None, timeout=300, skip=None):
            state('starting')
            said.append(self.row()[2])
            state('waiting')
            said.append(self.row()[2])
            return got
        self.patch('catch_stream', window)
        self.use(lambda episode: {'browser': {'page': 'https://player.example/embed/abc', 'referer': 'https://site.example/film/echo/'}, 'subs': []})
        self.click()
        self.assertEqual(said, ['opening browser', 'press play'])
        self.assertEqual(self.play.call_args.args[0], 'https://cdn.example/c.m3u8')
        self.assertEqual(self.play.call_args.kwargs['headers'], got['headers'])
        self.assertNotIn(self.echo, self.stub.library_streams)

    # -- what a failure says

    def test_a_provider_that_is_not_loaded_is_one_sentence_on_the_row_and_a_click_tries_again(self):
        providers = dict(self.registry.providers)
        self.registry.providers.clear()
        self.click()
        self.play.assert_not_called()
        self.assertEqual(self.stub.library_streams[self.echo], ('failed', 'the one source plugin is not loaded'))
        _n, _t, stats, tooltip, color = self.row()
        self.assertEqual((stats, color), ('failed', 'failed'))
        self.assertIn('Could not play it from the site: the one source plugin is not loaded (click to try again)', tooltip)
        self.stub.popup.hide.assert_not_called()  # (the popup stays: there is something to read)
        self.assertFalse(rt.is_media_playing(self.echo))
        self.registry.providers.update(providers)
        self.click()
        self.assertEqual(self.play.call_count, 1)
        self.assertNotIn(self.echo, self.stub.library_streams)

    def test_a_provider_that_fails_is_a_sentence_and_the_log_has_the_kind_of_error_and_no_address(self):
        def broken(episode):
            raise RuntimeError('boom at https://secret.example/x?token=abc')
        self.use(broken)
        self.click()
        self.play.assert_not_called()
        self.assertTrue(self.stub.library_streams[self.echo][1].startswith('RuntimeError: boom'))
        self.stub.note_request_failure.assert_called_once_with()
        self.assertTrue(any('RuntimeError' in line for line in self.logs), self.logs)
        self.assertFalse(any('secret.example' in line or 'token=abc' in line for line in self.logs), self.logs)

    def test_the_log_names_the_episode_and_what_each_server_said_with_hosts_only(self):
        def refused(episode):
            raise ValueError('No server gave a stream (embed.example: HTTP 403; https://user@cdn.example/a/b.m3u8?k=1: no stream)')
        self.use(refused)
        self.click()
        name = self.store.title(self.echo)['title']
        self.assertIn(f'library: {name} S01E01 could not be played from its site: ValueError: '
                      'No server gave a stream (embed.example: HTTP 403; cdn.example: no stream)', self.logs)
        self.stub.note_request_failure.assert_called_once_with()  # its servers were asked and gave nothing

    def test_a_finished_episode_that_too_little_of_was_played_leaves_its_numbers_in_the_log(self):
        first = self.store.next_unwatched(self.echo, 1)[0]['id']
        self.stub._on_library_played(self.echo, first, 99.0, 1.0, {'position': 2500.0, 'played': 60.0, 'duration': 2520.0})
        self.assertIn('library: an episode reached 99% and was not counted as watched: 60 s played of 2520 s, '
                      'started at 0 s, stopped at 2500 s', self.logs)
        self.assertEqual(self.store.next_unwatched(self.echo, 1)[0]['id'], first)

    def test_the_menu_offers_the_episodes_page_in_the_browser(self):
        page = self.stub._library_episode_page(self.echo)
        self.assertEqual(page, site_episode(1, 1)['ref'])
        opened = self.patch('open_link', mock.Mock())
        self.stub._library_menu_browser(None, mock.Mock(), page)
        opened.assert_called_once_with(page)

    def test_a_provider_that_says_why_not_in_its_own_words_has_them_shown(self):
        def refused(episode):
            raise ValueError('this source saves its films itself: it cannot play one from the site')
        self.use(refused)
        self.click()
        self.assertEqual(self.stub.library_streams[self.echo], ('failed', 'this source saves its films itself: it cannot play one from the site'))

    def test_without_mpv_the_row_says_so_and_nothing_stays_marked_as_playing(self):
        self.play.return_value = False
        self.click()
        self.assertEqual(self.stub.library_streams[self.echo], ('failed', 'mpv would not play it (is it installed?)'))
        self.assertFalse(rt.is_media_playing(self.echo))
        self.stub.popup.hide.assert_not_called()

    def test_an_address_that_is_not_http_is_not_handed_over(self):
        self.use(lambda episode: {'video': {'url': 'file:///etc/passwd'}, 'subs': []})
        self.click()
        self.play.assert_not_called()
        self.assertEqual(self.stub.library_streams[self.echo][1], 'The source gave an address that is not an http or https one.')

    def test_an_episode_that_left_the_list_before_its_turn_is_said_so_and_nothing_is_asked_of_the_site(self):
        self.assertEqual(self.stub._stream_episode(self.echo, 'gone'), 'This episode is not on the list any more.')
        self.assertEqual(self.resolved, [])

    def test_a_failure_is_shown_until_the_popup_is_built_again_but_not_a_title_still_being_got(self):
        self.registry.providers.clear()
        self.click()
        self.assertIn(self.echo, self.stub.library_streams)
        self.stub._library_streaming.add(self.echo)  # a click that is in the middle of it
        self.stub.forget_stream_failures()
        self.assertIn(self.echo, self.stub.library_streams)
        self.stub._library_streaming.discard(self.echo)
        self.stub.forget_stream_failures()
        self.assertEqual(self.stub.library_streams, {})
        self.assertEqual(self.row()[2], '')

    def test_nothing_is_started_for_a_title_with_nothing_to_watch(self):
        for number in (1, 2, 3):
            self.store.mark_watched(self.echo, self.ident(number), 1.0)
        self.stub.on_library_row_clicked(self.echo)
        self.assertEqual((self.stub._library_streaming, self.resolved), (set(), []))
        self.play.assert_not_called()

    # -- what playing does to what is kept

    def test_an_episode_watched_through_is_marked_and_the_next_is_played_next(self):
        self.click()
        self.end_of_playing(100.0, 0.0, position=1320.0, duration=1320.0, played=1320.0)
        self.assertIsNotNone(self.store.episode(self.echo, self.ident(1))['played'])
        self.assertIsNone(self.store.episode(self.echo, self.ident(1))['resume'])
        self.assertEqual(self.row()[1], 'S01E02 Name 2')
        self.click()
        self.assertEqual(self.play.call_args.args[1], 'Echo \u00b7 S01E02 Name 2')

    def test_an_episode_stopped_part_way_keeps_its_place_and_is_not_watched(self):
        self.click()
        self.end_of_playing(30.0, 900.0, position=396.0, duration=1320.0, played=396.0)
        episode = self.store.episode(self.echo, self.ident(1))
        self.assertIsNone(episode['played'])
        self.assertAlmostEqual(episode['resume'], 396.0, delta=15)
        self.click()
        self.assertAlmostEqual(self.play.call_args.kwargs['start'], episode['resume'])
        self.assertEqual(self.play.call_args.args[1], 'Echo \u00b7 S01E01 Name 1')

    def test_what_was_played_counts_from_where_it_carried_on_so_a_late_start_that_is_watched_to_the_end_is_watched(self):
        self.store.set_resume(self.echo, self.ident(1), 700.0)
        self.click()
        self.end_of_playing(100.0, 0.0, position=1320.0, duration=1320.0, played=620.0)  # (700 s of it was before the start)
        self.assertIsNotNone(self.store.episode(self.echo, self.ident(1))['played'])

    def test_a_stream_that_never_played_leaves_the_place_as_it_was(self):
        self.store.set_resume(self.echo, self.ident(1), 125.5)
        self.click()
        stopped, finished = self.watcher()
        stopped({'position': None, 'duration': None, 'played': None, 'went_on_to': None})
        finished(None, None)
        self.run_idle()
        episode = self.store.episode(self.echo, self.ident(1))
        self.assertEqual((episode['played'], episode['resume']), (None, 125.5))

    def test_a_film_streamed_to_its_end_goes_to_seen(self):
        film = self.track('movie', 4, 'Delta')
        self.store.set_page(film, 'one', FILM_PAGE, 'Delta', 1.0)
        self.store.merge_episodes(film, rt.episode_rows([film_episode()]))
        self.use(lambda episode: {'video': {'url': 'https://cdn.example/delta.m3u8'}, 'subs': []})
        self.addCleanup(rt.clear_media_playing, film, FILM_PAGE)
        self.stub.on_library_row_clicked(film)
        self.finish()
        self.assertEqual(self.play.call_args.args[:2], ('https://cdn.example/delta.m3u8', 'Delta'))
        self.end_of_playing(100.0, 0.0, position=7000.0, duration=7000.0, played=7000.0)
        self.assertEqual(self.store.mark_of(film)['state'], 'seen')
        self.stub._trash_episode_files.assert_not_called()

    def test_a_click_ends_what_an_earlier_one_was_following(self):
        before = self.stub._library_session
        self.click()
        self.assertIsNot(self.stub._library_session, before)

    # -- nothing is downloaded

    def test_a_download_that_finishes_meanwhile_is_not_appended_to_the_stream_in_mpv(self):
        self.registry.providers['one'].resolve = lambda e: {'video': {'url': self.site.base + '/' + str(e['episode']) + '.mp4', 'ext': '.mp4'}, 'subs': []}
        rt.set_media_playing(self.echo, self.ident(1))
        with mock.patch.object(rt, 'mpv_append_playlist') as append:
            self.run_job(2)
        self.assertTrue(os.path.exists(self.path(2)))  # (it did download: the file is there, and mpv was not given it)
        append.assert_not_called()

    def test_the_watch_tab_lists_by_the_order_of_the_library_not_with_files_first(self):
        first = self.track('tv', 6, 'Zulu', when=9.0)
        self.store.merge_episodes(first, rt.episode_rows([site_episode(1, 1)]))
        self.have(1)
        self.assertEqual(self.stub.library_watch_keys(self.store.watch_counts()), [first, self.echo])

class TestMeasuringTheScreen(unittest.TestCase):
    def test_the_monitor_is_measured_at_the_start_and_again_when_monitors_change(self):
        stub = type('Stub', (), {})()
        stub._measure_screen = rt.FluxTray._measure_screen.__get__(stub)
        with mock.patch.object(rt, 'primary_monitor_size', side_effect=[(1366, 768), (1920, 1080)]), mock.patch.object(rt, 'remember_screen_size') as remember, \
                mock.patch.object(rt.Gdk.Screen, 'get_default') as get_screen:
            stub._measure_screen()
            remember.assert_called_once_with((1366, 768))
            handler = get_screen.return_value.connect.call_args
            self.assertEqual(handler.args[0], 'monitors-changed')
            handler.args[1](get_screen.return_value)  # a monitor was plugged in
        self.assertEqual([c.args[0] for c in remember.call_args_list], [(1366, 768), (1920, 1080)])

    def test_without_a_screen_object_nothing_is_connected_and_nothing_breaks(self):
        stub = type('Stub', (), {})()
        stub._measure_screen = rt.FluxTray._measure_screen.__get__(stub)
        with mock.patch.object(rt, 'primary_monitor_size', return_value=None), mock.patch.object(rt, 'remember_screen_size') as remember, \
                mock.patch.object(rt.Gdk.Screen, 'get_default', return_value=None):
            stub._measure_screen()
        remember.assert_called_once_with(None)


if __name__ == '__main__':
    unittest.main()


class FakeMpvPlaylist:
    """mpv's playlist as far as the window uses it. The four functions of the app that talk to mpv are these methods; what the
    watcher does when mpv goes on is `StreamWindowCase.go_to`."""

    def __init__(self):
        self.entries, self.current, self.gone, self.refuses = [], None, False, False
        self.played, self.appended, self.removed, self.asked = [], [], [], 0

    def play(self, address, title, **kwargs):  # (play_stream: replaces the whole list)
        self.played.append((address, title, kwargs))
        self.entries, self.current = [address], 0
        return True

    def playlist(self):
        self.asked += 1
        if self.gone:
            return None
        return [{'filename': address, 'current': index == self.current} for index, address in enumerate(self.entries)]

    def append(self, address, title, headers=None, subs=(), stop_at_end=True):
        if self.gone or self.refuses:
            return False
        self.entries.append(address)
        self.appended.append({'address': address, 'title': title, 'headers': headers, 'subs': subs, 'stop_at_end': stop_at_end})
        return True

    def move(self, address, before):
        if self.gone or address not in self.entries or before not in self.entries:
            return False
        playing = None if self.current is None else self.entries[self.current]
        self.entries.remove(address)
        self.entries.insert(self.entries.index(before), address)
        if playing is not None:
            self.current = self.entries.index(playing)
        return True

    def remove(self, address):
        if self.gone or address not in self.entries or self.entries.index(address) == self.current:
            return False
        index = self.entries.index(address)
        self.entries.pop(index)
        if index < self.current:
            self.current -= 1
        self.removed.append(address)
        return True


class StreamWindowCase(FollowingCase):
    """docs/STREAM-PLAN.md, M3: a tracked show of seven episodes (four of the first season, three of the second) and a film, a
    provider that resolves each to an address of its own, and a mpv that is a `FakeMpvPlaylist`. `ahead` and `behind` are set and
    change nothing of the list."""

    NUMBERS = [(1, 1), (1, 2), (1, 3), (1, 4), (2, 1), (2, 2), (2, 3)]
    HEADERS = {'Referer': 'https://embed.example/'}
    SUBS = [{'url': 'https://cdn.example/ro.vtt', 'ext': '.vtt', 'lang': 'ro'}]

    def setUp(self):
        super().setUp()
        self.settings.update(ahead=2, behind=1)
        self.echo = self.track('tv', 5, 'Echo')
        self.film = self.track('movie', 4, 'Delta')
        self.resolved, self.failing, self.browser, self.threads = [], set(), set(), []
        self.gated, self.gate, self.entered = set(), threading.Event(), threading.Event()
        self.active = self.most_active = 0
        self.known_at_append = []
        self.registry.add('one', {'Echo': ECHO_PAGE, 'Delta': FILM_PAGE},
                          {ECHO_PAGE: ('Echo (the site)', [site_episode(s, n, f'Echo (the site) S0{s}E0{n} Name {s}{n}') for s, n in self.NUMBERS]),
                           FILM_PAGE: ('Delta', [film_episode()])}, resolve=self.resolve)
        self.follow()
        self.mpv = FakeMpvPlaylist()
        for name, value in (('play_stream', self.mpv.play), ('mpv_playlist', self.mpv.playlist), ('mpv_remove_entry', self.mpv.remove),
                            ('mpv_move_entry', self.mpv.move),
                            ('mpv_append_stream', self.append), ('variant_to_play', lambda url, headers=None, screen=None: url)):
            patcher = mock.patch.object(rt, name, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        real = threading.Thread  # (every thread the app starts is joined by `settle_threads`)

        def started(*args, **kwargs):
            thread = real(*args, **kwargs)
            self.threads.append(thread)
            return thread
        patcher = mock.patch.object(rt.threading, 'Thread', side_effect=started)
        patcher.start()
        self.addCleanup(patcher.stop)
        for s, n in self.NUMBERS:
            self.addCleanup(rt.clear_media_playing, self.echo, self.ident(s, n))
        self.addCleanup(self.release)

    def release(self):
        self.gate.set()  # (a test that left the provider waiting must not leave its thread waiting)
        self.settle_threads()

    # -- the site

    def ident(self, season, number):
        return f'https://site.example/e/s{season}-e{number}'

    def address(self, season, number):
        return f'https://cdn.example/s{season}e{number}/master.m3u8'

    def resolve(self, episode):
        self.resolved.append(episode['id'])
        self.active += 1
        self.most_active = max(self.most_active, self.active)
        try:
            if episode['id'] in self.gated:
                self.entered.set()
                self.assertTrue(self.gate.wait(10), 'the test did not let the provider answer')
            if episode['id'] in self.failing:
                raise RuntimeError('boom at https://secret.example/token')
            if episode['id'] in self.browser:
                return {'browser': {'page': 'https://player.example/p', 'referer': ECHO_PAGE}, 'subs': []}
            if episode['id'] == FILM_PAGE:
                return {'video': {'url': 'https://cdn.example/film/master.m3u8', 'headers': self.HEADERS}, 'subs': []}
            return {'video': {'url': self.address(episode['season'], episode['episode']), 'headers': self.HEADERS}, 'subs': list(self.SUBS)}
        finally:
            self.active -= 1

    def append(self, address, title, **kwargs):
        self.known_at_append.append(self.session().episode_of(address) is not None)  # (is the address the session's before mpv has it?)
        return self.mpv.append(address, title, **kwargs)

    # -- the clicks and the watcher

    def session(self):
        return self.stub._library_session

    def settle_threads(self):
        done = 0
        while done < len(self.threads):
            self.threads[done].join(10)
            self.assertFalse(self.threads[done].is_alive(), 'a thread of the app did not end')
            done += 1

    def click(self, key=None):
        self.stub.on_library_row_clicked(key or self.echo)
        end = time.time() + 5
        while time.time() < end and not any(function == self.stub._stream_ended for function, _args in self.idle):
            time.sleep(0.01)
        self.run_idle()
        self.settle_threads()

    def labels(self):
        return [address.split('/')[3] for address in self.mpv.entries]

    def go_to(self, index, percent=10.0, remaining=900.0, **info):
        """mpv goes to another entry (*next*, *previous*, or by itself) and the watcher does as `_watch_local_playback` does: it
        reports the entry that was left, with where mpv went, and asks to follow the entry it went to. Returns what was claimed."""
        address = self.mpv.entries[index]
        stopped, finished = self.watching()
        if stopped:
            stopped({'went_on_to': address, 'position': 100.0, 'duration': 1320.0, 'played': 100.0, **info})
        finished(percent, remaining)
        self.mpv.current = index
        claimed = self.mpv.played[-1][2]['follow'](address)
        self.on = (claimed['on_stopped'], claimed['on_finished']) if claimed else None
        self.run_idle()
        self.settle_threads()
        return claimed

    def watching(self):
        return self.on if getattr(self, 'on', None) else (self.mpv.played[-1][2]['on_stopped'], self.mpv.played[-1][2]['on_finished'])

    def watched(self, season, number):
        return self.store.episode(self.echo, self.ident(season, number))['played'] is not None


class TestTheStreamWindow(StreamWindowCase):
    # -- what a click puts in mpv's list

    def test_a_click_puts_the_next_episode_after_the_one_played(self):
        self.click()
        self.assertEqual(self.labels(), ['s1e1', 's1e2'])
        self.assertEqual(self.resolved, [self.ident(1, 1), self.ident(1, 2)])
        self.assertEqual([a['title'] for a in self.mpv.appended], ['Echo \u00b7 S01E02 Name 12'])
        for appended in self.mpv.appended:  # (asked for the way the site wants, with its subtitles, and stopped at its end)
            self.assertEqual((appended['headers'], appended['subs'], appended['stop_at_end']), (self.HEADERS, self.SUBS, True))
        self.assertEqual(self.mpv.removed, [])

    def test_the_session_knows_an_address_before_mpv_is_given_it_the_watcher_is_quick(self):
        known = []
        original = self.mpv.play
        self.mpv.play = lambda address, title, **kw: (known.append(self.session().episode_of(address)), original(address, title, **kw))[1]
        patcher = mock.patch.object(rt, 'play_stream', side_effect=lambda *a, **k: self.mpv.play(*a, **k))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.click()
        self.assertEqual(known, [self.ident(1, 1)])
        self.assertEqual(self.known_at_append, [True])

    def test_the_window_is_not_waited_for_the_click_is_answered_while_the_next_episodes_are_still_being_looked_up(self):
        self.gated = {self.ident(1, 2)}
        self.gate.clear()
        self.stub.on_library_row_clicked(self.echo)
        end = time.time() + 5
        while time.time() < end and not any(function == self.stub._stream_ended for function, _args in self.idle):
            time.sleep(0.01)
        self.assertTrue(self.entered.wait(5))
        self.run_idle()
        self.stub.popup.hide.assert_called_once_with()  # (the popup is closed, mpv plays the first)
        self.assertEqual(self.labels(), ['s1e1'])
        self.gate.set()
        self.settle_threads()
        self.assertEqual(self.labels(), ['s1e1', 's1e2'])

    def test_ahead_and_behind_do_not_change_the_list(self):
        self.settings.update(ahead=0, behind=None)
        self.click()
        self.assertEqual(self.labels(), ['s1e1', 's1e2'])

    def test_a_film_is_one_entry_and_nothing_follows_it(self):
        self.click(self.film)
        self.assertEqual(self.mpv.entries, ['https://cdn.example/film/master.m3u8'])
        self.assertEqual((self.mpv.appended, self.resolved), ([], [FILM_PAGE]))

    def test_the_episode_before_the_one_played_is_put_before_it_watched_or_not(self):
        for number in (1, 2, 3):
            self.store.mark_watched(self.echo, self.ident(1, number), 1.0)
        self.click()
        self.assertEqual(self.labels(), ['s1e3', 's1e4', 's2e1'])
        self.assertEqual(self.mpv.current, 1)

    # -- going on

    def test_next_and_previous_cross_seasons_with_one_episode_on_each_side(self):
        self.click()
        for index in (1, 2, 2):  # s1e2, s1e3, s1e4
            self.go_to(index)
        self.assertEqual(self.labels(), ['s1e3', 's1e4', 's2e1'])
        self.go_to(2)
        self.assertEqual((self.labels(), self.mpv.current), (['s1e4', 's2e1', 's2e2'], 1))
        self.go_to(0)  # previous: back in the first season
        self.assertEqual((self.labels(), self.mpv.current), (['s1e3', 's1e4', 's2e1'], 1))

    def test_what_was_left_for_a_later_one_is_watched_whatever_of_it_was_seen_and_the_row_follows_mpv(self):
        self.click()
        self.assertEqual(rt.playing_media_episode(self.echo), self.ident(1, 1))
        self.go_to(1, percent=3.0, remaining=1200.0)
        self.assertTrue(self.watched(1, 1))
        self.assertFalse(self.watched(1, 2))
        self.assertEqual(rt.playing_media_episode(self.echo), self.ident(1, 2))

    def test_no_episode_is_put_in_twice_whatever_the_passes(self):
        self.click()
        self.go_to(1)
        self.go_to(2)
        session = self.session()
        for _ in range(3):
            self.stub._stream_window_pass(session)
        self.assertEqual(len(set(self.mpv.entries)), len(self.mpv.entries))
        self.assertEqual(len(set(self.resolved)), len(self.resolved))

    def test_a_previous_marks_nothing_and_the_one_it_left_keeps_its_place(self):
        self.click()
        self.go_to(1)
        self.go_to(2)
        claimed = self.go_to(0, position=300.0, duration=1320.0, played=300.0)  # previous: s1e2, which was watched
        self.assertEqual(self.labels(), ['s1e1', 's1e2', 's1e3'])
        self.assertIsNone(claimed['on_stopped'])  # (played untracked: no mark, no place)
        self.assertFalse(self.watched(1, 3))
        self.assertIsNotNone(self.store.episode(self.echo, self.ident(1, 3))['resume'])
        self.assertFalse(rt.is_media_playing(self.echo))
        claimed = self.go_to(2)
        self.assertIsNotNone(claimed['on_stopped'])
        self.assertEqual(rt.playing_media_episode(self.echo), self.ident(1, 3))

    # -- what is left out

    def test_a_neighbour_whose_lookup_fails_is_left_out_and_nothing_further_takes_its_place(self):
        self.failing = {self.ident(1, 2)}
        self.click()
        self.assertEqual(self.labels(), ['s1e1'])
        logs = ' '.join(self.logs)
        self.assertIn('RuntimeError', logs)
        self.assertNotIn('secret.example', logs)
        self.assertNotIn('cdn.example', logs)
        self.stub._stream_window_pass(self.session())
        self.assertEqual(self.resolved, [self.ident(1, 1), self.ident(1, 2)])
        self.assertFalse(self.watched(1, 2))

    def test_a_neighbour_that_asks_for_a_browser_window_is_left_out(self):
        self.browser = {self.ident(1, 2)}
        self.click()
        self.assertEqual(self.labels(), ['s1e1'])
        self.assertIn(self.ident(1, 2), self.session().skipped)

    def test_an_episode_with_the_address_of_another_is_left_out(self):
        self.address = lambda season, number: f'https://cdn.example/s{season}e{1 if (season, number) == (1, 2) else number}/master.m3u8'
        self.click()
        self.assertEqual(len(self.mpv.entries), len(set(self.mpv.entries)))
        self.assertIn(self.ident(1, 2), self.session().skipped)
        self.assertEqual(self.session().episode_of(self.mpv.entries[0]), self.ident(1, 1))

    # -- what is not the session's any more

    def test_an_entry_that_is_not_the_sessions_is_not_followed_and_neither_is_one_of_an_older_click(self):
        self.click()
        follow = self.mpv.played[-1][2]['follow']
        self.assertIsNone(follow('https://other.example/something.m3u8'))
        self.assertTrue(follow(self.address(1, 2)))
        self.stub._library_session = object()  # (another click took over)
        self.assertIsNone(follow(self.address(1, 2)))

    def test_a_pass_of_a_click_that_another_has_replaced_appends_nothing(self):
        self.gated = {self.ident(1, 2)}
        self.gate.clear()
        self.stub.on_library_row_clicked(self.echo)
        self.assertTrue(self.entered.wait(5))
        self.stub._library_session = object()
        self.gate.set()
        self.settle_threads()
        self.run_idle()
        self.assertEqual((self.mpv.entries, self.mpv.appended), ([self.address(1, 1)], []))

    def test_an_episode_on_disk_is_put_in_the_list_as_its_file_and_followed_as_a_stream_is(self):
        path = os.path.join(self.dir, 'two.mp4')
        open(path, 'wb').close()
        self.store.set_file(self.echo, self.ident(1, 2), path)
        with mock.patch.object(rt, 'mpv_append_playlist', side_effect=lambda p, title, stop_at_end: self.mpv.append(p, title)) as append:
            self.click()
        append.assert_called_once_with(path, 'Echo \u00b7 S01E02 Name 12', stop_at_end=True)
        self.assertNotIn(self.ident(1, 2), self.resolved)  # the site is not asked about it
        self.go_to(1)
        self.assertEqual(self.mpv.entries, [self.address(1, 1), path, self.address(1, 3)])
        self.assertEqual(rt.playing_media_episode(self.echo), self.ident(1, 2))
        self.go_to(2)
        self.assertTrue(self.watched(1, 2))

    def test_when_mpv_is_gone_nothing_is_asked_of_the_sites(self):
        self.click()
        asked = len(self.resolved)
        self.mpv.gone = True
        self.stub._stream_window_pass(self.session())
        self.assertEqual(len(self.resolved), asked)

    def test_an_append_that_mpv_refuses_ends_the_pass_and_is_not_held_against_the_episode(self):
        self.mpv.refuses = True
        self.click()
        self.assertEqual((self.labels(), self.resolved), (['s1e1'], [self.ident(1, 1), self.ident(1, 2)]))  # (the second was not asked)
        self.assertEqual(self.session().skipped, set())
        self.assertIsNone(self.session().episode_of(self.address(1, 2)))
        self.mpv.refuses = False
        self.stub._stream_window_pass(self.session())
        self.assertEqual(self.labels(), ['s1e1', 's1e2'])

    def test_an_entry_is_not_appended_to_an_mpv_that_went_idle_while_the_site_was_asked(self):
        self.gated = {self.ident(1, 2)}
        self.gate.clear()
        self.stub.on_library_row_clicked(self.echo)
        self.assertTrue(self.entered.wait(5))
        self.mpv.current = None  # (the first stream failed: mpv is on nothing; appending would start the new entry on its own)
        self.gate.set()
        self.settle_threads()
        self.run_idle()
        self.assertEqual((self.mpv.entries, self.mpv.appended, self.resolved), ([self.address(1, 1)], [], [self.ident(1, 1), self.ident(1, 2)]))
        self.assertEqual(self.session().skipped, set())  # (the episode is not held against: a later pass may ask for it)

    def test_an_entry_is_not_appended_to_an_mpv_that_quit_while_the_site_was_asked_and_that_is_no_error(self):
        self.gated = {self.ident(1, 2)}
        self.gate.clear()
        self.stub.on_library_row_clicked(self.echo)
        self.assertTrue(self.entered.wait(5))
        self.mpv.gone = True
        self.gate.set()
        self.settle_threads()
        self.run_idle()
        self.assertEqual((self.mpv.appended, self.known_at_append), ([], []))  # (mpv was not asked to take it)
        self.assertEqual(self.logs, [])  # (and nothing went wrong in the thread)

    def test_when_mpv_plays_something_else_the_window_is_left_alone(self):
        self.click()
        self.mpv.entries.insert(0, 'https://other.example/live.m3u8')
        self.mpv.current = 0
        asked = len(self.resolved)
        self.stub._stream_window_pass(self.session())
        self.assertEqual((len(self.resolved), self.mpv.removed), (asked, []))

    # -- the thread

    def test_a_request_made_while_the_window_is_being_made_is_not_lost(self):
        self.gated = {self.ident(1, 2)}
        self.gate.clear()
        passes = []
        original = self.stub._stream_window_pass
        patcher = mock.patch.object(self.stub, '_stream_window_pass', side_effect=lambda session: (passes.append(session), original(session))[1])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.stub.on_library_row_clicked(self.echo)
        self.assertTrue(self.entered.wait(5))
        session = self.session()
        self.stub._stream_window_start(session)  # (a move, while the first pass waits for the site)
        self.assertTrue(session.again)
        self.gate.set()
        self.settle_threads()
        self.run_idle()
        self.assertFalse(session.running)
        self.assertEqual(len(passes), 2)  # (the first pass, and the one that was asked for meanwhile)
        self.assertEqual(self.labels(), ['s1e1', 's1e2'])

    def test_a_pass_that_fails_is_logged_without_an_address_and_the_thread_ends(self):
        self.click()
        with mock.patch.object(rt, 'plan_neighbours', side_effect=RuntimeError('boom at https://secret.example/x')):
            self.stub._stream_window_start(self.session())
            self.settle_threads()
        self.assertFalse(self.session().running)
        self.assertTrue(any('the stream playlist could not be kept: RuntimeError' in line for line in self.logs))
        self.assertFalse(any('secret.example' in line for line in self.logs))


class TestAPlayerThatSendsAPlaceholder(unittest.TestCase):
    def test_a_clip_of_a_minute_is_one_and_a_whole_or_unknown_length_is_not(self):
        for seconds, placeholder in ((60.0, True), (2400.0, False), (0, False)):
            with mock.patch.object(rt, 'stream_seconds', return_value=seconds):
                self.assertEqual(rt.FollowingMixin._is_placeholder('https://cdn.example/x.m3u8', {}), placeholder)


@unittest.skipUnless(shutil.which('mpv') and shutil.which('ffmpeg'), 'mpv and ffmpeg are not installed')
class TestTheStreamWindowInARealMpv(FollowingCase):
    """M3 with nothing mocked but the provider and the clock of the watcher: a click puts the neighbours of the episode in a real mpv, served only
    to the right headers, and as the owner goes on (`playlist-next`) the row and the marks follow; a *previous* changes nothing."""

    REFERER, AGENT, TOKEN = (test_playback.TestPlayStreamInARealMpv.REFERER, test_playback.TestPlayStreamInARealMpv.AGENT,
                             test_playback.TestPlayStreamInARealMpv.TOKEN)
    property = test_playback.TestPlayStreamInARealMpv.property
    property_or_none = test_playback.TestPlayStreamInARealMpv.property_or_none

    @classmethod
    def setUpClass(cls):
        test_playback.TestPlayStreamInARealMpv.setUpClass.__func__(cls)
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=duration=60:size=160x90:rate=10', '-f', 'lavfi',  # (60 s: the
                        '-i', 'sine=frequency=440:duration=60', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-g', '10',  # owner's
                        '-c:a', 'aac', '-shortest', '-f', 'hls', '-hls_time', '2', '-hls_list_size', '0', '-hls_playlist_type', 'vod',  # finger is slow)
                        os.path.join(cls.dir, 'long.m3u8')], check=True)
        for name in os.listdir(cls.dir):
            if name.startswith('long'):
                with open(os.path.join(cls.dir, name), 'rb') as served:
                    cls.files['/' + name] = served.read()

    def setUp(self):
        super().setUp()
        test_playback.TestPlayStreamInARealMpv.setUp(self)  # the mpv, the socket, the requests the server has seen
        self.settings.update(ahead=2, behind=1)
        self.echo = self.track('tv', 5, 'Echo')
        headers = {'Referer': self.REFERER, 'User-Agent': self.AGENT, 'X-Token': self.TOKEN}
        self.asked = []

        def resolve(episode):
            self.asked.append(episode['id'])
            return {'video': {'url': f'{self.base}/long.m3u8?e={episode["episode"]}', 'headers': headers}, 'subs': []}  # (an address of its own)
        self.registry.add('one', {'Echo': ECHO_PAGE},
                          {ECHO_PAGE: ('Echo (the site)', [site_episode(1, n, f'Echo (the site) S01E0{n} Name {n}') for n in (1, 2, 3, 4, 5, 6)])},
                          resolve=resolve)
        self.follow()
        for number in range(1, 7):
            self.addCleanup(rt.clear_media_playing, self.echo, self.ident(number))
        self.threads_before = set(threading.enumerate())
        original = rt._watch_local_playback  # (the watcher looks every 0.2 s here, not every 2)

        def quick(*args, **kwargs):
            return original(*args, poll=0.2, **kwargs)
        patcher = mock.patch.object(rt, '_watch_local_playback', side_effect=quick)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.end_the_watchers)

    def ident(self, number):
        return f'https://site.example/e/s1-e{number}'

    def address(self, number):
        from flux_tray import hls  # mpv is given this program's copy of the playlist, named for the address
        name = hashlib.sha256(f'{self.base}/long.m3u8?e={number}'.encode()).hexdigest()[:24]
        return os.path.join(hls.PLAYLIST_COPIES, name + '.m3u8')

    def end_the_watchers(self):
        try:
            rt._mpv_ipc([['quit']])
        except Exception:
            pass  # mpv is gone already
        joined = set()
        while True:  # every thread the test started, and the ones those start: a click's `_stream_thread` starts its watcher as it ends,
            late = [t for t in threading.enumerate() if t not in self.threads_before and t not in joined and t is not threading.current_thread()]
            if not late:  # and one that outlived the test would hand its work to the next test's mpv and idle list
                return
            for thread in late:
                thread.join(10)
                joined.add(thread)

    def entries(self):
        return [entry['filename'] for entry in rt.mpv_playlist() or []]

    def listed(self):
        """The numbers of the episodes in mpv's list, in its order: whether an entry is the address of
        its stream or its file."""
        session = self.stub._library_session
        found = [session.episode_of(address) for address in self.entries()] if session else []
        return [int(i.rsplit('e', 1)[1]) for i in found if i]

    def pump(self, condition, timeout=20):
        """What the watcher and the window hand to the main loop is run here until `condition` holds."""
        end = time.time() + timeout
        while time.time() < end:
            self.run_idle()
            if condition():
                return True
            time.sleep(0.05)
        self.run_idle()
        return bool(condition())

    def press(self, command):
        time.sleep(0.5)  # the watcher (every 0.2 s) has seen where the episode is, as it has by the time a person presses
        self.assertTrue(rt._mpv_ipc([[command]]))

    def title_is(self, title):
        return lambda: self.property_or_none('media-title') == title and self.property_or_none('duration')

    def watched(self, number):
        return self.store.episode(self.echo, self.ident(number))['played'] is not None

    def test_the_episode_before_and_the_one_after_are_put_in_mpv_around_the_one_played(self):
        for number in (1, 2):
            self.store.mark_watched(self.echo, self.ident(number), 1.0)
        self.stub.on_library_row_clicked(self.echo)
        self.assertTrue(self.pump(lambda: self.listed() == [2, 3, 4]), (self.entries(), self.logs))
        self.assertTrue(wait_until(self.title_is('Echo \u00b7 S01E03 Name 3'), 8), self.requests)
        self.assertEqual(self.property('playlist-pos'), 1)  # (the one before it was moved there, under what plays)
        self.press('playlist-next')
        self.assertTrue(wait_until(self.title_is('Echo \u00b7 S01E04 Name 4'), 8), self.requests)
        self.assertTrue(self.pump(lambda: self.watched(3)), self.logs)
        self.assertTrue(self.pump(lambda: self.listed() == [3, 4, 5]), (self.entries(), self.logs))
        for path, headers in self.requests:  # every entry's playlist and segments, asked the way the site wants
            self.assertEqual((headers.get('Referer'), headers.get('User-Agent'), headers.get('X-Token')), (self.REFERER, self.AGENT, self.TOKEN), path)

    def test_a_previous_marks_nothing_and_the_episode_it_left_keeps_its_place(self):
        for name, value in (('RESUME_MIN_SECONDS', 1), ('RESUME_REWIND_SECONDS', 0.5)):  # (the clip is 60 s long; a place is kept after 20)
            patcher = mock.patch.object(rt, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.stub.on_library_row_clicked(self.echo)
        self.assertTrue(self.pump(lambda: self.listed() == [1, 2]), (self.entries(), self.logs))
        self.press('playlist-next')
        self.assertTrue(wait_until(self.title_is('Echo \u00b7 S01E02 Name 2'), 8), self.requests)
        self.assertTrue(self.pump(lambda: self.watched(1)), self.logs)
        self.press('playlist-next')
        self.assertTrue(wait_until(lambda: (self.property_or_none('time-pos') or 0) >= 1.5 and self.property_or_none('media-title') == 'Echo \u00b7 S01E03 Name 3', 8))
        self.assertTrue(self.pump(lambda: self.listed() == [2, 3, 4]), (self.entries(), self.logs))
        self.press('playlist-prev')
        self.assertTrue(wait_until(self.title_is('Echo \u00b7 S01E02 Name 2'), 8), self.requests)
        self.assertTrue(self.pump(lambda: not self.watched(3) and self.store.episode(self.echo, self.ident(3))['resume'] is not None), self.logs)
        self.assertTrue(self.pump(lambda: self.listed() == [1, 2, 3]), (self.entries(), self.logs))
        self.assertTrue(self.watched(2))  # (watched when it was left for the third: playing it again changes nothing)
        self.press('playlist-next')  # forward again: the third is followed once more
        self.assertTrue(self.pump(lambda: rt.playing_media_episode(self.echo) == self.ident(3)), self.logs)
        self.assertTrue(self.pump(lambda: self.listed() == [2, 3, 4]), (self.entries(), self.logs))

    def test_a_list_of_files_and_streams_is_followed_from_one_kind_to_the_other(self):
        paths = {}
        for number in (1, 3):  # 1 and 3 are saved, the others come from the site
            paths[number] = os.path.join(self.dir, f'{number}.mp4')
            subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-i', os.path.join(type(self).dir, 'long.m3u8'), '-c', 'copy',
                            paths[number]], check=True)
            self.store.set_file(self.echo, self.ident(number), paths[number])
        self.stub.on_library_row_clicked(self.echo)
        self.assertTrue(self.pump(lambda: self.listed() == [1, 2]), (self.entries(), self.logs))
        self.assertEqual(self.entries()[0], paths[1])
        self.assertTrue(wait_until(self.title_is('Echo \u00b7 S01E01 Name 1'), 8))
        self.assertTrue(wait_until(lambda: (self.property_or_none('time-pos') or 0) >= 2.5, 8))  # (left sooner it would not count)
        self.press('playlist-next')  # from a file to a stream
        self.assertTrue(wait_until(self.title_is('Echo \u00b7 S01E02 Name 2'), 8), self.requests)
        self.assertTrue(self.pump(lambda: self.watched(1)), self.logs)
        self.assertTrue(self.pump(lambda: self.listed() == [1, 2, 3]), (self.entries(), self.logs))
        self.assertEqual(self.entries()[2], paths[3])
        self.assertTrue(wait_until(lambda: (self.property_or_none('time-pos') or 0) >= 2.5, 8))
        self.press('playlist-next')  # and from a stream to a file
        self.assertTrue(wait_until(self.title_is('Echo \u00b7 S01E03 Name 3'), 8))
        self.assertTrue(self.pump(lambda: self.watched(2)), self.logs)
        self.assertTrue(self.pump(lambda: self.listed() == [2, 3, 4]), (self.entries(), self.logs))
        self.assertEqual(self.asked, [self.ident(2), self.ident(4)])  # the site is not asked about a saved one

    def test_a_click_while_another_title_plays_replaces_the_whole_list_and_the_old_window_stops(self):
        self.stub.on_library_row_clicked(self.echo)
        self.assertTrue(self.pump(lambda: self.listed() == [1, 2]))
        self.pump(lambda: False, 0.5)  # (the click is over: the title can be clicked again)
        self.stub.on_library_row_clicked(self.echo)
        self.assertTrue(self.pump(lambda: self.listed() == [1, 2] and self.asked.count(self.ident(1)) == 2))
        self.assertEqual(self.property('playlist-count'), 2)  # (not four: the second click started the list again)
