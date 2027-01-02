import threading
import time
import types
import unittest
from types import SimpleNamespace
from unittest import mock

from facade import rt

REAL_AVAILABLE_ICON = rt._available_icon


def setUpModule():
    """Rows are built without a screen here, so the icon theme cannot be asked."""
    patcher = mock.patch.object(rt, '_available_icon', return_value='icon-name')
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class TestPopupCss(unittest.TestCase):
    def _rules(self):
        rules = {}
        for block in rt.POPUP_CSS.split('}'):
            if '{' in block:
                selectors, body = block.split('{', 1)
                for sel in selectors.split(','):
                    rules.setdefault(sel.strip(), []).append(body.strip())
        return rules

    def test_list_area_background_uses_the_shorthand_that_resets_theme_images(self):
        rules = self._rules()
        for selector in ('list', 'viewport', 'scrolledwindow', 'overlay', '.popup-content', '.weather-bar', '.timer-bar'):
            self.assertTrue(any('background:' in body for body in rules[selector]), selector)

    def test_no_plain_background_color_left_on_those_widgets(self):
        self.assertNotIn('background-color', rt.POPUP_CSS)

    def test_list_text_is_forced_dark(self):
        rules = self._rules()
        self.assertTrue(any('color: #000000' in b for b in rules['list label']))


class TestEmptyAreaClick(unittest.TestCase):
    class Stub:
        on_empty_area_button_press = rt.FluxTray.on_empty_area_button_press

        def __init__(self):
            self.popup = mock.MagicMock()

    def test_right_click_closes_the_popup(self):
        stub = self.Stub()
        self.assertTrue(stub.on_empty_area_button_press(None, mock.Mock(button=3)))
        stub.popup.hide.assert_called_once()

    def test_other_buttons_are_left_alone(self):
        stub = self.Stub()
        self.assertFalse(stub.on_empty_area_button_press(None, mock.Mock(button=1)))
        stub.popup.hide.assert_not_called()


class TestPopupWindowDoesNotHideItself(unittest.TestCase):
    def test_the_window_listens_for_keys_only_so_losing_focus_never_hides_it(self):
        app = mock.MagicMock()
        gtk = mock.MagicMock()
        with mock.patch.object(rt, 'Gtk', gtk), mock.patch.object(rt, 'Gdk', mock.MagicMock()):
            rt.FluxTray._new_popup_window(app)
        signals = [call.args[0] for call in gtk.Window.return_value.connect.call_args_list]
        self.assertEqual(signals, ['key-press-event'])


class TestTimerSliderWiring(unittest.TestCase):
    def test_the_countdown_slider_reports_when_it_is_held_and_let_go(self):
        app = mock.MagicMock()
        app.timer_remaining_seconds = 0
        gtk = mock.MagicMock()
        with mock.patch.object(rt, 'Gtk', gtk), mock.patch.object(rt, 'Gdk', mock.MagicMock()), \
                mock.patch.object(rt, 'load_timer_settings', return_value={'max_seconds': 7200, 'step_seconds': 60}):
            rt.FluxTray._add_timer_slide(app, mock.MagicMock())
        connected = [(c.args[0], c.args[1]) for c in gtk.Scale.return_value.connect.call_args_list]
        self.assertIn(('button-press-event', app.on_timer_slider_pressed), connected)
        self.assertIn(('button-release-event', app.on_timer_slider_released), connected)
        self.assertIn(('value-changed', app.on_timer_slider_changed), connected)


class TestPopupRebuildRules(unittest.TestCase):
    class Stub:
        show_popup = rt.FluxTray.show_popup
        _cancel_timer_slide_close = rt.FluxTray._cancel_timer_slide_close

        def __init__(self, visible):
            self.popup = mock.MagicMock()
            self.popup.get_visible.return_value = visible
            self.refresh_list = mock.Mock()
            self.probe_connectivity = mock.Mock()
            self.check_orphans_if_due = mock.Mock()
            self.position_popup = mock.Mock()
            self._fit_popup_width = mock.Mock()
            self._update_scroller_max_height = mock.Mock()
            self._listen_for_down = mock.Mock()
            self.old_popup = self.popup

        def build_popup_window(self):
            self.popup = mock.MagicMock()

    def test_auto_show_on_a_visible_popup_only_refreshes_the_list(self):
        stub = self.Stub(visible=True)
        with mock.patch.object(rt, 'is_fullscreen_active', return_value=False):
            stub.show_popup(auto=True)
        stub.refresh_list.assert_called_once()
        stub.old_popup.destroy.assert_not_called()

    def test_manual_show_rebuilds_the_window(self):
        stub = self.Stub(visible=True)
        with mock.patch.object(rt, 'is_fullscreen_active', return_value=False), \
                mock.patch.object(rt.threading, 'Thread') as thread:
            stub.show_popup()
        stub.old_popup.destroy.assert_called_once()
        stub.popup.show_all.assert_called_once()
        # a hand-opened popup looks for orphaned packages first, so the list it offers to remove is current
        thread.assert_called_once_with(target=stub.check_orphans_if_due, kwargs={'force': True}, daemon=True)
        thread.return_value.start.assert_called_once()
        stub.probe_connectivity.assert_not_called()  # the network is checked only after a read failed

    def test_a_rebuild_calls_off_the_close_meant_for_the_old_popup(self):
        stub = self.Stub(visible=True)
        stub._cancel_timer_slide_close = mock.Mock()
        with mock.patch.object(rt, 'is_fullscreen_active', return_value=False), \
                mock.patch.object(rt.threading, 'Thread'):
            stub.show_popup()
        stub._cancel_timer_slide_close.assert_called_once_with()

    def test_auto_show_on_a_hidden_popup_rebuilds(self):
        stub = self.Stub(visible=False)
        with mock.patch.object(rt, 'is_fullscreen_active', return_value=False), \
                mock.patch.object(rt.threading, 'Thread') as thread:
            stub.show_popup(auto=True)
        stub.old_popup.destroy.assert_called_once()
        thread.assert_not_called()  # an automatic open (new items) does not trigger a scan


class TestBreakingPulse(unittest.TestCase):
    class Stub:
        _breaking_pulse_tick = rt.FluxTray._breaking_pulse_tick
        _apply_breaking_state = rt.FluxTray._apply_breaking_state
        build_row = rt.FluxTray.build_row

        def __init__(self, visible=True):
            self.popup = mock.MagicMock()
            self.popup.get_visible.return_value = visible
            self._breaking_rows = []
            self._breaking_on = False
            self.timer_missed_boot = None
            self.timer_status_box = None
            self.timer_label = None
            self._highlight_words = ('breaking',)
            self.on_save_clicked = mock.Mock()
            self.on_read_later_remove_clicked = mock.Mock()

    def make_row(self):
        return mock.MagicMock()

    def test_build_row_registers_only_highlighted_titles(self):
        stub = self.Stub()
        with mock.patch.object(rt.Gtk, 'ListBoxRow', side_effect=self.make_row), mock.patch.object(rt.Gtk, 'Box'), \
                mock.patch.object(rt.Gtk, 'Button'), mock.patch.object(rt.Gtk, 'Image'), mock.patch.object(rt.Gtk, 'Label'), \
                mock.patch.object(rt.GLib, 'markup_escape_text', side_effect=lambda x: x):
            plain = stub.build_row({'id': '1', 'link': 'l', 'title': 'Quiet day'})
            breaking = stub.build_row({'id': '2', 'link': 'l', 'title': 'Breaking: something happened'})
        self.assertEqual(stub._breaking_rows, [breaking])
        self.assertNotIn(plain, stub._breaking_rows)

    def test_build_row_also_registers_items_highlighted_by_a_category(self):
        stub = self.Stub()
        with mock.patch.object(rt.Gtk, 'ListBoxRow', side_effect=self.make_row), mock.patch.object(rt.Gtk, 'Box'), \
                mock.patch.object(rt.Gtk, 'Button'), mock.patch.object(rt.Gtk, 'Image'), mock.patch.object(rt.Gtk, 'Label'), \
                mock.patch.object(rt.GLib, 'markup_escape_text', side_effect=lambda x: x):
            tagged = stub.build_row({'id': '1', 'link': 'l', 'title': 'Quiet day', 'tags': ['Sport', 'Breaking News']})
            other = stub.build_row({'id': '2', 'link': 'l', 'title': 'Quiet day', 'tags': ['Sport']})
        self.assertEqual(stub._breaking_rows, [tagged])
        self.assertNotIn(other, stub._breaking_rows)

    def test_tick_toggles_the_pulse_class_on_every_highlighted_row(self):
        stub = self.Stub()
        row = self.make_row()
        stub._breaking_rows = [row]
        self.assertTrue(stub._breaking_pulse_tick())
        row.get_style_context().add_class.assert_called_with('breaking-on')
        stub._breaking_pulse_tick()
        row.get_style_context().remove_class.assert_called_with('breaking-on')

    def test_no_work_while_the_popup_is_hidden_or_nothing_is_highlighted(self):
        hidden = self.Stub(visible=False)
        row = self.make_row()
        hidden._breaking_rows = [row]
        hidden._breaking_pulse_tick()
        row.get_style_context().add_class.assert_not_called()
        empty = self.Stub()
        self.assertTrue(empty._breaking_pulse_tick())
        self.assertFalse(empty._breaking_on)

    def test_a_row_built_mid_pulse_starts_in_the_current_phase(self):
        stub = self.Stub()
        stub._breaking_on = True
        with mock.patch.object(rt.Gtk, 'ListBoxRow', side_effect=self.make_row), mock.patch.object(rt.Gtk, 'Box'), \
                mock.patch.object(rt.Gtk, 'Button'), mock.patch.object(rt.Gtk, 'Image'), mock.patch.object(rt.Gtk, 'Label'), \
                mock.patch.object(rt.GLib, 'markup_escape_text', side_effect=lambda x: x):
            row = stub.build_row({'id': '2', 'link': 'l', 'title': 'BREAKING news'})
        row.get_style_context().add_class.assert_called_with('breaking-on')

    def test_css_uses_the_background_shorthand(self):
        self.assertIn('row.breaking-on { background:', rt.POPUP_CSS)


class TestANewsRowHasNoTooltip(unittest.TestCase):
    """What a tooltip said of a news item is in the window beside the popup (ui/reader.py)."""

    def build(self, entry, saved=False):
        stub = TestBreakingPulse.Stub()
        row = mock.MagicMock()
        with mock.patch.object(rt.Gtk, 'ListBoxRow', return_value=row), mock.patch.object(rt.Gtk, 'Box'), \
                mock.patch.object(rt.Gtk, 'Button'), mock.patch.object(rt.Gtk, 'Image'), mock.patch.object(rt.Gtk, 'Label') as label, \
                mock.patch.object(rt.GLib, 'markup_escape_text', side_effect=lambda x: x):
            stub.build_row(entry, saved=saved)
        return row, label.return_value

    def test_a_long_title_with_categories_sets_no_tooltip(self):
        row, label = self.build({'id': '1', 'link': 'l', 'title': 'x' * (rt.MAX_TITLE_LEN + 20), 'tags': ['a'], 'live': True})
        row.set_tooltip_text.assert_not_called()
        label.set_tooltip_text.assert_not_called()

    def test_the_row_carries_its_item_for_the_window(self):
        entry = {'id': '1', 'link': 'l', 'title': 'Short'}
        for saved in (False, True):
            self.assertIs(self.build(entry, saved=saved)[0].news_item, entry)


