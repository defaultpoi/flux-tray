import http.server
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from facade import rt
from helpers import TmpConfigCase


class TestFeedCheckRobustness(TmpConfigCase):
    class Stub:
        check_feeds = rt.FluxTray.check_feeds

        def __init__(self, online=True):
            self.online = online
            self.lock = rt.threading.Lock()
            self.state = {'seen': {}, 'unread': [], 'last_checked': {}}
            self.feed_validators = {}
            self.item_summaries, self.item_images = {}, {}
            self.on_new_items = mock.Mock()
            self.note_request_failure = mock.Mock()

    def test_offline_unforced_check_does_nothing(self):
        self.conf('[feeds]\nhttps://a.example/feed\n')
        stub = self.Stub(online=False)
        with mock.patch.object(rt.feedparser, 'parse') as parse, mock.patch.object(rt, 'save_state'):
            stub.check_feeds()
        parse.assert_not_called()
        self.assertEqual(stub.state['last_checked'], {})

    def test_forced_check_still_runs_offline(self):
        self.conf('[feeds]\nhttps://a.example/feed\n')
        stub = self.Stub(online=False)
        parsed = mock.Mock(bozo=False, entries=[])
        with mock.patch.object(rt.feedparser, 'parse', return_value=parsed) as parse, mock.patch.object(rt, 'save_state'):
            stub.check_feeds(force=True)
        parse.assert_called_once()

    def test_failed_fetch_is_retried_soon_not_after_a_full_interval(self):
        self.conf('[feeds]\nhttps://a.example/feed||30\n')  # 30 minute interval
        stub = self.Stub()
        failed = mock.Mock(bozo=True, entries=[])
        with mock.patch.object(rt.feedparser, 'parse', return_value=failed), \
                mock.patch.object(rt.time_module, 'time', return_value=1_000_000.0), \
                mock.patch.object(rt, 'save_state'):
            stub.check_feeds()
        due_again_in = 30 * 60 - (1_000_000.0 - stub.state['last_checked']['https://a.example/feed'])
        self.assertAlmostEqual(due_again_in, rt.FEED_RETRY_SECONDS, delta=1)

    def test_successful_fetch_counts_as_checked_now(self):
        self.conf('[feeds]\nhttps://a.example/feed\n')
        stub = self.Stub()
        ok = mock.Mock(bozo=False, entries=[])
        with mock.patch.object(rt.feedparser, 'parse', return_value=ok), \
                mock.patch.object(rt.time_module, 'time', return_value=1_000_000.0), \
                mock.patch.object(rt, 'save_state'):
            stub.check_feeds()
        self.assertEqual(stub.state['last_checked']['https://a.example/feed'], 1_000_000.0)


class TestPicturesFollowACheck(unittest.TestCase):
    def test_the_pictures_are_fetched_once_the_feeds_are_read(self):
        stub = mock.Mock()
        stub._check_lock = rt.threading.Lock()
        stub._check_lock.acquire()
        rt.FluxTray._check_feeds_guarded(stub, False)
        self.assertEqual([c[0] for c in stub.method_calls][:2], ['check_feeds', 'load_pictures_ahead'])


class TestOnlyWhatChanged(TmpConfigCase):
    """A feed that did not change answers 304 to a request that says what was read last. A real server, the real feedparser."""

    def setUp(self):
        super().setUp()
        case, self.items, self.asked, self.moved = self, ['a'], [], False

        class Feed(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if case.moved and self.path == '/feed':
                    self.send_response(301)
                    self.send_header('Location', '/now-here')
                    self.end_headers()
                    return
                tag = f'"{len(case.items)}"'
                case.asked.append(self.headers.get('If-None-Match'))
                self.send_response(304 if self.headers.get('If-None-Match') == tag else 200)
                self.send_header('ETag', tag)
                self.end_headers()
                if self.headers.get('If-None-Match') != tag:
                    entries = ''.join(f'<item><guid>{i}</guid><title>{i}</title></item>' for i in case.items)
                    self.wfile.write(f'<rss version="2.0"><channel><title>T</title>{entries}</channel></rss>'.encode())

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Feed)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f'http://127.0.0.1:{server.server_port}/feed'
        self.conf(f'[feeds]\n{self.url}\n')
        self.stub = TestFeedCheckRobustness.Stub()

    def check(self, day=0):
        with mock.patch.object(rt.time_module, 'time', return_value=time.time() + day * 24 * 3600), \
                mock.patch.object(rt, 'save_state'), mock.patch.object(rt.GLib, 'idle_add'):
            self.stub.check_feeds(force=True)

    def test_the_second_read_asks_only_for_a_change_and_no_change_is_not_a_failure(self):
        self.check()
        self.check()
        self.assertEqual(self.asked, [None, '"1"'])
        self.stub.note_request_failure.assert_not_called()
        self.assertEqual([e['title'] for e in self.stub.state['unread']], ['a'])

    def test_a_tick_with_no_feed_due_writes_nothing(self):
        self.stub.state['last_checked'] = {self.url: time.time()}
        with mock.patch.object(rt, 'save_state') as save:
            self.stub.check_feeds()
        save.assert_not_called()
        self.assertEqual(self.asked, [])

    def forgetting_time(self):
        """An item read once, then a feed unchanged for longer than a seen record is kept, then a new item."""
        self.check()
        self.stub.state['unread'] = []  # read
        for day in (16, 32, 48):
            self.check(day)
        self.items.append('b')
        self.check(49)
        return [e['title'] for e in self.stub.state['unread']]

    def test_what_an_unchanged_feed_listed_is_not_forgotten(self):
        self.assertEqual(self.forgetting_time(), ['b'])
        self.assertEqual(self.asked, [None, '"1"', '"1"', '"1"', '"1"'])

    def test_the_same_for_a_feed_that_moved(self):
        self.moved = True  # the answer then says 301, not 304
        self.assertEqual(self.forgetting_time(), ['b'])
        self.stub.note_request_failure.assert_not_called()
        self.assertEqual(self.asked, [None, '"1"', '"1"', '"1"', '"1"'])


