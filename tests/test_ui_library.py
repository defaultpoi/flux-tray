import copy
import json
import os
import shutil
import subprocess
import threading
import time
import types
import unittest
from unittest import mock

from facade import rt
from fakes_tmdb import FakeApi, load_samples, result, without_markers
from helpers import TmpConfigCase
from flux_tray.ui import rows as ui_rows
from test_ui_popup import with_real_popup_builders

SAMPLES = load_samples()
TOKEN = 'tmdb-read-access-token'
OMDB_KEY = 'omdb-key-9876'
REAL_GTK = unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')

OMDB_FIGHT_CLUB = {'Response': 'True', 'imdbID': 'tt0137523', 'Title': 'Fight Club', 'Year': '1999', 'Type': 'movie', 'Rated': 'R',
                   'imdbRating': '8.8', 'imdbVotes': '2,500,000', 'Metascore': '67', 'Director': 'David Fincher',
                   'Writer': 'Chuck Palahniuk, Jim Uhls', 'Actors': 'Brad Pitt, Edward Norton', 'Awards': 'Nominated for 1 Oscar',
                   'BoxOffice': '$37,030,102', 'DVD': 'N/A', 'Production': 'N/A', 'Website': 'N/A',
                   'Ratings': [{'Source': 'Internet Movie Database', 'Value': '8.8/10'},
                               {'Source': 'Rotten Tomatoes', 'Value': '81%'}]}
OMDB_THRONES = {'Response': 'True', 'imdbID': 'tt0944947', 'Title': 'Game of Thrones', 'Type': 'series', 'Rated': 'TV-MA',
                'imdbRating': '9.2', 'imdbVotes': '2,400,000', 'Metascore': 'N/A', 'Director': 'N/A', 'Writer': 'David Benioff',
                'Actors': 'Emilia Clarke', 'Awards': 'Won 59 Primetime Emmys', 'totalSeasons': '8',
                'Ratings': [{'Source': 'Internet Movie Database', 'Value': '9.2/10'}]}


def title(kind, ident, name, **kw):
    return rt.parse_result(result(kind, ident, name, **kw))


def label_texts(widget):
    """The text of every label under a widget, in the order they are packed."""
    found = []

    def walk(w):
        if isinstance(w, rt.Gtk.Label):
            found.append(w.get_text())
        if isinstance(w, rt.Gtk.Container):
            for child in w.get_children():
                walk(child)
    walk(widget)
    return found


def find_buttons(widget):
    found = []

    def walk(w):
        if isinstance(w, rt.Gtk.Button):
            found.append(w)
        if isinstance(w, rt.Gtk.Container):
            for child in w.get_children():
                walk(child)
    walk(widget)
    return found


def wait_until(case, condition, seconds=5):
    deadline = time.time() + seconds
    while not condition():
        if time.time() > deadline:
            case.fail('timed out')
        time.sleep(0.01)


class Stub(rt.LibraryMixin):
    """What the library mixin needs of the rest of the app."""

    def __init__(self, store):
        self.init_library(store)
        self.popup = mock.MagicMock()
        self.popup.get_visible.return_value = True
        self.shown, self.hidden, self.refreshed = [], 0, 0
        self.start_library_follow = mock.Mock()  # the passes of the following are tested in test_ui_following
        self._on_media_row_leave = mock.Mock()
        self.note_request_failure = mock.Mock()  # ui/connectivity.py

    def _show_metadata_popover(self, row, widget):
        self.shown.append((row, widget))

    def _hide_metadata_popover(self):
        self.hidden += 1

    def _library_refresh_popup(self):
        self.refreshed += 1
        return False