class TestAnUpdateRowAsksForTheWindow(unittest.TestCase):
    def test_it_carries_its_entry_and_has_no_tooltip(self):
        entry = {'id': '1', 'link': '', 'title': 'x' * (rt.MAX_TITLE_LEN + 20), 'pkgname': 'p'}
        stub = TestBreakingPulse.Stub()
        stub.install_status = {}
        row = mock.MagicMock()
        with mock.patch.object(rt.Gtk, 'ListBoxRow', return_value=row), mock.patch.object(rt.Gtk, 'Box'), \
                mock.patch.object(rt.Gtk, 'Label') as label:
            rt.FluxTray.build_info_row(stub, entry)
        self.assertIs(row.package_item, entry)
        row.set_tooltip_text.assert_not_called()
        label.return_value.set_tooltip_text.assert_not_called()


class TestTheNewsListAsksForItsWindow(unittest.TestCase):
    def test_the_list_is_connected_to_the_reader(self):
        app = with_real_popup_builders(mock.MagicMock())
        with mock.patch.object(rt, 'Gtk', mock.MagicMock()), mock.patch.object(rt, 'Gdk', mock.MagicMock()):
            rt.FluxTray._build_list_overlay(app)
        app._connect_reader.assert_called_once_with(app.listbox)


POPUP_BUILDERS = ('_new_popup_window', '_add_weather_bar', '_add_offline_banner', '_add_schedule_warning',
                  '_build_list_overlay', '_add_timer_slide', '_add_timer_status', '_build_footer', '_pack_accordions', '_build_accordion_row')


def with_real_popup_builders(app):
    """A mock app whose popup builder methods are the real ones, so that
    build_popup_window runs against mocked widgets."""
    for name in POPUP_BUILDERS:
        setattr(app, name, types.MethodType(getattr(rt.FluxTray, name), app))
    return app


class TestPopupReservesRoomForTheScheduleSlide(unittest.TestCase):
    """The popup window is never resized, so a short or empty list must already
    be tall enough for the Schedule slide when the person switches to it."""

    def build(self):
        gtk = mock.MagicMock()
        app = with_real_popup_builders(mock.MagicMock())
        app.timer_remaining_seconds = 0
        app.timer_mode = 'countdown'
        app.timer_visible = True
        with mock.patch.object(rt, 'Gtk', gtk), mock.patch.object(rt, 'Gdk', mock.MagicMock()), \
                mock.patch.object(rt, 'load_timer_settings', return_value={'max_seconds': 7200, 'step_seconds': 60}):
            rt.FluxTray.build_popup_window(app)
        return gtk.ScrolledWindow.return_value

    def test_the_list_area_is_at_least_as_tall_as_the_schedule_slide_plus_a_row(self):
        scroller = self.build()
        scroller.set_min_content_height.assert_called_once_with(rt.TIMER_RESERVED_HEIGHT_PX)
        self.assertGreaterEqual(
            rt.TIMER_RESERVED_HEIGHT_PX,
            rt.LIST_ROW_RESERVE_PX + rt.TIMER_HEIGHT_SCHEDULE_PX + rt.TIMER_SPACER_EXTRA_PX)

    def test_the_closed_timer_readout_is_an_overlay_that_lets_clicks_through(self):
        gtk = mock.MagicMock()
        app = with_real_popup_builders(mock.MagicMock())
        app.timer_remaining_seconds = 0
        app.timer_mode = 'countdown'
        app.timer_visible = False
        with mock.patch.object(rt, 'Gtk', gtk), mock.patch.object(rt, 'Gdk', mock.MagicMock()), \
                mock.patch.object(rt, 'load_timer_settings', return_value={'max_seconds': 7200, 'step_seconds': 60}):
            rt.FluxTray.build_popup_window(app)
        overlay = gtk.Overlay.return_value
        overlay.set_overlay_pass_through.assert_called_once()
        self.assertIs(app.timer_status_box, gtk.EventBox.return_value)
        self.assertIs(app.timer_status_label, gtk.Label.return_value)
        gtk.Label.return_value.set_justify.assert_any_call(gtk.Justification.RIGHT)
        app._update_timer_status.assert_called()

    def test_the_reserve_covers_the_slide_it_is_for(self):
        self.assertGreater(rt.TIMER_RESERVED_HEIGHT_PX, rt.TIMER_HEIGHT_SCHEDULE_PX)
        self.assertGreater(rt.TIMER_HEIGHT_SCHEDULE_PX, rt.TIMER_HEIGHT_COUNTDOWN_PX)


class TestOrphansHeader(unittest.TestCase):
    class Stub:
        build_orphans_header = rt.FluxTray.build_orphans_header
        _plural = staticmethod(rt.FluxTray._plural)

        def __init__(self, status=None):
            self.orphan_status = status
            self.build_header_row = mock.Mock()

    def build(self, names, status=None, **kwargs):
        stub = self.Stub(status)
        row = stub.build_orphans_header(names, **kwargs)
        return stub, row

    def test_the_title_counts_and_pluralises(self):
        stub, _ = self.build(['a', 'b', 'c'])
        self.assertEqual(stub.build_header_row.call_args[0][1], '3 orphaned packages')
        stub, _ = self.build(['a'])
        self.assertEqual(stub.build_header_row.call_args[0][1], '1 orphaned package')

    def test_it_is_a_clickable_header_flagged_for_the_orphan_menu(self):
        stub, _ = self.build(['a'], is_first=True)
        args, kwargs = stub.build_header_row.call_args
        self.assertEqual(args[0], '__orphans__')
        self.assertTrue(kwargs['orphans'])
        self.assertFalse(kwargs['clickable'])  # not a feed title: left-click opens the menu, nothing is marked read
        self.assertTrue(kwargs['is_first'])

    def test_a_running_or_finished_removal_replaces_the_count(self):
        stub, _ = self.build([], status='Removing…')
        self.assertEqual(stub.build_header_row.call_args[0][1], 'Orphaned packages · Removing…')
        stub, _ = self.build(['left'], status='Done')
        self.assertEqual(stub.build_header_row.call_args[0][1], 'Orphaned packages · Done')

    def test_the_tooltip_lists_the_first_fifteen_and_counts_the_rest(self):
        names = [f'pkg{i:02d}' for i in range(20)]
        _, row = self.build(names)
        tip = row.set_tooltip_text.call_args[0][0]
        self.assertIn('pkg00', tip)
        self.assertIn('pkg14', tip)
        self.assertNotIn('pkg15', tip)
        self.assertIn('... and 5 more', tip)

    def test_the_tooltip_without_names_is_just_the_explanation(self):
        _, row = self.build([], status='Done')
        self.assertNotIn('\n', row.set_tooltip_text.call_args[0][0])


