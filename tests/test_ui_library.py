import copy
import threading
import time
import unittest
from unittest import mock

from facade import rt
from fakes_tmdb import FakeApi, load_samples, result, without_markers
from helpers import TmpConfigCase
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
        self._on_media_row_enter = mock.Mock()
        self._on_media_row_leave = mock.Mock()

    def media_source_urls(self):
        return []

    def build_media_row(self, url):
        return None

    def _show_metadata_popover(self, row, widget):
        self.shown.append((row, widget))

    def _hide_metadata_popover(self):
        self.hidden += 1

    def _discovery_refresh(self):
        self.refreshed += 1
        return False


class LibraryCase(TmpConfigCase):
    def setUp(self):
        super().setUp()
        self.idle, self.logs = [], []
        for patcher in (mock.patch.object(rt.GLib, 'idle_add', side_effect=lambda f, *a: self.idle.append((f, a))),
                        mock.patch.object(rt, '_log', side_effect=self.logs.append)):
            patcher.start()
            self.addCleanup(patcher.stop)
        rt._rate_limited_until[0] = 0.0
        self.db = rt.Db(':memory:', rt.MIGRATIONS + rt.LIBRARY_MIGRATIONS)
        self.addCleanup(self.db.close)
        self.store = rt.LibraryStore(self.db)
        self.stub = Stub(self.store)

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