class TestG1lineFeed(TmpConfigCase):
    """The g1line.ro news API is read by its own reader, every other address by feedparser."""
    URL = 'https://g1line.ro/api/news.php'

    class Stub:
        check_feeds = rt.FluxTray.check_feeds

        def __init__(self):
            self.online = True
            self.lock = rt.threading.Lock()
            self.state = {'seen': {}, 'unread': [], 'last_checked': {}}
            self.feed_validators = {}
            self.item_summaries, self.item_images = {}, {}
            self.item_summaries = {}
            self.on_new_items = mock.Mock()
            self.note_request_failure = mock.Mock()

    def entries(self):
        return rt.entries_from_payload({'items': [
            {'id': 2, 'source': 'CNN', 'title': 'Second', 'source_url': 'https://cnn.example.com/2',
             'summary': 'About the second.', 'region': 'Europa'},
            {'id': 1, 'source': 'AP', 'title': 'First', 'source_url': 'https://ap.example.com/1', 'summary': 'About the first.'}]})

    def check(self, stub, entries=None, **kwargs):
        self.conf(f'[feeds]\n{self.URL}|G1line\n')
        parsed = SimpleNamespace(bozo=False, entries=self.entries() if entries is None else entries, feed={'link': 'https://g1line.ro/'})
        with mock.patch.object(rt, 'fetch_json_feed', return_value=parsed) as fetch, \
                mock.patch.object(rt.feedparser, 'parse') as parse, \
                mock.patch.object(rt, 'save_state'), mock.patch.object(rt.GLib, 'idle_add'):
            stub.check_feeds(force=True, **kwargs)
        return fetch, parse

    def test_the_api_is_read_by_its_own_reader_not_by_feedparser(self):
        fetch, parse = self.check(self.Stub())
        fetch.assert_called_once_with(self.URL)
        parse.assert_not_called()

    def test_another_address_still_goes_to_feedparser(self):
        stub = self.Stub()
        self.conf('[feeds]\nhttps://a.example/feed\n')
        parsed = mock.Mock(bozo=False, entries=[])
        with mock.patch.object(rt, 'fetch_json_feed') as fetch, mock.patch.object(rt.feedparser, 'parse', return_value=parsed) as parse, \
                mock.patch.object(rt, 'save_state'):
            stub.check_feeds(force=True)
        parse.assert_called_once_with('https://a.example/feed')
        fetch.assert_not_called()

    def test_the_items_are_source_and_title_with_the_source_page_as_the_link(self):
        stub = self.Stub()
        self.check(stub)
        self.assertEqual([(i['title'], i['link'], i['tags']) for i in stub.state['unread'] if 'tags' in i],
                         [('CNN: Second', 'https://cnn.example.com/2', ['Europa'])])
        self.assertEqual({i['title']: i['link'] for i in stub.state['unread']},
                         {'CNN: Second': 'https://cnn.example.com/2', 'AP: First': 'https://ap.example.com/1'})

    def test_the_summaries_are_in_memory_and_not_in_the_state_file(self):
        stub = self.Stub()
        self.check(stub)
        by_title = {i['title']: i for i in stub.state['unread']}
        self.assertEqual(rt.item_summary(stub.item_summaries, by_title['CNN: Second']), 'About the second.')
        self.assertEqual(rt.item_summary(stub.item_summaries, by_title['AP: First']), 'About the first.')
        self.assertNotIn('About the', rt.json.dumps(stub.state))

    def test_an_item_already_seen_keeps_its_summary_and_is_not_shown_again(self):
        stub = self.Stub()
        self.check(stub)
        stub.item_summaries.clear()  # as after a restart
        self.check(stub)
        self.assertEqual(len(stub.state['unread']), 2)
        self.assertEqual(len(stub.item_summaries[self.URL]), 2)

    def test_an_item_shows_when_it_is_new_and_the_first_read_shows_every_item(self):
        stub = self.Stub()
        self.check(stub)
        self.assertEqual(len(stub.state['unread']), 2)  # no date, so nothing is "too old"
        more = self.entries() + rt.entries_from_payload({'items': [{'id': 3, 'source': 'BBC', 'title': 'Third'}]})
        self.check(stub, more)
        self.assertEqual([i['title'] for i in stub.state['unread']][0], 'BBC: Third')
        self.assertEqual(len(stub.state['unread']), 3)

    def test_an_item_still_unread_keeps_its_text_when_the_feed_no_longer_lists_it(self):
        stub = self.Stub()
        self.check(stub)
        stub.state['unread'] = [i for i in stub.state['unread'] if i['title'] == 'AP: First']  # the other was read
        self.check(stub, rt.entries_from_payload({'items': [{'id': 3, 'source': 'BBC', 'title': 'Third', 'summary': 'New.'}]}))
        self.assertEqual(sorted(stub.item_summaries[self.URL].values()), ['About the first.', 'New.'])

    def test_an_rss_feed_s_text_and_picture_are_kept_too(self):
        stub = self.Stub()
        url = 'https://a.example/feed'
        self.conf(f'[feeds]\n{url}\n')
        entry = {'title': 'T', 'link': 'https://a.example/1', 'summary': '<p>Words.</p><img src="https://a.example/1.jpg">'}
        parsed = mock.Mock(bozo=False, entries=[entry])
        with mock.patch.object(rt.feedparser, 'parse', return_value=parsed), \
                mock.patch.object(rt, 'save_state'), mock.patch.object(rt.GLib, 'idle_add'):
            stub.check_feeds(force=True)
        stored = stub.state['unread'][0]
        self.assertEqual(rt.item_summary(stub.item_summaries, stored), 'Words.')
        self.assertEqual(rt.item_summary(stub.item_images, stored), 'https://a.example/1.jpg')

    def test_a_failed_read_is_a_failed_fetch(self):
        stub = self.Stub()
        self.conf(f'[feeds]\n{self.URL}\n')
        with mock.patch.object(rt, 'fetch_json_feed', side_effect=ValueError('not a g1line news response')), \
                mock.patch.object(rt, 'save_state'):
            stub.check_feeds(force=True)
        stub.note_request_failure.assert_called_once()
        self.assertEqual(stub.state['unread'], [])
        self.assertEqual(stub.item_summaries, {})

    def test_the_feed_menu_s_website_button_goes_to_g1line(self):
        stub = self.Stub()
        self.check(stub)
        self.assertEqual(rt.feed_source_url(self.URL, stub.state['feed_links']), 'https://g1line.ro/')