class TestRefreshListOrphans(unittest.TestCase):
    class Stub:
        refresh_list = rt.FluxTray.refresh_list
        _refresh_media_accordions = rt.FluxTray._refresh_media_accordions
        _media_tab_open = rt.FluxTray._media_tab_open
        build_orphans_header = rt.FluxTray.build_orphans_header
        add_orphan_rows = rt.FluxTray.add_orphan_rows
        add_update_summary_rows = rt.FluxTray.add_update_summary_rows
        _orphan_info_row = rt.FluxTray._orphan_info_row
        _plural = staticmethod(rt.FluxTray._plural)
        _name_list = staticmethod(rt.FluxTray._name_list)

        def __init__(self, state, popup_visible=False, status=None, expanded=False):
            self.lock = threading.RLock()
            self.state = state
            self.orphan_status = status
            self.orphans_expanded = expanded
            self.update_summary = None
            self.listbox = mock.MagicMock()
            self.listbox.get_children.return_value = []
            self.popup = mock.MagicMock()
            self.popup.get_visible.return_value = popup_visible
            self.headers = []

            def header(feed_url, name, **kwargs):
                self.headers.append(feed_url)
                return mock.MagicMock()

            self.build_header_row = header
            self.build_row = mock.Mock(return_value=mock.MagicMock())
            self.build_info_row = mock.Mock(return_value=mock.MagicMock())
            self.build_twitch_row = self.build_youtube_row = mock.Mock(return_value=mock.MagicMock())
            self.media_urls = []
            self.library_watch_keys = lambda: list(self.media_urls)
            self.podcast_urls = []
            self.podcast_source_urls = lambda: list(self.podcast_urls)
            self.podcast_notice_text = ''  # what the Podcasts accordion says about podcast lines left in [movies]
            self.podcast_notice = lambda: self.podcast_notice_text
            self.media_discovery_urls = []
            self.library_discovery_urls = lambda: list(self.media_discovery_urls)
            self.build_media_row = mock.Mock(return_value=mock.MagicMock())
            self.library_track_count = mock.Mock(return_value=0)
            self.media_accordion_revealer = None  # the Media tab: collapsed unless a test opens it
            self.load_pictures_ahead = mock.Mock()

            # Mock the media accordion
            self._media_accordion = mock.MagicMock()
            self._media_accordion.refresh = mock.Mock()
            self._podcast_accordion = mock.MagicMock()
            # build_popup_window creates the accordion; we'll mock the outer pack_start
            self._outer_packed = []
            def pack_start(widget, expand, fill, padding):
                self._outer_packed.append(widget)
            self.outer = mock.MagicMock()
            self.outer.pack_start = pack_start

    def refresh(self, stub, nudge=True):
        with mock.patch.object(rt, 'Gtk', mock.MagicMock()), \
                mock.patch.object(rt, 'load_feeds', return_value=[]), \
                mock.patch.object(rt, 'load_highlight_words', return_value=('breaking',)), \
                mock.patch.object(rt, 'load_orphan_nudge', return_value=nudge), \
                mock.patch('flux_tray.ui.popup.LibraryAccordion', return_value=stub._media_accordion):
            stub.refresh_list()

    def unread(self, n=2):
        return [{'id': str(i), 'title': f'Item {i}', 'link': 'l', 'feed_url': 'f'} for i in range(n)]

    def test_a_list_made_again_fetches_the_pictures_of_the_rows_that_moved_up(self):
        stub = self.Stub({'unread': self.unread()})
        self.refresh(stub)
        stub.load_pictures_ahead.assert_called_once_with()

    def test_media_alone_fills_a_popup_that_is_opened_by_hand(self):
        """Media items go to the accordion, not the main list. The accordion is always present."""
        stub = self.Stub({})
        stub.media_urls = ['https://example.com/feed.xml', 'https://archive.org/details/x']
        self.refresh(stub)
        # Main list should NOT have __media__ section - media is in accordion
        self.assertNotIn('__media__', stub.headers)
        # build_media_row should NOT be called for the main list
        stub.build_media_row.assert_not_called()
        # Accordion refresh should be called
        stub._media_accordion.refresh.assert_called()
        stub.popup.hide.assert_not_called()

    def test_media_comes_after_the_live_channels_and_before_the_news(self):
        """Media is in the accordion, not the main list. Main list has live then news."""
        stub = self.Stub({'unread': self.unread(), 'live_channels': [{'channel': 'a'}]})
        stub.media_urls = ['https://example.com/feed.xml']
        self.refresh(stub)
        # Main list: live channels, then news (no __media__)
        self.assertEqual(stub.headers[:2], ['__live__', 'f'])
        self.assertNotIn('__media__', stub.headers)
        # Accordion refresh should be called
        stub._media_accordion.refresh.assert_called()

    def test_a_media_only_popup_that_is_already_open_collapses_like_one_with_only_live_channels(self):
        """With only media and popup already open, main list shows 'No unread items' (media is in accordion)."""
        stub = self.Stub({}, popup_visible=True)
        stub.media_urls = ['https://example.com/feed.xml']
        self.refresh(stub)
        self.assertEqual(stub.headers, [])  # "No unread items" in main list
        stub.build_media_row.assert_not_called()
        stub.popup.hide.assert_called()

    def test_the_discover_list_never_holds_an_open_popup(self):
        stub = self.Stub({}, popup_visible=True)
        stub.media_discovery_urls = ['https://example.com/title']
        self.refresh(stub)
        stub.popup.hide.assert_called()

    def test_the_track_list_never_holds_an_open_popup(self):
        stub = self.Stub({}, popup_visible=True)
        stub.library_track_count.return_value = 2
        self.refresh(stub)
        stub.popup.hide.assert_called()

    def test_podcasts_never_hold_an_open_popup(self):
        stub = self.Stub({}, popup_visible=True)
        stub.podcast_urls = ['https://example.com/pod.xml']
        self.refresh(stub)
        stub.popup.hide.assert_called()

    def test_the_notice_about_podcast_lines_left_in_media_never_holds_an_open_popup(self):
        stub = self.Stub({}, popup_visible=True)
        stub.podcast_notice_text = '1 podcast is still in [movies]'
        self.refresh(stub)
        stub.popup.hide.assert_called()

    def test_a_popup_opened_by_hand_shows_the_notice_so_that_it_is_seen(self):
        stub = self.Stub({})  # not showing yet: the hand-opened case
        stub.podcast_notice_text = '1 podcast is still in [movies]'
        self.refresh(stub)
        stub.popup.hide.assert_not_called()
        stub._podcast_accordion.refresh.assert_called()

    def test_unread_news_still_holds_the_popup_whatever_else_is_ready(self):
        stub = self.Stub({'unread': self.unread()}, popup_visible=True)
        stub.podcast_urls = ['https://example.com/pod.xml']
        stub.media_urls = ['https://example.com/feed.xml']
        stub.media_discovery_urls = ['https://example.com/title']
        stub.library_track_count.return_value = 1
        self.refresh(stub)
        stub.popup.hide.assert_not_called()

    def test_a_popup_opened_by_hand_shows_what_is_ready_to_watch(self):
        stub = self.Stub({})  # not showing yet: the hand-opened case
        stub.podcast_urls = ['https://example.com/pod.xml']
        stub.media_discovery_urls = ['https://example.com/title']
        self.refresh(stub)
        stub.popup.hide.assert_not_called()
        stub._media_accordion.refresh.assert_called()
        stub._podcast_accordion.refresh.assert_called()

    def test_both_accordions_are_refreshed_even_when_the_popup_closes(self):
        stub = self.Stub({}, popup_visible=True)
        stub.podcast_urls = ['https://example.com/pod.xml']
        self.refresh(stub)
        stub.popup.hide.assert_called()
        stub._media_accordion.refresh.assert_called()

    def open_media_tab(self, stub, is_open=True):
        stub.media_accordion_revealer = mock.MagicMock()
        stub.media_accordion_revealer.get_reveal_child.return_value = is_open

    def test_reading_the_last_news_item_leaves_the_popup_open_while_the_media_tab_is_open(self):
        stub = self.Stub({}, popup_visible=True)
        self.open_media_tab(stub)
        self.refresh(stub)
        stub.popup.hide.assert_not_called()
        stub.listbox.add.assert_called()  # the "No unread items" row is there, under the open tab

    def test_the_media_tab_also_holds_a_popup_that_has_media_ready(self):
        stub = self.Stub({}, popup_visible=True)
        stub.media_urls = ['https://example.com/feed.xml']
        self.open_media_tab(stub)
        self.refresh(stub)
        stub.popup.hide.assert_not_called()

    def test_with_the_media_tab_closed_the_last_news_item_still_closes_the_popup(self):
        stub = self.Stub({}, popup_visible=True)
        self.open_media_tab(stub, is_open=False)
        self.refresh(stub)
        stub.popup.hide.assert_called_once()

    def test_the_podcast_tab_does_not_hold_the_popup_open(self):
        stub = self.Stub({}, popup_visible=True)
        stub._podcast_accordion.revealer.get_reveal_child.return_value = True
        self.refresh(stub)
        stub.popup.hide.assert_called_once()
        stub._podcast_accordion.refresh.assert_called()

    def test_without_media_there_is_no_section(self):
        stub = self.Stub({'unread': self.unread()})
        self.refresh(stub)
        self.assertNotIn('__media__', stub.headers)

    def test_orphans_alone_are_still_offered_on_a_hand_opened_popup(self):
        stub = self.Stub({'orphans': ['libfoo']})
        self.refresh(stub)
        self.assertEqual(stub.headers, ['__orphans__'])

    def test_orphans_come_last_after_the_news(self):
        stub = self.Stub({'unread': self.unread(), 'orphans': ['libfoo']})
        self.refresh(stub)
        self.assertEqual(stub.headers, ['f', '__orphans__'])

    def test_orphans_come_after_the_available_updates(self):
        stub = self.Stub({'available_updates': [{'pkgname': 'p', 'id': '1', 'title': 't', 'link': ''}], 'orphans': ['libfoo']})
        self.refresh(stub)
        self.assertEqual(stub.headers, ['__updates__', '__orphans__'])

    def test_no_orphans_no_row(self):
        stub = self.Stub({'unread': self.unread()})
        self.refresh(stub)
        self.assertEqual(stub.headers, ['f'])

    def test_switched_off_hides_the_row_even_with_orphans(self):
        stub = self.Stub({'unread': self.unread(), 'orphans': ['libfoo']})
        self.refresh(stub, nudge=False)
        self.assertEqual(stub.headers, ['f'])

    def test_a_removal_result_keeps_the_row_even_when_nothing_is_left(self):
        stub = self.Stub({'orphans': []}, status='Done')
        self.refresh(stub)
        self.assertEqual(stub.headers, ['__orphans__'])

    def test_reading_the_last_item_still_closes_the_popup_despite_orphans(self):
        stub = self.Stub({'orphans': ['libfoo']}, popup_visible=True)
        self.refresh(stub)
        stub.popup.hide.assert_called_once()  # the same auto-close as before: orphans never hold it open

    def test_a_refresh_nobody_asked_for_leaves_the_popup_open_and_still_lists_the_orphans(self):
        stub = self.Stub({'orphans': ['libfoo']}, popup_visible=True)
        with mock.patch.object(rt, 'Gtk', mock.MagicMock()), mock.patch.object(rt, 'load_feeds', return_value=[]), \
                mock.patch.object(rt, 'load_highlight_words', return_value=()), mock.patch.object(rt, 'load_orphan_nudge', return_value=True):
            stub.refresh_list(keep_open=True)
        stub.popup.hide.assert_not_called()
        self.assertEqual(stub.headers, ['__orphans__'])

    def test_the_popup_stays_while_a_removal_shows_its_status(self):
        for status in ('Removing…', 'Done', 'Failed'):
            stub = self.Stub({'orphans': []}, popup_visible=True, status=status)
            self.refresh(stub)
            stub.popup.hide.assert_not_called()


class TestOrphansStayOutOfTheAlerts(unittest.TestCase):
    class Stub:
        total_badge_count = rt.FluxTray.total_badge_count
        has_anything_to_show = rt.FluxTray.has_anything_to_show
        has_pkg_update = rt.FluxTray.has_pkg_update

        def __init__(self, state):
            self.lock = threading.RLock()
            self.state = state

    def test_orphans_do_not_count_in_the_tray_badge(self):
        stub = self.Stub({'unread': [1, 2], 'available_updates': [3], 'orphans': ['a', 'b', 'c', 'd']})
        self.assertEqual(stub.total_badge_count(), 3)
        self.assertEqual(self.Stub({'orphans': ['a']}).total_badge_count(), 0)

    def test_orphans_alone_are_not_something_to_show_so_they_never_auto_open_the_popup(self):
        self.assertFalse(self.Stub({'orphans': ['a']}).has_anything_to_show())

    def test_orphans_do_not_turn_the_icon_into_the_package_update_colour(self):
        self.assertFalse(self.Stub({'orphans': ['a']}).has_pkg_update())


class TestOrphanRowActivation(unittest.TestCase):
    class Stub:
        on_row_activated = rt.FluxTray.on_row_activated

        def __init__(self, online=True, active=0, status=None, expanded=False):
            self.online = online
            self.active_installs = active
            self.orphan_status = status
            self.orphans_expanded = expanded
            self.refresh_list = mock.Mock()
            self.remove_orphans = mock.Mock()
            self.install_all_updates = mock.Mock()

    def header(self):
        return mock.Mock(orphans_header=True, summary_header=False, spec_set=None)

    def action(self, name):
        return mock.Mock(orphans_action=name, spec_set=None, orphans_header=False, summary_header=False, install_all_header=False)

    def test_clicking_the_header_expands_and_collapses_the_choices(self):
        stub = self.Stub()
        stub.on_row_activated(None, self.header())
        self.assertTrue(stub.orphans_expanded)
        stub.refresh_list.assert_called_once_with(keep_open=True)
        stub.on_row_activated(None, self.header())
        self.assertFalse(stub.orphans_expanded)
        stub.remove_orphans.assert_not_called()  # opening the choices removes nothing

    def test_it_works_offline_because_removal_needs_no_network(self):
        stub = self.Stub(online=False)
        stub.on_row_activated(None, self.header())
        self.assertTrue(stub.orphans_expanded)

    def test_the_header_does_nothing_while_an_install_or_removal_runs_or_shows_its_result(self):
        for kwargs in ({'active': 1}, {'status': 'Removing…'}, {'status': 'Done'}):
            stub = self.Stub(**kwargs)
            stub.on_row_activated(None, self.header())
            self.assertFalse(stub.orphans_expanded, kwargs)
            stub.refresh_list.assert_not_called()

    def test_the_header_does_not_trigger_install_all(self):
        stub = self.Stub()
        stub.on_row_activated(None, self.header())
        stub.install_all_updates.assert_not_called()

    def test_remove_collapses_and_removes_without_touching_the_cache(self):
        stub = self.Stub(expanded=True)
        stub.on_row_activated(None, self.action('remove'))
        self.assertFalse(stub.orphans_expanded)
        stub.remove_orphans.assert_called_once_with(clean_cache=False)

    def test_remove_and_clean_cache_asks_for_the_cache_too(self):
        stub = self.Stub(expanded=True)
        stub.on_row_activated(None, self.action('remove_cache'))
        stub.remove_orphans.assert_called_once_with(clean_cache=True)

    def test_cancel_collapses_and_removes_nothing(self):
        stub = self.Stub(expanded=True)
        stub.on_row_activated(None, self.action('cancel'))
        self.assertFalse(stub.orphans_expanded)
        stub.remove_orphans.assert_not_called()
        stub.refresh_list.assert_called_once_with(keep_open=True)

    def test_the_choices_work_offline_too(self):
        stub = self.Stub(online=False, expanded=True)
        stub.on_row_activated(None, self.action('remove'))
        stub.remove_orphans.assert_called_once()