@REAL_GTK
class TestTheAccordion(LibraryCase):
    def setUp(self):
        super().setUp()
        self.conf(f'[media]\nengine=new\ntmdb_key={TOKEN}\n')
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
                         ['Watch', 'Discover (3)', 'Track (2)', 'Seen (1)'])
        self.assertEqual(self.accordion.header_label.get_text(), 'Media (3)')  # Watch and Discover only

    def test_opening_it_makes_the_rows_of_the_three_tabs(self):
        self.accordion.refresh()
        self.accordion._on_header_clicked(None)
        self.assertTrue(self.revealer.get_reveal_child())
        self.assertEqual([r.discovery_item['title'] for r in self.rows(self.accordion.discover_listbox)], ['Gamma', 'Alpha', 'Beta'])
        self.assertEqual([r.track_key for r in self.rows(self.accordion.track_listbox)], ['tv:5', 'movie:4'])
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
        self.assertEqual(self.accordion._tab_labels[1].get_text(), 'Discover (1)')

    def test_a_discover_row_is_the_old_row_with_its_places_title_and_line(self):
        self.accordion.expand()
        gamma, alpha, beta = self.rows(self.accordion.discover_listbox)
        self.assertEqual(label_texts(gamma), ['▲2', 'Gamma', 'movie 📅 2999-01-01 🎭 Science Fiction'])
        self.assertEqual(label_texts(alpha), ['▼1', 'Alpha', 'movie ⭐ 8.0 🎭 Drama'])
        self.assertEqual(label_texts(beta), ['▼1', 'Beta', 'series 🎭 Thriller'])
        self.assertEqual(alpha.get_child().popover_data, {'type': 'library', 'key': 'movie:1'})

    def test_a_track_row_says_what_the_title_is_and_where_it_starts(self):
        self.accordion.expand()
        echo, delta = self.rows(self.accordion.track_listbox)
        self.assertEqual(label_texts(echo), ['📺', 'Echo', 'Looking for a site… (from S02E05)', 'From S02E05', 'Stop tracking'])
        self.assertEqual(label_texts(delta), ['🎬', 'Delta', 'Looking for a site…', 'Stop tracking'])
        self.assertEqual(delta.get_child().popover_data, {'type': 'library', 'key': 'movie:4'})

    def test_a_click_on_a_title_of_discover_tracks_it(self):
        self.accordion.expand()
        beta = self.rows(self.accordion.discover_listbox)[2]
        self.accordion._on_discover_row_activated(None, beta)
        self.assertEqual(self.store.mark_of('tv:2')['state'], 'track')
        self.assertEqual([r.discovery_item['title'] for r in self.rows(self.accordion.discover_listbox)], ['Gamma', 'Alpha'])
        self.assertEqual([r.track_key for r in self.rows(self.accordion.track_listbox)], ['tv:2', 'tv:5', 'movie:4'])
        self.assertEqual(self.accordion._tab_labels[1].get_text(), 'Discover (2)')
        self.assertEqual(self.accordion._tab_labels[2].get_text(), 'Track (3)')
        self.assertEqual(self.accordion.header_label.get_text(), 'Media (2)')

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

    def test_a_click_on_a_seen_title_tracks_it_again(self):
        self.accordion.expand()
        zulu, = self.rows(self.accordion.dismissed_listbox)
        self.accordion._on_dismissed_row_activated(None, zulu)
        self.assertEqual(self.store.mark_of('movie:6')['state'], 'track')
        self.assertEqual(self.rows(self.accordion.dismissed_listbox), [])
        self.assertEqual([r.track_key for r in self.rows(self.accordion.track_listbox)], ['movie:6', 'tv:5', 'movie:4'])

    def test_stop_tracking_sends_the_title_to_seen(self):
        self.accordion.expand()
        delta = self.rows(self.accordion.track_listbox)[1]
        find_buttons(delta)[0].emit('clicked')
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
        self.assertEqual(self.accordion._tab_labels[1].get_text(), 'Discover (3)')  # the notice is not counted

    def test_what_a_tab_lists_is_read_from_the_catalogs_in_the_config(self):
        self.store.replace_catalog('list:9', 'Mine', [title('movie', 9, 'Nine')], 3.0, trend=False)
        self.conf('[media]\nengine=new\n[catalogs]\nlist:9|Mine\ntrending\n')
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
class TestTheWatchAndTrackTabs(LibraryCase):
    """Echo (a show, from S01E02, three episodes read) and Delta (a film a site has) are tracked; Foxtrot waits for a site."""

    def setUp(self):
        super().setUp()
        self.conf(f'[media]\nengine=new\ntmdb_key={TOKEN}\n')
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
        self.assertEqual(self.accordion.header_label.get_text(), 'Media (2)')

    def test_a_row_says_the_title_its_next_episode_and_what_is_done_about_it(self):
        self.accordion.refresh()
        film, show = self.watch_rows()
        self.assertEqual(label_texts(film), ['\u25cf', 'Delta', '- not downloaded'])
        self.assertEqual(label_texts(show), ['\u25cf', 'Echo - S01E02 Episode 2', '- not downloaded'])  # the first is before the start
        self.assertEqual(show.get_child().popover_data, {'type': 'library', 'key': 'tv:5'})

    def test_a_row_that_is_downloading_shows_the_percent_in_place_without_being_made_again(self):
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
        self.assertEqual(self.accordion.header_label.get_text(), 'Media (1)')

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

    def test_the_track_tab_has_the_shows_and_the_films_no_site_has_and_not_the_film_a_site_has(self):
        self.accordion.expand()
        self.assertEqual([r.track_key for r in self.accordion.track_listbox.get_children()], ['tv:5', 'tv:8'])
        self.assertEqual(self.accordion._tab_labels[2].get_text(), 'Track (2)')

    def test_a_track_row_says_where_the_show_is_followed_and_where_it_starts(self):
        self.accordion.expand()
        echo, foxtrot = self.accordion.track_listbox.get_children()
        self.assertEqual(label_texts(echo), ['\U0001f4fa', 'Echo', 'On fsonline.one - from S01E02', 'From S01E02', 'Stop tracking'])
        self.assertEqual(label_texts(foxtrot), ['\U0001f4fa', 'Foxtrot', 'Looking for a site\u2026', 'Start from\u2026', 'Stop tracking'])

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
        self.conf(f'[media]\nengine=new\ntmdb_key={TOKEN}\n')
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
        self.conf(f'[media]\nengine=new\ntmdb_key={TOKEN}\n')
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

    def test_a_film_cannot_be_removed_before_it_is_watched(self):
        buttons = self.buttons('movie:4')
        self.assertEqual(list(buttons), ['Remove movie and its file', 'Stop tracking'])
        self.assertFalse(buttons['Remove movie and its file'].get_sensitive())

    def test_a_film_that_was_watched_can_be_removed_at_once_or_kept(self):
        film_id = self.store.episodes('movie:4')[0]['id']
        self.store.mark_watched('movie:4', film_id, 5.0)
        self.store.set_remove_at('movie:4', 99.0)
        buttons = self.buttons('movie:4')
        self.assertEqual(list(buttons), ["I didn't finish it", 'Remove movie and its file', 'Stop tracking'])
        self.assertTrue(buttons['Remove movie and its file'].get_sensitive())
        with mock.patch.object(rt.threading, 'Thread') as thread:
            buttons['Remove movie and its file'].clicked()
        thread.assert_called_once_with(target=self.stub._remove_film_now, args=('movie:4',), daemon=True)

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
        self.conf('[media]\nengine=new\n')  # no key: nothing is asked while these look at what is kept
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
        return rt.MediaMixin._on_media_row_enter(self.stub, self.box, None)  # the old method hands over

    PINNED_FILM = ['Fight Club (1999)', 'IMDb', '8.8/10 (2,500,000 votes)', 'TMDb', '8.4/10 (33478 votes)', 'Metascore', '67/100',
                   'Rotten Tomatoes', '81%', 'Type', 'movie', 'Rated', 'R', 'Genre', 'Drama, Thriller', 'Runtime', '139 min',
                   'Released', '1999-10-15', 'Language', 'en', 'Awards', 'Nominated for 1 Oscar', 'Director', 'David Fincher',
                   'Writer', 'Chuck Palahniuk', 'Actors', 'Actor 0, Actor 1, Actor 2', 'Tagline', 'Mischief. Mayhem. Soap.',
                   'About Fight Club.']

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

    def test_it_shows_what_the_old_pipeline_shows_for_the_same_answers_and_only_a_rated_row_more(self):
        raw = self.keep_fight_club()
        search = {'results': [{'id': 550, 'title': 'Fight Club', 'release_date': '1999-10-15', 'vote_average': 8.437,
                               'vote_count': 33478, 'overview': 'About Fight Club.', 'original_language': 'en',
                               'poster_path': '/p.jpg'}]}
        with mock.patch.object(rt, '_tmdb_get', lambda path, key, **p: search if path.startswith('/search') else raw), \
                mock.patch.object(rt, '_omdb_get', lambda key, **p: OMDB_FIGHT_CLUB):
            old = rt._lookup('Fight Club', '1999', 'movie', 'okey', 'tkey')
        self.enter('movie:550')
        new = label_texts(self.stub.shown[0][1])
        expected = label_texts(rt.create_metadata_tooltip(old)) + [rt.TMDB_ATTRIBUTION]
        expected[expected.index('Type') + 2:expected.index('Type') + 2] = ['Rated', 'R']
        self.assertEqual(new, expected)

    def test_the_hover_of_a_show_is_the_old_hover_too_with_its_age_rating_the_only_new_row(self):
        raw = without_markers(copy.deepcopy(SAMPLES['/3/tv/1399']))
        raw['credits'] = {'cast': [{'name': 'Emilia Clarke'}], 'crew': []}
        self.store.upsert_titles([rt.parse_result({**result('tv', 1399, 'Game of Thrones', date='2011-04-17', vote=8.4,
                                                            votes=26000, genre_ids=(10765, 18)), 'overview': 'Winter.'})], 1.0)
        self.store.set_genres({18: 'Drama', 10765: 'Sci-Fi & Fantasy'}, 1.0)
        self.store.set_details('tv:1399', rt.parse_details(raw, 'tv'), time.time())
        self.store.set_omdb('tv:1399', rt.omdb_record(OMDB_THRONES), time.time())
        search = {'results': [{'id': 1399, 'name': 'Game of Thrones', 'first_air_date': '2011-04-17', 'vote_average': 8.4,
                               'vote_count': 26000, 'overview': 'Winter.', 'original_language': 'en', 'poster_path': '/p.jpg'}]}
        with mock.patch.object(rt, '_tmdb_get', lambda path, key, **p: search if path.startswith('/search') else raw), \
                mock.patch.object(rt, '_omdb_get', lambda key, **p: OMDB_THRONES):
            old = rt._lookup('Game of Thrones', '2011', 'series', 'okey', 'tkey')
        self.enter('tv:1399')
        new = label_texts(self.stub.shown[0][1])
        expected = label_texts(rt.create_metadata_tooltip(old)) + [rt.TMDB_ATTRIBUTION]
        expected[expected.index('Type') + 2:expected.index('Type') + 2] = ['Rated', 'TV-MA']
        self.assertEqual(new, expected)
        self.assertIn('Total Seasons', new)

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
        self.conf(f'[media]\nengine=new\ntmdb_key={TOKEN}\nomdb_key={OMDB_KEY}\n')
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

    def test_without_an_omdb_key_only_tmdb_is_asked(self):
        self.conf(f'[media]\nengine=new\ntmdb_key={TOKEN}\n')
        self.ask()
        self.assertEqual(self.api.asked('/'), [])
        self.assertIsNone(self.store.title('movie:550')['omdb'])

    def test_with_omdbs_daily_limit_used_up_omdb_is_not_asked(self):
        self.conf(f'[media]\nengine=new\ntmdb_key={TOKEN}\nomdb_key={OMDB_KEY}\nomdb_daily_limit=0\n')
        self.ask()
        self.assertEqual(self.api.asked('/'), [])
        self.assertIsNotNone(self.store.title('movie:550')['details'])
        self.assertTrue(any('daily limit' in text for text in self.logs))

    def test_without_a_tmdb_key_nothing_is_asked(self):
        self.conf('[media]\nengine=new\n')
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
        self.conf(f'[media]\nengine=new\ntmdb_key={TOKEN}\nqueue=7\n{extra}')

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
        self.conf('[media]\nengine=new\n')
        api = self.serving(self.routes)
        self.check()
        self.assertIn('tmdb_key', self.stub.library_notice)
        self.assertEqual(api.requests, [])
        self.run_idle()
        self.assertEqual(self.stub.refreshed, 1)

    def test_a_key_tmdb_refuses_is_said_without_the_key(self):
        self.config()
        self.serving({'/3/trending/all/day': lambda q, h: (401, {}, {}), '/3/genre/movie/list': lambda q, h: (401, {}, {}),
                      '/4/list/7': lambda q, h: (401, {}, {})})
        self.check()
        self.assertIn('401', self.stub.library_notice)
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
        self.conf(f'[media]\nengine=new\ntmdb_key={TOKEN}\n')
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