class TestLiveUpdates(TmpConfigCase):
    URL = 'https://a.example/feed'

    class Stub:
        check_feeds = rt.FluxTray.check_feeds
        on_new_items = rt.FluxTray.on_new_items

        def __init__(self):
            self.online = True
            self.lock = rt.threading.Lock()
            self.state = {'seen': {}, 'unread': [], 'last_checked': {}}
            self.feed_validators = {}
            self.item_summaries, self.item_images = {}, {}
            self.note_request_failure = mock.Mock()
            self.update_icon = mock.Mock()
            self.show_popup = mock.Mock()

    def check(self, stub, entries, now):
        self.conf(f'[feeds]\n{self.URL}\n')
        parsed = mock.Mock(bozo=False, entries=entries)
        with mock.patch.object(rt.feedparser, 'parse', return_value=parsed), \
                mock.patch.object(rt.time_module, 'time', return_value=now), \
                mock.patch.object(rt, 'entry_age_seconds', return_value=0), \
                mock.patch.object(rt, 'save_state'), mock.patch.object(rt.GLib, 'idle_add') as idle:
            stub.check_feeds(force=True)
        return idle

    def entry(self, updated, title='Story'):
        return {'id': 'e1', 'title': title, 'link': 'https://a.example/1', 'updated_parsed': rt.time.gmtime(updated)}

    def test_an_edited_entry_comes_back_as_a_live_item_with_the_double_sound(self):
        stub = self.Stub()
        self.check(stub, [self.entry(1000)], now=10_000.0)
        stub.state['unread'] = []  # read
        idle = self.check(stub, [self.entry(2000, 'Story (edited)')], now=10_000.0 + rt.UPDATE_REANNOUNCE_SECONDS + 1)
        self.assertEqual([(i['title'], i['live']) for i in stub.state['unread']], [('Story (edited)', True)])
        idle.assert_any_call(stub.on_new_items, True)

    def test_an_ordinary_new_item_has_the_single_sound(self):
        stub = self.Stub()
        idle = self.check(stub, [self.entry(1000)], now=10_000.0)
        idle.assert_any_call(stub.on_new_items)
        self.assertNotIn('live', stub.state['unread'][0])

    def test_the_second_sound_is_only_for_a_live_item_that_was_really_added(self):
        stub = self.Stub()
        with mock.patch.object(rt, 'play_notification_sound') as sound, mock.patch.object(rt.GLib, 'timeout_add') as later:
            stub.on_new_items()
            stub.on_new_items(True)
        self.assertEqual(sound.call_count, 2)
        later.assert_called_once_with(300, sound)

    def test_the_single_sound_is_silent_while_mpv_is_fullscreen(self):
        stub = self.Stub()
        with mock.patch.object(rt, 'is_mpv_fullscreen', return_value=True), \
                mock.patch.object(rt, 'play_notification_sound') as sound:
            stub.on_new_items()
        sound.assert_not_called()
        stub.update_icon.assert_called_once()  # the rest of the announcement is unchanged
        stub.show_popup.assert_called_once_with(auto=True)

    def test_the_single_sound_plays_when_mpv_is_not_fullscreen(self):
        stub = self.Stub()
        with mock.patch.object(rt, 'is_mpv_fullscreen', return_value=False), \
                mock.patch.object(rt, 'play_notification_sound') as sound:
            stub.on_new_items()
        sound.assert_called_once_with()

    def test_the_double_sound_of_a_live_update_plays_over_a_fullscreen_mpv(self):
        stub = self.Stub()
        with mock.patch.object(rt, 'is_mpv_fullscreen', return_value=True), \
                mock.patch.object(rt, 'play_notification_sound') as sound, mock.patch.object(rt.GLib, 'timeout_add') as later:
            stub.on_new_items(True)
        sound.assert_called_once_with()
        later.assert_called_once_with(300, sound)

    def test_an_update_within_the_hour_is_not_announced(self):
        stub = self.Stub()
        self.check(stub, [self.entry(1000)], now=10_000.0)
        stub.state['unread'] = []
        idle = self.check(stub, [self.entry(2000)], now=10_600.0)
        self.assertEqual(stub.state['unread'], [])
        idle.assert_not_called()