class TestExpandedOrphanRows(unittest.TestCase):
    """The choices under the header are plain list rows, so a short popup cannot clip them."""

    Stub = TestRefreshListOrphans.Stub

    def rows(self, orphans, **kwargs):
        stub = self.Stub({'orphans': orphans}, **kwargs)
        made = []

        def make_row():
            row = mock.MagicMock()
            made.append(row)
            return row

        with mock.patch.object(rt.Gtk, 'ListBoxRow', side_effect=make_row), mock.patch.object(rt.Gtk, 'Label') as label, \
                mock.patch.object(rt.GLib, 'markup_escape_text', side_effect=lambda x: x):
            stub.add_orphan_rows(orphans)
        added = [call.args[0] for call in stub.listbox.add.call_args_list]
        return stub, made, added, label

    def actions(self, made):
        return [row.orphans_action for row in made if hasattr(row, 'orphans_action') and isinstance(row.orphans_action, str)]

    def test_collapsed_shows_only_the_header(self):
        stub, made, added, _ = self.rows(['a', 'b'], expanded=False)
        self.assertEqual(len(added), 1)
        self.assertEqual(stub.headers, ['__orphans__'])
        self.assertEqual(self.actions(made), [])

    def test_expanded_offers_remove_then_remove_and_clean_then_cancel_above_the_names(self):
        _, made, _, _ = self.rows(['libfoo', 'libbar'], expanded=True)
        self.assertEqual(self.actions(made), ['remove', 'remove_cache', 'cancel'])

    def test_every_name_is_listed_and_the_actions_are_activatable_but_the_names_are_not(self):
        _, made, _, label = self.rows(['libfoo', 'libbar'], expanded=True)
        markups = [c.args[0] for l in [label.return_value] for c in l.set_markup.call_args_list]
        self.assertTrue(any('libfoo' in m for m in markups))
        self.assertTrue(any('libbar' in m for m in markups))
        action_rows = [r for r in made if isinstance(getattr(r, 'orphans_action', None), str)]
        self.assertTrue(all(r.set_activatable.call_args[0][0] for r in action_rows))
        info_rows = [r for r in made if r not in action_rows]
        self.assertTrue(all(not r.set_activatable.call_args[0][0] for r in info_rows))

    def test_the_remove_row_says_how_many_packages(self):
        _, _, _, label = self.rows(['a', 'b', 'c'], expanded=True)
        markups = [c.args[0] for c in label.return_value.set_markup.call_args_list]
        self.assertIn('<b>Remove 3 packages</b>', markups)
        _, _, _, label = self.rows(['a'], expanded=True)
        markups = [c.args[0] for c in label.return_value.set_markup.call_args_list]
        self.assertIn('<b>Remove 1 package</b>', markups)

    def test_a_long_list_is_cut_with_a_summary(self):
        names = [f'pkg{i}' for i in range(rt.ORPHAN_LIST_MAX_NAMES + 4)]
        _, _, _, label = self.rows(names, expanded=True)
        markups = [c.args[0] for c in label.return_value.set_markup.call_args_list]
        self.assertIn('... and 4 more', markups)
        self.assertFalse(any(f'pkg{rt.ORPHAN_LIST_MAX_NAMES}' in m for m in markups))

    def test_the_hint_on_keeping_a_package_is_shown(self):
        _, _, _, label = self.rows(['a'], expanded=True)
        markups = [c.args[0] for c in label.return_value.set_markup.call_args_list]
        self.assertTrue(any('xbps-pkgdb -m manual' in m for m in markups))

    def test_no_choices_while_a_removal_runs_or_shows_its_result(self):
        for status in ('Removing…', 'Done', 'Failed'):
            _, made, added, _ = self.rows(['a'], expanded=True, status=status)
            self.assertEqual(len(added), 1, status)
            self.assertEqual(self.actions(made), [], status)

    def test_nothing_to_choose_when_no_orphans_are_left(self):
        _, made, added, _ = self.rows([], expanded=True, status=None)
        self.assertEqual(self.actions(made), [])


class TestUpdateSummaryRows(unittest.TestCase):
    Stub = TestRefreshListOrphans.Stub

    def summary(self, ok=True, lines=('System update: OK',), details=()):
        return {'ok': ok, 'when': '10:46', 'lines': list(lines), 'details': list(details)}

    def rows(self, summary):
        stub = self.Stub({})
        stub.update_summary = summary
        markups = []
        with mock.patch.object(rt.Gtk, 'ListBoxRow', side_effect=lambda: mock.MagicMock()), \
                mock.patch.object(rt.Gtk, 'Label') as label, \
                mock.patch.object(rt.GLib, 'markup_escape_text', side_effect=lambda x: x):
            stub.header_calls = []
            stub.build_header_row = mock.Mock(return_value=mock.MagicMock())
            stub.add_update_summary_rows(is_first=True)
            markups = [c.args[0] for c in label.return_value.set_markup.call_args_list]
        return stub, markups

    def test_the_header_names_the_time_and_the_verdict_and_is_a_dismiss_target(self):
        stub, _ = self.rows(self.summary())
        args, kwargs = stub.build_header_row.call_args
        self.assertEqual(args[:2], ('__summary__', 'Topgrade · 10:46 · OK'))
        self.assertTrue(kwargs['summary'])
        self.assertFalse(kwargs['clickable'])  # a click dismisses it; it is not a feed title
        self.assertTrue(kwargs['is_first'])
        stub.build_header_row.return_value.set_tooltip_text.assert_called_once_with('Click to dismiss')

    def test_a_failed_run_says_failed(self):
        stub, _ = self.rows(self.summary(ok=False, lines=['A: FAILED']))
        self.assertEqual(stub.build_header_row.call_args[0][1], 'Topgrade · 10:46 · FAILED')

    def title(self, **extra):
        summary = self.summary()
        summary.update(extra)
        stub, _ = self.rows(summary)
        return stub.build_header_row.call_args[0][1]

    def test_the_header_counts_the_packages_that_were_updated(self):
        self.assertEqual(self.title(updated=['a', 'b', 'c']), 'Topgrade · 10:46 · OK · 3 packages updated')
        self.assertEqual(self.title(updated=['a']), 'Topgrade · 10:46 · OK · 1 package updated')
        self.assertEqual(self.title(updated=[]), 'Topgrade · 10:46 · OK · no packages updated')

    def test_a_failed_run_still_says_how_many_were_updated(self):
        stub, _ = self.rows(self.summary(ok=False, lines=['A: FAILED']) | {'updated': ['a', 'b']})
        self.assertEqual(stub.build_header_row.call_args[0][1], 'Topgrade · 10:46 · FAILED · 2 packages updated')

    def test_a_summary_without_the_package_lists_has_no_count(self):
        self.assertEqual(self.title(), 'Topgrade · 10:46 · OK')

    def test_the_updated_package_names_follow_on_one_wrapping_line(self):
        _, markups = self.rows(self.summary() | {'updated': ['libfoo', 'bar-devel', 'baz']})
        self.assertIn('Updated: libfoo, bar-devel, baz', markups)

    def test_each_change_is_its_own_row_with_the_old_and_new_version(self):
        _, markups = self.rows(self.summary() | {'updated': ['pkg1', 'pkg2'],
                                                 'changes': [('pkg1', '3.2', '3.3'), ('pkg2', '2.0', '2.1')]})
        self.assertIn('pkg1 3.2 -> 3.3', markups)
        self.assertIn('pkg2 2.0 -> 2.1', markups)
        self.assertFalse([m for m in markups if m.startswith('Updated')])  # replaces the comma list

    def test_a_change_without_an_old_version_still_shows_the_new_one(self):
        _, markups = self.rows(self.summary() | {'changes': [('pkg1', None, '3.3')]})
        self.assertIn('pkg1 -> 3.3', markups)

    def test_a_tool_change_is_listed_even_with_no_packages_updated(self):
        _, markups = self.rows(self.summary() | {'updated': [], 'changes': [('Claude Code', '2.1.304', '2.1.305')]})
        self.assertIn('Claude Code 2.1.304 -> 2.1.305', markups)

    def test_a_very_long_list_of_changes_is_cut_with_a_count_of_the_rest(self):
        changes = [(f'pkg{i}', '1', '2') for i in range(rt.SUMMARY_MAX_NAMES + 5)]
        _, markups = self.rows(self.summary() | {'changes': changes})
        self.assertIn(f'pkg{rt.SUMMARY_MAX_NAMES - 1} 1 -> 2', markups)
        self.assertNotIn(f'pkg{rt.SUMMARY_MAX_NAMES} 1 -> 2', markups)
        self.assertIn('… and 5 more', markups)

    def test_the_change_rows_wrap_and_are_escaped(self):
        stub = self.Stub({})
        stub.update_summary = self.summary() | {'changes': [('a<b', '1', '2')]}
        with mock.patch.object(rt.Gtk, 'ListBoxRow'), mock.patch.object(rt.Gtk, 'Label') as label, \
                mock.patch.object(rt.GLib, 'markup_escape_text', side_effect=lambda x: x.replace('<', '&lt;')):
            stub.build_header_row = mock.Mock(return_value=mock.MagicMock())
            stub.add_update_summary_rows()
        label.return_value.set_line_wrap.assert_called_with(True)
        self.assertIn('a&lt;b 1 -> 2', [c.args[0] for c in label.return_value.set_markup.call_args_list])

    def test_packages_that_did_not_update_are_called_out_in_red(self):
        _, markups = self.rows(self.summary() | {'updated': ['a'], 'not_updated': ['held']})
        line = [m for m in markups if 'Not updated' in m][0]
        self.assertIn('Not updated: held', line)
        self.assertIn('foreground="#b3261e"', line)

    def test_no_name_rows_when_both_lists_are_empty(self):
        _, markups = self.rows(self.summary() | {'updated': [], 'not_updated': []})
        self.assertFalse([m for m in markups if m.startswith('Updated') or 'Not updated' in m])

    def test_a_very_long_list_is_cut_with_a_count_of_the_rest(self):
        names = [f'pkg{i}' for i in range(rt.SUMMARY_MAX_NAMES + 5)]
        _, markups = self.rows(self.summary() | {'updated': names})
        line = [m for m in markups if m.startswith('Updated')][0]
        self.assertTrue(line.endswith('… and 5 more'))
        self.assertIn(f'pkg{rt.SUMMARY_MAX_NAMES - 1}', line)
        self.assertNotIn(f'pkg{rt.SUMMARY_MAX_NAMES},', line)

    def test_the_name_lines_wrap_instead_of_widening_the_popup(self):
        stub = self.Stub({})
        stub.update_summary = self.summary() | {'updated': ['a']}
        with mock.patch.object(rt.Gtk, 'ListBoxRow'), mock.patch.object(rt.Gtk, 'Label') as label, \
                mock.patch.object(rt.GLib, 'markup_escape_text', side_effect=lambda x: x):
            stub.build_header_row = mock.Mock(return_value=mock.MagicMock())
            stub.add_update_summary_rows()
        label.return_value.set_line_wrap.assert_called_with(True)

    def test_every_summary_line_is_a_row_and_failed_ones_stand_out(self):
        _, markups = self.rows(self.summary(ok=False, lines=['System update: OK', 'Flatpak: FAILED']))
        self.assertIn('System update: OK', markups)
        failed = [m for m in markups if 'Flatpak' in m][0]
        self.assertIn('foreground="#b3261e"', failed)
        self.assertNotIn('foreground', [m for m in markups if 'System update' in m][0])

    def test_a_failed_steps_output_follows_in_small_type(self):
        _, markups = self.rows(self.summary(ok=False, lines=['Broken: FAILED'], details=['Broken: sudo: a password is required']))
        self.assertIn('<small>Broken: sudo: a password is required</small>', markups)

    def test_markup_in_the_output_is_escaped(self):
        stub = self.Stub({})
        stub.update_summary = self.summary(lines=['<b>x</b>: OK'])
        with mock.patch.object(rt.Gtk, 'ListBoxRow'), mock.patch.object(rt.Gtk, 'Label'), \
                mock.patch.object(rt.GLib, 'markup_escape_text', side_effect=lambda x: x.replace('<', '&lt;')) as esc:
            stub.build_header_row = mock.Mock(return_value=mock.MagicMock())
            stub.add_update_summary_rows()
        esc.assert_any_call('<b>x</b>: OK')