class TestTheOldCodeHandsOver(LibraryCase):
    def test_with_engine_new_the_popups_questions_are_the_librarys(self):
        self.conf('[media]\nengine=new\n')
        self.assertEqual(rt.MediaMixin.discovery_source_urls(self.stub), [])
        self.assertEqual(rt.MediaMixin.track_item_count(self.stub), 0)
        self.fill()
        self.assertEqual(rt.MediaMixin.discovery_source_urls(self.stub), ['library'])
        self.assertEqual(rt.MediaMixin.track_item_count(self.stub), 2)

    def test_the_refresh_button_and_the_timers_start_the_librarys_check(self):
        self.conf('[media]\nengine=new\n')
        self.stub.start_library_check = mock.Mock()
        rt.MediaMixin.start_discovery_fetch(self.stub)
        self.stub.start_library_check.assert_called_once_with()

    def test_with_the_old_engine_none_of_it_is_asked(self):
        self.conf('[media]\nengine=old\n')
        old = mock.MagicMock()
        old.start_library_check = old.library_discovery_urls = old.library_track_count = mock.Mock()
        old._get_discovery_items_cached.return_value = ([], {}, {})
        old.media = {'watch': {}}
        old._media_data_lock = threading.Lock()
        self.assertEqual(rt.MediaMixin.discovery_source_urls(old), [])
        self.assertEqual(rt.MediaMixin.track_item_count(old), 0)
        old.library_discovery_urls.assert_not_called()

    def test_the_popup_builds_the_librarys_accordion_with_engine_new_and_the_old_one_otherwise(self):
        for text, wanted, other in (('[media]\nengine=new\n', 'LibraryAccordion', 'MediaAccordion'),
                                    ('[media]\n', 'MediaAccordion', 'LibraryAccordion')):
            self.conf(text)
            app = with_real_popup_builders(mock.MagicMock())
            app.timer_remaining_seconds, app.timer_mode, app.timer_visible = 0, 'countdown', False
            made = {name: mock.Mock() for name in ('MediaAccordion', 'LibraryAccordion')}
            for accordion in made.values():
                accordion.return_value.build.return_value = (mock.MagicMock(), mock.MagicMock())
            with mock.patch.object(rt, 'Gtk', mock.MagicMock()), mock.patch.object(rt, 'Gdk', mock.MagicMock()), \
                    mock.patch.object(rt, 'load_timer_settings', return_value={'max_seconds': 7200, 'step_seconds': 60}), \
                    mock.patch.object(rt, 'MediaAccordion', made['MediaAccordion']), \
                    mock.patch.object(rt, 'LibraryAccordion', made['LibraryAccordion']):
                rt.FluxTray.build_popup_window(app)
            made[wanted].assert_called_once_with(app)
            made[other].assert_not_called()
            self.assertIs(app._media_accordion, made[wanted].return_value)

    def test_the_app_has_the_library_in_its_bases_and_its_tables_in_the_file(self):
        self.assertTrue(issubclass(rt.FluxTray, rt.LibraryMixin))
        self.assertEqual(len(rt.LIBRARY_MIGRATIONS), 2)  # the titles and marks of R4, then what following them keeps (R5)
        self.assertTrue(all(name in rt.LIBRARY_MIGRATIONS[0] for name in ('lib_titles', 'lib_marks', 'lib_queue')))
        self.assertTrue(all(name in rt.LIBRARY_MIGRATIONS[1] for name in ('lib_follow', 'lib_episodes')))


if __name__ == '__main__':
    unittest.main()