class TestUnreadCap(TmpConfigCase):
    def test_oldest_unread_beyond_the_cap_are_dropped_but_stay_seen(self):
        self.conf('[feeds]\nhttps://a.example/feed\n')

        class Stub:
            check_feeds = rt.FluxTray.check_feeds

            def __init__(self):
                self.online = True
                self.lock = rt.threading.Lock()
                old = [{'id': f'old{i}', 'title': 't', 'link': '', 'feed_url': 'u'} for i in range(rt.MAX_UNREAD_ITEMS)]
                self.state = {'seen': {}, 'unread': old, 'last_checked': {}}
                self.feed_validators = {}
                self.item_summaries, self.item_images = {}, {}
                self.on_new_items = mock.Mock()
        stub = Stub()
        entries = [{'id': f'new{i}', 'title': 'x', 'link': f'l{i}'} for i in range(3)]
        parsed = mock.Mock(bozo=False, entries=entries)
        with mock.patch.object(rt.feedparser, 'parse', return_value=parsed), \
                mock.patch.object(rt, 'save_state'), mock.patch.object(rt.GLib, 'idle_add'):
            stub.check_feeds()
        unread = stub.state['unread']
        self.assertEqual(len(unread), rt.MAX_UNREAD_ITEMS)
        self.assertEqual([e['title'] for e in unread[:3]], ['x', 'x', 'x'])     # newest kept, at the front
        self.assertNotIn(f'old{rt.MAX_UNREAD_ITEMS - 1}', [e['id'] for e in unread])  # oldest dropped
        self.assertEqual(len(stub.state['seen']), 3)                             # and never resurfaces


class TestFeedMenuActions(unittest.TestCase):
    class Stub:
        _feed_menu_mute = rt.FluxTray._feed_menu_mute
        _feed_menu_open = rt.FluxTray._feed_menu_open

        def __init__(self):
            self.lock = rt.threading.Lock()
            self.state = {'unread': [
                {'id': '1', 'feed_url': 'u1', 'title': 'a', 'tags': ['sports']},
                {'id': '2', 'feed_url': 'u1', 'title': 'b', 'tags': ['news'], 'author': 'X'},
                {'id': '3', 'feed_url': 'u2', 'title': 'c', 'tags': ['sports']},
                {'id': '4', 'feed_url': 'u1', 'title': 'old item without stored tags'}]}
            self.update_icon = mock.Mock()
            self.refresh_list = mock.Mock()

    def test_muting_a_category_writes_the_rule_and_hides_matching_unread_items_of_that_feed_only(self):
        stub = self.Stub()
        popover = mock.Mock()
        with mock.patch.object(rt, 'add_feed_mute_rule', return_value=True) as add, mock.patch.object(rt, 'save_state'):
            stub._feed_menu_mute(None, popover, 'u1', 'category', 'sports')
        add.assert_called_once_with('u1', 'category', 'sports')
        popover.popdown.assert_called_once()
        self.assertEqual([e['id'] for e in stub.state['unread']], ['2', '3', '4'])
        stub.update_icon.assert_called_once()
        stub.refresh_list.assert_called_once()

    def test_muting_an_author(self):
        stub = self.Stub()
        with mock.patch.object(rt, 'add_feed_mute_rule', return_value=True), mock.patch.object(rt, 'save_state'):
            stub._feed_menu_mute(None, mock.Mock(), 'u1', 'author', 'X')
        self.assertEqual([e['id'] for e in stub.state['unread']], ['1', '3', '4'])

    def test_nothing_changes_when_the_rule_could_not_be_added(self):
        stub = self.Stub()
        with mock.patch.object(rt, 'add_feed_mute_rule', return_value=False):
            stub._feed_menu_mute(None, mock.Mock(), 'u1', 'category', 'sports')
        self.assertEqual(len(stub.state['unread']), 4)
        stub.refresh_list.assert_not_called()

    def test_open_closes_the_menu_and_opens_the_url(self):
        popover = mock.Mock()
        with mock.patch.object(rt.webbrowser, 'open') as opened:
            self.Stub()._feed_menu_open(None, popover, 'https://x.example/')
        popover.popdown.assert_called_once()
        opened.assert_called_once_with('https://x.example/')


