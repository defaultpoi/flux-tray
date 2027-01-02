"""ui/reader.py: the window beside the popup for a news row. Real GTK widgets; the pointer events are made here, and the
real run under xdotool is where real ones were sent."""
import time
import types
import unittest
from unittest import mock

from facade import rt

REAL_GTK = unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
FEED = 'https://a.example/feed'
LONG = 'A whole article. ' * 40


class App:
    """The reader's methods on a real popup with a real list; the rest of the app is mocks."""

    def __init__(self, items, texts=None, online=True):
        for name in dir(rt.ReaderMixin):
            if not name.startswith('__'):
                value = rt.ReaderMixin.__dict__[name]
                setattr(self, name, value.__func__ if isinstance(value, staticmethod) else
                        types.MethodType(value, self) if callable(value) else value)
        self.online = online
        self.lock = rt.threading.Lock()
        self.state = {'read_later': []}
        self.item_summaries = {FEED: texts or {}}
        self.item_images = {}
        self.item_pictures = {}
        self.picture_workers = 0
        self.popup_width = 471
        for name in ('open_read_later', '_remove_unread', 'update_icon', 'refresh_list'):
            setattr(self, name, mock.Mock())
        self.popup = rt.Gtk.Window(type=rt.Gtk.WindowType.POPUP)
        self.listbox = rt.Gtk.ListBox()
        self._connect_reader(self.listbox)
        for item in items:
            row = rt.Gtk.ListBoxRow()
            label = rt.Gtk.Label(label=item['title'])
            label.set_size_request(300, 24)
            row.add(label)
            setattr(row, 'package_item' if 'pkgname' in item else 'news_item', item)
            self.listbox.add(row)
        self.popup.add(self.listbox)
        self.popup.move(500, 50)
        self.popup.show_all()
        pump()

    def rows(self):
        return self.listbox.get_children()

    def _event(self, index, **more):
        allocation = self.rows()[index].get_allocation()
        return types.SimpleNamespace(x=5, y=allocation.y + allocation.height // 2, **more)

    def point_at(self, index):
        with mock.patch.object(rt.Gtk, 'get_event_widget', return_value=self.listbox):
            self._on_news_motion(self.listbox, self._event(index))

    def click(self, index, button=2):
        event = self._event(index, button=button, type=rt.Gdk.EventType.BUTTON_PRESS)
        with mock.patch.object(rt.Gtk, 'get_event_widget', return_value=self.listbox):
            return self._on_news_button(self.listbox, event)

    def leave(self):
        self._on_news_leave(self.listbox, types.SimpleNamespace(detail=rt.Gdk.NotifyType.NONLINEAR))

    def said(self):
        """Every visible label and button of the window, joined."""
        found = []

        def walk(widget):
            if not widget.get_visible():
                return
            if isinstance(widget, rt.Gtk.Label):
                found.append(widget.get_text())
            elif isinstance(widget, rt.Gtk.Container):
                for child in widget.get_children():
                    walk(child)
        walk(self._reader)
        return '\n'.join(found)


def pump(until=None, seconds=0.1):
    """Runs GTK for `seconds`, or until `until` answers (within 3 seconds)."""
    end = time.monotonic() + (3.0 if until else seconds)
    while time.monotonic() < end:
        while rt.Gtk.events_pending():
            rt.Gtk.main_iteration_do(False)
        if until and until():
            return
        time.sleep(0.005)
    if until:
        raise AssertionError('timed out')


def item(number, title=None, **more):
    return {'id': str(number), 'title': title or f'Story {number}', 'link': f'https://a.example/{number}',
            'feed_url': FEED, **more}


@REAL_GTK
class TestWhatAPointerAndAMiddleClickDo(unittest.TestCase):
    def app(self, items=None, texts=None, **kwargs):
        app = App(items or [item(1, tags=['World']), item(2), item(3)], texts={'1': 'First teaser.', '2': 'Second teaser.'}
                  if texts is None else texts, **kwargs)
        self.addCleanup(app.popup.destroy)
        self.addCleanup(app.close_reader)
        patches = [mock.patch.object(rt, 'NEWS_LOOKUP_DELAY_MS', 20), mock.patch.object(rt, 'fetch_article', return_value=LONG),
                   mock.patch.object(rt, 'page_picture', return_value=''),
                   mock.patch.object(rt, 'news_picture', return_value=rt.GdkPixbuf.Pixbuf.new(rt.GdkPixbuf.Colorspace.RGB, False, 8, 40, 30))]
        _delay, self.fetch, self.page_picture, self.news_picture = [p.start() for p in patches]
        for patch in patches:
            self.addCleanup(patch.stop)
        return app

    def test_over_a_widget_inside_a_row_the_row_is_still_that_one(self):
        app = self.app()
        inside = app.rows()[1].get_child()  # its events carry positions in itself, near 0, 0
        with mock.patch.object(rt.Gtk, 'get_event_widget', return_value=inside):
            self.assertIs(app._news_row_at(app.listbox, types.SimpleNamespace(x=1, y=1)), app.rows()[1])

    def test_the_window_is_there_as_the_pointer_reaches_a_row_and_leaving_takes_it_away(self):
        app = self.app()
        app.point_at(0)  # no pump: no wait
        for words in ('Story 1', 'First teaser.', 'Categories: World'):
            self.assertIn(words, app.said())
        self.assertIsNone(app._reader.bar)
        app.leave()
        self.assertIsNone(app._reader)
        self.fetch.assert_not_called()  # a hover downloads no page

    def test_moving_to_another_row_shows_that_one_at_once(self):
        app = self.app()
        app.point_at(0)
        app.point_at(1)
        self.assertIn('Second teaser.', app.said())
        self.assertNotIn('First teaser.', app.said())

    def test_a_pointer_only_passing_a_row_fetches_nothing(self):
        app = self.app(items=[item(1), item(2)])
        app.point_at(0)
        self.page_picture.assert_not_called()
        app.point_at(1)
        pump(lambda: self.page_picture.called)
        pump(seconds=0.1)
        self.page_picture.assert_called_once_with('https://a.example/2')

    def test_a_whole_article_in_the_feed_is_cut_in_a_hover_not_in_a_kept_window(self):
        app = self.app(texts={'1': 'word ' * 3000})
        app.point_at(0)
        self.assertEqual(len(app._reader.text.get_text()), rt.NEWS_HOVER_TEXT_CHARS)
        # a minimum width of many characters: without it GTK lays the text out at one a line to measure it
        self.assertGreater(app._reader.text.get_preferred_width()[0], 150)
        app.click(0)
        self.assertGreater(len(app._reader.text.get_text()), 2 * rt.NEWS_HOVER_TEXT_CHARS)

    def test_a_kept_window_fetches_without_waiting(self):
        app = self.app()
        with mock.patch.object(rt, 'NEWS_LOOKUP_DELAY_MS', 60_000):
            app.click(2)
            pump(lambda: self.page_picture.called)
        self.page_picture.assert_called_once_with('https://a.example/3')

    def test_the_author_is_under_the_title_and_the_categories_at_the_end(self):
        app = self.app(items=[item(1, author='Ana Pop', tags=['World'])])
        app.click(0)
        lines = app.said().split('\n')
        self.assertEqual(lines[lines.index('Story 1') + 1], 'Ana Pop')
        self.assertIn('Categories: World', lines)
        self.assertNotIn('Author:', app.said())

    def test_the_title_and_the_text_are_larger_than_the_list_s(self):
        app = self.app()
        app.click(0)
        self.assertIn('size="large"', app._reader.text.get_label())
        pump(lambda: 'A whole article.' in app.said())
        self.assertIn('size="large"', app._reader.text.get_label())
        self.assertIn('size="x-large"', str([c.get_label() for c in app._reader.body.get_children() if isinstance(c, rt.Gtk.Label)]))

    def test_without_a_picture_from_the_feed_the_page_s_is_shown(self):
        app = self.app()
        self.page_picture.return_value = 'https://a.example/page.jpg'
        app.point_at(2)  # a row with nothing from its feed
        pump(lambda: app._reader and app._reader.picture.get_visible())
        self.page_picture.assert_called_once_with('https://a.example/3')
        self.assertEqual(self.news_picture.call_args[0][0], 'https://a.example/page.jpg')

    def test_with_a_picture_from_the_feed_the_page_is_not_asked(self):
        app = self.app()
        app.item_images = {FEED: {'1': 'https://a.example/feed.jpg'}}
        app.point_at(0)
        pump(lambda: app._reader and app._reader.picture.get_visible())
        self.page_picture.assert_not_called()

    def test_a_page_that_names_no_picture_shows_none(self):
        app = self.app()
        app.point_at(0)
        pump(lambda: app._reader)
        pump(seconds=0.2)
        self.assertFalse(app._reader.picture.get_visible())
        self.news_picture.assert_not_called()

    def test_offline_and_on_github_no_page_is_asked_for_a_picture(self):
        for app in (self.app(online=False), self.app(items=[item(1, link='https://github.com/o/r/commit/a')])):
            app.click(0)
            pump(seconds=0.2)
        self.page_picture.assert_not_called()

    def test_a_row_with_nothing_more_to_show_opens_on_a_middle_click_only(self):
        app = self.app(items=[item(1), item(2), item(3, link='https://github.com/o/r/commit/a')], texts={})
        app.point_at(2)
        pump(seconds=0.2)
        self.assertIsNone(app._reader)
        self.assertTrue(app.click(2))
        self.assertIn('Story 3', app.said())

    def test_a_pinned_window_stays_until_the_same_row_is_middle_clicked_again(self):
        app = self.app()
        app.click(0)
        app.leave()
        app.point_at(1)
        pump()
        self.assertIn('Story 1', app.said())
        app.click(1)  # another row takes its place
        self.assertIn('Story 2', app.said())
        app.click(1)
        self.assertIsNone(app._reader)

    def test_a_middle_click_while_a_hover_is_waited_for_is_not_undone_by_it(self):
        app = self.app()
        app.point_at(1)
        app.click(0)
        pump(seconds=0.2)
        self.assertTrue(app._reader_pinned)
        self.assertIn('Story 1', app.said())

    def test_other_buttons_close_the_hover_and_go_on_to_the_list(self):
        app = self.app()
        app.point_at(0)
        pump(lambda: app._reader)
        self.assertFalse(app.click(0, button=3))
        self.assertIsNone(app._reader)

    def test_a_row_taken_away_takes_its_hover_and_a_closed_popup_takes_the_pinned_window(self):
        app = self.app()
        app.point_at(0)
        pump(lambda: app._reader)
        app.listbox.remove(app.rows()[0])
        self.assertIsNone(app._reader)
        app.click(0)
        app.popup.hide()
        pump()
        self.assertIsNone(app._reader)

    def test_a_pinned_window_shows_the_article_of_the_page(self):
        app = self.app()
        app.click(0)
        pump(lambda: 'A whole article.' in app.said())
        self.assertNotIn('First teaser.', app.said())
        self.assertNotIn('Loading', app.said())
        self.fetch.assert_called_once_with('https://a.example/1')

    def test_a_long_article_scrolls_inside_the_screen(self):
        app = self.app()
        self.fetch.return_value = LONG * 40
        app.click(0)
        pump(lambda: 'A whole article.' in app.said())
        pump()
        adjustment = app._reader.scroller.get_vadjustment()
        self.assertGreater(adjustment.get_upper(), adjustment.get_page_size())
        self.assertLessEqual(app._reader.get_size()[1], rt.screen_geometry().height)

    def test_a_page_that_gives_less_or_nothing_leaves_the_feed_s_text_and_says_so(self):
        app = self.app()
        for answer, words in (('Cookies.', 'no more text than the feed'), (rt.ArticleError('The page could not be loaded: HTTP 403.'), 'HTTP 403')):
            self.fetch.side_effect = [answer]
            app.click(0)
            pump(lambda: words in app.said())
            self.assertIn('First teaser.', app.said())
            app.click(0)

    def test_no_page_is_downloaded_offline_or_for_a_github_commit(self):
        app = self.app(items=[item(1, link='https://github.com/o/r/commit/a')], texts={'1': 'fix: a thing'})
        app.click(0)
        self.assertIn('fix: a thing', app.said())
        self.assertNotIn('Loading', app.said())
        offline = self.app(online=False)
        offline.click(0)
        self.assertIn('Offline', offline.said())
        pump()
        self.fetch.assert_not_called()

    def test_an_answer_for_a_window_that_is_gone_is_dropped(self):
        app = self.app()
        app.click(0)
        old = app._reader
        app.click(1)
        app._article_loaded(old, 'Text of the first page.', '')
        self.assertNotIn('Text of the first page.', app.said())

    def test_open_in_browser_is_a_click_on_the_row(self):
        app = self.app()
        app.click(0)
        with mock.patch.object(rt, 'open_link') as opened:
            app._reader.bar.get_children()[0].clicked()
        opened.assert_called_once_with('https://a.example/1')
        app._remove_unread.assert_called_once_with('1')
        app.refresh_list.assert_called_once_with()
        self.assertIsNone(app._reader)

    def test_open_in_browser_on_a_saved_item_takes_it_off_read_later(self):
        app = self.app()
        app.state['read_later'] = [item(1)]
        app.click(0)
        app._reader.bar.get_children()[0].clicked()
        app.open_read_later.assert_called_once_with('1', 'https://a.example/1')
        app._remove_unread.assert_not_called()



@REAL_GTK
class TestPicturesFetchedAhead(unittest.TestCase):
    def app(self, unread, saved=(), pictures=None, texts=None, **kwargs):
        app = App(unread, texts=texts, **kwargs)
        app.state = {'unread': list(unread), 'read_later': list(saved)}
        app.item_images = {FEED: pictures or {}}
        self.addCleanup(app.popup.destroy)
        self.addCleanup(app.close_reader)
        picture = rt.GdkPixbuf.Pixbuf.new(rt.GdkPixbuf.Colorspace.RGB, False, 8, 391, 220)
        picture.fill(0x336699ff)
        screen = types.SimpleNamespace(x=0, y=0, width=1920, height=1080)
        patches = [mock.patch.object(rt, 'page_picture', return_value=''),
                   mock.patch.object(rt, 'news_picture', return_value=picture),
                   mock.patch.object(rt, 'screen_geometry', return_value=screen)]
        self.page_picture, self.news_picture, _screen = [p.start() for p in patches]
        for patch in patches:
            self.addCleanup(patch.stop)
        return app

    def fetched(self, app, count):
        app.load_pictures_ahead()
        pump(lambda: len(app.item_pictures) == count and self.page_picture.call_count + self.news_picture.call_count >= count)
        pump()

    def test_a_hover_shows_a_picture_fetched_ahead_at_once(self):
        app = self.app([item(1)], pictures={'1': 'https://a.example/1.jpg'})
        self.fetched(app, 1)
        self.news_picture.reset_mock()
        app.show_reader(item(1), pinned=False)  # no pump: it is there when the window is
        self.assertTrue(app._reader.picture.get_visible())
        self.assertEqual(app._reader.picture.get_pixbuf().get_width(), 391)
        self.news_picture.assert_not_called()

    def test_unread_and_saved_items_are_asked_once_and_gone_ones_forgotten(self):
        app = self.app([item(1), item(2)], saved=[item(3)], pictures={'1': 'https://a.example/1.jpg'})
        app.item_pictures = {'9': b'of an item that is gone'}
        self.fetched(app, 3)
        self.assertEqual(self.news_picture.call_args_list, [mock.call('https://a.example/1.jpg', 455)])
        self.assertEqual(sorted(c.args[0] for c in self.page_picture.call_args_list),
                         ['https://a.example/2', 'https://a.example/3'])
        self.assertEqual(sorted(app.item_pictures), ['1', '2', '3'])
        app.load_pictures_ahead()
        pump()
        self.assertEqual((self.news_picture.call_count, self.page_picture.call_count), (1, 2))

    def test_offline_nothing_is_fetched_and_a_held_picture_still_shows(self):
        app = self.app([item(1)], pictures={'1': 'https://a.example/1.jpg'})
        self.fetched(app, 1)
        app.online = False
        self.news_picture.reset_mock()
        app.state['unread'].append(item(2))
        app.load_pictures_ahead()
        pump()
        self.assertNotIn('2', app.item_pictures)
        self.page_picture.assert_not_called()
        app.show_reader(item(1), pinned=False)
        self.assertTrue(app._reader.picture.get_visible())

    def test_one_that_could_not_be_had_ahead_is_asked_again_at_a_hover(self):
        app = self.app([item(1)], pictures={'1': 'https://a.example/1.jpg'})
        app.item_pictures = {'1': b''}
        app.show_reader(item(1), pinned=False)
        pump(lambda: app._reader.picture.get_visible())
        self.assertTrue(app.item_pictures['1'])

    def test_only_the_rows_the_popup_lists_are_fetched_and_the_rest_as_they_move_up(self):
        app = self.app([item(n) for n in range(1, 44)])
        self.fetched(app, 40)
        self.assertEqual(self.page_picture.call_count, 40)
        app.item_pictures['43'] = b'kept while its item is held'
        app.state['unread'] = app.state['unread'][2:]  # two read: 41 and 42 move up, 43 is the third
        app.load_pictures_ahead()
        pump(lambda: self.page_picture.call_count == 42 and not app.picture_workers)
        self.assertEqual(self.page_picture.call_count, 42)
        self.assertEqual(sorted(app.item_pictures, key=int), [str(n) for n in range(3, 44)])
        self.assertEqual(app.picture_workers, 0)

    def test_no_more_threads_are_started_while_they_run(self):
        app = self.app([item(n) for n in range(1, 11)])
        with mock.patch.object(rt.threading, 'Thread') as thread:
            app.load_pictures_ahead()
            app.load_pictures_ahead()
        self.assertEqual(thread.call_count, 2)

    def test_a_hover_holds_the_picture_the_title_and_the_text_without_cutting_them(self):
        title = 'A headline long enough to take a second line in a window of this width'
        app = self.app([item(1, title=title, author='Ana Pop')], pictures={'1': 'https://a.example/1.jpg'},
                       texts={'1': 'An excerpt of a few sentences, as feeds send them. ' * 8})
        self.fetched(app, 1)
        app.show_reader(app.state['unread'][0], pinned=False)
        pump()
        adjustment = app._reader.scroller.get_vadjustment()
        self.assertGreater(adjustment.get_upper(), 400)  # more than the hover used to be
        self.assertLessEqual(adjustment.get_upper(), adjustment.get_page_size())

    def test_a_picture_with_transparency_keeps_it(self):
        for alpha in (True, False):
            picture = rt.GdkPixbuf.Pixbuf.new(rt.GdkPixbuf.Colorspace.RGB, alpha, 8, 40, 30)
            picture.fill(0)
            self.assertEqual(rt._unpacked(rt._packed(picture)).get_has_alpha(), alpha)


COMMIT_ITEM = {'id': '9', 'title': 'term: update to 1.2.1.', 'feed_url': FEED,
               'link': 'https://github.com/void-linux/void-packages/commit/' + 'a' * 40}
NOTE = {'heading': 'Changes since 1.1.5', 'text': '1.2.1\n- Shift-Enter & <more>', 'link': 'https://example.com/NEWS',
        'button': 'Open changelog'}


@REAL_GTK
class TestTheWindowOfAPackageCommit(unittest.TestCase):
    item = COMMIT_ITEM

    def app(self, note=NOTE, **kwargs):
        app = App([self.item], **kwargs)
        self.addCleanup(app.popup.destroy)
        self.addCleanup(app.close_reader)
        patches = [mock.patch.object(rt, 'NEWS_LOOKUP_DELAY_MS', 20), mock.patch.object(rt, 'open_link'),
                   mock.patch.object(rt, 'package_note', return_value=note)]
        _delay, self.open_link, self.package_note = [p.start() for p in patches]
        for patch in patches:
            self.addCleanup(patch.stop)
        return app

    def buttons(self, app):
        return [b for b in app._reader.bar.get_children() if b.get_label() == 'Open changelog']

    def test_a_resting_pointer_shows_what_is_new(self):
        app = self.app()
        app.point_at(0)
        pump(lambda: app._reader is not None and 'Changes since 1.1.5' in app.said())
        self.assertIn('Shift-Enter & <more>', app.said())
        self.package_note.assert_called_once_with('a' * 40, 'term', '1.2.1')

    def test_the_kept_window_has_a_button_that_opens_it_and_leaves_the_item_unread(self):
        app = self.app()
        app.click(0)
        pump(lambda: self.buttons(app))
        self.buttons(app)[0].clicked()
        self.open_link.assert_called_once_with('https://example.com/NEWS')
        self.assertIsNone(app._reader)
        app._remove_unread.assert_not_called()

    def test_nothing_to_add_takes_the_line_away(self):
        app = self.app(note=None)
        app.click(0)
        pump(lambda: self.package_note.called)
        pump()
        self.assertNotIn('Looking up', app.said())
        self.assertEqual(self.buttons(app), [])

    def test_offline_nothing_is_looked_up(self):
        app = self.app(online=False)
        app.click(0)
        pump()
        self.package_note.assert_not_called()
        self.assertNotIn('Looking up', app.said())

    def test_the_subject_is_not_said_again_under_the_heading(self):
        for message, shown in (('term: update to 1.2.1.', None), ('term: update to 1.2.1.\n\nFixes a crash.', 'Fixes a crash.')):
            app = self.app(texts={'9': message})
            app.click(0)
            said = app.said()
            self.assertEqual(said.count('term: update to 1.2.1.'), 1, said)
            self.assertNotIn('The feed sends no text', said)
            if shown:
                self.assertIn(shown, said)

    def test_an_answer_for_a_window_that_is_gone_is_dropped(self):
        app = self.app()
        app.click(0)
        window = app._reader
        app.close_reader()
        self.assertFalse(app._package_loaded(window, NOTE))

UPDATE_ITEM = {'id': '7', 'title': 'Update available for term', 'link': '', 'pkgname': 'term', 'version': '1.2.1_1'}


@REAL_GTK
class TestTheWindowOfAnUpdateRow(TestTheWindowOfAPackageCommit):
    item = UPDATE_ITEM

    def test_a_resting_pointer_shows_what_is_new(self):
        app = self.app()
        app.point_at(0)
        pump(lambda: app._reader is not None and 'Changes since 1.1.5' in app.said())
        self.package_note.assert_called_once_with(None, 'term', '1.2.1_1')

    def test_the_kept_window_offers_no_page_and_says_nothing_of_a_feed(self):
        app = self.app()
        app.click(0)
        pump(lambda: self.buttons(app))
        self.assertEqual([b.get_label() for b in app._reader.bar.get_children()], ['Open changelog', '\u2715'])
        self.assertNotIn('The feed sends no text', app.said())

    test_the_subject_is_not_said_again_under_the_heading = None  # an update row has no message

class TestALeftClickOnAPackageCommit(unittest.TestCase):
    class Stub:
        on_row_activated = rt.FluxTray.on_row_activated
        open_package_page = rt.FluxTray.open_package_page
        _find_click_page = rt.FluxTray._find_click_page

        def __init__(self):
            self.online = True
            for name in ('_remove_unread', 'update_icon', 'refresh_list', 'remove_read_later', 'open_read_later'):
                setattr(self, name, mock.Mock())

    def click(self, row, page='https://example.com/home'):
        """Clicks `row`; what was opened once the looking up is done."""
        stub, done = self.Stub(), []
        with mock.patch.object(rt, 'click_page', side_effect=[page]), mock.patch.object(rt, 'open_link') as opened, \
                mock.patch.object(rt.GLib, 'idle_add', side_effect=done.append), \
                mock.patch.object(rt.threading, 'Thread') as thread, mock.patch.object(rt, '_log'):
            thread.side_effect = lambda target, args, daemon: types.SimpleNamespace(start=lambda: target(*args))
            stub.on_row_activated(None, row)
            for callback in done:
                self.assertFalse(callback())  # true would open it again and again
        return stub, opened

    def test_an_unread_row_opens_what_was_found_and_leaves_the_list(self):
        row = types.SimpleNamespace(entry_id='9', link=COMMIT_ITEM['link'], news_item=COMMIT_ITEM)
        stub, opened = self.click(row)
        opened.assert_called_once_with('https://example.com/home')
        stub._remove_unread.assert_called_once_with('9')

    def test_a_saved_row_does_too(self):
        row = types.SimpleNamespace(readlater_id='9', link=COMMIT_ITEM['link'], news_item=COMMIT_ITEM)
        stub, opened = self.click(row)
        opened.assert_called_once_with('https://example.com/home')
        stub.remove_read_later.assert_called_once_with('9')
        stub.open_read_later.assert_not_called()

    def test_a_look_up_that_fails_opens_the_commit(self):
        row = types.SimpleNamespace(entry_id='9', link=COMMIT_ITEM['link'], news_item=COMMIT_ITEM)
        _stub, opened = self.click(row, page=OSError('no'))
        opened.assert_called_once_with(COMMIT_ITEM['link'])

    def test_any_other_row_opens_its_own_page_at_once(self):
        item = {'id': '1', 'title': 'a: update to 1', 'link': 'https://example.com/a'}
        _stub, opened = self.click(types.SimpleNamespace(entry_id='1', link=item['link'], news_item=item))
        opened.assert_called_once_with('https://example.com/a')

if __name__ == '__main__':
    unittest.main()