class TestSummaryInTheList(unittest.TestCase):
    Stub = TestRefreshListOrphans.Stub

    def refresh(self, stub):
        with mock.patch.object(rt, 'Gtk', mock.MagicMock()), mock.patch.object(rt, 'load_feeds', return_value=[]), \
                mock.patch.object(rt, 'load_highlight_words', return_value=()), mock.patch.object(rt, 'load_orphan_nudge', return_value=True):
            stub.refresh_list()

    def summary(self):
        return {'ok': True, 'when': '10:46', 'lines': ['System update: OK'], 'details': []}

    def test_it_sits_after_the_updates_and_before_the_orphans(self):
        stub = self.Stub({'available_updates': [{'pkgname': 'p', 'id': '1', 'title': 't', 'link': ''}], 'orphans': ['libfoo']})
        stub.update_summary = self.summary()
        stub.add_update_summary_rows = lambda is_first=False: stub.headers.append('__summary__')
        self.refresh(stub)
        self.assertEqual(stub.headers, ['__updates__', '__summary__', '__orphans__'])

    def test_it_is_shown_even_when_nothing_else_is(self):
        stub = self.Stub({})
        stub.update_summary = self.summary()
        stub.add_update_summary_rows = lambda is_first=False: stub.headers.append('__summary__')
        self.refresh(stub)
        self.assertEqual(stub.headers, ['__summary__'])

    def test_it_keeps_a_visible_popup_open_so_the_result_is_seen(self):
        stub = self.Stub({}, popup_visible=True)
        stub.update_summary = self.summary()
        stub.add_update_summary_rows = lambda is_first=False: None
        self.refresh(stub)
        stub.popup.hide.assert_not_called()

    def test_without_a_summary_an_empty_popup_still_closes(self):
        stub = self.Stub({}, popup_visible=True)
        self.refresh(stub)
        stub.popup.hide.assert_called_once()


class TestSummaryRowActivation(unittest.TestCase):
    class Stub:
        on_row_activated = rt.FluxTray.on_row_activated

        def __init__(self, online=True):
            self.online = online
            self._clear_update_summary = mock.Mock()
            self.refresh_list = mock.Mock()

    def test_clicking_the_summary_header_dismisses_it_even_offline(self):
        for online in (True, False):
            stub = self.Stub(online=online)
            stub.on_row_activated(None, mock.Mock(summary_header=True))
            stub._clear_update_summary.assert_called_once_with()


class TestAvailableIcon(unittest.TestCase):
    def theme(self, have):
        theme = mock.Mock()
        theme.has_icon.side_effect = lambda name: name in have
        return theme

    def test_the_first_icon_the_theme_has_wins(self):
        with mock.patch.object(rt.Gtk.IconTheme, 'get_default', return_value=self.theme({'b', 'c'})):
            self.assertEqual(REAL_AVAILABLE_ICON(('a', 'b', 'c')), 'b')

    def test_without_any_of_them_the_last_is_used(self):
        with mock.patch.object(rt.Gtk.IconTheme, 'get_default', return_value=self.theme(set())):
            self.assertEqual(REAL_AVAILABLE_ICON(('a', 'b', 'c')), 'c')

    def test_with_no_screen_to_ask_the_first_is_used(self):
        with mock.patch.object(rt.Gtk.IconTheme, 'get_default', return_value=None):
            self.assertEqual(REAL_AVAILABLE_ICON(('a', 'b', 'c')), 'a')

    def test_the_save_and_remove_candidates_are_bookmark_and_minus_icons(self):
        self.assertEqual(rt.SAVE_ICONS[0], 'bookmark-new-symbolic')
        self.assertEqual(rt.REMOVE_ICONS[0], 'list-remove-symbolic')


class TestRowFrontButton(unittest.TestCase):
    class Stub:
        build_row = rt.FluxTray.build_row
        _apply_breaking_state = rt.FluxTray._apply_breaking_state

        def __init__(self):
            self._breaking_rows = []
            self._breaking_on = False
            self.timer_missed_boot = None
            self.timer_status_box = None
            self.timer_label = None
            self._highlight_words = ('breaking',)
            self.on_save_clicked = mock.Mock(name='on_save_clicked')
            self.on_read_later_remove_clicked = mock.Mock(name='on_remove')

    ENTRY = {'id': '7', 'title': 'Breaking: a story', 'link': 'https://x.example/7'}

    def build(self, saved):
        stub = self.Stub()
        buttons = []

        def make_button(*a, **k):
            button = mock.MagicMock()
            buttons.append(button)
            return button

        with mock.patch.object(rt.Gtk, 'ListBoxRow', side_effect=lambda: mock.MagicMock(spec_set=None)), \
                mock.patch.object(rt.Gtk, 'Box'), mock.patch.object(rt.Gtk, 'Button', side_effect=make_button), \
                mock.patch.object(rt.Gtk, 'Image') as image, mock.patch.object(rt.Gtk, 'Label'), \
                mock.patch.object(rt.GLib, 'markup_escape_text', side_effect=lambda x: x), \
                mock.patch.object(rt, '_available_icon', return_value='the-icon') as avail:
            row = stub.build_row(self.ENTRY, saved=saved)
        return stub, row, buttons, image, avail

    def test_an_unread_rows_icon_saves_it_for_later(self):
        stub, row, buttons, image, avail = self.build(saved=False)
        avail.assert_called_once_with(rt.SAVE_ICONS)
        image.new_from_icon_name.assert_called_once()
        self.assertEqual(image.new_from_icon_name.call_args[0][0], 'the-icon')
        buttons[0].set_tooltip_text.assert_called_once_with('Save for later')
        buttons[0].connect.assert_called_once_with('clicked', stub.on_save_clicked, '7')

    def test_an_unread_row_is_an_unread_row_with_an_entry_id(self):
        _, row, _, _, _ = self.build(saved=False)
        self.assertEqual((row.entry_id, row.link), ('7', 'https://x.example/7'))
        self.assertFalse(hasattr(row, 'readlater_id') and isinstance(row.readlater_id, str))

    def test_a_saved_rows_icon_removes_it_from_the_list(self):
        stub, row, buttons, _, avail = self.build(saved=True)
        avail.assert_called_once_with(rt.REMOVE_ICONS)
        buttons[0].set_tooltip_text.assert_called_once_with('Remove from Read later')
        buttons[0].connect.assert_called_once_with('clicked', stub.on_read_later_remove_clicked, '7')

    def test_a_saved_row_is_marked_for_the_read_later_handlers_not_the_unread_ones(self):
        _, row, _, _, _ = self.build(saved=True)
        self.assertEqual((row.readlater_id, row.link), ('7', 'https://x.example/7'))
        self.assertNotIsInstance(getattr(row, 'entry_id', None), str)

    def test_saved_rows_do_not_pulse_even_with_a_highlighted_title(self):
        stub, _, _, _, _ = self.build(saved=True)
        self.assertEqual(stub._breaking_rows, [])
        stub, _, _, _, _ = self.build(saved=False)
        self.assertEqual(len(stub._breaking_rows), 1)


class TestReadLaterSection(unittest.TestCase):
    Stub = TestRefreshListOrphans.Stub

    def entries(self, n):
        return [{'id': str(i), 'title': f't{i}', 'link': f'l{i}', 'feed_url': 'f'} for i in range(n)]

    def stub(self, state, **kwargs):
        stub = self.Stub(state, **kwargs)
        stub.add_read_later_rows = lambda items, is_first=False: stub.headers.append('__readlater__')
        stub.add_update_summary_rows = lambda is_first=False: stub.headers.append('__summary__')
        return stub

    def refresh(self, stub):
        with mock.patch.object(rt, 'Gtk', mock.MagicMock()), mock.patch.object(rt, 'load_feeds', return_value=[]), \
                mock.patch.object(rt, 'load_highlight_words', return_value=()), mock.patch.object(rt, 'load_orphan_nudge', return_value=True):
            stub.refresh_list()

    def unread(self):
        return [{'id': '1', 'title': 'Item', 'link': 'l', 'feed_url': 'f'}]

    def test_it_follows_the_news_and_precedes_the_updates(self):
        stub = self.stub({'unread': self.unread(), 'read_later': self.entries(2),
                          'available_updates': [{'pkgname': 'p', 'id': '1', 'title': 't', 'link': ''}], 'orphans': ['o']})
        self.refresh(stub)
        self.assertEqual(stub.headers, ['f', '__readlater__', '__updates__', '__orphans__'])

    def test_it_is_listed_even_when_nothing_is_unread(self):
        stub = self.stub({'read_later': self.entries(1)})
        self.refresh(stub)
        self.assertEqual(stub.headers, ['__readlater__'])

    def test_an_empty_list_has_no_section(self):
        stub = self.stub({'unread': self.unread(), 'read_later': []})
        self.refresh(stub)
        self.assertEqual(stub.headers, ['f'])

    def test_saved_items_never_keep_an_empty_popup_open(self):
        stub = self.stub({'read_later': self.entries(3)}, popup_visible=True)
        self.refresh(stub)
        stub.popup.hide.assert_called_once()  # the same auto-close as before: only unread items hold it open

    def test_the_section_has_its_own_header_with_the_count_and_a_row_per_item(self):
        stub = self.Stub({})
        added = []
        stub.listbox.add.side_effect = added.append
        rows = []
        stub.build_row = mock.Mock(side_effect=lambda e, saved=False: rows.append((e['id'], saved)) or mock.MagicMock())
        real = rt.FluxTray.add_read_later_rows
        with mock.patch.object(rt.Gtk, 'ListBoxRow'), mock.patch.object(rt.Gtk, 'Label'):
            real(stub, self.entries(3), is_first=True)
        self.assertEqual(stub.headers, ['__readlater__'])
        self.assertEqual(rows, [('0', True), ('1', True), ('2', True)])
        self.assertEqual(len(added), 4)  # header + three rows

    def test_a_very_long_list_is_cut_with_a_count_of_the_rest(self):
        stub = self.Stub({})
        built = []
        stub.build_row = mock.Mock(side_effect=lambda e, saved=False: built.append(e) or mock.MagicMock())
        real = rt.FluxTray.add_read_later_rows
        with mock.patch.object(rt.Gtk, 'ListBoxRow'), mock.patch.object(rt.Gtk, 'Label') as label:
            real(stub, self.entries(rt.MAX_LIST_ITEMS + 3))
        self.assertEqual(len(built), rt.MAX_LIST_ITEMS)
        label.assert_any_call(label='... and 3 more')

    def test_the_header_names_the_count(self):
        stub = self.Stub({})
        titles = []
        stub.build_header_row = lambda feed_url, title, **kw: titles.append((feed_url, title, kw)) or mock.MagicMock()
        stub.build_row = mock.Mock(return_value=mock.MagicMock())
        with mock.patch.object(rt.Gtk, 'ListBoxRow'), mock.patch.object(rt.Gtk, 'Label'):
            rt.FluxTray.add_read_later_rows(stub, self.entries(4))
        self.assertEqual(titles[0][:2], ('__readlater__', 'Read later (4)'))
        self.assertFalse(titles[0][2]['clickable'])


class TestSavedRowActivation(unittest.TestCase):
    class Stub:
        on_row_activated = rt.FluxTray.on_row_activated

        def __init__(self, online=True):
            self.online = online
            self.active_installs = 0
            self.orphan_status = None
            self.orphans_expanded = False
            self.open_read_later = mock.Mock()
            self.refresh_list = mock.Mock()

    def saved(self):
        return mock.Mock(spec=['readlater_id', 'link'], readlater_id='7', link='https://x.example/7')

    def test_clicking_a_saved_item_opens_it_and_takes_it_off_the_list(self):
        stub = self.Stub()
        stub.on_row_activated(None, self.saved())
        stub.open_read_later.assert_called_once_with('7', 'https://x.example/7')

    def test_offline_it_does_nothing_like_the_news_items(self):
        stub = self.Stub(online=False)
        stub.on_row_activated(None, self.saved())
        stub.open_read_later.assert_not_called()