class TestSaveForLater(unittest.TestCase):
    class Stub:
        save_for_later = rt.FluxTray.save_for_later
        on_save_clicked = rt.FluxTray.on_save_clicked
        remove_read_later = rt.FluxTray.remove_read_later
        on_read_later_remove_clicked = rt.FluxTray.on_read_later_remove_clicked
        open_read_later = rt.FluxTray.open_read_later
        _note_undo = rt.FluxTray._note_undo
        undo_dismissal = rt.FluxTray.undo_dismissal
        _undo = ()

        def __init__(self, read_later=()):
            self.lock = rt.threading.Lock()
            self.state = {'unread': [
                {'id': '1', 'title': 'one', 'link': 'l1', 'feed_url': 'u'},
                {'id': '2', 'title': 'two', 'link': 'l2', 'feed_url': 'u', 'tags': ['x'], 'author': 'A'},
                {'id': '3', 'title': 'three', 'link': 'l3', 'feed_url': 'u'}],
                'read_later': list(read_later)}
            self.update_icon = mock.Mock()
            self.refresh_list = mock.Mock()

    def save(self, stub, ids, now=100.0):
        with mock.patch.object(rt, 'save_state') as save, mock.patch.object(rt.time_module, 'time', return_value=now):
            stub.save_for_later(ids)
        return save

    def test_a_saved_item_leaves_unread_and_joins_read_later_with_its_details(self):
        stub = self.Stub()
        save = self.save(stub, ['2'])
        self.assertEqual([e['id'] for e in stub.state['unread']], ['1', '3'])
        saved = stub.state['read_later']
        self.assertEqual([e['id'] for e in saved], ['2'])
        self.assertEqual((saved[0]['tags'], saved[0]['author'], saved[0]['saved']), (['x'], 'A', 100.0))
        save.assert_called_once_with(stub.state)
        stub.update_icon.assert_called_once()
        stub.refresh_list.assert_called_once()

    def test_the_icon_in_front_of_an_item_saves_that_item(self):
        stub = self.Stub()
        with mock.patch.object(rt, 'save_state'):
            stub.on_save_clicked(None, '3')
        self.assertEqual([e['id'] for e in stub.state['read_later']], ['3'])

    def test_several_items_keep_their_order_and_go_in_front_of_older_saves(self):
        stub = self.Stub(read_later=[{'id': '0', 'title': 'old', 'link': 'l0', 'saved': 1.0}])
        self.save(stub, ['3', '1'])
        self.assertEqual([e['id'] for e in stub.state['read_later']], ['1', '3', '0'])  # unread order, newest first

    def test_an_item_that_is_already_saved_is_only_taken_off_unread(self):
        stub = self.Stub(read_later=[{'id': '1', 'title': 'one', 'link': 'l1', 'saved': 1.0}])
        self.save(stub, ['1'])
        self.assertEqual([e['id'] for e in stub.state['read_later']], ['1'])
        self.assertEqual(stub.state['read_later'][0]['saved'], 1.0)
        self.assertEqual([e['id'] for e in stub.state['unread']], ['2', '3'])

    def test_unknown_ids_change_nothing(self):
        stub = self.Stub()
        self.save(stub, ['nope'])
        self.assertEqual(len(stub.state['unread']), 3)
        self.assertEqual(stub.state['read_later'], [])

    def test_removing_a_saved_item_takes_it_off_the_list_only(self):
        stub = self.Stub(read_later=[{'id': 'a', 'title': 'A', 'link': 'la'}, {'id': 'b', 'title': 'B', 'link': 'lb'}])
        with mock.patch.object(rt, 'save_state') as save:
            stub.on_read_later_remove_clicked(None, 'a')
        self.assertEqual([e['id'] for e in stub.state['read_later']], ['b'])
        self.assertEqual(len(stub.state['unread']), 3)
        save.assert_called_once()
        stub.refresh_list.assert_called_once()

    def test_opening_a_saved_item_removes_it_and_opens_its_link(self):
        stub = self.Stub(read_later=[{'id': 'a', 'title': 'A', 'link': 'https://x.example/la'}])
        with mock.patch.object(rt, 'save_state'), mock.patch.object(rt.webbrowser, 'open') as opened:
            stub.open_read_later('a', 'https://x.example/la')
        self.assertEqual(stub.state['read_later'], [])
        opened.assert_called_once_with('https://x.example/la')


class TestBringingBack(unittest.TestCase):
    """What Backspace puts back (ui/keys.py): the stories last dismissed or saved."""

    def setUp(self):
        patcher = mock.patch.object(rt, 'save_state')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.stub = TestSaveForLater.Stub(read_later=[{'id': 'a', 'title': 'A', 'link': 'la'}])

    def ids(self):
        return [[e['id'] for e in self.stub.state[name]] for name in ('unread', 'read_later')]

    def test_saves_and_removals_come_back_latest_first_to_their_places(self):
        self.stub.on_save_clicked(None, '2')
        self.stub.on_read_later_remove_clicked(None, 'a')
        self.assertEqual(self.ids(), [['1', '3'], ['2']])
        self.assertEqual(self.stub.undo_dismissal(), 'a')
        self.assertEqual(self.ids(), [['1', '3'], ['2', 'a']])
        self.assertEqual(self.stub.undo_dismissal(), '2')
        self.assertEqual(self.ids(), [['1', '2', '3'], ['a']])
        self.assertIsNone(self.stub.undo_dismissal())

    def test_a_save_that_was_opened_since_is_passed_over(self):
        self.stub.on_read_later_remove_clicked(None, 'a')
        self.stub.on_save_clicked(None, '2')
        with mock.patch.object(rt, 'open_link'):
            self.stub.open_read_later('2', 'l2')
        self.assertEqual(self.stub.undo_dismissal(), 'a')
        self.assertEqual(self.ids(), [['1', '3'], ['a']])

    def test_only_the_last_twenty_are_kept(self):
        self.stub.state['unread'] = [{'id': str(n)} for n in range(25)]
        for n in range(25):
            self.stub._note_undo('unread', str(n))
            self.stub.state['unread'].pop(0)
        back = []
        while (item_id := self.stub.undo_dismissal()) is not None:
            back.append(item_id)
        self.assertEqual(back, [str(n) for n in range(24, 4, -1)])


