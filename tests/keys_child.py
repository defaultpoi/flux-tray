"""Run by test_ui_keys.py, never by discovery (the name): the real app under an empty HOME, real key presses (xdotool under
Xvfb), and a window of "another program" that is being typed in. No check is scheduled and no page is downloaded."""
import copy
import os
import pathlib
import subprocess
import time
import unittest

from facade import rt

assert pathlib.Path(rt.CONFIG_DIR).is_relative_to(os.environ['HOME']), 'the app must not see the real HOME'

FEEDS = ['https://a.example/feed', 'https://b.example/feed']


def item(ident, feed=0):
    return {'id': ident, 'title': f'Story {ident}', 'link': f'https://a.example/{ident}', 'feed_url': FEEDS[feed]}


UNREAD = [item('1'), item('2'), item('3', feed=1)]
SAVED = [item('s1'), item('s2')]


def pump(seconds=0.15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while rt.Gtk.events_pending():
            rt.Gtk.main_iteration_do(False)
        time.sleep(0.005)


def xdotool(*args):
    subprocess.run(['xdotool', *args], check=True, timeout=10)
    pump()


def key(*names):
    xdotool('key', *names)


def chord(shift='Shift_R'):
    xdotool('keydown', shift, 'keydown', 'slash')
    xdotool('keyup', 'slash', 'keyup', shift)


def setUpModule():
    global APP, OTHER, ENTRY, OPENED, ARTICLE
    pathlib.Path(rt.CONFIG_DIR).mkdir(parents=True, exist_ok=True)
    pathlib.Path(rt.CONFIG_FILE).write_text('[feeds]\n' + ''.join(f'{url}|Feed {n}|60\n' for n, url in enumerate(FEEDS)))
    rt.GLib.timeout_add = rt.GLib.timeout_add_seconds = lambda *args, **kwargs: 0  # no checks
    for name in ('probe_connectivity', 'check_orphans_if_due', 'watch_podcast_config', '_measure_screen'):
        setattr(rt.FluxTray, name, lambda self, *args, **kwargs: None)
    OPENED, ARTICLE = [], ['A paragraph of the article.\n\n' * 120]
    rt.open_link = OPENED.append
    rt.fetch_article = lambda link: ARTICLE[0]
    rt.page_picture = lambda link: ''
    APP = rt.FluxTray()  # takes Right Shift+/ when the main loop first runs
    OTHER = rt.Gtk.Window(title='flux-other-program')
    ENTRY = rt.Gtk.Entry()
    OTHER.add(ENTRY)
    OTHER.show_all()
    pump(0.5)


class Case(unittest.TestCase):
    def setUp(self):
        if APP.popup is not None:
            APP.popup.hide()
        APP.close_reader()
        xdotool('mousemove', '5', '900')  # away from the popup, which is at the right edge
        self.state(unread=UNREAD, read_later=SAVED)
        OPENED.clear()
        self.type_elsewhere()

    def state(self, **lists):
        APP.state.update({name: copy.deepcopy(value) for name, value in lists.items()})

    def type_elsewhere(self):
        """The focus on the other program (with no window manager, a popup that is presented takes it; on XFCE it cannot)."""
        xdotool('search', '--name', '^flux-other-program$', 'windowfocus', '--sync')
        ENTRY.set_text('')

    def open(self):
        chord()
        self.assertTrue(APP.popup.get_visible())
        self.assertTrue(APP._popup_keys.held)

    def marked(self):
        found = [row.news_item['id'] for row in APP._news_rows() if row.get_style_context().has_class('key-row')]
        self.assertLessEqual(len(found), 1)
        return found[0] if found else None

    def ids(self, name):
        return [entry['id'] for entry in APP.state[name]]


class TestOpeningAndClosing(Case):
    def test_it_opens_holding_the_keyboard_with_the_first_row_marked_and_closes_at_the_next_press(self):
        self.open()
        self.assertEqual(self.marked(), '1')
        xdotool('type', 'abc')
        self.assertEqual(ENTRY.get_text(), '')
        chord()
        self.assertFalse(APP.popup.get_visible())
        self.assertFalse(APP._popup_keys.held)
        self.type_elsewhere()
        xdotool('type', 'abc')
        self.assertEqual(ENTRY.get_text(), 'abc')

    def test_the_left_shift_types_a_question_mark_and_opens_nothing(self):
        chord('Shift_L')
        self.assertFalse(APP.popup is not None and APP.popup.get_visible())
        self.assertEqual(ENTRY.get_text(), '?')

    def test_held_down_in_an_open_popup_it_closes_it_once_when_let_go(self):
        self.open()
        xdotool('keydown', 'Shift_R', 'keydown', 'slash')
        pump(1.2)  # past the delay after which a held key repeats
        self.assertTrue(APP.popup.get_visible())
        xdotool('keyup', 'slash', 'keyup', 'Shift_R')
        pump(0.3)
        self.assertFalse(APP.popup.get_visible())

    def test_a_popup_that_opened_by_itself_takes_no_key_and_the_press_closes_it(self):
        APP.show_popup(auto=True)
        pump()
        self.type_elsewhere()
        xdotool('type', 'hi')
        key('Down')
        self.assertEqual((ENTRY.get_text(), self.marked()), ('hi', None))
        chord()
        self.assertFalse(APP.popup.get_visible())

    def test_the_pointer_leaving_the_popup_gives_back_the_keyboard_and_the_mark(self):
        self.open()
        x, y = APP.popup.get_position()
        xdotool('mousemove', str(x + 200), str(y + 100))
        self.assertTrue(APP._popup_keys.held)
        xdotool('mousemove', '5', '900')
        self.assertFalse(APP._popup_keys.held)
        self.assertIsNone(self.marked())
        self.assertTrue(APP.popup.get_visible())
        self.type_elsewhere()
        xdotool('type', 'hi')
        self.assertEqual(ENTRY.get_text(), 'hi')


class TestTheRows(Case):
    def test_up_goes_round_the_news_rows_read_later_included_and_dismisses_nothing(self):
        self.open()
        seen = []
        for _ in range(5):
            key('Up')
            seen.append(self.marked())
        self.assertEqual(seen, ['s2', 's1', '3', '2', '1'])
        self.assertEqual(self.ids('unread'), ['1', '2', '3'])

    def test_down_dismisses_the_unread_row_it_leaves_and_marks_the_next(self):
        self.open()
        key('Down')
        self.assertEqual((self.ids('unread'), self.marked()), (['2', '3'], '2'))
        key('Down')
        self.assertEqual((self.ids('unread'), self.marked()), (['3'], '3'))
        key('Down')  # the last news item: as with a right click, the popup closes, and the saved ones stay
        self.assertEqual((self.ids('unread'), self.ids('read_later')), ([], ['s1', 's2']))
        self.assertFalse(APP.popup.get_visible())
        self.assertFalse(APP._popup_keys.held)
        self.assertEqual(OPENED, [])

    def test_down_leaves_a_saved_row_where_it_is_and_goes_round_to_the_top(self):
        self.open()
        key('Up')
        key('Up')
        key('Down')
        self.assertEqual(self.marked(), 's2')
        key('Down')
        self.assertEqual((self.marked(), self.ids('unread'), self.ids('read_later')), ('1', ['1', '2', '3'], ['s1', 's2']))

    def test_down_on_the_bottom_row_dismisses_it_and_goes_round_to_the_top(self):
        self.state(read_later=[])
        self.open()
        key('Up')
        key('Down')
        self.assertEqual((self.ids('unread'), self.marked()), (['1', '2'], '1'))

    def test_down_past_the_listed_rows_brings_up_the_ones_that_did_not_fit(self):
        self.state(unread=[item(str(n)) for n in range(42)], read_later=[])
        self.open()
        for row in APP._news_rows()[:-1]:
            APP._remove_unread_row(row, row.entry_id)
        self.assertEqual(self.marked(), '39')
        key('Down')
        self.assertEqual((self.ids('unread'), self.marked()), (['40', '41'], '40'))

    def test_left_opens_the_window_for_the_marked_row_and_again_closes_it(self):
        self.open()
        key('Down')
        key('Left')
        self.assertEqual((APP._reader_item, APP._reader_pinned), ('2', True))
        key('Left')
        self.assertIsNone(APP._reader)
        key('Left')
        key('Down')  # moving on takes it away
        self.assertEqual((APP._reader, self.marked()), (None, '3'))

    def test_right_dismisses_as_a_right_click_does_and_marks_the_next(self):
        self.open()
        key('Right')
        self.assertEqual((self.ids('unread'), self.marked()), (['2', '3'], '2'))
        key('Up')
        key('Up')
        self.assertEqual(self.marked(), 's1')
        key('Right')
        self.assertEqual((self.ids('read_later'), self.marked()), (['s2'], 's2'))
        key('Right')  # the last row: the one before it is marked
        self.assertEqual((self.ids('read_later'), self.marked()), ([], '3'))
        self.assertEqual(OPENED, [])

    def test_dismissing_the_last_news_item_closes_the_popup_and_gives_back_the_keyboard(self):
        self.state(unread=UNREAD[:1], read_later=[])
        self.open()
        key('Right')
        self.assertFalse(APP.popup.get_visible())
        self.assertFalse(APP._popup_keys.held)

    def test_enter_opens_it_in_the_browser_and_marks_the_next(self):
        self.open()
        key('Return')
        self.assertEqual(OPENED, ['https://a.example/1'])
        self.assertEqual((self.ids('unread'), self.marked(), APP.popup.get_visible()), (['2', '3'], '2', True))
        key('Up')  # round to the last saved one
        key('KP_Enter')
        self.assertEqual((OPENED[-1], self.ids('read_later')), ('https://a.example/s2', ['s1']))

    def test_the_mark_stays_on_its_item_when_the_list_is_made_again(self):
        self.open()
        key('Down')
        self.state(unread=[item('0')] + UNREAD)
        APP.refresh_list()
        self.assertEqual(self.marked(), '2')
        self.state(unread=[item('0')] + [UNREAD[0], UNREAD[2]])  # and on the row in its place when it is gone
        APP.refresh_list()
        self.assertEqual(self.marked(), '3')
        key('Down')
        self.assertEqual(self.marked(), 's1')

    def test_a_right_click_on_the_marked_row_leaves_the_mark_on_the_next(self):
        self.open()
        row = APP._news_rows()[0]
        APP._remove_unread_row(row, row.entry_id)
        self.assertEqual(self.marked(), '2')

    def test_in_a_long_list_the_marked_row_is_scrolled_into_view_and_round_to_the_top(self):
        self.state(unread=[item(str(n)) for n in range(40)], read_later=[])
        self.open()
        pump()
        adjustment = APP.scroller.get_vadjustment()
        self.assertGreater(adjustment.get_upper(), adjustment.get_page_size())  # or the test shows nothing

        def in_view(ident):
            self.assertEqual(self.marked(), ident)
            area = APP._highlighted_row().get_allocation()
            self.assertGreaterEqual(area.y, adjustment.get_value())
            self.assertLessEqual(area.y + area.height, adjustment.get_value() + adjustment.get_page_size())

        key('Up')
        in_view('39')
        key('Up')
        adjustment.set_value(0)  # scrolled away with the wheel
        key('Down')  # dismisses 38
        in_view('39')
        key('Down')
        self.assertEqual((self.marked(), adjustment.get_value()), ('0', 0))


class TestTheWindowAndTheBoxes(Case):
    def test_space_and_the_page_keys_scroll_the_article_and_escape_closes_it_before_the_popup(self):
        self.open()
        key('space')  # nothing to scroll yet, and no button is pressed by it
        key('Left')
        pump(0.5)
        adjustment = APP._reader.scroller.get_vadjustment()
        self.assertGreater(adjustment.get_upper(), 2 * adjustment.get_page_size())
        key('Page_Down')
        down = adjustment.get_value()
        self.assertGreater(down, 0)
        key('space')
        self.assertGreater(adjustment.get_value(), down)
        key('Page_Up')
        self.assertAlmostEqual(adjustment.get_value(), down, delta=1)
        key('Escape')
        self.assertEqual((APP._reader, APP.popup.get_visible(), self.marked()), (None, True, '1'))
        key('Escape')
        self.assertFalse(APP.popup.get_visible())

    def test_a_box_that_is_typed_in_keeps_its_keys(self):
        self.open()
        box = rt.Gtk.Entry()
        APP.popup.get_child().pack_start(box, False, False, 0)
        box.show()
        box.grab_focus()
        xdotool('type', 'who?')
        key('Left')
        xdotool('type', 'm')
        key('Down')
        self.assertEqual((box.get_text(), self.marked(), APP._reader, APP.popup.get_visible()), ('whom?', '1', None, True))

    def test_a_box_that_takes_the_keyboard_takes_it_over_from_the_rows(self):
        self.open()
        other = rt.KeyboardGrab(APP.scroller)
        self.assertTrue(other.take())
        self.assertEqual((APP._popup_keys.held, self.marked()), (False, None))
        xdotool('mousemove', '6', '901')
        other.release()
        self.type_elsewhere()
        xdotool('type', 'hi')
        self.assertEqual(ENTRY.get_text(), 'hi')