class TestReadLaterHeaderClick(unittest.TestCase):
    class Stub:
        on_row_activated = rt.FluxTray.on_row_activated
        build_header_row = rt.FluxTray.build_header_row

        def __init__(self, online=True):
            self.online = online
            self.active_installs = 0
            self.orphan_status = None
            self.orphans_expanded = False
            self.open_all_read_later = mock.Mock()
            self.mark_feed_read = mock.Mock()
            self.install_all_updates = mock.Mock()

    class Row:  # a row that keeps the attributes the code sets on it, as a GTK row does
        def __init__(self):
            self.activatable = self.tooltip = None

        def set_activatable(self, value):
            self.activatable = value

        def set_tooltip_text(self, text):
            self.tooltip = text

        def __getattr__(self, name):
            if name.startswith('set_') or name == 'add':
                return lambda *args: None
            raise AttributeError(name)

    def header(self, stub):
        gtk = mock.MagicMock()
        gtk.ListBoxRow.side_effect = self.Row
        with mock.patch.object(rt, 'Gtk', gtk):
            return stub.build_header_row('__readlater__', 'Read later (2)', clickable=False, readlater=True)

    def test_a_click_on_the_header_opens_all_saved_items_and_marks_no_feed_read(self):
        stub = self.Stub()
        stub.on_row_activated(None, self.header(stub))
        stub.open_all_read_later.assert_called_once_with()
        stub.mark_feed_read.assert_not_called()

    def test_offline_it_does_nothing_like_the_other_news_headers(self):
        stub = self.Stub(online=False)
        stub.on_row_activated(None, self.header(stub))
        stub.open_all_read_later.assert_not_called()

    def test_the_header_can_be_clicked_and_says_what_a_click_does(self):
        row = self.header(self.Stub())
        self.assertTrue(row.activatable)
        self.assertEqual(row.tooltip, 'Open all saved items as tabs')

    def test_the_section_builds_its_header_that_way(self):
        stub = TestReadLaterSection.Stub({})
        calls = []
        stub.build_header_row = lambda feed_url, title, **kw: calls.append(kw) or mock.MagicMock()
        stub.build_row = mock.Mock(return_value=mock.MagicMock())
        with mock.patch.object(rt.Gtk, 'ListBoxRow'), mock.patch.object(rt.Gtk, 'Label'):
            rt.FluxTray.add_read_later_rows(stub, [{'id': '1', 'title': 't', 'link': 'l', 'feed_url': 'f'}])
        self.assertTrue(calls[0]['readlater'])


class TestFeedSectionOrder(unittest.TestCase):
    Stub = TestRefreshListOrphans.Stub
    FEEDS = [('a', 'Feed A', None), ('b', 'Feed B', None), ('c', 'Feed C', None)]

    def unread(self, *feeds):
        return [{'id': str(i), 'title': f't{i}', 'link': 'l', 'feed_url': f} for i, f in enumerate(feeds)]

    def headers(self, unread, feeds=None):
        stub = self.Stub({'unread': unread})
        with mock.patch.object(rt, 'Gtk', mock.MagicMock()), mock.patch.object(rt, 'load_feeds', return_value=feeds or self.FEEDS), \
                mock.patch.object(rt, 'load_highlight_words', return_value=()), mock.patch.object(rt, 'load_orphan_nudge', return_value=True):
            stub.refresh_list()
        return stub.headers

    def test_feeds_are_listed_in_config_order_whatever_the_newest_item_is(self):
        self.assertEqual(self.headers(self.unread('c', 'b', 'a')), ['a', 'b', 'c'])

    def test_marking_the_newest_item_read_leaves_the_feed_order_alone(self):
        unread = self.unread('a', 'b', 'a', 'b', 'c')
        before = self.headers(unread)
        after = self.headers(unread[1:])  # a's newest item was read; the next in line is from b
        self.assertEqual(before, ['a', 'b', 'c'])
        self.assertEqual(after, before)

    def test_a_feed_that_runs_out_of_unread_items_just_disappears(self):
        unread = self.unread('a', 'b', 'c')
        self.assertEqual(self.headers(unread[1:]), ['b', 'c'])

    def test_the_order_is_the_same_when_only_part_of_a_long_list_is_shown(self):
        unread = self.unread(*(['c'] * rt.MAX_LIST_ITEMS + ['a']))
        self.assertEqual(self.headers(unread), ['c'])  # the cut falls inside c's items: a is not shown at all


class TestMissedCountdownPulse(unittest.TestCase):
    Stub = TestBreakingPulse.Stub

    def stub(self, missed, visible=True):
        stub = self.Stub(visible=visible)
        stub.timer_missed_boot = missed
        stub.timer_status_box = mock.MagicMock()
        stub.timer_label = mock.MagicMock()
        return stub

    def test_a_missed_countdown_pulses_even_with_no_highlighted_news(self):
        stub = self.stub(missed=5000.0)
        stub._breaking_pulse_tick()
        self.assertTrue(stub._breaking_on)
        for widget in (stub.timer_status_box, stub.timer_label):
            widget.get_style_context.return_value.add_class.assert_called_with('missed-on')
        stub._breaking_pulse_tick()
        for widget in (stub.timer_status_box, stub.timer_label):
            widget.get_style_context.return_value.remove_class.assert_called_with('missed-on')

    def test_no_pulse_while_the_popup_is_hidden(self):
        stub = self.stub(missed=5000.0, visible=False)
        stub._breaking_pulse_tick()
        self.assertFalse(stub._breaking_on)

    def test_nothing_pulses_without_a_miss(self):
        stub = self.stub(missed=None)
        stub._breaking_pulse_tick()
        self.assertFalse(stub._breaking_on)  # no highlighted rows and no miss: nothing to pulse
        stub.timer_status_box.get_style_context.assert_not_called()

    def test_the_timer_widgets_do_not_pulse_for_highlighted_news_alone(self):
        stub = self.stub(missed=None)
        stub._breaking_rows = [mock.MagicMock()]
        stub._breaking_pulse_tick()
        stub.timer_status_box.get_style_context.assert_not_called()
        stub.timer_label.get_style_context.assert_not_called()



class TestPopupWidth(unittest.TestCase):
    """The popup is as wide as the widest weather view needs, so a long forecast
    never pushes it past the screen's right edge."""

    class Stub:
        _fit_popup_width = rt.FluxTray._fit_popup_width
        _refit_open_popup = rt.FluxTray._refit_open_popup
        position_popup = rt.FluxTray.position_popup

        def __init__(self, widths, view='today', visible=True):
            self.widths = widths  # the weather bar's width per view
            self.weather_view = view
            self.popup_width = rt.WINDOW_WIDTH
            self.built = []
            self.popup = mock.MagicMock()
            self.popup.get_visible.return_value = visible
            self.popup.get_size.return_value = (rt.WINDOW_WIDTH, 640)
            self.weather_box = mock.Mock()
            self.weather_box.get_preferred_width.side_effect = lambda: (self.widths[self.weather_view], self.widths[self.weather_view])
            self.status_icon = mock.Mock()
            self.status_icon.get_geometry.return_value = (False, None, None, None)

        def rebuild_weather_bar(self):
            self.built.append(self.weather_view)

    def test_a_wide_forecast_widens_the_popup_for_both_views(self):
        stub = self.Stub({'today': 417, 'forecast': 531})
        self.assertTrue(stub._fit_popup_width())
        self.assertEqual(stub.popup_width, 531)
        stub.popup.set_default_size.assert_called_once_with(531, -1)

    def test_it_does_not_depend_on_which_view_is_showing(self):
        for view in ('today', 'forecast'):
            stub = self.Stub({'today': 417, 'forecast': 531}, view=view)
            stub._fit_popup_width()
            self.assertEqual(stub.popup_width, 531, view)
            self.assertEqual(stub.weather_view, view)
            self.assertEqual(stub.built[-1], view)  # the bar is left showing what it showed

    def test_narrow_content_keeps_the_default_width(self):
        stub = self.Stub({'today': 417, 'forecast': 432})
        self.assertFalse(stub._fit_popup_width())
        self.assertEqual(stub.popup_width, rt.WINDOW_WIDTH)
        stub.popup.set_default_size.assert_called_once_with(rt.WINDOW_WIDTH, -1)

    def test_it_says_whether_the_width_changed(self):
        stub = self.Stub({'today': 417, 'forecast': 531})
        self.assertTrue(stub._fit_popup_width())
        self.assertFalse(stub._fit_popup_width())
        stub.widths['forecast'] = 612
        self.assertTrue(stub._fit_popup_width())

    def test_an_open_popup_is_resized_and_put_back_against_the_right_edge(self):
        stub = self.Stub({'today': 417, 'forecast': 531})
        stub.position_popup = mock.Mock()
        stub._refit_open_popup()
        stub.popup.resize.assert_called_once_with(531, 640)  # the height it has is kept
        stub.position_popup.assert_called_once_with()

    def test_an_open_popup_whose_width_did_not_change_is_left_alone(self):
        stub = self.Stub({'today': 417, 'forecast': 432})
        stub.position_popup = mock.Mock()
        stub._refit_open_popup()
        stub.popup.resize.assert_not_called()
        stub.position_popup.assert_not_called()

    def test_a_hidden_or_missing_popup_is_not_touched(self):
        stub = self.Stub({'today': 417, 'forecast': 531}, visible=False)
        stub._refit_open_popup()
        self.assertEqual(stub.built, [])
        stub.popup = None
        stub._refit_open_popup()  # no popup at all: nothing to do

    def place(self, width, screen_width=1920, screen_x=0):
        stub = self.Stub({'today': 417, 'forecast': 417})
        stub.popup_width = width
        geo = mock.Mock(x=screen_x, y=0, width=screen_width, height=1080)
        with mock.patch.object(rt.Gdk.Display, 'get_default') as display:
            display.return_value.get_primary_monitor.return_value.get_geometry.return_value = geo
            stub.position_popup()
        return stub.popup.move.call_args.args

    def test_the_popup_is_placed_by_its_own_width_so_its_right_edge_is_flush(self):
        self.assertEqual(self.place(471)[0], 1920 - 471)
        self.assertEqual(self.place(612)[0], 1920 - 612)

    def test_a_second_monitor_offset_is_kept(self):
        self.assertEqual(self.place(531, screen_width=1366, screen_x=1920)[0], 1920 + 1366 - 531)

    def test_a_popup_wider_than_the_screen_starts_at_its_left_edge(self):
        self.assertEqual(self.place(2500, screen_width=1366)[0], 0)


class TestPopupWidthIsFittedBeforePlacing(unittest.TestCase):
    def test_the_width_is_settled_before_the_popup_is_positioned(self):
        stub = TestPopupRebuildRules.Stub(visible=False)
        order = mock.Mock()
        stub._fit_popup_width = order.fit
        stub.position_popup = order.place
        with mock.patch.object(rt, 'is_fullscreen_active', return_value=False), mock.patch.object(rt.threading, 'Thread'):
            stub.show_popup()
        self.assertEqual([c[0] for c in order.mock_calls], ['fit', 'place'])


if __name__ == '__main__':
    unittest.main()