class TestOpenAllAsTabs(unittest.TestCase):
    class Stub:
        _feed_menu_open_all = rt.FluxTray._feed_menu_open_all
        _open_tabs = staticmethod(rt.FluxTray._open_tabs)

        def __init__(self):
            self.lock = rt.threading.Lock()
            self.state = {'unread': [
                {'id': '1', 'feed_url': 'u1', 'title': 'a', 'link': 'https://x/1'},
                {'id': '2', 'feed_url': 'u2', 'title': 'b', 'link': 'https://x/2'},
                {'id': '3', 'feed_url': 'u1', 'title': 'c', 'link': 'https://x/3'},
                {'id': '4', 'feed_url': 'u1', 'title': 'd', 'link': ''}]}
            self.update_icon = mock.Mock()
            self.refresh_list = mock.Mock()

    def open_all(self, stub, feed='u1'):
        popover = mock.Mock()
        with mock.patch.object(rt, 'save_state') as save, mock.patch.object(rt.threading, 'Thread') as thread:
            stub._feed_menu_open_all(None, popover, feed)
        return popover, save, thread

    def test_every_unread_item_of_that_feed_is_opened_in_the_background_in_order(self):
        stub = self.Stub()
        popover, _, thread = self.open_all(stub)
        popover.popdown.assert_called_once()
        thread.assert_called_once_with(target=stub._open_tabs, args=(['https://x/1', 'https://x/3'],), daemon=True)
        thread.return_value.start.assert_called_once()

    def test_opened_items_count_as_read_and_other_feeds_are_untouched(self):
        stub = self.Stub()
        _, save, _ = self.open_all(stub)
        self.assertEqual([e['id'] for e in stub.state['unread']], ['2'])  # the link-less one counts as read too
        save.assert_called_once_with(stub.state)
        stub.update_icon.assert_called_once()
        stub.refresh_list.assert_called_once()

    def test_a_feed_with_nothing_to_open_starts_no_thread(self):
        stub = self.Stub()
        stub.state['unread'] = [{'id': '4', 'feed_url': 'u1', 'title': 'd', 'link': ''}]
        _, _, thread = self.open_all(stub)
        thread.assert_not_called()

    def test_tabs_are_opened_one_after_another_with_a_short_pause(self):
        events = []
        with mock.patch.object(rt.webbrowser, 'open_new_tab', side_effect=lambda l: events.append(('tab', l))), \
                mock.patch.object(rt.time_module, 'sleep', side_effect=lambda s: events.append(('sleep', s))):
            rt.FluxTray._open_tabs(['https://x.example/a', 'https://x.example/b'])
        self.assertEqual(events, [('tab', 'https://x.example/a'), ('sleep', rt.OPEN_TABS_DELAY_SECONDS),
                                  ('tab', 'https://x.example/b'), ('sleep', rt.OPEN_TABS_DELAY_SECONDS)])

    def test_a_link_that_is_not_a_web_address_is_skipped_without_a_pause(self):
        events = []
        with mock.patch.object(rt.webbrowser, 'open_new_tab', side_effect=lambda l: events.append(('tab', l))), \
                mock.patch.object(rt.time_module, 'sleep', side_effect=lambda s: events.append(('sleep', s))):
            rt.FluxTray._open_tabs(['file:///etc/passwd', 'https://x.example/b'])
        self.assertEqual(events, [('tab', 'https://x.example/b'), ('sleep', rt.OPEN_TABS_DELAY_SECONDS)])


class TestOpenAllReadLater(unittest.TestCase):
    class Stub:
        open_all_read_later = rt.FluxTray.open_all_read_later
        _open_tabs = staticmethod(rt.FluxTray._open_tabs)

        def __init__(self, read_later=None):
            self.lock = rt.threading.Lock()
            self.state = {
                'unread': [{'id': 'u1', 'feed_url': 'f', 'title': 'unread', 'link': 'https://x/u1'}],
                'read_later': [
                    {'id': '1', 'title': 'a', 'link': 'https://x/1'},
                    {'id': '2', 'title': 'b', 'link': ''},
                    {'id': '3', 'title': 'c', 'link': 'https://x/3'}] if read_later is None else read_later}
            self.refresh_list = mock.Mock()

    def click(self, stub):
        with mock.patch.object(rt, 'save_state') as save, mock.patch.object(rt.threading, 'Thread') as thread:
            stub.open_all_read_later()
        return save, thread

    def test_every_saved_item_is_opened_as_a_tab_in_the_background_in_list_order(self):
        stub = self.Stub()
        _, thread = self.click(stub)
        thread.assert_called_once_with(target=stub._open_tabs, args=(['https://x/1', 'https://x/3'],), daemon=True)
        thread.return_value.start.assert_called_once()

    def test_opened_items_leave_the_list_as_opening_one_does_and_unread_news_is_untouched(self):
        stub = self.Stub()
        save, _ = self.click(stub)
        self.assertEqual(stub.state['read_later'], [])  # the link-less item leaves too
        self.assertEqual([e['id'] for e in stub.state['unread']], ['u1'])
        save.assert_called_once_with(stub.state)
        stub.refresh_list.assert_called_once()

    def test_an_empty_list_starts_no_thread(self):
        stub = self.Stub(read_later=[])
        _, thread = self.click(stub)
        thread.assert_not_called()

    def test_the_tabs_are_new_browser_tabs(self):
        events = []
        with mock.patch.object(rt.webbrowser, 'open_new_tab', side_effect=lambda l: events.append(l)), \
                mock.patch.object(rt.time_module, 'sleep'):
            rt.FluxTray._open_tabs(['https://x.example/a', 'https://x.example/b'])
        self.assertEqual(events, ['https://x.example/a', 'https://x.example/b'])