class LibraryCase(TmpConfigCase):
    def setUp(self):
        super().setUp()
        self.idle, self.logs = [], []
        for patcher in (mock.patch.object(rt.GLib, 'idle_add', side_effect=lambda f, *a: self.idle.append((f, a))),
                        mock.patch.object(rt, '_log', side_effect=self.logs.append),
                        # the hover's poster thread would fetch from the real TMDb and queue its picture in a later test
                        mock.patch.object(ui_rows, 'threading', types.SimpleNamespace(Thread=mock.Mock()))):
            patcher.start()
            self.addCleanup(patcher.stop)
        rt._rate_limited_until[0] = 0.0
        self.db = rt.Db(':memory:', rt.MIGRATIONS + rt.LIBRARY_MIGRATIONS)
        self.addCleanup(self.db.close)
        self.store = rt.LibraryStore(self.db)
        self.stub = Stub(self.store)
        self.addCleanup(self.stop_downloads, self.stub.library_queue)  # (a test may put a mock in its place)
        # a click's details thread outlives the test's TMDb and asks the real one; the tests of the details take it back
        self.stub._library_load_details = mock.Mock()

    def stop_downloads(self, queue):
        """A heart starts a real download thread. Left running, it asks for the rows to be refreshed after the test's
        database is closed and its GLib.idle_add is real again, so a later test's main loop runs that."""
        queue.cancel_keys(list(queue.states()), wait=5)
        self.assertTrue(queue.wait_idle(10))

    def run_idle(self):
        pending, self.idle[:] = list(self.idle), []
        for function, args in pending:
            function(*args)

    def serving(self, routes):
        api = FakeApi(routes)
        api.__enter__()
        self.addCleanup(api.__exit__, None, None, None)
        for name, value in (('TMDB_V3', api.v3), ('TMDB_V4', api.v4), ('OMDB_URL', api.base + '/')):
            patcher = mock.patch.object(rt, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return api

    def fill(self):
        """Three titles in trending (Gamma moved up two, Alpha and Beta down one), two tracked and one seen."""
        self.store.set_genres({18: 'Drama', 53: 'Thriller', 878: 'Science Fiction'}, 1.0)
        first = [title('movie', 1, 'Alpha', vote=8.0, genre_ids=(18,)), title('tv', 2, 'Beta', vote=0, votes=0, genre_ids=(53,)),
                 title('movie', 3, 'Gamma', date='2999-01-01', vote=0, votes=0, genre_ids=(878,))]
        self.store.replace_catalog('trending', 'Trending', first, 1.0)
        self.store.replace_catalog('trending', 'Trending', [first[2], first[0], first[1]], 2.0)
        self.store.upsert_titles([title('movie', 4, 'Delta'), title('tv', 5, 'Echo'), title('movie', 6, 'Zulu')], 1.0)
        self.store.mark('movie:4', 'track', 5.0)
        self.store.mark('tv:5', 'track', 6.0, (2, 5))
        self.store.mark('movie:6', 'seen', 7.0)


class TestALibraryTestLeavesNoDownloadThread(unittest.TestCase):
    def test_a_download_still_running_when_a_test_ends_is_waited_for(self):
        queues = []

        class Leaves(LibraryCase):
            def runTest(self):
                queues.append(self.stub.library_queue)
                self.stub.library_queue.enqueue([rt.DownloadJob('movie:1', lambda control: time.sleep(0.3), 'movie:1')])

        result = unittest.TestResult()
        Leaves().run(result)
        self.assertEqual((result.errors, result.failures), ([], []))
        self.assertTrue(queues[0].wait_idle(0))


@REAL_GTK
class TestTheAccordion(LibraryCase):
    def setUp(self):
        super().setUp()
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        self.fill()
        self.accordion = rt.LibraryAccordion(self.stub)
        self.header, self.revealer = self.accordion.build()
        self.stub._media_accordion = self.accordion

    def rows(self, listbox):
        return listbox.get_children()

    def test_with_the_accordion_closed_no_rows_are_made_and_the_counts_are_there(self):
        self.accordion.refresh()
        for listbox in (self.accordion.discover_listbox, self.accordion.track_listbox, self.accordion.dismissed_listbox):
            self.assertEqual(self.rows(listbox), [])
        self.assertEqual([self.accordion._tab_labels[i].get_text() for i in range(4)],
                         ['Watch', 'Find (3)', 'Track (2)', 'Seen (1)'])
        self.assertEqual(self.accordion.header_label.get_text(), 'Movies (0 - 3)')  # Watch's rows, then Discover's

    def test_opening_it_makes_no_rows_of_find_track_or_seen_and_each_makes_its_own_when_it_is_first_shown(self):
        self.accordion.refresh()
        self.revealer.show_all()  # a page can be chosen only once it is shown
        self.accordion._on_header_clicked(None)
        self.accordion.refresh()  # (as news that arrives while it is open does)
        self.assertTrue(self.revealer.get_reveal_child())
        others = (self.accordion.discover_listbox, self.accordion.track_listbox, self.accordion.dismissed_listbox)
        self.assertEqual([self.rows(listbox) for listbox in others], [[], [], []])
        self.accordion.notebook.set_current_page(1)
        self.assertEqual([r.discovery_item['title'] for r in self.rows(self.accordion.discover_listbox)], ['Gamma', 'Alpha', 'Beta'])
        self.assertEqual(self.rows(self.accordion.track_listbox), [])
        self.accordion.notebook.set_current_page(2)
        self.assertEqual([r.track_key for r in self.rows(self.accordion.track_listbox)], ['tv:5', 'movie:4'])
        self.accordion.notebook.set_current_page(3)
        self.assertEqual([r.discovery_item['title'] for r in self.rows(self.accordion.dismissed_listbox)], ['Zulu'])

    def test_a_refresh_while_it_is_open_remakes_them_and_closing_and_refreshing_drops_them(self):
        self.accordion.expand()
        self.store.upsert_titles([title('movie', 7, 'Newcomer')], 3.0)
        self.store.replace_catalog('trending', 'Trending', [title('movie', 7, 'Newcomer')], 3.0)
        self.accordion.refresh()
        self.assertEqual([r.discovery_item['title'] for r in self.rows(self.accordion.discover_listbox)], ['Newcomer'])
        self.accordion.collapse()
        self.accordion.refresh()
        self.assertEqual(self.rows(self.accordion.discover_listbox), [])
        self.assertEqual(self.accordion._tab_labels[1].get_text(), 'Find (1)')

    def test_a_discover_row_is_the_old_row_with_its_places_title_and_line(self):
        self.accordion.expand()
        gamma, alpha, beta = self.rows(self.accordion.discover_listbox)
        self.assertEqual(label_texts(gamma), ['▲2', 'Gamma', 'MOVIE', '📅 2999-01-01 🎭 Science Fiction'])
        self.assertEqual(label_texts(alpha), ['▼1', 'Alpha', 'MOVIE', '⭐ 8.0 🎭 Drama'])
        self.assertEqual(label_texts(beta), ['▼1', 'Beta', 'SERIES', '🎭 Thriller'])
        self.assertEqual(alpha.get_child().popover_data, {'type': 'library', 'key': 'movie:1'})

    def test_a_track_row_says_what_the_title_is_and_where_it_starts(self):
        self.accordion.expand()
        echo, delta = self.rows(self.accordion.track_listbox)
        self.assertEqual(label_texts(echo), ['Echo', 'SERIES', 'Looking for a site… (from S02E05)', 'From S02E05', '\u2661'])
        self.assertEqual(label_texts(delta), ['Delta', 'MOVIE', 'Looking for a site…'])
        self.assertEqual(delta.get_child().popover_data, {'type': 'library', 'key': 'movie:4'})

    def test_a_click_on_a_title_of_discover_tracks_it(self):
        self.accordion.expand()
        beta = self.rows(self.accordion.discover_listbox)[2]
        self.accordion._on_discover_row_activated(None, beta)
        self.assertEqual(self.store.mark_of('tv:2')['state'], 'track')
        self.assertEqual([r.discovery_item['title'] for r in self.rows(self.accordion.discover_listbox)], ['Gamma', 'Alpha'])
        self.assertEqual([r.track_key for r in self.rows(self.accordion.track_listbox)], ['tv:2', 'tv:5', 'movie:4'])
        self.assertEqual(self.accordion._tab_labels[1].get_text(), 'Find (2)')
        self.assertEqual(self.accordion._tab_labels[2].get_text(), 'Track (3)')
        self.assertEqual(self.accordion.header_label.get_text(), 'Movies (0 - 2)')

    def test_a_right_click_on_a_title_of_discover_makes_it_seen(self):
        self.accordion.expand()
        alpha = self.rows(self.accordion.discover_listbox)[1]
        self.accordion.discover_listbox.get_row_at_y = lambda y: alpha
        self.assertTrue(self.accordion._on_discover_button_press(None, mock.Mock(button=3, y=5)))
        self.assertEqual(self.store.mark_of('movie:1')['state'], 'seen')
        self.assertEqual([r.discovery_item['title'] for r in self.rows(self.accordion.discover_listbox)], ['Gamma', 'Beta'])
        self.assertEqual([r.discovery_item['title'] for r in self.rows(self.accordion.dismissed_listbox)], ['Alpha', 'Zulu'])

    def test_a_left_button_press_in_discover_is_left_to_the_row(self):
        self.accordion.expand()
        self.assertFalse(self.accordion._on_discover_button_press(None, mock.Mock(button=1, y=5)))

    def test_a_middle_click_on_a_title_of_discover_watches_it_now_and_neither_tracks_nor_dismisses_it(self):
        self.accordion.expand()
        alpha = self.rows(self.accordion.discover_listbox)[1]
        self.accordion.discover_listbox.get_row_at_y = lambda y: alpha
        self.stub.watch_now = mock.Mock()
        with mock.patch.object(self.stub, 'library_choose') as chosen, mock.patch.object(self.stub, 'library_dismiss') as dismissed:
            self.assertTrue(self.accordion._on_discover_button_press(None, mock.Mock(button=2, y=5)))
        self.stub.watch_now.assert_called_once_with('movie:1')
        chosen.assert_not_called()
        dismissed.assert_not_called()
        self.assertIsNone(self.store.mark_of('movie:1'))
        self.assertEqual([r.discovery_item['title'] for r in self.rows(self.accordion.discover_listbox)], ['Gamma', 'Alpha', 'Beta'])
        self.assertEqual(self.accordion._tab_labels[1].get_text(), 'Find (3)')

    def test_the_other_buttons_do_not_watch_now(self):
        self.accordion.expand()
        alpha = self.rows(self.accordion.discover_listbox)[1]
        self.accordion.discover_listbox.get_row_at_y = lambda y: alpha
        self.stub.watch_now = mock.Mock()
        for button in (1, 3):
            self.accordion._on_discover_button_press(None, mock.Mock(button=button, y=5))
        self.stub.watch_now.assert_not_called()

    def test_a_middle_press_that_is_not_on_a_title_is_left_alone(self):
        self.accordion.expand()
        self.accordion.discover_listbox.get_row_at_y = lambda y: None
        self.stub.watch_now = mock.Mock()
        self.assertFalse(self.accordion._on_discover_button_press(None, mock.Mock(button=2, y=5000)))
        self.stub.watch_now.assert_not_called()

    def test_the_row_of_a_title_being_watched_now_says_what_that_says_and_nothing_else_changes(self):
        self.accordion.expand()
        before = [label_texts(r) for r in self.rows(self.accordion.discover_listbox)]
        self.stub.library_watch_now['movie:1'] = 'Looking\u2026'
        self.accordion.refresh_find_row('movie:1')
        gamma, alpha, beta = self.rows(self.accordion.discover_listbox)
        self.assertEqual(label_texts(alpha), ['\u25bc1', 'Alpha', 'MOVIE', 'Looking\u2026'])
        self.assertEqual([label_texts(gamma), label_texts(beta)], [before[0], before[2]])
        self.assertEqual(alpha.discovery_item['_cache_key'], 'movie:1')  # still a row that a click tracks
        self.assertEqual(alpha.get_child().popover_data, {'type': 'library', 'key': 'movie:1'})
        self.stub.library_watch_now['movie:1'] = 'No source has this film.'
        self.accordion.refresh_find_row('movie:1')
        self.assertEqual(label_texts(self.rows(self.accordion.discover_listbox)[1]), ['\u25bc1', 'Alpha', 'MOVIE', 'No source has this film.'])
        del self.stub.library_watch_now['movie:1']
        self.accordion.refresh_find_row('movie:1')
        self.assertEqual([label_texts(r) for r in self.rows(self.accordion.discover_listbox)], before)

    def test_the_words_of_a_watch_now_stay_when_the_list_is_made_again(self):
        self.accordion.expand()
        self.stub.library_watch_now['tv:2'] = 'Looking\u2026'
        self.accordion.refresh()
        gamma, alpha, beta = self.rows(self.accordion.discover_listbox)
        self.assertEqual(label_texts(beta), ['\u25bc1', 'Beta', 'SERIES', 'Looking\u2026'])
        self.assertEqual(label_texts(alpha), ['\u25bc1', 'Alpha', 'MOVIE', '\u2b50 8.0 \U0001f3ad Drama'])

    def test_a_popup_built_again_drops_the_sentence_of_a_failed_watch_now_and_keeps_looking(self):
        self.stub.library_watch_now.update({'movie:1': 'No source has this film.', 'tv:2': 'Looking\u2026'})
        self.stub._library_watching_now.add('tv:2')
        accordion = rt.LibraryAccordion(self.stub)  # (the popup builds one each time it is built)
        header, revealer = accordion.build()
        self.stub._media_accordion = accordion
        accordion.expand()
        gamma, alpha, beta = self.rows(accordion.discover_listbox)
        self.assertEqual(label_texts(alpha), ['\u25bc1', 'Alpha', 'MOVIE', '\u2b50 8.0 \U0001f3ad Drama'])
        self.assertEqual(label_texts(beta), ['\u25bc1', 'Beta', 'SERIES', 'Looking\u2026'])

    def test_a_title_the_filter_hides_gets_no_row_from_a_watch_now(self):
        self.accordion.expand()
        self.accordion.filter.kind = 'movie'
        self.accordion._refresh_discover_tab()
        self.assertEqual([r.discovery_item['title'] for r in self.rows(self.accordion.discover_listbox)], ['Gamma', 'Alpha'])
        self.stub.library_watch_now['tv:2'] = 'Looking\u2026'
        self.accordion.refresh_find_row('tv:2')
        self.assertEqual([r.discovery_item['title'] for r in self.rows(self.accordion.discover_listbox)], ['Gamma', 'Alpha'])

    def test_refreshing_a_row_before_the_rows_are_made_does_nothing(self):
        self.stub.library_watch_now['movie:1'] = 'Looking\u2026'
        self.assertFalse(self.accordion.refresh_find_row('movie:1'))
        self.assertEqual(self.rows(self.accordion.discover_listbox), [])

    def test_a_click_on_a_seen_title_tracks_it_again(self):
        self.accordion.expand()
        zulu, = self.rows(self.accordion.dismissed_listbox)
        self.accordion._on_dismissed_row_activated(None, zulu)
        self.assertEqual(self.store.mark_of('movie:6')['state'], 'track')
        self.assertEqual(self.rows(self.accordion.dismissed_listbox), [])
        self.assertEqual([r.track_key for r in self.rows(self.accordion.track_listbox)], ['movie:6', 'tv:5', 'movie:4'])

    def test_a_track_row_has_no_button_to_stop_it(self):
        self.accordion.expand()
        echo, delta = self.rows(self.accordion.track_listbox)
        self.assertEqual([b.get_label() for b in find_buttons(echo)], ['From S02E05', '\u2661'])
        self.assertEqual(find_buttons(delta), [])

    def test_stop_tracking_sends_the_title_to_seen(self):
        self.accordion.expand()
        delta = self.rows(self.accordion.track_listbox)[1]
        self.accordion.track_listbox.get_row_at_y = lambda y: delta
        self.assertTrue(self.accordion._on_track_button_press(None, mock.Mock(button=3, y=5)))
        self.run_idle()
        self.assertEqual(self.store.mark_of('movie:4')['state'], 'seen')
        self.assertEqual([r.track_key for r in self.rows(self.accordion.track_listbox)], ['tv:5'])
        self.assertEqual([r.discovery_item['title'] for r in self.rows(self.accordion.dismissed_listbox)], ['Delta', 'Zulu'])

    def test_a_right_click_on_a_tracked_title_stops_it_too(self):
        self.accordion.expand()
        echo = self.rows(self.accordion.track_listbox)[0]
        self.accordion.track_listbox.get_row_at_y = lambda y: echo
        self.assertTrue(self.accordion._on_track_button_press(None, mock.Mock(button=3, y=5)))
        self.run_idle()
        self.assertEqual(self.store.mark_of('tv:5')['state'], 'seen')

    def test_a_notice_is_the_first_row_of_discover(self):
        self.stub.library_notice = 'TMDb refused the key (HTTP 401)'
        self.accordion.expand()
        first = self.rows(self.accordion.discover_listbox)[0]
        self.assertEqual(label_texts(first), ['TMDb refused the key (HTTP 401)'])
        self.assertFalse(first.get_activatable())
        self.accordion._on_discover_row_activated(None, first)  # nothing to choose
        self.assertEqual(self.store.discover_count(['trending']), 3)
        self.assertEqual(self.accordion._tab_labels[1].get_text(), 'Find (3)')  # the notice is not counted

    def test_what_a_tab_lists_is_read_from_the_catalogs_in_the_config(self):
        self.store.replace_catalog('list:9', 'Mine', [title('movie', 9, 'Nine')], 3.0, trend=False)
        self.conf('[movies]\n[catalogs]\nlist:9|Mine\ntrending\n')
        self.accordion.expand()
        self.assertEqual([r.discovery_item['title'] for r in self.rows(self.accordion.discover_listbox)],
                         ['Nine', 'Gamma', 'Alpha', 'Beta'])

    def test_a_motion_over_a_row_asks_for_its_hover(self):
        self.accordion.expand()
        alpha = self.rows(self.accordion.discover_listbox)[1]
        self.accordion.discover_listbox.get_row_at_y = lambda y: alpha
        self.stub._on_media_row_enter = mock.Mock()
        self.accordion._on_listbox_motion(self.accordion.discover_listbox, mock.Mock(y=5))
        self.stub._on_media_row_enter.assert_called_once_with(alpha.get_child(), None)


def find_all(widget, kind):
    found = []

    def walk(w):
        if isinstance(w, kind):
            found.append(w)
        if isinstance(w, rt.Gtk.Container):
            for child in w.get_children():
                walk(child)
    walk(widget)
    return found


def site_episode(season, number, title=None):
    ident = f'https://site/s{season}-e{number}'
    return {'id': ident, 'name': title or f'Episode {number}', 'season': season, 'episode': number, 'date': '',
            'data': {'id': ident, 'ref': ident, 'title': title or f'Episode {number}', 'driver': 'one'}}


@REAL_GTK
class TestSeenIsMadeAgain(LibraryCase):
    def test_a_title_that_comes_to_seen_while_the_accordion_is_open_gets_its_row(self):
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        self.fill()
        accordion = rt.LibraryAccordion(self.stub)
        accordion.build()
        accordion.expand()
        self.store.mark('movie:4', 'seen', 8.0)
        accordion.refresh_following()
        self.assertEqual([r.discovery_item['title'] for r in accordion.dismissed_listbox.get_children()], ['Delta', 'Zulu'])


@REAL_GTK
class TestTheDownloadOfAFavouriteInSeen(LibraryCase):
    def setUp(self):
        super().setUp()
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        self.fill()
        self.state = None
        self.stub.library_download_words = lambda key: self.state
        self.accordion = rt.LibraryAccordion(self.stub)
        self.accordion.build()
        self.accordion.expand()

    def row(self):
        return self.accordion.dismissed_listbox.get_children()[0]

    def test_the_row_says_how_far_it_is_and_the_same_row_follows_the_download(self):
        row = self.row()
        plain = row.line_label.get_text() if row.line_label else ''
        for self.state in (('queued', 'Waiting'), ('45%', 'Downloading'), ('failed', 'Download failed: x')):
            self.accordion.refresh_watch_rows()
            self.assertTrue(self.row().line_label.get_text().startswith(self.state[0]), self.state)
            self.assertEqual(self.row().get_tooltip_text(), self.state[1])
        row = self.row()
        self.state = ('failed again', 'x')
        self.accordion.refresh_watch_rows()
        self.assertIs(self.row(), row)
        self.state = None
        self.accordion.refresh_watch_rows()
        self.assertEqual(self.row().line_label.get_text() if self.row().line_label else '', plain)


class TestTheWordsOfADownload(LibraryCase):
    def test_they_are_said_of_a_favourite_film_only(self):
        self.fill()
        episode = {'id': 'e1'}
        self.stub.library.episodes = lambda key: [episode]
        self.stub.library.is_favourite = lambda key: True
        self.stub.library_queue = mock.Mock(state=mock.Mock(return_value={'state': 'downloading', 'percent': 45}))
        self.assertEqual(self.stub.library_download_words('movie:6')[0], '45%')
        self.stub.library.is_favourite = lambda key: False
        self.assertIsNone(self.stub.library_download_words('movie:6'))


@REAL_GTK
@unittest.skipUnless(shutil.which('xdotool') and os.environ.get('DISPLAY'), 'needs xdotool and a display')
class TestARealMiddleClick(LibraryCase):
    """docs/FAVOURITES-PLAN.md, F3, with a real X pointer (xdotool under Xvfb, no window manager): a middle click on a row of Find
    reaches `_on_discover_button_press` as button 2 and does not also track the title (GTK's list activates a row on the primary
    button only); a left click, the control, does track it, so the pointer does reach the list."""

    def setUp(self):
        super().setUp()
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        self.fill()
        self.accordion = rt.LibraryAccordion(self.stub)
        header, self.revealer = self.accordion.build()
        self.stub._media_accordion = self.accordion
        self.stub.watch_now = mock.Mock()
        self.window = rt.Gtk.Window()
        self.window.set_default_size(420, 600)
        self.window.add(self.revealer)
        self.addCleanup(self.window.destroy)
        self.accordion.expand()
        self.window.move(0, 0)
        self.window.show_all()
        self.accordion.notebook.set_current_page(1)  # Find (a page can be chosen only once it is shown)
        self.pump(lambda: self.window.get_window() is not None and self.window.get_window().is_viewable() and
                  self.accordion.discover_listbox.get_children()[0].get_mapped())
        self.assertEqual(self.accordion.notebook.get_current_page(), 1)

    @staticmethod
    def pump(until=None, seconds=3.0):
        """Lets GTK handle what is pending, until `until()` holds or the time is up (the events come from another process)."""
        end = time.time() + seconds
        while True:
            while rt.Gtk.events_pending():
                rt.Gtk.main_iteration_do(False)
            if (until is not None and until()) or time.time() > end:
                return
            time.sleep(0.02)

    def click(self, row, button):
        x, y = self.row_centre(row)
        subprocess.run(['xdotool', 'mousemove', '--sync', str(x), str(y), 'click', str(button)], check=True, timeout=10)

    def row_centre(self, row):
        """Where the middle of a row is on the screen."""
        _width, height = row.get_allocated_width(), row.get_allocated_height()
        _ok, root_x, root_y = self.window.get_window().get_origin()
        x, y = row.translate_coordinates(self.window, _width // 2, height // 2)
        return root_x + x, root_y + y

    def test_a_middle_click_watches_the_title_now_and_does_not_track_it_where_a_left_click_does(self):
        rows = self.accordion.discover_listbox.get_children()
        self.assertEqual([r.discovery_item['title'] for r in rows], ['Gamma', 'Alpha', 'Beta'])
        self.click(rows[1], 2)  # Alpha
        self.pump(lambda: self.stub.watch_now.called)
        self.stub.watch_now.assert_called_once_with('movie:1')
        self.pump(seconds=0.4)  # (a row that was activated would be tracked by now)
        self.assertIsNone(self.store.mark_of('movie:1'))
        self.assertEqual([r.discovery_item['title'] for r in self.accordion.discover_listbox.get_children()], ['Gamma', 'Alpha', 'Beta'])
        self.stub.watch_now.assert_called_once()
        # the control: the same pointer, the left button, tracks the title and does not watch it now
        self.click(self.accordion.discover_listbox.get_children()[0], 1)  # Gamma
        self.pump(lambda: self.store.mark_of('movie:3') is not None)
        self.assertEqual(self.store.mark_of('movie:3')['state'], 'track')
        self.stub.watch_now.assert_called_once()

    def test_a_right_click_still_makes_it_seen_and_does_not_watch_it_now(self):
        rows = self.accordion.discover_listbox.get_children()
        self.click(rows[1], 3)
        self.pump(lambda: self.store.mark_of('movie:1') is not None)
        self.assertEqual(self.store.mark_of('movie:1')['state'], 'seen')
        self.stub.watch_now.assert_not_called()


@REAL_GTK
class TestTheHeader(LibraryCase):
    """The accordion's header is `Movies`, and with something in Watch or Discover `Movies (6 - 20)`: the rows of Watch, then
    the rows of Discover (Track and Seen are not counted)."""

    def setUp(self):
        super().setUp()
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        self.accordion = rt.LibraryAccordion(self.stub)
        self.header, self.revealer = self.accordion.build()
        self.stub._media_accordion = self.accordion

    def header_text(self):
        self.accordion.refresh()
        return self.accordion.header_label.get_text()

    def test_it_is_called_movies_before_anything_is_counted(self):
        self.assertEqual(self.accordion.header_label.get_text(), 'Movies')
        self.assertEqual(self.header_text(), 'Movies')  # and with nothing to count it stays plain

    def test_it_says_the_rows_of_watch_and_then_those_of_discover(self):
        self.store.replace_catalog('trending', 'Trending',
                                   [title('movie', n, f'Title {n}', vote=8.0) for n in (1, 2, 3)], 1.0)
        self.store.upsert_titles([title('movie', 4, 'Delta')], 1.0)
        self.store.mark('movie:4', 'track', 6.0)
        self.store.merge_episodes('movie:4', [{**site_episode(None, None, 'Delta'), 'season': None, 'episode': None}])
        self.store.set_page('movie:4', 'fsonline_one', 'https://site/delta', 'Delta', 1.0)
        self.assertEqual(self.header_text(), 'Movies (1 - 3)')
        self.assertEqual([self.accordion._tab_labels[i].get_text() for i in (0, 1)], ['Watch (1)', 'Find (3)'])

    def test_the_four_tabs_are_called_watch_find_track_and_seen(self):
        self.assertEqual([self.accordion._tab_labels[i].get_text() for i in range(4)], ['Watch', 'Find', 'Track', 'Seen'])  # as built

    def test_the_counts_of_the_tabs_are_as_big_and_bold_as_their_names(self):
        self.store.replace_catalog('trending', 'Trending', [title('movie', 1, 'Alpha', vote=8.0)], 1.0)
        self.accordion.refresh()
        self.assertEqual(self.accordion._tab_labels[1].get_label(), '<b>Find (1)</b>')  # one bold run
        self.assertEqual(self.accordion._tab_labels[0].get_label(), '<b>Watch</b>')  # and nothing to count stays plain

    def test_the_numbers_are_as_big_and_bold_as_the_name(self):
        self.store.replace_catalog('trending', 'Trending', [title('movie', 1, 'Alpha', vote=8.0)], 1.0)
        self.accordion.refresh()
        markup = self.accordion.header_label.get_label()
        self.assertEqual(markup, '<b>Movies (0 - 1)</b>')  # one bold run: no smaller or lighter span for the numbers


@REAL_GTK
class TestTheWatchTabWhileStreaming(LibraryCase):
    """docs/STREAM-PLAN.md, M2: the default mode. The rows of Watch say what a click does, and nothing is downloaded."""

    def setUp(self):
        super().setUp()
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')  # (no mode=: stream is the default)
        self.store.upsert_titles([title('tv', 5, 'Echo'), title('movie', 4, 'Delta')], 1.0)
        self.store.mark('tv:5', 'track', 5.0, (1, 2))
        self.store.mark('movie:4', 'track', 6.0)
        self.store.set_follow('tv:5', {'imdb_id': None, 'status': 'Returning Series', 'next_air': '', 'seasons': [[1, 3], [2, 8]]}, 1.0)
        self.store.set_page('tv:5', 'fsonline_one', 'https://site/echo', 'Echo', 1.0)
        self.store.merge_episodes('tv:5', [site_episode(1, n) for n in (1, 2, 3)], (1, 2))
        self.store.merge_episodes('movie:4', [{**site_episode(None, None, 'Delta'), 'season': None, 'episode': None}])
        self.accordion = rt.LibraryAccordion(self.stub)
        self.header, self.revealer = self.accordion.build()
        self.stub._media_accordion = self.accordion
        self.accordion.refresh()

    def watch_rows(self):
        return self.accordion.watch_listbox.get_children()

    def test_a_row_says_stream_in_the_place_of_not_downloaded(self):
        film, show = self.watch_rows()
        self.assertEqual(label_texts(film), ['\u25cf', 'Delta', '- stream', '\u2661'])
        self.assertEqual(label_texts(show), ['\u25cf', 'Echo - S01E02 Episode 2', '- stream', '\u2661'])

    def test_a_failure_is_failed_on_the_row_in_place_with_its_sentence_in_the_hover(self):
        film, show = self.watch_rows()
        self.stub.library_streams['tv:5'] = ('failed', 'No source has this show.')
        self.accordion.refresh_watch_rows()
        self.assertEqual(self.watch_rows(), [film, show])  # the same rows, not made again
        self.assertEqual(label_texts(show)[2], '- failed')
        self.assertIn('Could not play it from the site: No source has this show.', show.get_tooltip_markup())

    def test_while_the_site_is_asked_the_row_says_looking(self):
        self.stub.library_streams['movie:4'] = ('looking', None)
        self.accordion.refresh_watch_rows()
        self.assertEqual(label_texts(self.watch_rows()[0])[2], '- Looking\u2026')

    def test_building_the_popup_again_forgets_what_a_failure_said(self):
        self.stub.library_streams['tv:5'] = ('failed', 'No source has this show.')
        rt.LibraryAccordion(self.stub)
        self.assertEqual(self.stub.library_streams, {})



@REAL_GTK
class TestTheWatchAndTrackTabs(LibraryCase):
    """Echo (a show, from S01E02, three episodes read) and Delta (a film a site has) are tracked; Foxtrot waits for a site."""

    def setUp(self):
        super().setUp()
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        self.store.upsert_titles([title('tv', 5, 'Echo'), title('movie', 4, 'Delta'), title('tv', 8, 'Foxtrot')], 1.0)
        self.store.mark('tv:5', 'track', 5.0, (1, 2))
        self.store.mark('movie:4', 'track', 6.0)
        self.store.mark('tv:8', 'track', 4.0)
        self.store.set_follow('tv:5', {'imdb_id': None, 'status': 'Returning Series', 'next_air': '', 'seasons': [[1, 3], [2, 8]]}, 1.0)
        self.store.set_page('tv:5', 'fsonline_one', 'https://site/echo', 'Echo', 1.0)
        self.store.merge_episodes('tv:5', [site_episode(1, n) for n in (1, 2, 3)], (1, 2))
        self.store.merge_episodes('movie:4', [{**site_episode(None, None, 'Delta'), 'season': None, 'episode': None}])
        self.accordion = rt.LibraryAccordion(self.stub)
        self.header, self.revealer = self.accordion.build()
        self.stub._media_accordion = self.accordion

    def watch_rows(self):
        return self.accordion.watch_listbox.get_children()

    def test_the_watch_tab_lists_what_a_site_has_with_something_to_watch_even_with_the_accordion_closed(self):
        self.accordion.refresh()
        self.assertEqual([r.library_key for r in self.watch_rows()], ['movie:4', 'tv:5'])  # the one tracked last first
        self.assertEqual(self.accordion._tab_labels[0].get_text(), 'Watch (2)')
        self.assertEqual(self.accordion.header_label.get_text(), 'Movies (2 - 0)')

    def test_a_row_says_the_title_its_next_episode_and_what_is_done_about_it(self):
        self.accordion.refresh()
        film, show = self.watch_rows()
        self.assertEqual(label_texts(film), ['\u25cf', 'Delta', '- stream', '\u2661'])  # (a film has a heart, a show none)
        self.assertEqual(label_texts(show), ['\u25cf', 'Echo - S01E02 Episode 2', '- stream', '\u2661'])  # the first is before the start
        self.assertEqual(show.get_child().popover_data, {'type': 'library', 'key': 'tv:5'})

    def test_a_row_that_is_downloading_shows_the_percent_in_place_without_being_made_again(self):
        self.db.run("INSERT INTO lib_favourites (key, added) VALUES ('tv:5', 1.0)")  # (only a favourite is told of a download)
        self.accordion.refresh()
        film, show = self.watch_rows()
        with mock.patch.object(self.stub.library_queue, 'state', side_effect=lambda key: {'state': 'downloading', 'percent': 42}
                               if key == ('tv:5', 'https://site/s1-e2') else None):
            self.accordion.refresh_watch_rows()
        self.assertEqual(self.watch_rows(), [film, show])  # the same rows
        self.assertEqual(label_texts(show)[2], '- 42%')

    def test_when_the_titles_listed_change_the_tab_is_made_again(self):
        self.accordion.refresh()
        self.store.mark_watched('movie:4', self.store.episodes('movie:4')[0]['id'], 9.0)
        self.accordion.refresh_watch_rows()
        self.assertEqual([r.library_key for r in self.watch_rows()], ['tv:5'])
        self.assertEqual(self.accordion._tab_labels[0].get_text(), 'Watch (1)')
        self.assertEqual(self.accordion.header_label.get_text(), 'Movies (1 - 0)')

    def test_a_click_plays_it_and_a_right_click_opens_its_menu(self):
        self.accordion.refresh()
        self.stub.on_library_row_clicked = mock.Mock()
        self.stub.show_library_menu = mock.Mock()
        row = self.watch_rows()[1]
        self.accordion._on_watch_row_activated(None, row)
        self.stub.on_library_row_clicked.assert_called_once_with('tv:5')
        event = mock.Mock(button=3, y=0)
        with mock.patch.object(self.accordion.watch_listbox, 'get_row_at_y', return_value=row):
            self.assertTrue(self.accordion._on_watch_button_press(None, event))
        self.stub.show_library_menu.assert_called_once_with(row, event)
        event.button = 1
        self.assertFalse(self.accordion._on_watch_button_press(None, event))

    def test_the_hover_of_a_watch_row_is_the_hover_of_its_title(self):
        self.accordion.refresh()
        box = self.watch_rows()[1].get_child()
        self.assertEqual(box.popover_data['key'], 'tv:5')

    def test_a_motion_over_a_watch_row_asks_for_its_hover_as_over_a_discover_row(self):
        self.accordion.refresh()
        row = self.watch_rows()[1]
        self.accordion.watch_listbox.get_row_at_y = lambda y: row
        self.stub._on_media_row_enter = mock.Mock()
        self.accordion._on_listbox_motion(self.accordion.watch_listbox, mock.Mock(y=5))
        self.stub._on_media_row_enter.assert_called_once_with(row.get_child(), None)
        self.assertIs(self.accordion._hovered_row, row)
        self.accordion._on_listbox_motion(self.accordion.watch_listbox, mock.Mock(y=6))  # the same row: asked once
        self.stub._on_media_row_enter.assert_called_once()

    def test_the_track_tab_has_the_shows_and_the_films_no_site_has_and_not_the_film_a_site_has(self):
        self.accordion.expand()
        self.assertEqual([r.track_key for r in self.accordion.track_listbox.get_children()], ['tv:5', 'tv:8'])
        self.assertEqual(self.accordion._tab_labels[2].get_text(), 'Track (2)')

    def test_a_track_row_says_where_the_show_is_followed_and_where_it_starts(self):
        self.accordion.expand()
        echo, foxtrot = self.accordion.track_listbox.get_children()
        self.assertEqual(label_texts(echo), ['Echo', 'SERIES', 'On fsonline.one - from S01E02', 'From S01E02', '\u2661'])
        self.assertEqual(label_texts(foxtrot), ['Foxtrot', 'SERIES', 'Looking for a site\u2026', 'Start from\u2026', '\u2661'])

    def test_a_site_that_cannot_be_read_is_said_in_the_row(self):
        self.stub.library_errors['tv:5'] = 'HTTP 500'
        self.accordion.expand()
        echo = self.accordion.track_listbox.get_children()[0]
        self.assertEqual(label_texts(echo)[2], 'Last check failed: HTTP 500')

    def test_stopping_takes_the_title_out_of_both_tabs(self):
        self.accordion.expand()
        self.accordion._on_stop_tracking_clicked(None, 'tv:5', None)
        self.run_idle()
        self.assertEqual([r.library_key for r in self.watch_rows()], ['movie:4'])
        self.assertEqual([r.track_key for r in self.accordion.track_listbox.get_children()], ['tv:8'])


@REAL_GTK
class TestStartFrom(LibraryCase):
    def setUp(self):
        super().setUp()
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        self.store.upsert_titles([title('tv', 5, 'Echo')], 1.0)
        self.store.mark('tv:5', 'track', 5.0, (2, 3))
        self.store.set_follow('tv:5', {'imdb_id': None, 'status': 'Ended', 'next_air': '', 'seasons': [[1, 10], [2, 8]]}, 1.0)
        self.accordion = rt.LibraryAccordion(self.stub)
        self.accordion.build()
        self.stub._media_accordion = self.accordion
        self.stub.library_set_start = mock.Mock(return_value=True)
        self.popover = mock.Mock()
        self.data = self.store.follow('tv:5')
        self.content = self.accordion._start_from_content(self.data, self.popover)
        self.spins = dict(zip(('season', 'episode'), find_all(self.content, rt.Gtk.SpinButton)))
        self.buttons = {b.get_label(): b for b in find_buttons(self.content)}
        self.problem = next(label for label in find_all(self.content, rt.Gtk.Label) if label.get_text() == '')

    def test_it_starts_on_where_the_title_is_started_from(self):
        self.assertEqual((self.spins['season'].get_value_as_int(), self.spins['episode'].get_value_as_int()), (2, 3))

    def test_a_title_started_from_the_beginning_offers_the_first_episode(self):
        self.store.set_start('tv:5', None)
        content = self.accordion._start_from_content(self.store.follow('tv:5'), self.popover)
        spins = find_all(content, rt.Gtk.SpinButton)
        self.assertEqual([s.get_value_as_int() for s in spins], [1, 1])
        self.assertFalse({b.get_label(): b for b in find_buttons(content)}['From the beginning'].get_sensitive())

    def test_a_start_the_seasons_allow_is_set_and_the_popover_goes(self):
        self.spins['season'].set_value(1)
        self.spins['episode'].set_value(10)
        self.buttons['Start here'].clicked()
        self.stub.library_set_start.assert_called_once_with('tv:5', (1, 10))
        self.popover.popdown.assert_called_once_with()

    def test_a_season_the_show_lacks_is_said_and_nothing_is_set(self):
        self.spins['season'].set_value(3)
        self.buttons['Start here'].clicked()
        self.assertEqual(self.problem.get_text(), 'The show has 2 seasons, not 3.')
        self.stub.library_set_start.assert_not_called()
        self.popover.popdown.assert_not_called()

    def test_an_episode_a_season_lacks_and_season_zero_are_said(self):
        self.spins['season'].set_value(2)
        self.spins['episode'].set_value(9)
        self.buttons['Start here'].clicked()
        self.assertEqual(self.problem.get_text(), 'Season 2 has 8 episodes, not 9.')
        self.spins['season'].set_value(0)
        self.buttons['Start here'].clicked()
        self.assertIn('specials', self.problem.get_text())
        self.stub.library_set_start.assert_not_called()

    def test_the_beginning_clears_the_start(self):
        self.buttons['From the beginning'].clicked()
        self.stub.library_set_start.assert_called_once_with('tv:5', None)
        self.popover.popdown.assert_called_once_with()

    def test_before_the_seasons_are_known_only_the_numbers_are_checked(self):
        self.store.upsert_titles([title('tv', 6, 'Golf')], 1.0)
        self.store.mark('tv:6', 'track', 6.0)
        content = self.accordion._start_from_content(self.store.follow('tv:6'), self.popover)
        spins = find_all(content, rt.Gtk.SpinButton)
        spins[0].set_value(7)
        spins[1].set_value(40)
        {b.get_label(): b for b in find_buttons(content)}['Start here'].clicked()
        self.stub.library_set_start.assert_called_once_with('tv:6', (7, 40))


@REAL_GTK
class TestTheMenuOfAWatchRow(LibraryCase):
    def setUp(self):
        super().setUp()
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        self.store.upsert_titles([title('tv', 5, 'Echo'), title('movie', 4, 'Delta')], 1.0)
        self.store.mark('tv:5', 'track', 5.0)
        self.store.mark('movie:4', 'track', 6.0)
        self.store.merge_episodes('tv:5', [site_episode(1, 1), site_episode(1, 2)])
        self.store.merge_episodes('movie:4', [{**site_episode(None, None, 'Delta'), 'season': None, 'episode': None}])
        self.popover = mock.Mock()

    def buttons(self, key):
        self.content = self.stub._library_menu_content(key, self.popover)  # (kept: a menu that is gone takes its buttons with it)
        return {b.get_label(): b for b in find_buttons(self.content)}

    def test_a_show_has_stop_tracking_and_nothing_to_take_back_before_anything_was_watched(self):
        self.assertEqual(list(self.buttons('tv:5')), ['Stop tracking'])

    def test_what_was_watched_last_can_be_taken_back(self):
        self.store.mark_watched('tv:5', 'https://site/s1-e1', 5.0)
        self.assertEqual(list(self.buttons('tv:5')), ['Mark as not watched', 'Stop tracking'])
        self.stub.mark_library_unwatched = mock.Mock()
        self.buttons('tv:5')['Mark as not watched'].clicked()
        self.stub.mark_library_unwatched.assert_called_once_with('tv:5', 'https://site/s1-e1')
        self.popover.popdown.assert_called_once_with()

    def test_a_film_has_only_stop_tracking(self):
        self.assertEqual(list(self.buttons('movie:4')), ['Stop tracking'])

    def test_stopping_from_the_menu_stops_tracking(self):
        self.stub.library_stop = mock.Mock()
        self.buttons('tv:5')['Stop tracking'].clicked()
        self.stub.library_stop.assert_called_once_with('tv:5')
        self.popover.popdown.assert_called_once_with()

    def test_the_menu_opens_on_the_row(self):
        row = mock.Mock(library_key='tv:5')
        self.stub._show_row_menu = mock.Mock()
        event = mock.Mock()
        self.stub.show_library_menu(row, event)
        (shown_row, shown_event, content), _ = self.stub._show_row_menu.call_args
        self.assertEqual((shown_row, shown_event), (row, event))
        self.assertEqual([b.get_label() for b in find_buttons(content(self.popover))], ['Stop tracking'])


@REAL_GTK
class TestTheHover(LibraryCase):
    def setUp(self):
        super().setUp()
        self.conf('[movies]\n')  # no key: nothing is asked while these look at what is kept
        self.row = rt.Gtk.ListBoxRow()
        self.box = rt.Gtk.Box()
        self.row.add(self.box)

    def keep_fight_club(self):
        raw = without_markers(copy.deepcopy(SAMPLES['/3/movie/550']))
        raw['credits'] = {'cast': [{'name': f'Actor {i}'} for i in range(12)], 'crew': [{'job': 'Director', 'name': 'David Fincher'}]}
        self.store.set_genres({18: 'Drama', 53: 'Thriller'}, 1.0)
        self.store.upsert_titles([rt.parse_result({**result('movie', 550, 'Fight Club', date='1999-10-15', vote=8.437,
                                                            votes=33478, genre_ids=(18, 53)), 'overview': 'About Fight Club.'})], 1.0)
        self.store.set_details('movie:550', rt.parse_details(raw, 'movie'), time.time())
        self.store.set_omdb('movie:550', rt.omdb_record(OMDB_FIGHT_CLUB), time.time())
        return raw

    def enter(self, key):
        data = {'type': 'library', 'key': key}
        self.box.popover_data = data
        return rt.LibraryMixin._on_media_row_enter(self.stub, self.box, None)

    PINNED_FILM = ['Fight Club (1999)', 'IMDb', '8.8/10 (2,500,000 votes)', 'TMDb', '8.4/10 (33478 votes)', 'Metascore', '67/100',
                   'Rotten Tomatoes', '81%', 'Type', 'movie', 'Genre', 'Drama, Thriller', 'Runtime', '139 min',
                   'Released', '1999-10-15', 'Language', 'en', 'Awards', 'Nominated for 1 Oscar', 'Director', 'David Fincher',
                   'Writer', 'Chuck Palahniuk', 'Actors', 'Actor 0, Actor 1, Actor 2', 'Tagline', 'Mischief. Mayhem. Soap.',
                   'Budget', '$63,000,000', 'Box Office', '$100,853,753', 'About Fight Club.']

    def test_the_hover_of_a_film_is_the_old_hover_with_the_notice_under_it(self):
        self.keep_fight_club()
        self.assertTrue(self.enter('movie:550'))
        (row, tooltip), = self.stub.shown
        self.assertIs(row, self.row)
        self.assertEqual(label_texts(tooltip), self.PINNED_FILM + [rt.TMDB_ATTRIBUTION])

    def test_the_notice_is_small_wrapped_and_the_last_thing_in_the_hover(self):
        self.keep_fight_club()
        self.enter('movie:550')
        labels = []

        def walk(widget):
            if isinstance(widget, rt.Gtk.Label):
                labels.append(widget)
            if isinstance(widget, rt.Gtk.Container):
                for child in widget.get_children():
                    walk(child)
        walk(self.stub.shown[0][1])
        notice = labels[-1]
        self.assertEqual(notice.get_text(), rt.TMDB_ATTRIBUTION)
        self.assertTrue(notice.get_style_context().has_class('dim-label'))
        self.assertTrue(notice.get_line_wrap())
        self.assertFalse(labels[-2].get_style_context().has_class('dim-label'))  # the plot above it is not dimmed

    def test_the_hover_of_a_film_has_its_rows_in_order_with_the_attribution_last(self):
        self.keep_fight_club()
        self.enter('movie:550')
        new = label_texts(self.stub.shown[0][1])
        self.assertEqual(new, self.PINNED_FILM + [rt.TMDB_ATTRIBUTION])
        for gone in ('Rated', 'R', 'DVD'):  # the age rating and the DVD date are not in the hover (OMDb says R and N/A)
            self.assertNotIn(gone, new)

    def test_the_hover_of_a_show_has_no_age_rating_nor_money_and_the_attribution_last(self):
        raw = without_markers(copy.deepcopy(SAMPLES['/3/tv/1399']))
        raw['credits'] = {'cast': [{'name': 'Emilia Clarke'}], 'crew': []}
        self.store.upsert_titles([rt.parse_result({**result('tv', 1399, 'Game of Thrones', date='2011-04-17', vote=8.4,
                                                            votes=26000, genre_ids=(10765, 18)), 'overview': 'Winter.'})], 1.0)
        self.store.set_genres({18: 'Drama', 10765: 'Sci-Fi & Fantasy'}, 1.0)
        self.store.set_details('tv:1399', rt.parse_details(raw, 'tv'), time.time())
        self.store.set_omdb('tv:1399', rt.omdb_record(OMDB_THRONES), time.time())
        self.enter('tv:1399')
        new = label_texts(self.stub.shown[0][1])
        self.assertEqual(new, ['Game of Thrones (2011)', 'IMDb', '9.2/10 (2,400,000 votes)', 'TMDb', '8.4/10 (26000 votes)', 'Type', 'series', 'Genre', 'Sci-Fi & Fantasy, Drama', 'Released', '2011-04-17', 'Language', 'en', 'Awards', 'Won 59 Primetime Emmys', 'Writer', 'David Benioff', 'Actors', 'Emilia Clarke', 'Tagline', 'Winter is coming.', 'Total Seasons', '8', 'Total Episodes', '73', 'Winter.', rt.TMDB_ATTRIBUTION])

    def test_a_film_tmdb_has_no_revenue_for_shows_omdbs_box_office_and_no_budget(self):
        raw = self.keep_fight_club()
        raw.update(budget=0, revenue=0)
        self.store.set_details('movie:550', rt.parse_details(raw, 'movie'), time.time())
        self.enter('movie:550')
        texts = label_texts(self.stub.shown[0][1])
        self.assertIn('Box Office', texts)
        self.assertEqual(texts[texts.index('Box Office') + 1], '$37,030,102')
        self.assertNotIn('Budget', texts)

    def test_before_anything_is_asked_the_hover_has_what_the_catalog_said(self):
        self.store.set_genres({18: 'Drama'}, 1.0)
        self.store.upsert_titles([title('movie', 8, 'Fresh', date='2020-02-02', vote=7.25, votes=12, genre_ids=(18,))], 1.0)
        self.assertTrue(self.enter('movie:8'))
        texts = label_texts(self.stub.shown[0][1])
        self.assertEqual(texts, ['Fresh (2020)', 'TMDb', '7.2/10 (12 votes)', 'Type', 'movie', 'Genre', 'Drama', 'Released', '2020-02-02',
                                 'About Fresh.', rt.TMDB_ATTRIBUTION])

    def test_a_title_that_is_not_kept_has_no_hover(self):
        self.assertFalse(self.enter('movie:404'))
        self.assertEqual(self.stub.shown, [])

    def test_the_old_hover_of_the_other_rows_has_no_notice(self):
        tooltip = rt.create_metadata_tooltip({'title': 'Old', 'overview': 'x'})
        self.assertNotIn(rt.TMDB_ATTRIBUTION, label_texts(tooltip))


@REAL_GTK
class TestTheDetailsOfAHoveredTitle(LibraryCase):
    def setUp(self):
        super().setUp()
        del self.stub._library_load_details
        self.conf(f'[movies]\ntmdb_key={TOKEN}\nomdb_key={OMDB_KEY}\n')
        self.store.upsert_titles([title('movie', 550, 'Fight Club', date='1999-10-15')], 1.0)
        self.raw = without_markers(copy.deepcopy(SAMPLES['/3/movie/550']))
        self.api = self.serving({'/3/movie/550': self.raw, '/': lambda q, h: (200, OMDB_FIGHT_CLUB, {})})
        self.listbox = rt.Gtk.ListBox()
        self.row = rt.Gtk.ListBoxRow()
        self.listbox.add(self.row)
        self.accordion = mock.Mock(_hovered_row=self.row)
        self.stub._media_accordion = self.accordion

    def ask(self, hovered=None):
        self.stub._library_load_details('movie:550', hovered)
        wait_until(self, lambda: not self.stub._library_details_busy)

    def test_a_title_hovered_for_the_first_time_gets_its_details_and_omdbs_record_kept(self):
        self.ask(self.row)
        row = self.store.title('movie:550')
        self.assertEqual(row['imdb_id'], 'tt0137523')
        self.assertIn('Drama', row['details'])
        self.assertIn('8.8', row['omdb'])
        self.assertEqual(self.api.asked('/')[0][0], {'apikey': OMDB_KEY, 'i': 'tt0137523'})
        self.assertEqual(self.api.asked('/3/movie/550')[0][1]['authorization'], f'Bearer {TOKEN}')

    def test_what_is_kept_is_not_asked_again_for_a_week(self):
        self.ask(self.row)
        asked = len(self.api.requests)
        self.ask(self.row)
        self.assertEqual(len(self.api.requests), asked)
        self.store.db.run('UPDATE lib_titles SET details_at = ?, omdb_at = ?', (time.time() - 8 * 86400,) * 2)
        self.ask(self.row)
        self.assertEqual(len(self.api.requests), asked + 2)

    def test_details_kept_before_they_held_a_budget_are_asked_again_once_even_when_new(self):
        self.ask(self.row)
        asked = len(self.api.requests)
        old = {k: v for k, v in rt.parse_details(without_markers(copy.deepcopy(SAMPLES['/3/movie/550'])), 'movie').items()
               if k not in ('budget', 'revenue')}
        self.store.set_details('movie:550', old, time.time())  # as read by the code before this one: a minute old
        self.ask(self.row)
        self.assertEqual(len(self.api.asked('/3/movie/550')), 2)  # TMDb again; OMDb's record is a minute old: not again
        self.assertEqual(len(self.api.requests), asked + 1)
        self.assertEqual(rt.hover_meta(self.store.title('movie:550'), {})['budget'], '$63,000,000')
        self.ask(self.row)
        self.assertEqual(len(self.api.requests), asked + 1)  # and not a third time

    def test_the_hover_is_made_again_when_the_answer_comes_and_the_pointer_is_still_on_the_row(self):
        self.ask(self.row)
        self.run_idle()
        self.assertEqual(self.stub.hidden, 1)
        (row, tooltip), = self.stub.shown
        self.assertIs(row, self.row)
        self.assertIn('8.8/10 (2,500,000 votes)', label_texts(tooltip))

    def test_a_row_a_click_took_out_of_its_list_meanwhile_is_not_drawn_on(self):
        self.ask(self.row)
        self.listbox.remove(self.row)  # as a click on a title of Discover does, with the pointer still "on" it
        self.run_idle()  # (this raised, in the real run: the row is not in the popup, so it has no place to show beside)
        self.assertEqual((self.stub.hidden, self.stub.shown), (0, []))

    def test_the_hover_is_left_alone_when_the_pointer_has_moved_on(self):
        self.ask(self.row)
        other = rt.Gtk.ListBoxRow()
        self.listbox.add(other)
        self.accordion._hovered_row = other
        self.run_idle()
        self.assertEqual((self.stub.hidden, self.stub.shown), (0, []))

    def test_an_omdb_that_fails_for_a_hovered_title_is_logged_with_the_title_and_its_imdb_id(self):
        self.api = self.serving({'/3/movie/550': self.raw, '/': lambda q, h: (500, {}, {})})
        self.ask(self.row)
        self.assertIn('library: Fight Club (tt0137523): OMDb: HTTP 500', self.logs)
        self.stub.note_request_failure.assert_called_once_with()

    def test_without_an_omdb_key_only_tmdb_is_asked(self):
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        self.ask()
        self.assertEqual(self.api.asked('/'), [])
        self.assertIsNone(self.store.title('movie:550')['omdb'])

    def test_with_omdbs_daily_limit_used_up_omdb_is_not_asked(self):
        self.conf(f'[movies]\ntmdb_key={TOKEN}\nomdb_key={OMDB_KEY}\nomdb_daily_limit=0\n')
        self.ask()
        self.assertEqual(self.api.asked('/'), [])
        self.assertIsNotNone(self.store.title('movie:550')['details'])
        self.assertTrue(any('daily limit' in text for text in self.logs))
        self.stub.note_request_failure.assert_not_called()

    def test_without_a_tmdb_key_nothing_is_asked(self):
        self.conf('[movies]\n')
        self.ask()
        self.assertEqual(self.api.requests, [])

    def test_an_answer_that_could_not_be_had_is_not_kept_and_nothing_breaks(self):
        self.api.routes['/3/movie/550'] = lambda q, h: (500, {}, {})
        self.ask(self.row)
        row = self.store.title('movie:550')
        self.assertIsNone(row['details'])
        self.assertIsNone(row['omdb'])
        self.run_idle()
        self.assertEqual(self.stub.shown, [])
        self.assertTrue(any('HTTP 500' in text for text in self.logs))

    def test_a_title_tmdb_does_not_know_is_not_kept_as_unknown(self):
        del self.api.routes['/3/movie/550']
        self.ask()
        self.assertIsNone(self.store.title('movie:550')['details_at'])

    def test_a_click_that_tracks_a_title_asks_for_its_details_too(self):
        self.stub.library_choose('movie:550')
        wait_until(self, lambda: not self.stub._library_details_busy)
        self.assertEqual(self.store.mark_of('movie:550')['state'], 'track')
        self.assertIsNotNone(self.store.title('movie:550')['details'])

    def test_a_title_whose_details_are_being_asked_is_not_asked_twice(self):
        release = threading.Event()
        self.api.routes['/3/movie/550'] = lambda q, h: (release.wait(5) and (200, self.raw, {}))
        self.stub._library_load_details('movie:550')
        self.stub._library_load_details('movie:550')
        release.set()
        wait_until(self, lambda: not self.stub._library_details_busy)
        self.assertEqual(len(self.api.asked('/3/movie/550')), 1)


class TestTheCheck(LibraryCase):
    def setUp(self):
        super().setUp()
        pages = {1: [result('movie', 1, 'One'), result('tv', 2, 'Two')], 2: [result('movie', 3, 'Three')], 3: [result('tv', 4, 'Four')]}
        self.routes = {
            '/3/trending/all/day': lambda q, h: (200, {'total_pages': 500, 'results': pages[int(q['page'])]}, {}),
            '/3/genre/movie/list': {'genres': [{'id': 18, 'name': 'Drama'}]},
            '/3/genre/tv/list': {'genres': [{'id': 10765, 'name': 'Sci-Fi & Fantasy'}]},
            '/4/list/7': lambda q, h: (200, {'name': 'Queue', 'total_pages': 1, 'results': [result('movie', 10, 'Queued'), result('tv', 11, 'Show')],
                                             'comments': {'movie:10': None, 'tv:11': 'seen'}}, {}),
        }

    def config(self, extra=''):
        self.conf(f'[movies]\ntmdb_key={TOKEN}\nqueue=7\n{extra}')

    def check(self):
        self.stub._library_running.acquire()  # as start_library_check does
        self.stub._library_check_guarded()

    def test_the_catalog_the_genres_and_the_queue_list_are_read_and_kept(self):
        self.config()
        api = self.serving(self.routes)
        self.check()
        self.assertEqual([r['key'] for r in self.store.discover(['trending'])], ['movie:1', 'tv:2', 'movie:3', 'tv:4'])
        self.assertEqual(self.store.genres(), {18: 'Drama', 10765: 'Sci-Fi & Fantasy'})
        self.assertEqual(self.store.mark_of('movie:10')['state'], 'track')
        self.assertEqual(self.store.mark_of('tv:11')['state'], 'seen')
        self.assertIsNone(self.stub.library_notice)
        self.run_idle()
        self.assertEqual(self.stub.refreshed, 1)
        self.assertTrue(all(h['authorization'] == f'Bearer {TOKEN}' for _, _, h in api.requests))
        self.assertFalse(self.stub._library_running.locked())

    def test_a_second_check_reads_the_queue_list_but_not_a_catalog_that_is_fresh(self):
        self.config()
        api = self.serving(self.routes)
        self.check()
        trending, genres, queue = (len(api.asked(p)) for p in ('/3/trending/all/day', '/3/genre/movie/list', '/4/list/7'))
        self.check()
        self.assertEqual(len(api.asked('/3/trending/all/day')), trending)
        self.assertEqual(len(api.asked('/3/genre/movie/list')), genres)
        self.assertEqual(len(api.asked('/4/list/7')), queue + 1)

    def test_a_catalog_older_than_six_hours_is_read_again_and_shows_how_far_titles_moved(self):
        self.config()
        api = self.serving(self.routes)
        self.check()
        self.store.db.run('UPDATE lib_catalogs SET read = ?', (time.time() - 7 * 3600,))
        api.routes['/3/trending/all/day'] = lambda q, h: (200, {'results': [result('tv', 2, 'Two'), result('movie', 1, 'One')] if q['page'] == '1' else []}, {})
        self.check()
        self.assertEqual({r['key']: r['moved'] for r in self.store.discover(['trending'])}, {'tv:2': 1, 'movie:1': -1})

    def test_without_a_key_there_is_a_notice_and_nothing_is_asked(self):
        self.conf('[movies]\n')
        api = self.serving(self.routes)
        self.check()
        self.assertIn('tmdb_key in [movies]', self.stub.library_notice)  # the section the key is read from
        self.assertEqual(api.requests, [])
        self.run_idle()
        self.assertEqual(self.stub.refreshed, 1)

    def test_a_key_tmdb_refuses_is_said_without_the_key(self):
        self.config()
        self.serving({'/3/trending/all/day': lambda q, h: (401, {}, {}), '/3/genre/movie/list': lambda q, h: (401, {}, {}),
                      '/4/list/7': lambda q, h: (401, {}, {})})
        self.check()
        self.assertIn('401', self.stub.library_notice)
        self.stub.note_request_failure.assert_called_once_with()  # once for the whole read
        self.assertNotIn(TOKEN, self.stub.library_notice)
        self.assertFalse(any(TOKEN in text for text in self.logs))
        self.assertEqual(self.store.discover(['trending']), [])

    def test_a_catalog_that_cannot_be_read_leaves_what_was_kept_and_the_rest_goes_on(self):
        self.config()
        api = self.serving(self.routes)
        self.check()
        self.store.db.run('UPDATE lib_catalogs SET read = 0')
        api.routes['/3/trending/all/day'] = lambda q, h: (500, {}, {})
        api.routes['/4/list/7'] = lambda q, h: (200, {'name': 'Queue', 'results': [result('movie', 10, 'Queued')], 'comments': {'movie:10': 'seen'}}, {})
        self.check()
        self.assertEqual(len(self.store.discover(['trending'])), 4)  # as it was
        self.assertIn('Trending: TMDb answered HTTP 500', self.stub.library_notice)
        self.assertEqual(self.store.mark_of('movie:10')['state'], 'seen')  # the queue list was read all the same

    def test_a_list_catalog_is_read_in_its_order_and_a_catalog_no_longer_in_the_config_is_forgotten(self):
        self.config('[catalogs]\nlist:5|Mine|vote_average.desc\ntrending\n')
        self.routes['/4/list/5'] = {'name': 'Mine', 'total_pages': 1, 'results': [result('movie', 20, 'Twenty')]}
        api = self.serving(self.routes)
        self.check()
        self.assertEqual(api.asked('/4/list/5')[0][0]['sort_by'], 'vote_average.desc')
        self.assertEqual([r['key'] for r in self.store.discover(['list:5'])], ['movie:20'])
        self.config('[catalogs]\ntrending\n')
        self.check()
        self.assertIsNone(self.store.catalog_read('list:5'))

    def test_without_a_queue_line_no_list_is_read(self):
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        api = self.serving(self.routes)
        self.check()
        self.assertEqual(api.asked('/4/list/7'), [])

    def test_a_check_that_is_running_is_not_started_again_and_one_that_is_not_is_started(self):
        with mock.patch('flux_tray.ui.library.threading.Thread') as thread:
            self.stub.start_library_check()
            thread.assert_called_once()
            self.assertTrue(self.stub._library_running.locked())
            self.stub.start_library_check()
            thread.assert_called_once()

    def test_a_check_that_breaks_is_logged_and_does_not_keep_the_next_one_out(self):
        self.config()
        self.serving(self.routes)
        with mock.patch.object(self.store, 'replace_catalog', side_effect=RuntimeError('boom')):
            self.check()
        self.assertTrue(any('boom' in text for text in self.logs))
        self.assertFalse(self.stub._library_running.locked())


def omdb_answer(rating, votes, ident):
    return {'Response': 'True', 'imdbID': ident, 'imdbRating': rating, 'imdbVotes': votes}


class TestTheRatingOfForeignTitles(LibraryCase):
    """The check asks IMDb's rating of the titles Find lists, a day apart: first those of trending in neither Romanian nor English,
    which Discover judges them by, then the oldest answer; at most a hundred a pass, and the hover's reserve is left."""

    def setUp(self):
        super().setUp()
        page = [result('movie', 1, 'One', language='en'), result('movie', 2, 'Hit', language='ko'), result('movie', 3, 'Meh', language='ja'),
                result('tv', 4, 'Ghost', language='fr'), result('movie', 5, 'No Id', language='de')]
        self.omdb = {'tt1': omdb_answer('6.5', '1,000', 'tt1'), 'tt2': omdb_answer('8.6', '20,000', 'tt2'),
                     'tt3': omdb_answer('7.2', '50,000', 'tt3'), 'tt4': {'Response': 'False', 'Error': 'Incorrect IMDb ID.'}}
        self.routes = {
            '/3/trending/all/day': lambda q, h: (200, {'total_pages': 500, 'results': page if q['page'] == '1' else []}, {}),
            '/3/genre/movie/list': {'genres': [{'id': 18, 'name': 'Drama'}]},
            '/3/genre/tv/list': {'genres': [{'id': 10765, 'name': 'Sci-Fi & Fantasy'}]},
            '/3/movie/1': {'id': 1, 'imdb_id': 'tt1'}, '/3/movie/2': {'id': 2, 'imdb_id': 'tt2'}, '/3/movie/3': {'id': 3, 'imdb_id': 'tt3'},
            '/3/tv/4': {'id': 4, 'external_ids': {'imdb_id': 'tt4'}}, '/3/movie/5': {'id': 5},
            '/': lambda q, h: (200, self.omdb[q['i']], {}),
        }

    def config(self, extra='', omdb=True):
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n' + (f'omdb_key={OMDB_KEY}\n' if omdb else '') + extra)

    def check(self):
        self.stub._library_running.acquire()  # as start_library_check does
        self.stub._library_check_guarded()

    def listed(self):
        return [r['key'] for r in self.store.discover(['trending'])]

    def test_foreign_titles_are_rated_and_discover_lists_the_ones_that_pass(self):
        self.config()
        api = self.serving(self.routes)
        self.check()
        self.assertEqual(self.listed(), ['movie:1', 'movie:2'])  # 3 is rated 7.2, 4 is not on OMDb, 5 has no IMDb id
        self.assertEqual(self.store.discover_count(['trending']), 2)
        self.assertEqual(sorted(q['i'] for q, _ in api.asked('/')), ['tt1', 'tt2', 'tt3', 'tt4'])  # the English one too; not the one with no id
        self.assertEqual([len(api.asked(f'/3/{kind}/{ident}')) for kind, ident in (('movie', 1), ('movie', 2), ('movie', 3), ('tv', 4), ('movie', 5))],
                         [1, 1, 1, 1, 1])
        self.assertEqual(self.store.title('movie:1')['omdb_at'] is not None, True)  # the rows of Find show IMDb's number, not only the hidden ones
        self.run_idle()
        self.assertEqual(self.stub.refreshed, 2)  # once for the catalog, once for what IMDb said
        self.assertFalse(self.stub._library_running.locked())

    def test_what_was_asked_is_asked_again_after_a_day_and_a_title_without_an_imdb_id_after_a_week(self):
        self.config()
        api = self.serving(self.routes)
        self.check()
        self.check()
        self.assertEqual(len(api.asked('/')), 4)  # nothing is asked twice in a day
        self.assertEqual(len(api.asked('/3/movie/5')), 1)
        self.store.db.run('UPDATE lib_titles SET omdb_at = ? WHERE omdb_at IS NOT NULL', (time.time() - 25 * 3600,))
        self.check()
        self.assertEqual(len(api.asked('/')), 8)
        self.assertEqual(len(api.asked('/3/movie/5')), 1)  # the one with no IMDb id costs TMDb's details too: not asked for a week
        self.store.db.run('UPDATE lib_titles SET omdb_at = ? WHERE omdb_at IS NOT NULL', (time.time() - 8 * 86400,))
        self.check()
        self.assertEqual(len(api.asked('/')), 12)
        self.assertEqual(len(api.asked('/3/movie/5')), 2)  # TMDb may have its IMDb id by now
        self.assertEqual(len(api.asked('/3/movie/2')), 1)  # it has it already

    def test_without_an_omdb_key_nothing_is_asked_and_the_foreign_titles_stay_hidden(self):
        self.config(omdb=False)
        api = self.serving(self.routes)
        self.check()
        self.assertEqual(self.listed(), ['movie:1'])  # nothing can rate the others
        self.assertEqual(api.asked('/'), [])
        self.store.db.put('omdb_quota', {'day': time.strftime('%Y-%m-%d', time.gmtime()), 'used': 1000})
        self.assertIsNone(self.stub.omdb_notice())  # no key: no requests, so no limit to say
        self.assertEqual([p for p, _, _ in api.requests if p.startswith('/3/movie/') or p.startswith('/3/tv/')], [])
        self.run_idle()
        self.assertEqual(self.stub.refreshed, 1)

    def test_an_omdb_that_fails_ends_the_pass_and_what_is_not_rated_stays_hidden(self):
        self.config()
        self.routes['/'] = lambda q, h: (500, {}, {})
        api = self.serving(self.routes)
        self.check()
        self.assertEqual(len(api.asked('/')), 1)
        self.assertEqual(self.listed(), ['movie:1'])
        self.assertTrue(any('OMDb: HTTP 500' in text for text in self.logs))
        self.assertIn('library: Hit (tt2): OMDb: HTTP 500', self.logs)  # which title it was
        self.stub.note_request_failure.assert_called_once_with()
        self.run_idle()
        self.assertEqual(self.stub.refreshed, 1)
        self.assertFalse(self.stub._library_running.locked())

    def test_a_title_omdb_cannot_get_is_skipped_and_the_pass_goes_on_with_the_others(self):
        self.config()
        self.omdb['tt2'] = {'Response': 'False', 'Error': 'Error getting data.'}  # the first of the foreign ones
        api = self.serving(self.routes)
        self.check()
        self.assertEqual(sorted(q['i'] for q, _ in api.asked('/')), ['tt1', 'tt2', 'tt3', 'tt4'])  # none was left unasked
        self.assertEqual(self.listed(), ['movie:1'])  # 2 is not rated: hidden; 1 was rated after it
        self.assertFalse(self.store.title('movie:2')['omdb'])  # nothing was kept for it
        self.assertEqual([text for text in self.logs if 'tt2' in text], ['library: Hit (tt2): OMDb: Error getting data.'])
        self.stub.note_request_failure.assert_not_called()  # OMDb answered, about this one title
        self.assertEqual([r['key'] for r in self.store.to_rate(time.time())][:1], ['movie:2'])  # asked again at the next check
        self.run_idle()
        self.assertFalse(self.stub._library_running.locked())

    def test_the_daily_limit_ends_the_pass(self):
        self.config('omdb_daily_limit=2\n')
        api = self.serving(self.routes)
        self.check()
        self.assertEqual(sorted(q['i'] for q, _ in api.asked('/')), ['tt2', 'tt3'])  # the hidden foreign ones come first
        self.assertEqual(self.listed(), ['movie:1', 'movie:2'])  # 3 was rated 7.2; 4 and 5 wait for tomorrow, hidden
        self.assertIn('limit for today is reached', self.stub.omdb_notice())

    def test_a_title_tmdb_does_not_know_is_not_rated_and_the_others_still_are(self):
        self.config()
        self.routes['/3/movie/2'] = lambda q, h: (404, {}, {})  # the first of the foreign ones
        api = self.serving(self.routes)
        self.check()
        self.assertEqual(self.listed(), ['movie:1'])  # 2 is not rated, so not listed; 3, 4 and 5 are rated and fall
        self.assertIsNone(self.store.title('movie:2')['omdb'])
        self.assertEqual(sorted(q['i'] for q, _ in api.asked('/')), ['tt1', 'tt3', 'tt4'])
        self.check()
        self.assertEqual(len(api.asked('/3/movie/2')), 2)  # asked again at the next check

    def test_a_list_title_is_rated_too_and_a_low_rating_does_not_hide_it(self):
        self.config('[catalogs]\ntrending\nlist:5|Mine\n')
        self.routes['/4/list/5'] = {'name': 'Mine', 'total_pages': 1, 'results': [result('movie', 99, 'Mine', language='ko')]}
        self.routes['/3/movie/99'] = {'id': 99, 'imdb_id': 'tt99'}
        self.omdb['tt99'] = omdb_answer('3.1', '40', 'tt99')
        api = self.serving(self.routes)
        self.check()
        self.assertEqual([q['i'] for q, _ in api.asked('/') if q['i'] == 'tt99'], ['tt99'])
        self.assertEqual(json.loads(self.store.title('movie:99')['omdb'])['imdb_rating'], 3.1)
        self.assertEqual([r['key'] for r in self.store.discover(['list:5'])], ['movie:99'])  # a list is not judged: the owner chose it

    def test_a_title_the_hover_is_asking_about_is_left_to_it(self):
        self.config()
        api = self.serving(self.routes)
        self.stub._library_details_busy.add('movie:2')
        self.check()
        self.assertEqual(api.asked('/3/movie/2'), [])
        self.assertEqual(self.stub._library_details_busy, {'movie:2'})  # the pass took none of its own with it
        self.assertEqual(sorted(q['i'] for q, _ in api.asked('/')), ['tt1', 'tt3', 'tt4'])

    def test_at_most_a_hundred_titles_are_asked_in_a_pass_and_the_rest_in_the_next(self):
        self.config()
        page = [result('movie', n, f'T{n}', language='en') for n in range(1, 131)]
        self.routes['/3/trending/all/day'] = lambda q, h: (200, {'total_pages': 500, 'results': page if q['page'] == '1' else []}, {})
        self.routes.update({f'/3/movie/{n}': {'id': n, 'imdb_id': f'tt{n}'} for n in range(1, 131)})
        self.routes['/'] = lambda q, h: (200, omdb_answer('7.0', '1,000', q['i']), {})
        api = self.serving(self.routes)
        self.check()
        self.assertEqual(len(api.asked('/')), 100)
        self.check()
        self.assertEqual(len(api.asked('/')), 130)  # the thirty left, none twice
        self.assertEqual(len({q['i'] for q, _ in api.asked('/')}), 130)
        self.check()
        self.assertEqual(len(api.asked('/')), 130)

    def test_the_reserve_is_left_for_the_hover_and_the_titles_left_are_said(self):
        self.config('omdb_daily_limit=12\n')  # a reserve of 1
        self.store.db.put('omdb_quota', {'day': time.strftime('%Y-%m-%d', time.gmtime()), 'used': 9})  # 3 left
        api = self.serving(self.routes)
        self.check()
        self.assertEqual(len(api.asked('/')), 2)  # the third request would take the reserve
        self.assertEqual(self.stub._omdb_waiting, 3)
        self.assertIn('nearly used: the IMDb ratings of 3 titles are asked again after midnight UTC', self.stub.omdb_notice())
        self.run_idle()
        self.assertEqual(self.stub.refreshed, 2)

    def test_a_notice_that_appears_refreshes_the_popup_though_nothing_was_kept(self):
        self.config('omdb_daily_limit=12\n')
        self.store.db.put('omdb_quota', {'day': time.strftime('%Y-%m-%d', time.gmtime()), 'used': 11})  # 1 left: the reserve's
        api = self.serving(self.routes)
        self.check()
        self.assertEqual(api.asked('/'), [])
        self.assertEqual(self.stub._omdb_waiting, 5)
        self.run_idle()
        self.assertEqual(self.stub.refreshed, 2)  # once for the catalog, once for the notice

    def test_a_pass_that_finds_nothing_to_ask_does_not_keep_an_old_count_of_waiting_titles(self):
        self.config()
        self.serving(self.routes)
        self.stub._omdb_waiting = 4
        self.check()
        self.assertEqual(self.stub._omdb_waiting, 0)
        self.assertIsNone(self.stub.omdb_notice())

    @REAL_GTK
    def test_find_says_when_the_limit_is_reached(self):
        self.config('omdb_daily_limit=2\n')
        self.serving(self.routes)
        self.check()
        accordion = rt.LibraryAccordion(self.stub)
        header, revealer = accordion.build()
        self.stub._media_accordion = accordion
        accordion.expand()
        notices = [label_texts(row)[0] for row in accordion.discover_listbox.get_children() if not hasattr(row, 'discovery_item')]
        self.assertEqual(notices, ["OMDb's limit for today is reached: IMDb ratings are asked again after midnight UTC."])


class TestWhatThePopupAsks(LibraryCase):
    def test_the_popups_questions_are_the_librarys(self):
        self.assertEqual(self.stub.library_discovery_urls(), [])
        self.assertEqual(self.stub.library_track_count(), 0)
        self.fill()
        self.assertEqual(self.stub.library_discovery_urls(), ['library'])
        self.assertEqual(self.stub.library_track_count(), 2)

    def test_the_timers_and_the_refresh_button_start_the_librarys_check(self):
        self.stub.start_library_check = mock.Mock()
        with mock.patch.object(rt, 'run_when_online') as when_online:
            self.assertFalse(self.stub.initial_library_check())
        when_online.assert_called_once_with(self.stub.start_library_check)
        with mock.patch.object(rt.GLib, 'timeout_add_seconds') as timer:
            self.assertFalse(self.stub.periodic_library_check())
        self.stub.start_library_check.assert_called_once_with()
        timer.assert_called_once_with(rt.load_media_settings()['interval'], self.stub.periodic_library_check)  # re-armed

    def test_the_popup_builds_the_librarys_accordion(self):
        app = with_real_popup_builders(mock.MagicMock())
        app.timer_remaining_seconds, app.timer_mode, app.timer_visible = 0, 'countdown', False
        made = mock.Mock()
        made.return_value.build.return_value = (mock.MagicMock(), mock.MagicMock())
        with mock.patch.object(rt, 'Gtk', mock.MagicMock()), mock.patch.object(rt, 'Gdk', mock.MagicMock()), \
                mock.patch.object(rt, 'load_timer_settings', return_value={'max_seconds': 7200, 'step_seconds': 60}), \
                mock.patch.object(rt, 'LibraryAccordion', made):
            rt.FluxTray.build_popup_window(app)
        made.assert_called_once_with(app)
        self.assertIs(app._media_accordion, made.return_value)

    def test_settings_of_the_old_media_code_left_in_media_are_named_once_in_the_log_and_in_a_notice(self):
        self.conf('[movies]\nengine=new\ndiscovery=imdb-charts\npath=~/videos\n')
        text = self.stub.library_leftover_notice()
        self.assertEqual(text, 'engine=, discovery= in [movies] are not read any more: delete the lines from config.conf.')
        self.stub.library_leftover_notice()
        self.assertEqual(self.logs, [text])
        self.conf('[movies]\ndiscovery_types=series\n')
        self.assertEqual(self.stub.library_leftover_notice(), 'discovery_types= in [movies] is not read any more: delete the line from config.conf.')

    def test_without_them_there_is_no_notice(self):
        self.conf('[movies]\npath=~/videos\ntmdb_key=x\n')
        self.assertEqual(self.stub.library_leftover_notice(), '')
        self.assertEqual(self.logs, [])

    def test_the_app_has_the_library_in_its_bases_and_its_tables_in_the_file(self):
        self.assertTrue(issubclass(rt.FluxTray, rt.LibraryMixin))
        self.assertEqual(len(rt.LIBRARY_MIGRATIONS), 7)  # titles and marks, what following keeps, the language, the favourites, no grace, the watched time, the wait for subtitles
        self.assertTrue(all(name in rt.LIBRARY_MIGRATIONS[0] for name in ('lib_titles', 'lib_marks', 'lib_queue')))
        self.assertTrue(all(name in rt.LIBRARY_MIGRATIONS[1] for name in ('lib_follow', 'lib_episodes')))
        self.assertIn('lang', rt.LIBRARY_MIGRATIONS[2])
        self.assertIn('lib_favourites', rt.LIBRARY_MIGRATIONS[3])


@REAL_GTK
class TestTheFindBar(LibraryCase):
    """Above Find's list: the switch of the kind and the Filter button (stars and a genre). Alpha (a film, 8.0, Drama), Beta (a
    show, 9.0, Drama), Gamma (a film, 6.0, Comedy), Delta (a show, 7.2, Comedy and Crime) and Epsilon (a film not out yet, Drama)."""

    def setUp(self):
        super().setUp()
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        self.store.set_genres({18: 'Drama', 35: 'Comedy', 80: 'Crime'}, 1.0)
        self.store.replace_catalog('trending', 'Trending', [
            title('movie', 1, 'Alpha', vote=8.0, genre_ids=(18,)), title('tv', 2, 'Beta', vote=9.0, genre_ids=(18,)),
            title('movie', 3, 'Gamma', vote=6.0, genre_ids=(35,)), title('tv', 4, 'Delta', vote=7.2, genre_ids=(35, 80)),
            title('movie', 5, 'Epsilon', date='2999-01-01', vote=0, votes=0, genre_ids=(18,))], 1.0)
        self.accordion = rt.LibraryAccordion(self.stub)
        self.header, self.revealer = self.accordion.build()
        self.stub._media_accordion = self.accordion
        self.accordion.expand()

    def listed(self):
        return [row.discovery_item['title'] for row in self.accordion.discover_listbox.get_children()
                if hasattr(row, 'discovery_item')]

    def choose(self, content, text):
        """Click the choice of a popover with this label."""
        next(b for b in find_all(content, rt.Gtk.RadioButton) if b.get_label() == text).set_active(True)

    def test_the_bar_is_above_the_list_and_nothing_is_narrowed_at_first(self):
        children = self.accordion.discover_page.get_children()
        self.assertEqual(children, [children[0], self.accordion.discover_scroller])  # the bar, then the list
        self.assertEqual([b.get_label() for b in self.accordion._kind_buttons.values()], ['All', 'Movies', 'Series'])
        self.assertTrue(self.accordion._kind_buttons['all'].get_active())
        self.assertEqual(self.listed(), ['Alpha', 'Beta', 'Gamma', 'Delta', 'Epsilon'])
        self.assertEqual((self.accordion.filter_label.get_text(), self.accordion.find_count.get_text()), ('Filter', ''))

    def test_the_switch_lists_only_movies_or_only_series_and_the_counts_stay_the_whole_list(self):
        self.accordion._kind_buttons['movie'].set_active(True)
        self.assertEqual(self.listed(), ['Alpha', 'Gamma', 'Epsilon'])
        self.assertEqual(self.accordion.find_count.get_text(), '3 of 5')
        self.assertEqual(self.accordion._tab_labels[1].get_text(), 'Find (5)')  # the tab and the header count the list, not the view
        self.assertEqual(self.accordion.header_label.get_text(), 'Movies (0 - 5)')
        self.accordion._kind_buttons['series'].set_active(True)
        self.assertEqual((self.listed(), self.accordion.find_count.get_text()), (['Beta', 'Delta'], '2 of 5'))
        self.accordion._kind_buttons['all'].set_active(True)
        self.assertEqual((len(self.listed()), self.accordion.find_count.get_text()), (5, ''))

    def test_a_minimum_of_stars_lists_what_shows_that_many_and_not_what_shows_none(self):
        content = self.accordion._filter_content(mock.Mock())
        self.assertEqual([b.get_label() for b in find_all(content, rt.Gtk.RadioButton)][2:7], ['Any', '6+', '7+', '7.5+', '8+'])
        self.choose(content, '7+')
        self.assertEqual(self.listed(), ['Alpha', 'Beta', 'Delta'])  # Gamma's 6.0 is out, and Epsilon shows a day, not stars
        self.assertEqual((self.accordion.filter_label.get_text(), self.accordion.find_count.get_text()), ('⭐7+', '3 of 5'))
        self.choose(content, '8+')
        self.assertEqual(self.listed(), ['Alpha', 'Beta'])
        self.choose(content, 'Any')
        self.assertEqual(len(self.listed()), 5)

    def test_the_genres_offered_are_those_of_the_kind_and_one_narrows_the_list(self):
        self.assertEqual([b.get_label() for b in find_all(self.accordion._filter_content(mock.Mock()), rt.Gtk.RadioButton)][7:],
                         ['Any genre', 'Comedy', 'Crime', 'Drama'])
        self.accordion._kind_buttons['movie'].set_active(True)
        content = self.accordion._filter_content(mock.Mock())
        self.assertEqual([b.get_label() for b in find_all(content, rt.Gtk.RadioButton)][7:], ['Any genre', 'Comedy', 'Drama'])  # no Crime film
        self.choose(content, 'Comedy')
        self.assertEqual((self.listed(), self.accordion.filter_label.get_text()), (['Gamma'], 'Comedy'))

    def test_the_kind_the_genre_and_the_stars_narrow_together(self):
        self.accordion._kind_buttons['series'].set_active(True)
        content = self.accordion._filter_content(mock.Mock())
        self.choose(content, 'Comedy')
        self.choose(content, '7+')
        self.assertEqual((self.listed(), self.accordion.filter_label.get_text()), (['Delta'], 'Comedy · ⭐7+'))
        self.choose(content, '8+')
        self.assertEqual(self.listed(), [])
        notice = self.accordion.discover_listbox.get_children()[0]
        self.assertEqual(label_texts(notice), ['Nothing matches the filter.'])  # and the count says 0 of 5
        self.assertEqual(self.accordion.find_count.get_text(), '0 of 5')

    def test_a_genre_the_switch_has_left_is_still_offered_so_that_it_can_be_taken_off(self):
        self.accordion._kind_buttons['series'].set_active(True)
        self.choose(self.accordion._filter_content(mock.Mock()), 'Crime')
        self.accordion._kind_buttons['movie'].set_active(True)  # no film is Crime
        self.assertEqual(self.listed(), [])
        names = [b.get_label() for b in find_all(self.accordion._filter_content(mock.Mock()), rt.Gtk.RadioButton)][7:]
        self.assertEqual(names, ['Any genre', 'Crime', 'Comedy', 'Drama'])

    def test_clear_takes_off_the_genre_and_the_stars_and_leaves_the_kind(self):
        self.accordion._kind_buttons['series'].set_active(True)
        content = self.accordion._filter_content(mock.Mock())
        self.choose(content, 'Drama')
        self.choose(content, '8+')
        popover = mock.Mock()
        self.accordion._on_filter_clear(None, popover)
        popover.popdown.assert_called_once()
        self.assertEqual((self.listed(), self.accordion.filter_label.get_text()), (['Beta', 'Delta'], 'Filter'))
        self.assertEqual(self.accordion.find_count.get_text(), '2 of 5')  # the kind is still a filter

    def test_the_filter_is_the_apps_so_a_popup_built_again_keeps_it(self):
        self.accordion._kind_buttons['movie'].set_active(True)
        self.choose(self.accordion._filter_content(mock.Mock()), '7+')
        again = rt.LibraryAccordion(self.stub)
        again.build()
        self.assertTrue(again._kind_buttons['movie'].get_active())
        self.assertEqual(again.filter_label.get_text(), '⭐7+')
        again.expand()
        self.assertEqual([r.discovery_item['title'] for r in again.discover_listbox.get_children()], ['Alpha'])

    def test_closing_the_accordion_drops_the_items_and_the_count_but_not_the_filter(self):
        self.accordion._kind_buttons['movie'].set_active(True)
        self.accordion.collapse()
        self.accordion.refresh()
        self.assertEqual((self.accordion._find_items, self.accordion.find_count.get_text()), ([], ''))
        self.assertTrue(self.stub.find_filter.active)

    def test_a_title_that_is_chosen_leaves_the_count_and_the_genres_too(self):
        self.accordion._kind_buttons['series'].set_active(True)
        delta = self.accordion.discover_listbox.get_children()[1]
        self.accordion._on_discover_row_activated(None, delta)
        self.assertEqual((self.listed(), self.accordion.find_count.get_text()), (['Beta'], '1 of 4'))
        names = [b.get_label() for b in find_all(self.accordion._filter_content(mock.Mock()), rt.Gtk.RadioButton)][7:]
        self.assertEqual(names, ['Any genre', 'Drama'])  # Delta's Comedy and Crime went with it

    def test_the_popover_sorts_the_list_by_stars_and_says_so_on_the_right(self):
        content = self.accordion._filter_content(mock.Mock())
        self.assertEqual([b.get_label() for b in find_all(content, rt.Gtk.RadioButton)][:2], ['Chart order', 'Stars ↓'])
        self.choose(content, 'Stars ↓')
        self.assertEqual(self.listed(), ['Beta', 'Alpha', 'Delta', 'Gamma', 'Epsilon'])  # 9.0 8.0 7.2 6.0, and the one with none last
        self.assertEqual(self.accordion.find_count.get_text(), 'by stars')  # nothing is narrowed
        self.assertEqual(self.accordion.filter_label.get_text(), 'Filter')
        self.choose(content, 'Chart order')
        self.assertEqual((self.listed(), self.accordion.find_count.get_text()), (['Alpha', 'Beta', 'Gamma', 'Delta', 'Epsilon'], ''))

    def test_the_sort_goes_with_the_filter_and_survives_clear_and_a_popup_built_again(self):
        self.accordion._kind_buttons['series'].set_active(True)
        content = self.accordion._filter_content(mock.Mock())
        self.choose(content, 'Stars ↓')
        self.choose(content, '8+')
        self.assertEqual((self.listed(), self.accordion.find_count.get_text()), (['Beta'], '1 of 5 · by stars'))
        self.accordion._on_filter_clear(None, mock.Mock())
        self.assertEqual((self.listed(), self.accordion.find_count.get_text()), (['Beta', 'Delta'], '2 of 5 · by stars'))
        again = rt.LibraryAccordion(self.stub)
        again.build()
        again.expand()
        self.assertEqual([r.discovery_item['title'] for r in again.discover_listbox.get_children()], ['Beta', 'Delta'])
        self.assertTrue(find_all(again._filter_content(mock.Mock()), rt.Gtk.RadioButton)[1].get_active())  # `Stars ↓` shows pressed

    def test_the_filter_button_opens_a_popover(self):
        button = find_buttons(self.accordion.discover_page)[0]
        self.stub.on_launcher_closed = mock.Mock()  # the popup's, which destroys the popover once it is closed
        with mock.patch.object(rt.Gtk.Popover, 'popup') as popup:
            self.accordion._on_filter_clicked(button)
        popup.assert_called_once_with()

    def test_a_long_genre_is_cut_short_and_the_bar_stays_within_the_popup(self):
        self.stub.find_filter.genre = 'Documentary of Many Odd Words'
        self.accordion._refresh_discover_tab()
        self.assertEqual(self.accordion.filter_label.get_ellipsize(), rt.Pango.EllipsizeMode.END)
        bar = self.accordion.discover_page.get_children()[0]
        self.assertLessEqual(bar.get_preferred_width()[0], rt.WINDOW_WIDTH)

    def test_seen_rows_carry_the_kind_tag_like_find_rows(self):
        self.store.mark('tv:2', 'seen', 9.0)
        self.accordion.refresh()
        row = self.accordion.dismissed_listbox.get_children()[0]
        self.assertEqual(label_texts(row), ['', 'Beta', 'SERIES', '⭐ 9.0 🎭 Drama'])  # the empty one is the cell of the move


@REAL_GTK
class TestTheSearchBox(LibraryCase):
    """The box after the Filter button of Find: Enter asks TMDb for the text, and Find lists what TMDb found, not the charts, until
    the box is emptied. Dune and Dune: Prophecy are what TMDb finds; Seen One, a film already in Seen, is found too."""

    def setUp(self):
        super().setUp()
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        self.store.set_genres({18: 'Drama', 35: 'Comedy'}, 1.0)
        self.store.replace_catalog('trending', 'Trending', [title('movie', 1, 'Alpha', vote=8.0), title('tv', 2, 'Beta', vote=9.0)], 1.0)
        self.store.upsert_titles([title('movie', 20, 'Seen One')], 1.0)
        self.store.mark('movie:20', 'seen', 2.0)
        self.found = {
            'dune': {'multi': [result('movie', 10, 'Dune', vote=8.0), result('tv', 11, 'Dune: Prophecy', vote=6.5),
                               result('movie', 20, 'Seen One')],
                     'movie': [result('movie', 10, 'Dune', vote=8.0), result('movie', 12, 'Dune: Part Two', vote=8.5)],
                     'tv': [result('tv', 11, 'Dune: Prophecy', vote=6.5)]},
            'zzzz': {'multi': [], 'movie': [], 'tv': []},
            'a': {'multi': [result('movie', 31, 'From A')]}, 'b': {'multi': [result('movie', 32, 'From B')]}}
        self.api = self.serving({f'/3/search/{path}': self.answer(path) for path in ('multi', 'movie', 'tv')})
        self.accordion = self.make()

    def answer(self, path):
        def serve(query, headers):
            return 200, {'page': 1, 'results': self.found.get(query['query'], {}).get(path, [])}, {}
        return serve

    def make(self):
        accordion = rt.LibraryAccordion(self.stub)
        accordion.build()
        self.stub._media_accordion = accordion
        accordion.expand()
        return accordion

    def listed(self):
        return [row.discovery_item['title'] for row in self.accordion.discover_listbox.get_children() if hasattr(row, 'discovery_item')]

    def notices(self):
        return [row.get_child().get_text() for row in self.accordion.discover_listbox.get_children() if not hasattr(row, 'discovery_item')]

    def asked(self):
        return [(path, query['query']) for path, query, _ in self.api.requests if path.startswith('/3/search/')]

    def search(self, text):
        """Types the text and presses Enter, and lets the answer in."""
        entry = self.accordion.search_entry
        entry.set_text(text)
        entry.emit('activate')
        wait_until(self, lambda: self.idle)
        self.run_idle()

    def test_the_box_comes_after_the_filter_button_and_before_the_count(self):
        bar = self.accordion.discover_page.get_children()[0]
        children = bar.get_children()
        self.assertIsInstance(children[1], rt.Gtk.Button)
        self.assertIs(children[2], self.accordion.search_entry)
        self.assertIs(children[3], self.accordion.find_count)
        self.assertTrue(bar.query_child_packing(children[2])[0])  # it takes what the bar has left
        self.assertEqual(self.accordion.search_entry.get_placeholder_text(), 'Search TMDb')
        self.assertTrue(self.accordion.search_entry.get_sensitive())

    def test_the_box_and_the_count_never_widen_the_popup_with_the_longest_words(self):
        bar = self.accordion.discover_page.get_children()[0]
        bar.show_all()
        self.accordion.filter_label.set_text('Science Fiction \u00b7 \u2b507.5+')
        self.accordion.find_count.set_text('12 of 20 \u00b7 by stars')
        self.accordion.search_entry.set_text('a long title typed in the box that goes on and on')
        self.assertLess(bar.get_preferred_width()[0], rt.WINDOW_WIDTH - 60)  # (the bar's margins and the popup's are in the 60)

    def test_without_a_key_there_is_nothing_to_search_with_and_the_box_says_so(self):
        self.conf('[movies]\n')
        entry = self.make().search_entry
        self.assertFalse(entry.get_sensitive())
        self.assertIn('tmdb_key', entry.get_tooltip_text())

    def test_typing_asks_nothing_and_enter_asks_tmdb_and_lists_what_it_found_instead_of_the_charts(self):
        self.accordion.search_entry.set_text('dune')
        self.assertEqual((self.asked(), self.listed()), ([], ['Alpha', 'Beta']))
        self.search('dune')
        self.assertEqual(self.asked(), [('/3/search/multi', 'dune')])
        (query, _), = self.api.asked('/3/search/multi')
        self.assertEqual((query['include_adult'], query['page']), ('false', '1'))
        self.assertEqual(self.listed(), ['Dune', 'Dune: Prophecy'])  # Seen One is in Seen
        self.assertEqual(self.notices(), ['1 more is already in Track or Seen.'])
        self.assertEqual(self.accordion._tab_labels[1].get_text(), 'Find (2)')  # the tab counts the charts, not the search

    def test_a_search_nothing_matches_says_so(self):
        self.search('zzzz')
        self.assertEqual((self.listed(), self.notices()), ([], ['TMDb has no title for \u201czzzz\u201d.']))

    def test_the_kind_switch_asks_tmdb_for_that_kind_once_something_is_searched(self):
        self.accordion._kind_buttons['movie'].set_active(True)
        self.assertEqual(self.asked(), [])  # nothing searched: the switch only narrows the charts
        self.search('dune')
        self.accordion._kind_buttons['series'].set_active(True)
        self.assertEqual(self.accordion.discover_listbox.get_children()[0].get_child().get_text(), 'Searching TMDb\u2026')
        wait_until(self, lambda: self.idle)
        self.run_idle()
        self.assertEqual(self.asked(), [('/3/search/movie', 'dune'), ('/3/search/tv', 'dune')])
        self.assertEqual(self.listed(), ['Dune: Prophecy'])

    def test_the_filter_narrows_what_was_found(self):
        self.search('dune')
        self.accordion._on_stars_toggled(mock.Mock(**{'get_active.return_value': True}), 7)
        self.assertEqual((self.listed(), self.accordion.find_count.get_text()), (['Dune'], '1 of 2'))

    def test_while_tmdb_is_asked_find_says_so_and_does_not_show_an_earlier_search(self):
        self.search('dune')
        with mock.patch('flux_tray.ui.library.threading.Thread'):
            self.search_without_waiting('zzzz')
        self.assertEqual((self.listed(), self.notices()), ([], ['Searching TMDb\u2026']))

    def search_without_waiting(self, text):
        self.accordion.search_entry.set_text(text)
        self.accordion.search_entry.emit('activate')

    def test_emptying_the_box_brings_the_charts_back_and_asks_nothing(self):
        self.search('dune')
        self.accordion.search_entry.set_text('')
        self.assertEqual(self.listed(), ['Alpha', 'Beta'])
        self.assertEqual(len(self.asked()), 1)
        self.assertEqual(self.stub.find_filter.query, '')

    def test_enter_on_an_empty_box_asks_nothing_and_ends_a_search(self):
        self.accordion.search_entry.set_text('   ')
        self.accordion.search_entry.emit('activate')
        self.assertEqual((self.asked(), self.stub.find_filter.query), ([], ''))
        self.search('dune')
        self.accordion.search_entry.handler_block_by_func(self.accordion._on_search_changed)
        self.accordion.search_entry.set_text('')  # (what is left of the box is not what ends a search: Enter on it does)
        self.accordion.search_entry.handler_unblock_by_func(self.accordion._on_search_changed)
        self.accordion.search_entry.emit('activate')
        self.assertEqual((self.listed(), self.stub.find_filter.query), (['Alpha', 'Beta'], ''))

    def test_the_answer_of_an_older_search_is_not_written_nor_shown(self):
        with mock.patch('flux_tray.ui.library.threading.Thread') as thread:
            self.search_without_waiting('a')
            self.search_without_waiting('b')
        (_, first), (_, second) = [(c.kwargs['target'], c.kwargs['args']) for c in thread.call_args_list]
        self.stub._library_search_guarded(*second)
        self.stub._library_search_guarded(*first)  # the older answer comes last
        self.assertEqual([r['key'] for r in self.store.discover([rt.SEARCH_CATALOG])], ['movie:32'])
        self.run_idle()
        self.assertEqual(self.listed(), ['From B'])

    def test_an_older_answer_does_not_end_the_searching_of_a_newer_search(self):
        self.search('dune')  # what is kept of an earlier search must not show while the newer one is asked
        with mock.patch('flux_tray.ui.library.threading.Thread') as thread:
            self.search_without_waiting('a')
            self.search_without_waiting('b')
        (_, first), _second = [(c.kwargs['target'], c.kwargs['args']) for c in thread.call_args_list]
        self.stub._library_search_guarded(*first)
        self.run_idle()
        self.assertEqual((self.listed(), self.notices(), self.stub.find_search_note), ([], ['Searching TMDb\u2026'], 'Searching TMDb\u2026'))

    def test_without_a_key_a_search_says_so_and_asks_nothing(self):
        self.conf('[movies]\n')
        self.stub.library_search('dune', 'all')  # (the box is off without a key; this is for a key taken out while the popup is open)
        wait_until(self, lambda: self.idle)
        self.run_idle()
        self.assertEqual((self.asked(), self.stub.find_search_note), ([], rt.NO_KEY_NOTICE))
        self.stub.note_request_failure.assert_not_called()  # nothing was asked for: no reason to check the network

    def test_an_answer_that_comes_after_the_box_was_emptied_is_dropped(self):
        with mock.patch('flux_tray.ui.library.threading.Thread') as thread:
            self.search_without_waiting('dune')
        self.accordion.search_entry.set_text('')
        self.stub._library_search_guarded(*thread.call_args.kwargs['args'])
        self.run_idle()
        self.assertEqual((self.listed(), self.notices(), self.stub.find_search_note), (['Alpha', 'Beta'], [], None))
        self.assertEqual(self.store.discover([rt.SEARCH_CATALOG]), [])

    def test_a_search_tmdb_cannot_answer_is_said_and_logged_and_the_next_one_is_not_held_back(self):
        self.api.routes['/3/search/multi'] = lambda query, headers: (500, {}, {})
        self.search('dune')
        self.assertEqual((self.listed(), self.notices()), ([], ['TMDb answered HTTP 500']))
        self.assertTrue(any('search' in text and 'HTTP 500' in text for text in self.logs))
        self.stub.note_request_failure.assert_called_once_with()
        self.api.routes['/3/search/multi'] = self.answer('multi')
        self.search('dune')
        self.assertEqual((self.listed(), self.stub.find_search_note), (['Dune', 'Dune: Prophecy'], None))

    def test_a_search_that_breaks_says_it_failed_and_does_not_stay_searching(self):
        with mock.patch.object(self.store, 'replace_catalog', side_effect=RuntimeError('boom')):
            self.search('dune')
        self.assertEqual(self.notices(), ['The search failed.'])
        self.assertTrue(any('boom' in text for text in self.logs))

    def test_a_popup_built_again_keeps_the_search_and_the_text_and_asks_nothing(self):
        self.search('dune')
        self.accordion.search_entry.set_text('dune ')  # typed on, not searched
        again = self.make()
        self.assertEqual(again.search_entry.get_text(), 'dune ')
        self.assertEqual([row.discovery_item['title'] for row in again.discover_listbox.get_children() if hasattr(row, 'discovery_item')],
                         ['Dune', 'Dune: Prophecy'])
        self.assertEqual(len(self.asked()), 1)

    def test_a_search_answered_while_the_accordion_is_shut_makes_no_rows(self):
        self.accordion.collapse()
        self.accordion.refresh()  # shut: the rows are dropped
        self.accordion.refresh_find()
        self.assertEqual(self.accordion.discover_listbox.get_children(), [])

    def test_a_title_found_is_tracked_by_a_left_click_like_any_row(self):
        self.search('dune')
        row = next(r for r in self.accordion.discover_listbox.get_children() if hasattr(r, 'discovery_item'))
        self.accordion.discover_listbox.emit('row-activated', row)
        self.assertEqual(self.store.mark_of('movie:10')['state'], 'track')

    def test_escape_clears_the_box_while_it_is_typed_in_then_lets_the_keyboard_go(self):
        self.search('dune')
        keys = self.accordion._keys = mock.Mock(held=True)
        self.assertTrue(self.accordion.take_escape())
        self.assertEqual((self.accordion.search_entry.get_text(), self.listed()), ('', ['Alpha', 'Beta']))
        self.assertFalse(self.accordion.take_escape())
        keys.release.assert_called_once_with()

    def test_shutting_the_accordion_or_taking_it_down_gives_the_keyboard_back(self):
        for end in (self.accordion.collapse, self.accordion.dispose):
            with self.subTest(end=end.__name__):
                keys = self.accordion._keys = mock.Mock(held=True)
                end()
                keys.release.assert_called_once_with()

    def test_escape_is_left_to_the_popup_when_the_box_is_not_being_typed_in(self):
        self.accordion._keys = mock.Mock(held=False)
        self.accordion.search_entry.set_text('dune')
        self.assertFalse(self.accordion.take_escape())
        self.assertEqual(self.accordion.search_entry.get_text(), 'dune')



@REAL_GTK
@unittest.skipUnless(shutil.which('xdotool') and os.environ.get('DISPLAY'), 'needs xdotool and a display')
class TestTypingInTheBoxWithARealKeyboard(LibraryCase):
    """The popup is a window of type POPUP, which no window manager gives the keyboard: the box takes the keyboard when it is clicked
    into (xdotool under Xvfb: a real pointer and real key presses) and gives it back on Enter, Escape, the pointer leaving the popup
    and the popup being hidden."""

    def setUp(self):
        super().setUp()
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        self.store.replace_catalog('trending', 'Trending', [title('movie', 1, 'Alpha')], 1.0)
        self.api = self.serving({'/3/search/multi': {'page': 1, 'results': [result('movie', 10, 'Dune')]}})
        self.accordion = rt.LibraryAccordion(self.stub)
        header, revealer = self.accordion.build()
        self.stub._media_accordion = self.accordion
        self.window = rt.Gtk.Window(type=rt.Gtk.WindowType.POPUP)
        self.window.set_default_size(420, 500)
        self.window.connect('key-press-event', lambda widget, event: rt.FluxTray.on_popup_key(self.stub, widget, event))
        self.window.add(revealer)
        self.addCleanup(self.window.destroy)
        self.accordion.expand()
        self.window.move(0, 0)
        self.window.show_all()
        self.accordion.notebook.set_current_page(1)
        self.entry = self.accordion.search_entry
        self.pump(lambda: self.window.get_window() is not None and self.window.get_window().is_viewable() and self.entry.get_mapped())

    pump = staticmethod(TestARealMiddleClick.pump)

    def xdotool(self, *args):
        subprocess.run(['xdotool', *args], check=True, timeout=10)

    def click_the_box(self):
        _ok, root_x, root_y = self.window.get_window().get_origin()
        x, y = self.entry.translate_coordinates(self.window, self.entry.get_allocated_width() // 2, self.entry.get_allocated_height() // 2)
        self.xdotool('mousemove', str(root_x + x), str(root_y + y), 'click', '1')  # (no --sync: it waits for a move that never comes when the pointer is there)
        self.pump(lambda: self.accordion._keys.held)

    def test_clicking_the_box_takes_the_keyboard_and_what_is_typed_is_in_it_and_enter_searches_and_lets_go(self):
        self.click_the_box()
        self.assertTrue(self.accordion._keys.held)
        self.xdotool('type', '--delay', '30', 'dune')
        self.pump(lambda: self.entry.get_text() == 'dune')
        self.assertEqual(self.entry.get_text(), 'dune')
        self.assertEqual(self.api.asked('/3/search/multi'), [])  # typing asks nothing
        self.xdotool('key', 'Return')
        self.pump(lambda: self.stub.find_filter.query == 'dune' and not self.accordion._keys.held)
        self.assertEqual((self.stub.find_filter.query, self.accordion._keys.held), ('dune', False))
        wait_until(self, lambda: self.idle)
        self.run_idle()
        self.assertEqual([r.discovery_item['title'] for r in self.accordion.discover_listbox.get_children() if hasattr(r, 'discovery_item')],
                         ['Dune'])

    def test_escape_clears_the_text_and_keeps_the_popup_then_lets_go_and_closes_it(self):
        self.click_the_box()
        self.xdotool('type', '--delay', '30', 'x')
        self.pump(lambda: self.entry.get_text() == 'x')
        self.xdotool('key', 'Escape')
        self.pump(lambda: self.entry.get_text() == '')
        self.assertEqual((self.entry.get_text(), self.accordion._keys.held, self.window.get_visible()), ('', True, True))
        self.xdotool('key', 'Escape')
        self.pump(lambda: not self.window.get_visible())
        self.assertEqual((self.accordion._keys.held, self.window.get_visible()), (False, False))

    def test_the_pointer_leaving_the_popup_gives_the_keyboard_back(self):
        self.click_the_box()
        self.xdotool('mousemove', '--sync', '630', '470')  # outside the 420 pixels of the popup
        self.pump(lambda: not self.accordion._keys.held)
        self.assertFalse(self.accordion._keys.held)
        self.assertTrue(self.window.get_visible())  # the popup stays: a click elsewhere never closed it

    def test_the_pointer_moving_inside_the_popup_does_not_give_it_back(self):
        self.click_the_box()
        _ok, root_x, root_y = self.window.get_window().get_origin()
        for x, y in ((200, 480), (60, 20), (330, 480)):  # across the popup, out of the box and back into it
            self.xdotool('mousemove', str(root_x + x), str(root_y + y))
            self.pump(seconds=0.25)
        self.click_the_box()
        self.pump(seconds=0.25)
        self.assertTrue(self.accordion._keys.held)

    def test_a_crossing_into_a_widget_of_the_popup_is_not_leaving_it_and_a_real_leaving_is(self):
        self.click_the_box()
        keys = self.accordion._keys
        keys._on_leave(self.window, types.SimpleNamespace(detail=rt.Gdk.NotifyType.INFERIOR))
        self.assertTrue(keys.held)
        keys._on_leave(self.window, types.SimpleNamespace(detail=rt.Gdk.NotifyType.NONLINEAR))
        self.assertFalse(keys.held)

    def test_hiding_the_popup_gives_the_keyboard_back_even_when_the_pointer_never_was_in_it(self):
        self.xdotool('mousemove', '630', '470')  # outside: no crossing will give the keyboard back
        self.pump(seconds=0.25)
        self.assertTrue(self.accordion._keys.take())
        self.window.hide()
        self.pump(lambda: not self.accordion._keys.held)
        self.assertFalse(self.accordion._keys.held)

    def test_hiding_the_popup_gives_the_keyboard_back(self):
        self.click_the_box()
        self.window.hide()
        self.pump(lambda: not self.accordion._keys.held)
        self.assertFalse(self.accordion._keys.held)


@REAL_GTK
class TestTheTrackSwitch(LibraryCase):
    """Above Track's list: the switch All | Movies | Series (Echo and Foxtrot are shows, Delta a film)."""

    def setUp(self):
        super().setUp()
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        self.store.upsert_titles([title('tv', 20, 'Echo'), title('movie', 21, 'Delta'), title('tv', 22, 'Foxtrot')], 1.0)
        for key, start in (('tv:20', (2, 5)), ('movie:21', None), ('tv:22', (1, 1))):
            self.store.mark(key, 'track', 5.0, start)
        self.accordion = rt.LibraryAccordion(self.stub)
        self.header, self.revealer = self.accordion.build()
        self.stub._media_accordion = self.accordion
        self.accordion.expand()

    def listed(self):
        return [label_texts(row)[0] for row in self.accordion.track_listbox.get_children() if hasattr(row, 'track_key')]

    def test_the_bar_is_above_the_list_and_everything_is_listed_at_first(self):
        children = self.accordion.track_page.get_children()
        self.assertEqual(children, [children[0], self.accordion.track_scroller])
        self.assertEqual([b.get_label() for b in self.accordion._track_kind_buttons.values()], ['All', 'Movies', 'Series'])
        self.assertEqual((self.listed(), self.accordion.track_count.get_text()), (['Delta', 'Echo', 'Foxtrot'], ''))

    def test_the_switch_lists_only_movies_or_only_series_and_the_tab_count_stays(self):
        self.accordion._track_kind_buttons['movie'].set_active(True)
        self.assertEqual((self.listed(), self.accordion.track_count.get_text()), (['Delta'], '1 of 3'))
        self.assertEqual(self.accordion._tab_labels[2].get_text(), 'Track (3)')
        self.accordion._track_kind_buttons['series'].set_active(True)
        self.assertEqual((self.listed(), self.accordion.track_count.get_text()), (['Echo', 'Foxtrot'], '2 of 3'))
        self.accordion._track_kind_buttons['all'].set_active(True)
        self.assertEqual((len(self.listed()), self.accordion.track_count.get_text()), (3, ''))

    def test_a_switch_that_leaves_nothing_says_so(self):
        self.store.db.run("DELETE FROM lib_marks WHERE key != 'movie:21'")  # only the film is tracked
        self.accordion.refresh()
        self.accordion._track_kind_buttons['series'].set_active(True)
        notice = self.accordion.track_listbox.get_children()[0]
        self.assertEqual(label_texts(notice), ['Nothing matches the switch.'])
        self.assertEqual(self.accordion.track_count.get_text(), '0 of 1')

    def test_the_switch_is_the_apps_so_a_popup_built_again_keeps_it_and_closing_clears_the_count(self):
        self.accordion._track_kind_buttons['series'].set_active(True)
        again = rt.LibraryAccordion(self.stub)
        again.build()
        self.assertTrue(again._track_kind_buttons['series'].get_active())
        self.accordion.collapse()
        self.accordion.refresh()
        self.assertEqual(self.accordion.track_count.get_text(), '')
        self.assertEqual(self.stub.track_kind, 'series')


@REAL_GTK
class TestFavouriteFilmsInThePopup(LibraryCase):
    """docs/FAVOURITES-PLAN.md, F1. Delta (a film) and Echo (a show) are in Watch; Alpha, Mike and Zulu (films) and Foxtrot (a
    show) are in Seen."""

    def setUp(self):
        super().setUp()
        self.conf(f'[movies]\ntmdb_key={TOKEN}\n')
        self.store.upsert_titles([title('movie', 4, 'Delta'), title('tv', 5, 'Echo'), title('movie', 1, 'Alpha'),
                                  title('movie', 6, 'Zulu'), title('movie', 7, 'Mike'), title('tv', 8, 'Foxtrot')], 1.0)
        self.store.mark('movie:4', 'track', 6.0)
        self.store.mark('tv:5', 'track', 5.0, (1, 2))
        for key in ('movie:1', 'movie:6', 'movie:7', 'tv:8'):
            self.store.mark(key, 'seen', 2.0)
        self.store.merge_episodes('tv:5', [site_episode(1, n) for n in (1, 2, 3)], (1, 2))
        self.store.merge_episodes('movie:4', [{**site_episode(None, None, 'Delta'), 'season': None, 'episode': None}])
        self.accordion = rt.LibraryAccordion(self.stub)
        self.header, self.revealer = self.accordion.build()
        self.stub._media_accordion = self.accordion
        self.accordion.expand()
        self.accordion.refresh()  # (the rows of Watch too)
        self.now = time.time()

    def seen_rows(self):
        return [r for r in self.accordion.dismissed_listbox.get_children() if hasattr(r, 'discovery_item')]

    def seen_titles(self):
        return [r.discovery_item['title'] for r in self.seen_rows()]

    def seen_row(self, name):
        return next(r for r in self.seen_rows() if r.discovery_item['title'] == name)

    def watch_row(self, key):
        return next(r for r in self.accordion.watch_listbox.get_children() if r.library_key == key)

    def favourites(self):
        """Zulu was never replayed, Mike once, Alpha three times; so Zulu, Mike, Alpha is the order of the list."""
        day = 86400
        self.store.set_favourite('movie:6', self.now - 30 * day)
        self.store.set_favourite('movie:7', self.now - 60 * day)
        self.store.note_play('movie:7', self.now - 5 * day)
        self.store.set_favourite('movie:1', self.now - 90 * day)
        for days in (20, 10, 1):
            self.store.note_play('movie:1', self.now - days * day)

    def heart_of(self, row):
        heart = getattr(row, 'library_heart', None)
        return heart.get_label() if heart else None

    def choose_hearts(self):
        self.accordion._seen_view_buttons['favourites'].set_active(True)

    # -- where the heart is

    def test_a_film_has_a_heart_in_watch_and_in_seen_and_a_show_in_watch_but_not_in_seen(self):
        self.assertEqual(self.heart_of(self.watch_row('movie:4')), '\u2661')
        self.assertEqual(self.heart_of(self.watch_row('tv:5')), '\u2661')
        self.assertEqual([(t, self.heart_of(self.seen_row(t))) for t in ('Alpha', 'Mike', 'Zulu')], [(t, '\u2661') for t in ('Alpha', 'Mike', 'Zulu')])
        self.assertIsNone(self.heart_of(self.seen_row('Foxtrot')))

    def test_find_has_no_heart_and_track_has_one_for_a_show_only(self):
        self.store.replace_catalog('trending', 'Trending', [title('movie', 11, 'Whiskey', vote=8.0)], 1.0)
        self.store.upsert_titles([title('movie', 12, 'Papa')], 1.0)
        self.store.mark('movie:12', 'track', 7.0)  # a film no site has yet: it is in Track
        self.accordion.refresh()
        find = [r for r in self.accordion.discover_listbox.get_children() if hasattr(r, 'discovery_item')]
        track = [r for r in self.accordion.track_listbox.get_children() if hasattr(r, 'track_key')]
        self.assertEqual(([r.discovery_item['title'] for r in find], sorted(r.track_key for r in track)), (['Whiskey'], ['movie:12', 'tv:5']))
        self.assertEqual([self.heart_of(r) for r in find], [None])
        self.assertEqual({r.track_key: self.heart_of(r) for r in track}, {'movie:12': None, 'tv:5': '\u2661'})

    def test_a_click_on_the_heart_of_a_show_turns_both_its_hearts(self):
        def track_row():
            return next(r for r in self.accordion.track_listbox.get_children() if getattr(r, 'track_key', None) == 'tv:5')
        watch = self.watch_row('tv:5')
        self.assertIn('keep its next episode downloaded', watch.library_heart.get_tooltip_text())
        track_row().library_heart.clicked()
        self.assertTrue(self.store.is_favourite('tv:5'))
        self.assertEqual((self.heart_of(watch), self.heart_of(track_row())), ('\u2665', '\u2665'))
        self.assertIn('its files to the Trash', watch.library_heart.get_tooltip_text())
        watch.library_heart.clicked()
        self.assertEqual((self.heart_of(watch), self.heart_of(track_row())), ('\u2661', '\u2661'))
        self.assertFalse(self.store.is_favourite('tv:5'))

    def test_a_heart_that_was_set_shows_when_the_rows_are_made_again(self):
        self.favourites()
        self.store.set_favourite('movie:4', 1.0)
        self.accordion.refresh()
        self.assertEqual(self.heart_of(self.watch_row('movie:4')), '\u2665')
        self.assertEqual((self.heart_of(self.seen_row('Alpha')), self.heart_of(self.seen_row('Zulu'))), ('\u2665', '\u2665'))

    # -- the heart's click

    def test_a_click_on_the_heart_of_a_film_in_watch_makes_it_a_favourite_and_a_second_takes_it_off(self):
        row = self.watch_row('movie:4')
        before = label_texts(row)[:-1]
        row.library_heart.clicked()
        self.assertTrue(self.store.is_favourite('movie:4'))
        self.assertEqual(self.heart_of(row), '\u2665')
        self.assertEqual(label_texts(row)[:-1], before)  # nothing else on the row changed
        self.assertEqual(self.store.mark_of('movie:4')['state'], 'track')
        row.library_heart.clicked()
        self.assertFalse(self.store.is_favourite('movie:4'))
        self.assertEqual(self.heart_of(row), '\u2661')

    def test_a_click_on_the_heart_of_a_film_in_seen_does_the_same_and_does_not_track_it(self):
        row = self.seen_row('Alpha')
        row.library_heart.clicked()
        self.assertTrue(self.store.is_favourite('movie:1'))
        self.assertEqual(self.heart_of(row), '\u2665')
        self.assertEqual(self.store.mark_of('movie:1')['state'], 'seen')
        self.stub.start_library_follow.assert_called_once_with()  # nothing is kept of it: the sites are asked, to download it
        self.assertEqual(self.seen_titles(), ['Alpha', 'Foxtrot', 'Mike', 'Zulu'])

    def test_a_click_on_the_row_of_a_favourite_replays_the_film_and_one_on_any_other_row_tracks_the_film(self):
        self.favourites()
        self.stub.replay_favourite = mock.Mock(return_value=True)
        self.accordion._on_dismissed_row_activated(None, self.seen_row('Alpha'))
        self.stub.replay_favourite.assert_called_once_with('movie:1')
        self.assertEqual(self.store.mark_of('movie:1')['state'], 'seen')  # it is not tracked again
        self.stub.start_library_follow.assert_not_called()
        with mock.patch.object(self.stub, '_library_load_details'):
            self.accordion._on_dismissed_row_activated(None, self.seen_row('Foxtrot'))
        self.assertEqual(self.store.mark_of('tv:8')['state'], 'track')
        self.stub.replay_favourite.assert_called_once_with('movie:1')  # (the show's click did not replay anything)

    def test_a_film_that_is_no_favourite_is_tracked_by_a_click_and_not_replayed(self):
        self.stub.replay_favourite = mock.Mock()
        with mock.patch.object(self.stub, '_library_load_details'):
            self.accordion._on_dismissed_row_activated(None, self.seen_row('Mike'))
        self.stub.replay_favourite.assert_not_called()
        self.assertEqual(self.store.mark_of('movie:7')['state'], 'track')

    def test_a_click_on_a_row_that_is_a_notice_does_nothing(self):
        self.stub.replay_favourite = mock.Mock()
        self.accordion._on_dismissed_row_activated(None, mock.Mock(spec=[]))
        self.stub.replay_favourite.assert_not_called()

    # -- what a replay says on its row

    def say(self, key, text):
        self.stub.library_replays[key] = text
        self.accordion.refresh_seen_row(key)

    def test_a_replay_that_is_going_on_says_looking_in_the_place_of_the_second_line_and_the_rest_is_as_it_was(self):
        before = label_texts(self.seen_row('Alpha'))
        others = [r for r in self.seen_rows() if r.discovery_item['title'] != 'Alpha']
        self.say('movie:1', 'Looking\u2026')
        after = label_texts(self.seen_row('Alpha'))
        self.assertEqual(len(after), len(before))
        self.assertEqual([a for a, b in zip(after, before) if a != b], ['Looking\u2026'])
        self.assertEqual([a for a in after if a == 'Alpha'], ['Alpha'])  # the name stays
        self.assertEqual([r for r in self.seen_rows() if r.discovery_item['title'] != 'Alpha'], others)  # no other row was made again

    def test_the_row_stays_where_it_was_in_the_list_and_keeps_its_heart_that_still_works(self):
        before = self.seen_titles()
        self.say('movie:1', 'Looking\u2026')
        self.assertEqual(self.seen_titles(), before)
        row = self.seen_row('Alpha')
        self.assertEqual(self.heart_of(row), '\u2661')
        row.library_heart.clicked()
        self.assertTrue(self.store.is_favourite('movie:1'))
        self.assertEqual(self.heart_of(row), '\u2665')

    def test_a_failure_is_one_sentence_on_the_row_until_it_is_cleared_and_then_the_row_is_as_before(self):
        before = label_texts(self.seen_row('Alpha'))
        self.say('movie:1', 'No source has this film.')
        self.assertIn('No source has this film.', label_texts(self.seen_row('Alpha')))
        self.stub.library_replays.pop('movie:1')
        self.accordion.refresh_seen_row('movie:1')
        self.assertEqual(label_texts(self.seen_row('Alpha')), before)

    def test_in_the_favourites_list_the_words_take_the_place_of_when_it_was_played(self):
        self.favourites()
        self.choose_hearts()
        before = label_texts(self.seen_row('Alpha'))
        self.say('movie:1', 'Looking\u2026')
        self.assertEqual(self.seen_titles(), ['Zulu', 'Mike', 'Alpha'])
        after = label_texts(self.seen_row('Alpha'))
        self.assertIn('Looking\u2026', after)
        self.assertEqual(len(after), len(before))
        self.stub.library_replays.pop('movie:1')
        self.accordion.refresh_seen_row('movie:1')
        self.assertEqual(label_texts(self.seen_row('Alpha')), before)  # the line that says when it was played is back, not lost

    def test_the_words_stay_when_the_whole_list_is_made_again_or_the_switch_is_turned(self):
        self.favourites()
        self.stub.library_replays['movie:7'] = 'mpv would not play it (is it installed?)'
        self.accordion.refresh_seen()
        self.assertIn('mpv would not play it (is it installed?)', label_texts(self.seen_row('Mike')))
        self.choose_hearts()
        self.assertIn('mpv would not play it (is it installed?)', label_texts(self.seen_row('Mike')))
        self.assertNotIn('mpv would not play it (is it installed?)', label_texts(self.seen_row('Zulu')))

    def test_a_title_that_is_not_listed_or_a_list_not_made_yet_is_left_alone(self):
        self.accordion.refresh_seen_row('movie:99')  # not in the list: nothing happens
        self.accordion.refresh_seen_row('movie:4')  # in Watch, not in Seen
        self.assertEqual(self.seen_titles(), ['Alpha', 'Foxtrot', 'Mike', 'Zulu'])
        unbuilt = rt.LibraryAccordion(self.stub)
        self.assertFalse(unbuilt.refresh_seen())
        self.assertFalse(unbuilt.refresh_seen_row('movie:1'))

    def test_a_row_made_again_is_still_a_row_of_seen_for_a_click(self):
        self.favourites()
        self.stub.replay_favourite = mock.Mock(return_value=True)
        self.say('movie:1', 'Looking\u2026')
        self.accordion._on_dismissed_row_activated(None, self.seen_row('Alpha'))
        self.stub.replay_favourite.assert_called_once_with('movie:1')

    # -- the switch

    def test_the_switch_is_above_seens_list_and_everything_is_listed_at_first(self):
        children = self.accordion.seen_page.get_children()
        self.assertEqual(children, [children[0], self.accordion.dismissed_scroller])
        self.assertEqual([b.get_label() for b in self.accordion._seen_view_buttons.values()], ['All', '\u2665'])
        self.assertEqual((self.seen_titles(), self.accordion.seen_count.get_text()), (['Alpha', 'Foxtrot', 'Mike', 'Zulu'], ''))

    def test_the_heart_of_the_switch_lists_the_favourites_the_one_played_least_recently_first(self):
        self.favourites()
        self.choose_hearts()
        self.assertEqual(self.seen_titles(), ['Zulu', 'Mike', 'Alpha'])
        self.assertEqual(self.accordion.seen_count.get_text(), '3 of 4')
        self.assertEqual(self.accordion.dismissed_listbox.get_children()[0].discovery_item['title'], 'Zulu')

    def test_the_counts_of_the_tab_and_the_header_stay_what_they_are(self):
        self.favourites()
        self.accordion._update_tab_counts()
        self.accordion._update_header_label()
        tab, header = self.accordion._tab_labels[3].get_text(), self.accordion.header_label.get_text()
        self.choose_hearts()
        self.assertEqual((self.accordion._tab_labels[3].get_text(), self.accordion.header_label.get_text()), (tab, header))
        self.assertEqual(tab, 'Seen (4)')

    def test_a_row_of_the_list_says_how_often_and_when_the_film_was_played(self):
        self.favourites()
        self.choose_hearts()

        def says(name):  # (the rating and the genres follow it on the same line)
            return next(t for t in label_texts(self.seen_row(name)) if t.startswith(('played', 'never'))).split(' \u00b7 ')[0]
        self.assertEqual(says('Zulu'), 'never played, added 4 weeks ago')
        self.assertEqual(says('Mike'), 'played once, last 5 days ago')
        self.assertEqual(says('Alpha'), 'played 3 times, last yesterday')

    def test_the_rows_of_all_do_not_say_it(self):
        self.favourites()
        self.assertFalse(any(t.startswith(('played', 'never')) for row in self.seen_rows() for t in label_texts(row)))

    def test_a_favourite_that_is_in_watch_is_not_in_the_list_of_seen(self):
        self.favourites()
        self.store.set_favourite('movie:4', self.now)
        self.choose_hearts()
        self.assertEqual((self.seen_titles(), self.accordion.seen_count.get_text()), (['Zulu', 'Mike', 'Alpha'], '3 of 4'))

    def test_all_brings_back_the_alphabetical_list_and_clears_the_count(self):
        self.favourites()
        self.choose_hearts()
        self.accordion._seen_view_buttons['all'].set_active(True)
        self.assertEqual((self.seen_titles(), self.accordion.seen_count.get_text()), (['Alpha', 'Foxtrot', 'Mike', 'Zulu'], ''))

    def test_last_watched_puts_a_replayed_favourite_first_and_is_kept(self):
        self.store.set_favourite('movie:6', self.now)
        self.store.note_play('movie:6', self.now)
        self.store.set_favourite('movie:1', self.now)
        self.store.note_play('movie:1', self.now - 100)
        self.accordion._seen_sort_buttons['watched'].set_active(True)
        self.assertEqual(self.seen_titles(), ['Zulu', 'Alpha', 'Foxtrot', 'Mike'])
        again = rt.LibraryAccordion(self.stub)
        again.build()
        self.assertTrue(again._seen_sort_buttons['watched'].get_active())
        self.accordion._seen_sort_buttons['az'].set_active(True)
        self.assertEqual(self.seen_titles(), ['Alpha', 'Foxtrot', 'Mike', 'Zulu'])

    def test_the_order_switch_is_not_shown_with_the_favourites(self):
        switch = self.accordion._seen_sort_switch
        self.assertEqual([b.get_label() for b in self.accordion._seen_sort_buttons.values()], ['A\u2013Z', 'Last watched'])
        self.accordion.seen_page.show_all()
        self.assertTrue(switch.get_visible())
        self.choose_hearts()
        self.accordion.seen_page.show_all()  # (the popup does this: it must not bring the switch back)
        self.assertFalse(switch.get_visible())
        self.accordion._seen_view_buttons['all'].set_active(True)
        self.assertTrue(switch.get_visible())

    def test_with_no_favourite_the_list_says_so(self):
        self.choose_hearts()
        self.assertEqual(self.seen_titles(), [])
        notice, = self.accordion.dismissed_listbox.get_children()
        self.assertIn('No favourite film', label_texts(notice)[0])
        self.assertEqual(self.accordion.seen_count.get_text(), '0 of 4')

    def test_a_heart_taken_off_in_the_list_takes_the_film_out_of_it_at_once(self):
        self.favourites()
        self.choose_hearts()
        self.seen_row('Mike').library_heart.clicked()
        self.assertEqual((self.seen_titles(), self.accordion.seen_count.get_text()), (['Zulu', 'Alpha'], '2 of 4'))
        self.accordion._seen_view_buttons['all'].set_active(True)
        self.assertIn('Mike', self.seen_titles())  # still seen

    def test_a_film_made_a_favourite_in_watch_is_in_the_list_once_it_is_seen(self):
        self.watch_row('movie:4').library_heart.clicked()
        self.store.mark('movie:4', 'seen', time.time())
        self.choose_hearts()
        self.assertEqual(self.seen_titles(), ['Delta'])

    def test_the_switch_is_the_apps_so_a_popup_built_again_keeps_it_and_closing_clears_the_count(self):
        self.favourites()
        self.choose_hearts()
        again = rt.LibraryAccordion(self.stub)
        again.build()
        self.assertTrue(again._seen_view_buttons['favourites'].get_active())
        self.accordion.collapse()
        self.accordion.refresh()
        self.assertEqual(self.accordion.seen_count.get_text(), '')
        self.assertEqual(self.stub.seen_view, 'favourites')


class TestTakingTheHeartOffAFilmInSeen(LibraryCase):
    """A favourite keeps its page and its episode for replaying it; when the heart goes, what only the heart kept goes too."""

    def setUp(self):
        super().setUp()
        self.store.upsert_titles([title('movie', 4, 'Delta')], 1.0)
        self.store.mark('movie:4', 'seen', 2.0)
        self.store.set_page('movie:4', 'one', 'https://site.example/film/delta/', 'Delta', 3.0)
        self.store.merge_episodes('movie:4', [{**site_episode(None, None, 'Delta'), 'season': None, 'episode': None}])
        self.episode = self.store.episodes('movie:4')[0]['id']
        self.store.mark_watched('movie:4', self.episode, 4.0)
        self.store.set_favourite('movie:4', 5.0)

    def test_what_was_kept_for_replaying_the_film_goes_and_it_can_be_tracked_again(self):
        self.stub.library_set_favourite('movie:4', False)
        self.assertFalse(self.store.is_favourite('movie:4'))
        self.assertEqual((self.store.counts('movie:4')[2], self.store.page_title('movie:4')), (0, ''))
        self.store.mark('movie:4', 'track', 6.0)
        self.assertEqual(self.store.track_count(), 1)  # in Track, where a film no site has yet is

    def test_a_file_that_could_not_be_trashed_keeps_it_all(self):
        self.store.set_file('movie:4', self.episode, '/films/delta.mp4')
        with mock.patch.object(self.stub, '_trash_episode_files', return_value=False):
            self.stub.library_set_favourite('movie:4', False)
        self.assertFalse(self.store.is_favourite('movie:4'))
        self.assertEqual((self.store.counts('movie:4')[2], self.store.page_title('movie:4')), (1, 'Delta'))

    def test_a_film_that_is_not_watched_keeps_its_episode(self):
        self.store.mark_unwatched('movie:4', self.episode)
        self.stub.library_set_favourite('movie:4', False)
        self.assertEqual(self.store.counts('movie:4')[2], 1)

    def test_a_film_that_is_tracked_loses_the_heart_and_nothing_else(self):
        self.store.mark('movie:4', 'track', 6.0)
        self.stub.library_set_favourite('movie:4', False)
        self.assertFalse(self.store.is_favourite('movie:4'))
        self.assertEqual(self.store.counts('movie:4')[2], 1)


class TestTheKindTag(unittest.TestCase):
    def test_a_movie_is_amber_and_anything_else_is_a_blue_series(self):
        self.assertIn('MOVIE', rt.kind_tag('movie'))
        self.assertIn('#b35900', rt.kind_tag('movie'))
        for kind in ('series', 'tv'):  # Find says `series`, Track says `tv`
            self.assertIn('SERIES', rt.kind_tag(kind))
            self.assertIn('#1c5fa8', rt.kind_tag(kind))


@REAL_GTK
class TestAPosterThatCannotBeLoaded(unittest.TestCase):
    def test_it_starts_a_connection_check(self):
        with mock.patch.object(rt, 'get_cached_poster', return_value=None), mock.patch.object(rt, 'request_failed') as failed, \
                mock.patch.object(rt.urllib.request, 'urlopen', side_effect=OSError('down')):
            rt.create_metadata_tooltip({'poster': 'https://image.example/p.jpg', 'title': 'Echo'})
            wait_until(self, lambda: failed.called)


if __name__ == '__main__':
    unittest.main()