class FakeListbox:
    def __init__(self, rows):
        self.rows = list(rows)

    def get_children(self):
        return list(self.rows)

    def remove(self, row):
        self.rows.remove(row)


class TestRemovingAnUnreadRow(unittest.TestCase):
    """A right-click on a news row takes just that row away, and its feed's header with the feed's last item."""

    class Stub:
        _remove_unread_row = rt.FluxTray._remove_unread_row
        _remove_unread = rt.FluxTray._remove_unread
        _note_undo = rt.FluxTray._note_undo
        _undo = ()

        def __init__(self, rows):
            self.listbox = FakeListbox(rows)
            self.lock = threading.Lock()
            self.state = {'unread': [{'id': r.entry_id, 'feed_url': r.feed_url} for r in rows if hasattr(r, 'entry_id')]}
            self.popup = mock.Mock()
            self.popup.get_visible.return_value = True
            self.update_icon = mock.Mock()
            self.refresh_list = mock.Mock()

    @staticmethod
    def header(feed):
        return SimpleNamespace(header_feed_url=feed)

    @staticmethod
    def news(item_id, feed):
        return SimpleNamespace(entry_id=item_id, feed_url=feed)

    def setUp(self):
        self.a_header, self.b_header = self.header('a'), self.header('b')
        self.a1, self.a2, self.b1 = self.news('a1', 'a'), self.news('a2', 'a'), self.news('b1', 'b')
        self.stub = self.Stub([self.a_header, self.a1, self.a2, self.b_header, self.b1])
        patcher = mock.patch.object(rt, 'save_state')
        self.saved = patcher.start()
        self.addCleanup(patcher.stop)

    def test_one_of_two_items_leaves_the_header(self):
        self.stub._remove_unread_row(self.a1, 'a1')
        self.assertEqual(self.stub.listbox.rows, [self.a_header, self.a2, self.b_header, self.b1])
        self.assertEqual([e['id'] for e in self.stub.state['unread']], ['a2', 'b1'])
        self.saved.assert_called_once()
        self.stub.update_icon.assert_called_once()

    def test_the_last_item_of_a_feed_takes_its_header_but_not_the_others(self):
        self.stub._remove_unread_row(self.a1, 'a1')
        self.stub._remove_unread_row(self.a2, 'a2')
        self.assertEqual(self.stub.listbox.rows, [self.b_header, self.b1])

    def test_the_list_is_refreshed_only_when_no_unread_item_is_left(self):
        self.stub._remove_unread_row(self.a1, 'a1')
        self.stub._remove_unread_row(self.a2, 'a2')
        self.stub.refresh_list.assert_not_called()  # the other feed still has an item
        self.stub._remove_unread_row(self.b1, 'b1')
        self.assertEqual(self.stub.listbox.rows, [])
        self.assertEqual(self.stub.state['unread'], [])
        # not keep_open: the refresh closes the popup when nothing but live channels, media, podcasts... is left
        self.stub.refresh_list.assert_called_once_with()

    def test_the_list_is_refreshed_when_the_last_listed_row_goes_and_more_are_unread(self):
        self.stub.state['unread'].append({'id': 'past the limit', 'feed_url': 'b'})
        for row, item_id in ((self.a1, 'a1'), (self.a2, 'a2'), (self.b1, 'b1')):
            self.stub._remove_unread_row(row, item_id)
        self.stub.refresh_list.assert_called_once_with()

    def test_the_last_item_leaves_a_popup_that_is_not_showing_alone(self):
        self.stub.popup.get_visible.return_value = False
        for row, item_id in ((self.a1, 'a1'), (self.a2, 'a2'), (self.b1, 'b1')):
            self.stub._remove_unread_row(row, item_id)
        self.stub.refresh_list.assert_not_called()

    def test_the_last_item_refreshes_the_popup_even_when_other_rows_are_still_listed(self):
        live = SimpleNamespace(twitch_channel='c')  # a live channel does not hold a popup open either
        self.stub.listbox.rows.append(live)
        for row, item_id in ((self.a1, 'a1'), (self.a2, 'a2'), (self.b1, 'b1')):
            self.stub._remove_unread_row(row, item_id)
        self.stub.refresh_list.assert_called_once_with()

    def test_a_row_that_does_not_know_its_feed_leaves_the_headers_alone(self):
        odd = SimpleNamespace(entry_id='x')
        self.stub.listbox.rows.append(odd)
        self.stub._remove_unread_row(odd, 'x')
        self.assertEqual(self.stub.listbox.rows, [self.a_header, self.a1, self.a2, self.b_header, self.b1])

    def test_a_news_row_is_tagged_with_its_feed(self):
        class Builder:
            build_row = rt.FluxTray.build_row

            def __init__(self):
                self._highlight_words = ()
                self.on_save_clicked = mock.Mock()
                self.on_read_later_remove_clicked = mock.Mock()
                self._breaking_rows = []
        row = Builder().build_row({'id': 'n1', 'link': 'l', 'title': 'T', 'feed_url': 'https://a.example/feed'})
        self.assertEqual((row.entry_id, row.feed_url), ('n1', 'https://a.example/feed'))


REAL_GTK = unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')


class TestBuildingThePopupLinksTheAccordions(unittest.TestCase):
    def test_the_popup_is_built_with_its_accordions_linked(self):
        gtk = mock.MagicMock()
        app = with_real_popup_builders(mock.MagicMock())
        app.timer_remaining_seconds = 0
        app.timer_mode = 'countdown'
        app.timer_visible = True
        with mock.patch.object(rt, 'Gtk', gtk), mock.patch.object(rt, 'Gdk', mock.MagicMock()), \
                mock.patch.object(rt, 'load_timer_settings', return_value={'max_seconds': 7200, 'step_seconds': 60}):
            rt.FluxTray.build_popup_window(app)
        app._link_accordions.assert_called_once_with()


class AccordionPopup:
    """The three accordions of the popup, as build_popup_window makes and links them, on the real widgets."""
    _media_accordions = rt.FluxTray._media_accordions
    _link_accordions = rt.FluxTray._link_accordions
    _on_accordion_revealed = rt.FluxTray._on_accordion_revealed
    _fit_popup_height = rt.FluxTray._fit_popup_height
    popup = None
    _pack_accordions = rt.FluxTray._pack_accordions
    _build_accordion_row = rt.FluxTray._build_accordion_row

    def __init__(self):
        patcher = mock.patch.object(rt.LibraryAccordion, '_ensure_built')  # its rows are not what is looked at here
        patcher.start()
        self._patcher = patcher
        self._media_accordion = rt.LibraryAccordion(self)
        self._podcast_accordion = rt.PodcastAccordion(self)
        self._music_accordion = rt.MusicAccordion(self)
        self.media_accordion_header, self.media_accordion_revealer = self._media_accordion.build()
        self.podcast_accordion_header, self.podcast_accordion_revealer = self._podcast_accordion.build()
        self.music_accordion_header, self.music_accordion_revealer = self._music_accordion.build()
        self._link_accordions()

    def dispose(self):
        self._patcher.stop()
        for accordion in self._media_accordions():
            accordion.dispose()


@REAL_GTK
class TestTheAccordionsOpenOneAtATime(unittest.TestCase):
    def setUp(self):
        self.popup = AccordionPopup()
        self.addCleanup(self.popup.dispose)
        self.media, self.podcasts, self.music = self.popup._media_accordion, self.popup._podcast_accordion, self.popup._music_accordion

    def open(self):
        return [a.revealer.get_reveal_child() for a in (self.media, self.podcasts, self.music)]

    def test_opening_the_music_accordion_while_media_is_open_closes_media(self):
        self.media.header_button.clicked()
        self.assertEqual(self.open(), [True, False, False])
        self.music.header_button.clicked()
        self.assertEqual(self.open(), [False, False, True])

    def test_and_opening_media_while_music_is_open_closes_music(self):
        self.music.header_button.clicked()
        self.media.header_button.clicked()
        self.assertEqual(self.open(), [True, False, False])

    def test_podcasts_are_one_of_them_too(self):
        self.media.header_button.clicked()
        self.podcasts.header_button.clicked()
        self.assertEqual(self.open(), [False, True, False])
        self.music.header_button.clicked()
        self.assertEqual(self.open(), [False, False, True])

    def test_clicking_the_open_one_closes_it_and_opens_nothing_else(self):
        self.music.header_button.clicked()
        self.music.header_button.clicked()
        self.assertEqual(self.open(), [False, False, False])

    def test_one_opened_by_the_program_closes_the_open_one_as_well(self):
        self.music.header_button.clicked()
        self.media.expand()
        self.assertEqual(self.open(), [True, False, False])