class TestFeedMenuReadLater(unittest.TestCase):
    class Stub:
        _feed_menu_later = rt.FluxTray._feed_menu_later
        save_for_later = mock.Mock()

        def __init__(self):
            self.lock = rt.threading.Lock()
            self.state = {'unread': [
                {'id': '1', 'feed_url': 'u1', 'title': 'a', 'tags': ['sports']},
                {'id': '2', 'feed_url': 'u1', 'title': 'b', 'tags': ['news'], 'author': 'X'},
                {'id': '3', 'feed_url': 'u2', 'title': 'c', 'tags': ['sports']},
                {'id': '4', 'feed_url': 'u1', 'title': 'no stored tags'}]}
            self.save_for_later = mock.Mock()

    def choose(self, stub, field, value, added=True):
        popover = mock.Mock()
        with mock.patch.object(rt, 'add_feed_readlater_rule', return_value=added) as add:
            stub._feed_menu_later(None, popover, 'u1', field, value)
        return popover, add

    def test_choosing_a_category_writes_the_rule_and_files_the_matching_unread_items_of_that_feed(self):
        stub = self.Stub()
        popover, add = self.choose(stub, 'category', 'sports')
        add.assert_called_once_with('u1', 'category', 'sports')
        popover.popdown.assert_called_once()
        stub.save_for_later.assert_called_once_with(['1'])  # not feed u2's item

    def test_choosing_an_author(self):
        stub = self.Stub()
        self.choose(stub, 'author', 'X')
        stub.save_for_later.assert_called_once_with(['2'])

    def test_a_rule_that_was_already_there_still_files_what_matches_now(self):
        stub = self.Stub()
        self.choose(stub, 'category', 'sports', added=False)
        stub.save_for_later.assert_called_once_with(['1'])

    def test_nothing_matching_files_nothing(self):
        stub = self.Stub()
        self.choose(stub, 'category', 'cooking')
        stub.save_for_later.assert_not_called()

    def test_matching_ignores_case_like_the_rules_do(self):
        stub = self.Stub()
        self.choose(stub, 'category', 'SPORTS')
        stub.save_for_later.assert_called_once_with(['1'])


class TestFeedMenuLayout(unittest.TestCase):
    class Stub:
        _show_feed_menu = rt.FluxTray._show_feed_menu
        _feed_menu_room = rt.FluxTray._feed_menu_room

        def __init__(self, online=True):
            self.online = online
            self.popup = None  # no window to measure: the menu takes its default room
            self.lock = rt.threading.Lock()
            self.state = {'unread': [
                {'id': '1', 'feed_url': 'u1', 'title': 'a', 'link': 'l1', 'tags': ['Sports'], 'author': 'Ana'},
                {'id': '2', 'feed_url': 'u1', 'title': 'b', 'link': 'l2', 'tags': ['Sports', 'News']},
                {'id': '3', 'feed_url': 'u2', 'title': 'c', 'link': 'l3', 'tags': ['Other']}],
                'feed_links': {'u1': 'https://site.example/'}}
            self.on_launcher_closed = mock.Mock()
            for name in ('_feed_menu_open_all', '_feed_menu_open', '_feed_menu_mute', '_feed_menu_later'):
                setattr(self, name, mock.Mock(name=name))

    def build(self, stub):
        buttons, labels = [], []

        def make_button(label=None):
            button = mock.MagicMock()
            button.text = label
            buttons.append(button)
            return button

        def make_label(label=None):
            lab = mock.MagicMock()
            lab.text = label
            lab.set_text.side_effect = lambda text: setattr(lab, 'text', text)
            lab.set_markup.side_effect = lambda text: setattr(lab, 'text', text)
            labels.append(lab)
            return lab

        boxes = []

        def make_box(orientation=None, spacing=0):
            box = mock.MagicMock()
            box.orientation = orientation
            boxes.append(box)
            return box

        gtk = mock.MagicMock()
        gtk.Button.side_effect = make_button
        gtk.Label.side_effect = make_label
        gtk.Box.side_effect = make_box
        gtk.boxes = boxes
        row = mock.Mock(header_feed_url='u1')
        row.get_allocation.return_value = mock.Mock(x=0, height=20)
        with mock.patch.object(rt, 'Gtk', gtk), mock.patch.object(rt, 'Gdk', mock.MagicMock()):
            stub._show_feed_menu(row, mock.Mock(x=5.0))
        return buttons, labels, gtk

    def test_the_menu_starts_with_open_all_counting_that_feeds_unread_items(self):
        stub = self.Stub()
        buttons, _, _ = self.build(stub)
        first = buttons[0]
        self.assertEqual(first.text, 'Open all 2 as tabs')
        first.set_sensitive.assert_called_with(True)
        args = first.connect.call_args[0]
        self.assertEqual((args[0], args[1], args[3]), ('clicked', stub._feed_menu_open_all, 'u1'))

    def test_the_count_follows_the_unread_items_of_that_feed(self):
        stub = self.Stub()
        stub.state['unread'] = stub.state['unread'][:1]
        buttons, _, _ = self.build(stub)
        self.assertEqual(buttons[0].text, 'Open all 1 as tabs')

    def test_open_all_is_disabled_offline_or_with_nothing_to_open(self):
        buttons, _, _ = self.build(self.Stub(online=False))
        buttons[0].set_sensitive.assert_called_with(False)
        stub = self.Stub()
        stub.state['unread'] = [e for e in stub.state['unread'] if e['feed_url'] != 'u1']
        buttons, _, _ = self.build(stub)
        self.assertEqual(buttons[0].text, 'Open all 0 as tabs')
        buttons[0].set_sensitive.assert_called_with(False)

    def test_website_and_xml_stay_in_the_menu(self):
        stub = self.Stub()
        buttons, _, _ = self.build(stub)
        self.assertEqual([b.text for b in buttons[1:3]], ['Website', 'XML'])
        self.assertEqual(buttons[1].connect.call_args[0][3], 'https://site.example/')
        self.assertEqual(buttons[2].connect.call_args[0][3], 'u1')

    def test_every_category_and_author_has_a_mute_and_a_later_button(self):
        stub = self.Stub()
        buttons, labels, _ = self.build(stub)
        texts = [b.text for b in buttons[3:]]
        self.assertEqual(texts, ['Mute', 'Later'] * 3)  # Sports, News, Ana
        names = [l.text for l in labels if l.text and '(' in l.text]
        self.assertEqual(sorted(names), ['Ana (1)', 'News (1)', 'Sports (2)'])

    def test_the_buttons_call_the_right_handlers_with_the_field_and_name(self):
        stub = self.Stub()
        buttons, labels, _ = self.build(stub)
        mutes = [b for b in buttons if b.text == 'Mute']
        laters = [b for b in buttons if b.text == 'Later']
        for button, handler in [(b, stub._feed_menu_mute) for b in mutes] + [(b, stub._feed_menu_later) for b in laters]:
            args = button.connect.call_args[0]
            self.assertEqual(args[0], 'clicked')
            self.assertIs(args[1], handler)
            self.assertEqual(args[3], 'u1')
        called = {(b.connect.call_args[0][4], b.connect.call_args[0][5]) for b in laters}
        self.assertEqual(called, {('category', 'Sports'), ('category', 'News'), ('author', 'Ana')})

    def test_other_feeds_terms_are_not_offered(self):
        stub = self.Stub()
        _, labels, _ = self.build(stub)
        self.assertFalse([l for l in labels if l.text and 'Other' in l.text])

    def test_a_feed_without_categories_or_authors_says_so(self):
        stub = self.Stub()
        stub.state['unread'] = [{'id': '9', 'feed_url': 'u1', 'title': 'z', 'link': 'l'}]
        buttons, labels, _ = self.build(stub)
        self.assertEqual(len([l for l in labels if l.text == 'none among the unread items']), 2)
        self.assertEqual([b.text for b in buttons[3:]], [])

    def test_the_three_open_actions_share_one_row_to_keep_the_menu_short(self):
        stub = self.Stub()
        buttons, _, gtk = self.build(stub)
        horizontal = [b for b in gtk.boxes if b.orientation == gtk.Orientation.HORIZONTAL]
        action_row = horizontal[0]  # the first horizontal box is the row of open actions
        packed = [call.args[0] for call in action_row.pack_start.call_args_list]
        self.assertEqual(packed, buttons[:3])

    def test_menu_text_is_forced_dark_because_the_menu_sits_on_a_white_scroller(self):
        stub = self.Stub()
        _, labels, _ = self.build(stub)
        text_labels = [l for l in labels if l.text and ('(' in l.text or 'Categories' in l.text or 'Authors' in l.text)]
        self.assertTrue(text_labels)
        for label in text_labels:
            label.get_style_context.return_value.add_class.assert_called_with('menu-text')

    def test_the_menu_is_opened(self):
        stub = self.Stub()
        _, _, gtk = self.build(stub)
        gtk.Popover.new.return_value.popup.assert_called_once()


class TestFeedMenuRoom(unittest.TestCase):
    class Stub:
        _feed_menu_room = rt.FluxTray._feed_menu_room

        def __init__(self, window_height=400):
            self.popup = mock.MagicMock()
            self.popup.get_allocated_height.return_value = window_height

    def row(self, top, height=30):
        row = mock.Mock()
        row.translate_coordinates.return_value = (0, top)
        row.get_allocation.return_value = mock.Mock(height=height)
        return row

    def test_a_title_near_the_top_opens_downwards_with_the_room_left_below_it(self):
        position, height = self.Stub(window_height=400)._feed_menu_room(self.row(top=40))
        self.assertEqual(position, rt.Gtk.PositionType.BOTTOM)
        self.assertEqual(height, 280)  # 400 - 70 - 30 = 300, capped at the usual maximum

    def test_little_room_below_means_a_smaller_scrolling_menu(self):
        position, height = self.Stub(window_height=250)._feed_menu_room(self.row(top=40))
        self.assertEqual(position, rt.Gtk.PositionType.BOTTOM)
        self.assertEqual(height, 250 - 70 - rt.FEED_MENU_EDGE_PX)

    def test_a_title_near_the_bottom_opens_upwards(self):
        position, height = self.Stub(window_height=400)._feed_menu_room(self.row(top=300))
        self.assertEqual(position, rt.Gtk.PositionType.TOP)
        self.assertEqual(height, 270)  # 300 - 30

    def test_the_menu_is_never_squeezed_below_a_minimum(self):
        _, height = self.Stub(window_height=100)._feed_menu_room(self.row(top=40))
        self.assertEqual(height, rt.FEED_MENU_MIN_HEIGHT_PX)

    def test_without_a_popup_or_a_position_the_default_applies(self):
        stub = self.Stub()
        stub.popup = None
        self.assertEqual(stub._feed_menu_room(self.row(top=40)), (rt.Gtk.PositionType.BOTTOM, rt.FEED_MENU_MAX_HEIGHT_PX))
        stub = self.Stub()
        row = self.row(top=40)
        row.translate_coordinates.return_value = None
        self.assertEqual(stub._feed_menu_room(row), (rt.Gtk.PositionType.BOTTOM, rt.FEED_MENU_MAX_HEIGHT_PX))

    def test_the_menu_uses_the_position_and_height_it_was_given(self):
        stub = TestFeedMenuLayout.Stub()
        stub._feed_menu_room = lambda row: ('the-side', 123)
        gtk = mock.MagicMock()
        row = mock.Mock(header_feed_url='u1')
        row.get_allocation.return_value = mock.Mock(x=0, height=20)
        with mock.patch.object(rt, 'Gtk', gtk), mock.patch.object(rt, 'Gdk', mock.MagicMock()):
            stub._show_feed_menu(row, mock.Mock(x=5.0))
        gtk.Popover.new.return_value.set_position.assert_called_once_with('the-side')
        gtk.ScrolledWindow.return_value.set_max_content_height.assert_called_once_with(123)


if __name__ == '__main__':
    unittest.main()