@REAL_GTK
class TestTheHeadersAreOneRowOfTabs(unittest.TestCase):
    """What is on the screen: the popup's packing of the three accordions (`_pack_accordions`, the code build_popup_window
    calls) in a window as wide as the popup."""

    def setUp(self):
        self.popup = AccordionPopup()
        self.addCleanup(self.popup.dispose)
        self.media, self.podcasts, self.music = self.popup._media_accordion, self.popup._podcast_accordion, self.popup._music_accordion
        self.window = rt.Gtk.Window()
        self.window.set_default_size(471, 400)
        self.addCleanup(self.window.destroy)
        box = rt.Gtk.Box(orientation=rt.Gtk.Orientation.VERTICAL)
        self.popup._pack_accordions(box)
        for accordion in self.popup._media_accordions():
            accordion.revealer.set_transition_duration(0)
        self.window.add(box)
        self.window.show_all()  # Podcasts and Music stay hidden: they show only while there is something to show
        self.show(self.podcasts)
        self.show(self.music)
        self.flush(lambda: self.window.get_mapped() and all(box[2] > 50 for box in self.boxes(self.media, self.podcasts, self.music)))

    def show(self, accordion):
        accordion.header_button.show()
        accordion.revealer.show()

    def hide(self, accordion):
        accordion.header_button.hide()
        accordion.revealer.hide()

    def flush(self, until=lambda: True, timeout=10.0):
        end = time.monotonic() + timeout
        while True:
            while rt.Gtk.events_pending():
                rt.Gtk.main_iteration_do(False)
            if until() or time.monotonic() > end:
                return
            time.sleep(0.01)

    def settle(self):
        """A resize is made on the next frame, not in the pass that asked for it: runs the main loop for a moment."""
        self.flush(lambda: False, timeout=0.3)

    def boxes(self, *accordions):
        """(x, y, width, height) of the headers, in the window's own coordinates, as the window has them now."""
        out = []
        for accordion in accordions:
            header = accordion.header_button
            x, y = header.translate_coordinates(self.window, 0, 0)
            out.append((x, y, header.get_allocated_width(), header.get_allocated_height()))
        return out

    def test_the_three_headers_are_on_one_line_in_the_order_movies_podcasts_music(self):
        movies, podcasts, music = self.boxes(self.media, self.podcasts, self.music)
        self.assertEqual(movies[1], podcasts[1])
        self.assertEqual(podcasts[1], music[1])
        self.assertLess(movies[0], podcasts[0])
        self.assertLess(podcasts[0], music[0])

    def test_they_share_the_width_equally_and_do_not_make_the_popup_wider(self):
        boxes = self.boxes(self.media, self.podcasts, self.music)
        widths = [box[2] for box in boxes]
        self.assertLessEqual(max(widths) - min(widths), 1)
        self.assertEqual(sum(widths), self.window.get_allocated_width())
        self.assertLessEqual(self.window.get_allocated_width(), 471)

    def test_a_long_count_is_cut_short_rather_than_widening_the_row(self):
        self.media.header_label.set_markup('<b>Movies (123456789 - 123456789 - 123456789)</b>')
        self.settle()
        self.assertLessEqual(self.window.get_allocated_width(), 471)
        widths = [box[2] for box in self.boxes(self.media, self.podcasts, self.music)]
        self.assertLessEqual(max(widths) - min(widths), 1)

    def test_a_header_that_is_not_shown_leaves_its_width_to_the_others(self):
        self.hide(self.podcasts)
        self.flush(lambda: self.boxes(self.media)[0][2] > 471 // 3 + 20)  # two of them share the line now
        movies, music = self.boxes(self.media, self.music)
        self.assertEqual(movies[1], music[1])
        self.assertLessEqual(abs(movies[2] - music[2]), 1)
        self.assertEqual(movies[2] + music[2], self.window.get_allocated_width())
        self.hide(self.music)
        self.flush(lambda: self.boxes(self.media)[0][2] == self.window.get_allocated_width())
        self.assertEqual(self.boxes(self.media)[0][2], self.window.get_allocated_width())  # Movies alone is the whole line

    def test_the_open_list_is_under_the_row_whichever_accordion_it_is(self):
        for accordion in (self.media, self.podcasts, self.music):
            accordion.header_button.clicked()
            self.flush(lambda: accordion.revealer.get_child_revealed())
            header_bottom = max(box[1] + box[3] for box in self.boxes(self.media, self.podcasts, self.music))
            list_top = accordion.revealer.translate_coordinates(self.window, 0, 0)[1]
            self.assertGreaterEqual(list_top, header_bottom, accordion.header_label.get_text())
            accordion.header_button.clicked()  # shut it again, so that the next one opens alone

    def test_the_header_of_the_open_list_is_marked_as_the_selected_tab_and_no_other(self):
        def marked():
            return [a.header_button.get_style_context().has_class(rt.OPEN_HEADER_CLASS) for a in (self.media, self.podcasts, self.music)]
        self.assertEqual(marked(), [False, False, False])
        self.music.header_button.clicked()
        self.assertEqual(marked(), [False, False, True])
        self.media.header_button.clicked()  # opening another one takes the mark off the first
        self.assertEqual(marked(), [True, False, False])
        self.media.header_button.clicked()  # and a click on the open one shuts it: no tab is selected
        self.assertEqual(marked(), [False, False, False])

    def test_one_opened_by_the_program_is_marked_too(self):
        self.media.expand()
        self.assertTrue(self.media.header_button.get_style_context().has_class(rt.OPEN_HEADER_CLASS))
        self.music.header_button.clicked()
        self.assertFalse(self.media.header_button.get_style_context().has_class(rt.OPEN_HEADER_CLASS))

    def test_the_mark_has_a_style_rule(self):
        self.assertIn(f'media-accordion-header.{rt.OPEN_HEADER_CLASS}', rt.POPUP_CSS)


@REAL_GTK
class TestTheMusicAccordionIsAsTallAsMedia(unittest.TestCase):
    """What is on the screen: each accordion in a window the way the popup packs them, opened with no animation."""

    def setUp(self):
        self.popup = AccordionPopup()
        self.addCleanup(self.popup.dispose)
        self.window = rt.Gtk.Window()
        self.addCleanup(self.window.destroy)
        box = rt.Gtk.Box(orientation=rt.Gtk.Orientation.VERTICAL)
        for accordion in self.popup._media_accordions():
            header, revealer = accordion.header_button, accordion.revealer
            revealer.set_transition_duration(0)
            box.pack_end(revealer, False, False, 0)
            box.pack_end(header, False, False, 0)
        self.window.add(box)
        self.window.show_all()
        self.popup._music_accordion.header_button.show()
        self.popup._music_accordion.revealer.show()
        self.flush(self.window.get_mapped)

    def flush(self, until=lambda: True, timeout=10.0):
        """Runs the main loop until `until()` holds or the time is up: a window under Xvfb is not mapped, and a revealer
        not open, after one pass of it (a slower machine, CI's, read the list's height as 1 px after one)."""
        end = time.monotonic() + timeout
        while True:
            while rt.Gtk.events_pending():
                rt.Gtk.main_iteration_do(False)
            if until() or time.monotonic() > end:
                return
            time.sleep(0.01)

    def open(self, accordion):
        accordion.header_button.clicked()
        self.flush(lambda: accordion.revealer.get_child_revealed() and accordion.revealer.get_child().get_allocated_height() > 1)

    def test_with_two_songs_it_is_as_tall_as_the_media_accordion_with_its_four_tabs(self):
        music, media = self.popup._music_accordion, self.popup._media_accordion
        music.listbox.add(rt.Gtk.Label(label='one song'))
        music.listbox.show_all()
        self.open(music)
        music_height = music.scroller.get_allocated_height()
        self.open(media)
        self.flush(lambda: not music.revealer.get_reveal_child())
        self.assertEqual(music.revealer.get_reveal_child(), False)
        self.assertGreater(music_height, 100)  # not the two rows it used to be
        self.assertEqual(music_height, media.notebook.get_allocated_height())

    def test_a_long_list_does_not_make_it_taller_it_scrolls(self):
        music = self.popup._music_accordion
        for number in range(200):
            music.listbox.add(rt.Gtk.Label(label=f'song {number}'))
        music.listbox.show_all()
        self.open(music)
        self.assertEqual(music.scroller.get_allocated_height(), rt.media_accordion_height())


@REAL_GTK
class TestThePodcastsAccordionIsAsTallAsMedia(unittest.TestCase):
    """The same, for Podcasts: it was as tall as its rows (up to a third of the screen), which left a popup with one podcast
    far shorter than the open Movies and Music."""
    flush = TestTheMusicAccordionIsAsTallAsMedia.flush
    open = TestTheMusicAccordionIsAsTallAsMedia.open

    def setUp(self):
        self.popup = AccordionPopup()
        self.addCleanup(self.popup.dispose)
        self.window = rt.Gtk.Window()
        self.addCleanup(self.window.destroy)
        box = rt.Gtk.Box(orientation=rt.Gtk.Orientation.VERTICAL)
        for accordion in self.popup._media_accordions():
            header, revealer = accordion.header_button, accordion.revealer
            revealer.set_transition_duration(0)
            box.pack_end(revealer, False, False, 0)
            box.pack_end(header, False, False, 0)
        self.window.add(box)
        self.window.show_all()
        self.popup._podcast_accordion.header_button.show()
        self.popup._podcast_accordion.revealer.show()
        self.flush(self.window.get_mapped)

    def test_with_one_podcast_it_is_as_tall_as_the_media_accordion_with_its_four_tabs(self):
        podcasts, media = self.popup._podcast_accordion, self.popup._media_accordion
        podcasts.listbox.add(rt.Gtk.Label(label='one podcast'))
        podcasts.listbox.show_all()
        self.open(podcasts)
        podcasts_height = podcasts.scroller.get_allocated_height()
        self.open(media)
        self.flush(lambda: not podcasts.revealer.get_reveal_child())
        self.assertEqual(podcasts.revealer.get_reveal_child(), False)
        self.assertGreater(podcasts_height, 100)  # not the one row it used to be
        self.assertEqual(podcasts_height, media.notebook.get_allocated_height())

    def test_a_long_list_does_not_make_it_taller_it_scrolls(self):
        podcasts = self.popup._podcast_accordion
        for number in range(200):
            podcasts.listbox.add(rt.Gtk.Label(label=f'podcast {number}'))
        podcasts.listbox.show_all()
        self.open(podcasts)
        self.assertEqual(podcasts.scroller.get_allocated_height(), rt.media_accordion_height())


class TestEscapeInThePopup(unittest.TestCase):
    """Escape closes the popup, except that the first one clears a search box of Find that is being typed in."""

    def press(self, accordion, keyval=None):
        window = mock.Mock()
        event = SimpleNamespace(keyval=rt.Gdk.KEY_Escape if keyval is None else keyval)
        app = SimpleNamespace(_media_accordion=accordion)
        return rt.FluxTray.on_popup_key(app, window, event), window

    def test_it_hides_the_popup(self):
        for accordion in (None, mock.Mock(**{'take_escape.return_value': False})):
            handled, window = self.press(accordion)
            self.assertFalse(handled)
            window.hide.assert_called_once_with()

    def test_a_search_box_that_took_the_key_keeps_the_popup_open(self):
        accordion = mock.Mock(**{'take_escape.return_value': True})
        handled, window = self.press(accordion)
        self.assertTrue(handled)
        window.hide.assert_not_called()

    def test_another_key_does_nothing(self):
        accordion = mock.Mock()
        handled, window = self.press(accordion, keyval=-1)
        self.assertFalse(handled)
        window.hide.assert_not_called()
        accordion.take_escape.assert_not_called()


class TestAPopupThatWaitedForTheMoviesList(unittest.TestCase):
    """The popup stays under the open Movies list when the last news item is read, and closes when it is collapsed."""

    class Stub(TestRefreshListOrphans.Stub):
        _media_accordions = rt.FluxTray._media_accordions
        _on_accordion_revealed = rt.FluxTray._on_accordion_revealed

        def __init__(self):
            super().__init__({'unread': []}, popup_visible=True)
            self.media_accordion_revealer = mock.Mock(get_reveal_child=mock.Mock(return_value=True))
            self._media_accordion.revealer = self.media_accordion_revealer
            self._podcast_accordion.revealer.get_reveal_child.return_value = False

    def setUp(self):
        self.stub = self.Stub()
        TestRefreshListOrphans.refresh(None, self.stub)

    def collapse(self):
        revealer = self.stub.media_accordion_revealer
        revealer.get_reveal_child.return_value = False
        self.stub._on_accordion_revealed(revealer, None)

    def test_collapsing_it_closes_the_popup(self):
        self.stub.popup.hide.assert_not_called()
        self.collapse()
        self.stub.popup.hide.assert_called_once_with()

    def test_opening_another_list_instead_does_not(self):
        self.stub._podcast_accordion.revealer.get_reveal_child.return_value = True
        self.collapse()
        self.stub.popup.hide.assert_not_called()

    def test_news_that_came_meanwhile_keeps_it_open(self):
        self.stub.state['unread'] = [{'id': '1', 'feed_url': 'u', 'title': 't', 'link': ''}]
        with mock.patch.object(rt, 'group_unread_by_feed', return_value=[]):
            TestRefreshListOrphans.refresh(None, self.stub)
        self.collapse()
        self.stub.popup.hide.assert_not_called()


@REAL_GTK
class TestThePopupShrinksWithItsLists(unittest.TestCase):
    def setUp(self):
        self.app = AccordionPopup()
        self.addCleanup(self.app.dispose)
        outer = rt.Gtk.Box(orientation=rt.Gtk.Orientation.VERTICAL)
        self.app._pack_accordions(outer)
        self.app.popup = rt.Gtk.Window(type=rt.Gtk.WindowType.POPUP)
        self.addCleanup(self.app.popup.destroy)
        self.app.popup_width = 400
        self.app.popup.set_default_size(400, -1)
        self.app.popup.add(outer)
        self.app.popup.show_all()

    def settle(self):
        end = time.monotonic() + 0.6  # longer than the slide
        while time.monotonic() < end:
            rt.Gtk.main_iteration_do(False)
            time.sleep(0.01)

    def test_collapsing_the_open_list_gives_the_height_back(self):
        self.settle()
        closed = self.app.popup.get_size()[1]
        self.app._media_accordion.header_button.clicked()
        self.settle()
        self.assertGreater(self.app.popup.get_size()[1], closed + 100)
        self.app._media_accordion.header_button.clicked()
        self.settle()
        self.assertEqual(self.app.popup.get_size()[1], closed)
