import gc
import os
import shutil
import tempfile
import threading
import unittest
import weakref
from unittest import mock

from facade import rt
from helpers import isolate_media_caches, TmpConfigCase


URL = 'https://archive.org/details/show'
POD = 'https://example.com/pod.xml'
POD2 = 'https://example.com/pod2.xml'


def ep(episode_id, number=None, date='', title=None):
    return {'id': episode_id, 'title': title or f'Show S01E0{number or 1} {episode_id}', 'date': date or f'2020-01-0{number or 1}',
            'season': 1 if number else None, 'episode': number}


def entry_with(*episodes, watched=(), new=(), files=None, title='Show', last=None):
    entry = rt.new_media_entry()
    entry.update(title=title, baselined=True, episodes=list(episodes), known=[e['id'] for e in episodes],
                 watched=list(watched), new=list(new), files=dict(files or {}), last_watched=last)
    return entry


class FakeDriver:
    """What the registry hands the mixin: a name, a default order, listing, and the
    optional resolve and download."""

    def __init__(self, name, order, download=None, resolve=None):
        self.name, self.order, self.download, self.resolve = name, order, download, resolve
        self.list_episodes = mock.Mock(return_value=(name, []))


class FakeRegistry:
    def __init__(self):
        self.by_source = {URL: FakeDriver('archive', 'oldest'), POD: FakeDriver('feed', 'newest')}
        self.by_episode_name = {}
        self.refreshed = 0
        self.discovery = []
        self.finding = []
        self.errors = {}

    def refresh(self):
        self.refreshed += 1

    def listing(self, source, result):
        driver = self.by_source[source]
        if isinstance(result, Exception):
            driver.list_episodes = mock.Mock(side_effect=result)
        else:
            driver.list_episodes = mock.Mock(return_value=result)

    def driver_for(self, source):
        if source not in self.by_source:
            raise rt.NoDriver(f'no source handler for {source}')
        return self.by_source[source], source

    def driver_of(self, episode):
        name = episode.get('driver') or ('archive' if str(episode.get('kind', '')).startswith('archive') else 'feed')
        for driver in self.by_source.values():
            if driver.name == name:
                return driver
        raise rt.NoDriver(f'the {name} source plugin is not loaded')

    def discovery_plugins(self):
        return self.discovery

    def finders(self):
        return self.finding


class Stub:
    _effective_order = rt.FluxTray._effective_order
    _check_media_guarded = rt.FluxTray._check_media_guarded
    start_media_check = rt.FluxTray.start_media_check
    watch_media_config = rt.FluxTray.watch_media_config
    _on_media_config_event = rt.FluxTray._on_media_config_event
    _media_config_changed = rt.FluxTray._media_config_changed
    _file_size = staticmethod(rt.FluxTray._file_size)
    _check_media = rt.FluxTray._check_media
    _media_file_ready = staticmethod(rt.FluxTray._media_file_ready)
    _plan_media_downloads = rt.FluxTray._plan_media_downloads
    _enqueue_media = rt.FluxTray._enqueue_media
    _media_worker = rt.FluxTray._media_worker
    _cleanup_partial_files = rt.FluxTray._cleanup_partial_files
    _media_display_name = rt.FluxTray._media_display_name
    _download_media_episode = rt.FluxTray._download_media_episode
    _media_source_order = rt.FluxTray._media_source_order
    on_media_row_clicked = rt.FluxTray.on_media_row_clicked
    _on_media_played = rt.FluxTray._on_media_played
    _follow_media_playback = rt.FluxTray._follow_media_playback
    mark_media_watched = rt.FluxTray.mark_media_watched
    media_source_urls = rt.FluxTray.media_source_urls
    podcast_source_urls = rt.FluxTray.podcast_source_urls
    _shown_media_urls = rt.FluxTray._shown_media_urls
    _podcast_set = rt.FluxTray._podcast_set
    _on_podcasts_new = rt.FluxTray._on_podcasts_new
    _refresh_media_accordions = rt.FluxTray._refresh_media_accordions
    build_media_row = rt.FluxTray.build_media_row
    _update_media_row = rt.FluxTray._update_media_row
    _refresh_media_rows = rt.FluxTray._refresh_media_rows
    _consumed_media_sources = rt.FluxTray._consumed_media_sources
    remove_consumed_media = rt.FluxTray.remove_consumed_media
    _media_menu_remove = rt.FluxTray._media_menu_remove
    _remove_sources = rt.FluxTray._remove_sources
    _remove_dynamic_source = rt.FluxTray._remove_dynamic_source
    _cancel_source_downloads = rt.FluxTray._cancel_source_downloads
    _drop_media_sources = rt.FluxTray._drop_media_sources
    _set_media_resume = rt.FluxTray._set_media_resume
    mark_media_unwatched = rt.FluxTray.mark_media_unwatched
    _schedule_movie_removal = rt.FluxTray._schedule_movie_removal
    _trash_source_files = rt.FluxTray._trash_source_files
    _trash_episode_files = rt.FluxTray._trash_episode_files
    remove_due_movies = rt.FluxTray.remove_due_movies
    _prune_watched_files = rt.FluxTray._prune_watched_files
    _is_discovery_url = rt.FluxTray._is_discovery_url
    get_discovery_items = rt.FluxTray.get_discovery_items
    get_dismissed_items = rt.FluxTray.get_dismissed_items
    _on_discovery_row_activated = rt.FluxTray._on_discovery_row_activated
    start_discovery_fetch = rt.FluxTray.start_discovery_fetch
    _fetch_discovery_guarded = rt.FluxTray._fetch_discovery_guarded
    _fetch_discovery_bg = rt.FluxTray._fetch_discovery_bg
    _discovery_seen = rt.FluxTray._discovery_seen
    _dismiss_discovery = rt.FluxTray._dismiss_discovery
    _sync_discovery_ids = rt.FluxTray._sync_discovery_ids
    _discovery_refresh = rt.FluxTray._discovery_refresh
    _on_discovery_dismiss = rt.FluxTray._on_discovery_dismiss
    _on_discovery_row_activated = rt.FluxTray._on_discovery_row_activated
    _cached_metadata_of = staticmethod(rt.FluxTray._cached_metadata_of)
    _media_menu_remove_dynamic = rt.FluxTray._media_menu_remove_dynamic
    _add_discovered_source = rt.FluxTray._add_discovered_source
    _read_discovery_plugins = rt.FluxTray._read_discovery_plugins
    _read_discovery_sources = rt.FluxTray._read_discovery_sources
    _enrich_discovery = rt.FluxTray._enrich_discovery
    _watch_title = rt.FluxTray._watch_title
    _stop_watching = rt.FluxTray._stop_watching
    _set_series_start = rt.FluxTray._set_series_start
    _replan_after_start = rt.FluxTray._replan_after_start
    _stop_tracking = rt.FluxTray._stop_tracking
    track_item_count = rt.FluxTray.track_item_count
    _cancel_source_downloads = rt.FluxTray._cancel_source_downloads
    _forget_watch_of = rt.FluxTray._forget_watch_of
    _search_watched = rt.FluxTray._search_watched
    _release_lost_sources = rt.FluxTray._release_lost_sources
    _watching_items = rt.FluxTray._watching_items
    discovery_source_urls = rt.FluxTray.discovery_source_urls
    _is_movie = rt.FluxTray._is_movie
    _movie_sources = rt.FluxTray._movie_sources
    _has_something_to_watch = rt.FluxTray._has_something_to_watch
    _on_media_row_enter = rt.FluxTray._on_media_row_enter
    _on_media_row_leave = rt.FluxTray._on_media_row_leave
    _invalidate_discovery_cache = rt.FluxTray._invalidate_discovery_cache
    _get_discovery_items_cached = rt.FluxTray._get_discovery_items_cached

    def __init__(self):
        self.media = {'sources': {}, 'watch': {}}
        self.media_status = {}
        self.media_errors = {}
        self.media_registry = FakeRegistry()
        self._media_request_lock = threading.Lock()
        self._media_checking = False
        self._media_pending_all = False
        self._media_pending = set()
        self._media_known_sources = set()
        self._media_config_monitor = None
        self._media_config_timer = None
        self._media_data_lock = threading.Lock()
        self._media_queue_lock = threading.Lock()
        self._media_queue = []
        self._media_current = None
        self._media_worker_running = False
        self._media_cancel = set()
        self._discovery_items_cache = None
        self._media_session = None
        self.popup = mock.MagicMock()
        self.popup.get_visible.return_value = False
        self.listbox = mock.MagicMock()
        self.note_request_failure = mock.Mock()
        self.on_new_items = mock.Mock()
        self.refresh_list = mock.Mock()
        self.lock = threading.Lock()
        self.state = {}
        self._media_header_row = None


def run_idle(idle):
    """Runs what was handed to GLib.idle_add (a list of (function, args)), as the main loop would; returns the
    mock that stood for the notification sound, to be asked whether it played."""
    queued, idle[:] = list(idle), []
    with mock.patch.object(rt, 'play_notification_sound') as sound:
        for f, a in queued:
            f(*a)
    return sound


class MediaCase(unittest.TestCase):
    def setUp(self):
        isolate_media_caches(self)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.sources = [(URL, None, None)]
        self.settings = {'path': self.dir, 'interval': 3600, 'ahead': 2, 'behind': None, 'grace': 24 * 3600,
                         'sleep': 0, 'screen': None}
        self.movies = set()  # the sources marked `movie` in the config
        self.idle = []
        for name, value in (('load_media_sources', mock.Mock(side_effect=lambda: list(self.sources))),
                            ('load_media_movies', mock.Mock(side_effect=lambda: set(self.movies))),
                            ('load_media_settings', mock.Mock(side_effect=lambda: dict(self.settings))),
                            ('save_media', mock.Mock()),
                            ('load_media_cache', mock.Mock(return_value={})),
                            ('get_all_cached_items', mock.Mock(return_value=[]))):
            patcher = mock.patch.object(rt, name, value)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(rt.GLib, 'idle_add', side_effect=lambda f, *a: self.idle.append((f, a)))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(rt.GLib, 'markup_escape_text',
                                    side_effect=lambda t: t.replace('&', '&amp;').replace('<', '&lt;'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def queued(self, stub, name):
        return [a for f, a in self.idle if f == getattr(stub, name)]

    def run_idle(self):
        return run_idle(self.idle)

    def touch(self, name):
        path = os.path.join(self.dir, name)
        with open(path, 'w') as f:
            f.write('x')
        return path


class TestMediaRowView(unittest.TestCase):
    def setUp(self):
        isolate_media_caches(self)

    def view(self, entry, order='oldest', downloaded=False, status=None, name='Show'):
        return rt.media_row_view(name, entry, order, downloaded, status, is_playing=False)

    def test_the_row_of_a_paused_source_says_it_is_no_longer_followed(self):
        entry = entry_with(ep('a', 1), ep('b', 2))
        self.assertNotIn('no longer followed', self.view(entry)[3])
        self.assertIn('no longer followed', self.view(dict(entry, paused=True))[3])

    def test_the_tooltip_is_escaped_markup_and_needs_no_gtk(self):
        entry = entry_with(ep('a', 1), ep('b', 2), watched=['a'], last={'id': 'a', 'title': 'Tom & <Jerry>'})
        tooltip = self.view(entry, name='Show')[3]
        self.assertIn('Last watched: Tom &amp; &lt;Jerry&gt;', tooltip)
        self.assertNotIn('<Jerry>', tooltip)

    def test_the_tooltip_has_no_title_details_the_popover_with_the_poster_shows_them(self):
        entry = entry_with(ep('a', 1, title='Pilot'))
        meta = {'title': 'Show', 'year': '2020', 'imdb_rating': 8.0, 'genre': 'Drama', 'overview': 'A plot.', 'total_episodes': 30}
        with mock.patch.object(rt, 'get_cached_metadata', return_value=meta):
            name, text, stats, tooltip, color = self.view(entry)
        self.assertEqual(tooltip.split('\n'), [text, 'Click to download', '1 unwatched'])  # what the row cannot say itself
        for detail in ('Show (2020)', 'IMDb', 'Drama', 'A plot.'):
            self.assertNotIn(detail, tooltip)
        self.assertEqual(text, 'S01E01/30 Pilot')  # the total of episodes still comes from the metadata

    def test_a_ready_episode(self):
        entry = entry_with(ep('a', 1), ep('b', 2))
        self.assertEqual(self.view(entry, downloaded=True)[:3], ('Show', 'S01E01 a', 'ready'))
        self.assertEqual(self.view(entry, downloaded=True)[4], 'ready')

    def test_the_next_episode_is_the_first_unwatched_in_order(self):
        entry = entry_with(ep('a', 1), ep('b', 2), watched=['a'])
        self.assertEqual(self.view(entry)[1], 'S01E02 b')
        newest = entry_with(ep('a', 1), ep('b', 2), watched=['b'])
        self.assertEqual(self.view(newest, order='newest')[1], 'S01E01 a')

    def test_the_title_is_cleaned_of_the_series_name_and_number(self):
        entry = entry_with(ep('x', 1, title='Show S01E01 Pilot'))
        self.assertEqual(self.view(entry)[1], 'S01E01 Pilot')
        self.assertEqual(self.view(entry, name='My Name')[1], 'S01E01 Pilot')  # the feed's own title is cut too

    def test_an_episode_without_a_number_shows_its_date(self):
        entry = entry_with(ep('p', None, date='2025-09-03', title='Pod episode 3'))
        self.assertEqual(self.view(entry)[1], '2025-09-03 Pod episode 3')

    def test_one_that_is_not_on_disk(self):
        _, _, stats, tooltip, color = self.view(entry_with(ep('a', 1)))
        self.assertEqual((stats, color), ('not downloaded', 'idle'))
        self.assertIn('Click to download', tooltip)

    def test_progress(self):
        _, _, stats, tooltip, color = self.view(entry_with(ep('a', 1)), status={'state': 'downloading', 'percent': 43})
        self.assertEqual((stats, color), ('43%', 'busy'))
        self.assertIn('Downloading', tooltip)

    def test_queued(self):
        _, _, stats, _t, color = self.view(entry_with(ep('a', 1)), status={'state': 'queued'})
        self.assertEqual((stats, color), ('queued', 'busy'))

    def test_a_failure_shows_why_in_the_tooltip(self):
        _, _, stats, tooltip, color = self.view(entry_with(ep('a', 1)), status={'state': 'failed', 'error': 'HTTP Error 503'})
        self.assertEqual((stats, color), ('failed', 'failed'))
        self.assertIn('HTTP Error 503', tooltip)

    def test_a_failure_without_a_message_is_still_explained(self):
        self.assertIn('unknown error', self.view(entry_with(ep('a', 1)), status={'state': 'failed'})[3])

    def test_new_episodes_are_counted_after_the_status(self):
        entry = entry_with(ep('a', 1), ep('b', 2), ep('c', 3), new=['b', 'c'])
        self.assertEqual(self.view(entry, downloaded=True)[2], 'ready - 2 new')
        self.assertEqual(self.view(entry, status={'state': 'downloading', 'percent': 5})[2], '5% - 2 new')

    def test_watched_new_episodes_are_not_counted(self):
        entry = entry_with(ep('a', 1), ep('b', 2), new=['b'], watched=['b'])
        self.assertEqual(self.view(entry, downloaded=True)[2], 'ready')

    def test_everything_watched(self):
        entry = entry_with(ep('a', 1), watched=['a'], last={'id': 'a', 'title': 'Pilot'})
        name, text, stats, tooltip, color = self.view(entry)
        self.assertEqual((text, stats, color), ('all watched', '', 'idle'))
        self.assertEqual(tooltip, 'Last watched: Pilot')

    def test_new_episodes_are_still_counted_when_nothing_is_left_to_watch(self):
        entry = entry_with(ep('a', 1), watched=['a'], new=['a'])
        self.assertEqual(self.view(entry)[2], '')  # watched ones are not new

    def test_a_source_with_no_episodes(self):
        self.assertEqual(self.view(entry_with())[1:3], ('no episodes yet', ''))

    def test_a_source_that_cannot_be_read_shows_why_and_offers_a_retry(self):
        name, text, stats, tooltip, color = rt.media_row_view('Show', entry_with(), 'oldest', False, None, 'yt-dlp is not installed', is_playing=False)
        self.assertEqual((text, stats, color), ('cannot be read', '', 'failed'))
        self.assertEqual(tooltip.split('\n'), ['yt-dlp is not installed', 'Click to try again'])

    def test_a_source_with_episodes_that_failed_its_last_check_keeps_its_row_and_notes_it(self):
        entry = entry_with(ep('a', 1))
        _, text, stats, tooltip, color = rt.media_row_view('Show', entry, 'oldest', True, None, 'OSError: offline', is_playing=False)
        self.assertEqual((text, stats, color), ('S01E01 a', 'ready', 'ready'))
        self.assertIn('Last check failed: OSError: offline', tooltip)

    def test_the_error_is_in_the_tooltip_when_everything_is_watched_too(self):
        entry = entry_with(ep('a', 1), watched=['a'])
        self.assertEqual(rt.media_row_view('Show', entry, 'oldest', False, None, 'x', is_playing=False)[3], 'Last check failed: x')

    def test_the_tooltip_has_the_episode_the_hint_the_count_and_the_last_watched(self):
        entry = entry_with(ep('a', 1), ep('b', 2), ep('c', 3), watched=['a'], last={'id': 'a', 'title': 'A title'})
        tooltip = self.view(entry, downloaded=True)[3]
        self.assertEqual(tooltip.split('\n'), ['S01E02 b', 'Click to play', '2 unwatched', 'Last watched: A title'])

    def test_a_last_watched_without_a_title_shows_its_id(self):
        entry = entry_with(ep('a', 1), watched=['a'], last={'id': 'a', 'title': ''})
        self.assertEqual(self.view(entry)[3], 'Last watched: a')


class TestChecking(MediaCase):
    def check(self, stub, **listings):
        """Runs a check with the listings given as {source url: result} on the fake drivers."""
        for source, result in listings.items():
            stub.media_registry.listing(source, result)
        stub._check_media()

    def test_the_first_check_sets_the_baseline_and_announces_nothing(self):
        stub = Stub()
        stub._plan_media_downloads = mock.Mock()
        stub.media_registry.listing(URL, ('Show', [ep('a', 1), ep('b', 2)]))
        stub._check_media()
        entry = stub.media['sources'][URL]
        self.assertTrue(entry['baselined'])
        self.assertEqual(entry['watched'], [])  # the archive driver's default is a series: from the start
        self.assertEqual(len(self.queued(stub, '_refresh_media_rows')), 1)
        stub._plan_media_downloads.assert_called_once_with()
        self.save_media.assert_called_with(stub.media)
        self.assertEqual(stub.media_registry.refreshed, 1)  # plugins are looked at before every check

    def test_a_feed_is_a_podcast_and_starts_at_its_latest(self):
        self.sources = [(POD, 'Pod', None)]
        stub = Stub()
        stub._plan_media_downloads = mock.Mock()
        stub.media_registry.listing(POD, ('Pod', [ep('a', 1), ep('b', 2), ep('c', 3)]))
        stub._check_media()
        self.assertEqual(sorted(stub.media['sources'][POD]['watched']), ['a', 'b'])

    def test_the_configured_order_wins_over_the_drivers(self):
        self.sources = [(POD, 'Pod', 'oldest')]
        stub = Stub()
        stub._plan_media_downloads = mock.Mock()
        stub.media_registry.listing(POD, ('Pod', [ep('a', 1), ep('b', 2)]))
        stub._check_media()
        self.assertEqual(stub.media['sources'][POD]['watched'], [])

    def test_a_new_episode_makes_no_sound_and_opens_no_popup(self):
        stub = Stub()
        stub._plan_media_downloads = mock.Mock()
        stub.media['sources'][URL] = entry_with(ep('a', 1))
        stub.media_registry.listing(URL, ('Show', [ep('a', 1), ep('b', 2)]))
        stub._check_media()
        self.assertEqual(stub.media['sources'][URL]['new'], ['b'])
        self.assertEqual(len(self.queued(stub, '_refresh_media_rows')), 1)  # its row is brought up to date, quietly
        self.run_idle().assert_not_called()
        stub.on_new_items.assert_not_called()  # which is what plays the sound and opens the popup

    def test_a_new_podcast_episode_is_announced_by_a_sound_alone(self):
        self.sources = [(POD, 'Pod', None)]
        stub = Stub()
        stub._plan_media_downloads = mock.Mock()
        stub.media['sources'][POD] = entry_with(ep('a', 1))
        stub.media_registry.listing(POD, ('Pod', [ep('a', 1), ep('b', 2)]))
        stub._check_media()
        self.assertEqual(stub.media['sources'][POD]['new'], ['b'])
        self.assertEqual(len(self.queued(stub, '_on_podcasts_new')), 1)
        self.assertEqual(self.queued(stub, '_refresh_media_rows'), [])
        self.run_idle().assert_called_once_with()
        stub.on_new_items.assert_not_called()  # a podcast never opens the popup

    def test_a_series_episode_stays_silent_when_a_podcast_has_one_too(self):
        self.sources = [(URL, None, None), (POD, 'Pod', None)]
        stub = Stub()
        stub._plan_media_downloads = mock.Mock()
        stub.media['sources'][URL] = entry_with(ep('a', 1))
        stub.media['sources'][POD] = entry_with(ep('a', 1))
        stub.media_registry.listing(URL, ('Show', [ep('a', 1), ep('b', 2)]))
        stub.media_registry.listing(POD, ('Pod', [ep('a', 1), ep('b', 2)]))
        stub._check_media()
        self.assertEqual(len(self.queued(stub, '_on_podcasts_new')), 1)
        self.run_idle().assert_called_once_with()  # the podcast's sound, once; the series adds none
        stub.on_new_items.assert_not_called()

    ADDED = 'fsonline_one:https://fsonline.one/film/show-2024'

    def with_added_source(self):
        """A stub with one source of the config and one that a click added, each with its own driver."""
        stub = Stub()
        stub._plan_media_downloads = mock.Mock()
        stub._search_watched = mock.Mock()
        stub.media['sources'][URL] = entry_with(ep('a', 1))
        stub.media['sources'][self.ADDED] = entry_with(ep('x', 1), title='Added')
        stub.media_registry.by_source[self.ADDED] = FakeDriver('fsonline_one', 'newest')
        return stub

    def test_a_paused_source_is_not_read_any_more_but_is_still_there_to_watch(self):
        stub = self.with_added_source()
        stub.media['sources'][self.ADDED]['paused'] = True
        stub.media_registry.listing(URL, ('Show', [ep('a', 1)]))
        stub.media_registry.listing(self.ADDED, ('Added', [ep('x', 1), ep('y', 2)]))
        stub._check_media()
        stub.media_registry.by_source[self.ADDED].list_episodes.assert_not_called()
        self.assertEqual([e['id'] for e in stub.media['sources'][self.ADDED]['episodes']], ['x'])  # what it had is kept
        self.assertIn(self.ADDED, stub.media_source_urls())

    def test_a_source_added_by_a_click_is_read_again_at_every_full_check(self):
        # it is monitored: a new episode of a series that was clicked is found, not only the first at the click
        stub = self.with_added_source()
        stub.media_registry.listing(URL, ('Show', [ep('a', 1)]))
        stub.media_registry.listing(self.ADDED, ('Added', [ep('x', 1), ep('y', 2)]))
        stub._check_media()
        self.assertEqual(stub.media['sources'][self.ADDED]['new'], ['y'])
        self.assertEqual(len(self.queued(stub, '_refresh_media_rows')), 1)

    def test_a_source_added_by_a_click_goes_by_the_drivers_order_not_a_configured_one(self):
        stub = self.with_added_source()
        stub.media_registry.listing(URL, ('Show', [ep('a', 1)]))
        stub.media_registry.listing(self.ADDED, ('Added', [ep('x', 1)]))
        with mock.patch.object(rt, 'merge_episodes', wraps=rt.merge_episodes) as merge:
            stub._check_media()
        orders = {call.args[0] is stub.media['sources'][self.ADDED]: call.args[3] for call in merge.call_args_list}
        self.assertEqual(orders[True], 'newest')

    def test_a_check_of_particular_sources_reads_those_only(self):
        stub = self.with_added_source()
        stub.media_registry.listing(URL, ('Show', [ep('a', 1)]))
        stub.media_registry.listing(self.ADDED, ('Added', [ep('x', 1)]))
        stub._check_media(only=[self.ADDED])
        stub.media_registry.by_source[self.ADDED].list_episodes.assert_called_once()
        stub.media_registry.by_source[URL].list_episodes.assert_not_called()

    def test_a_source_is_read_outside_the_media_lock(self):
        # the network under the lock would hold up everything that shows the list
        stub = self.with_added_source()
        held = []
        for source in (URL, self.ADDED):
            stub.media_registry.listing(source, ('T', [ep('a', 1)]))
            original = stub.media_registry.by_source[source].list_episodes
            stub.media_registry.by_source[source].list_episodes = mock.Mock(
                side_effect=lambda target, original=original: (held.append(stub._media_data_lock.locked()), original(target))[1])
        stub._check_media()
        self.assertEqual(held, [False, False])

    def test_an_added_source_whose_plugin_is_gone_says_so_and_the_others_go_on(self):
        stub = self.with_added_source()
        del stub.media_registry.by_source[self.ADDED]
        stub.media_registry.listing(URL, ('Show', [ep('a', 1)]))
        stub._check_media()
        self.assertIn(self.ADDED, stub.media_errors)
        self.assertNotIn(URL, stub.media_errors)

    def test_discovery_rows_are_never_read_as_sources(self):
        stub = self.with_added_source()
        stub.media['sources']['discovery:imdb:tt1'] = rt.new_media_entry()
        stub.media_registry.listing(URL, ('Show', [ep('a', 1)]))
        stub.media_registry.listing(self.ADDED, ('Added', [ep('x', 1)]))
        stub._check_media()
        self.assertNotIn('discovery:imdb:tt1', stub.media_errors)

    def test_a_source_that_cannot_be_read_keeps_what_is_known_and_the_others_go_on(self):
        self.sources = [(URL, None, None), (POD, None, None)]
        stub = Stub()
        stub._plan_media_downloads = mock.Mock()
        old = entry_with(ep('a', 1))
        stub.media['sources'][URL] = old
        stub.media_registry.listing(URL, OSError('offline'))
        stub.media_registry.listing(POD, ('Pod', [ep('p', 1)]))
        stub._check_media()
        stub.note_request_failure.assert_called_once_with()  # a network error may mean the connection is down
        self.assertIs(stub.media['sources'][URL], old)
        self.assertEqual(old['episodes'], [ep('a', 1)])
        self.assertIn(POD, stub.media['sources'])
        self.assertEqual(stub.media_errors, {URL: 'OSError: offline'})
        stub._plan_media_downloads.assert_called_once_with()

    def test_a_drivers_own_complaint_is_shown_as_it_is_and_is_not_a_network_failure(self):
        stub = Stub()
        stub._plan_media_downloads = mock.Mock()
        stub.media_registry.listing(URL, ValueError('yt-dlp is not installed (sudo xbps-install yt-dlp)'))
        stub._check_media()
        self.assertEqual(stub.media_errors, {URL: 'yt-dlp is not installed (sudo xbps-install yt-dlp)'})
        stub.note_request_failure.assert_not_called()

    def test_a_bug_in_a_plugin_is_shown_with_its_kind(self):
        stub = Stub()
        stub._plan_media_downloads = mock.Mock()
        stub.media_registry.listing(URL, KeyError('episodes'))
        stub._check_media()
        self.assertEqual(stub.media_errors[URL], "KeyError: 'episodes'")

    def test_a_source_nobody_handles_says_so(self):
        self.sources = [('ftp://example.com/x', None, None)]
        stub = Stub()
        stub._plan_media_downloads = mock.Mock()
        stub._check_media()
        self.assertEqual(stub.media_errors, {'ftp://example.com/x': 'no source handler for ftp://example.com/x'})
        stub.note_request_failure.assert_not_called()

    def test_a_source_that_reads_again_loses_its_error(self):
        stub = Stub()
        stub._plan_media_downloads = mock.Mock()
        stub.media_errors[URL] = 'old problem'
        stub.media_registry.listing(URL, ('Show', [ep('a', 1)]))
        stub._check_media()
        self.assertNotIn(URL, stub.media_errors)

    def test_removed_sources_are_not_read(self):
        self.sources = []
        stub = Stub()
        stub._plan_media_downloads = mock.Mock()
        stub._check_media()
        for driver in stub.media_registry.by_source.values():
            driver.list_episodes.assert_not_called()

    def test_a_full_check_is_skipped_while_another_is_running(self):
        stub = Stub()
        stub._media_checking = True
        with mock.patch.object(rt.threading, 'Thread') as thread:
            stub.start_media_check()
        thread.assert_not_called()
        self.assertFalse(stub._media_pending_all)  # skipped, not queued: the periodic tick does not pile up

    def test_a_check_runs_in_a_thread(self):
        stub = Stub()
        with mock.patch.object(rt.threading, 'Thread') as thread:
            stub.start_media_check()
        self.assertEqual(thread.call_args.kwargs['target'], stub._check_media_guarded)
        thread.return_value.start.assert_called_once_with()
        self.assertTrue(stub._media_checking)
        self.assertTrue(stub._media_pending_all)

    def test_a_check_of_given_sources_is_queued_behind_the_one_running(self):
        stub = Stub()
        stub._media_checking = True
        with mock.patch.object(rt.threading, 'Thread') as thread:
            stub.start_media_check(only=['https://new.example/a'])
            stub.start_media_check(only=['https://new.example/b'])
        thread.assert_not_called()
        self.assertEqual(stub._media_pending, {'https://new.example/a', 'https://new.example/b'})

    def test_a_check_of_given_sources_starts_when_none_is_running(self):
        stub = Stub()
        with mock.patch.object(rt.threading, 'Thread') as thread:
            stub.start_media_check(only=['https://new.example/a'])
        thread.return_value.start.assert_called_once_with()
        self.assertEqual(stub._media_pending, {'https://new.example/a'})
        self.assertFalse(stub._media_pending_all)

    def test_the_thread_runs_what_was_asked_for_and_then_stops(self):
        stub = Stub()
        stub._media_checking = True
        stub._media_pending_all = True
        stub._check_media = mock.Mock()
        stub._check_media_guarded()
        stub._check_media.assert_called_once_with(None)
        self.assertFalse(stub._media_checking)
        self.assertEqual((stub._media_pending, stub._media_pending_all), (set(), False))

    def test_a_request_that_arrives_during_a_check_is_run_right_after_it(self):
        stub = Stub()
        stub._media_checking = True
        stub._media_pending_all = True
        calls = []

        def check(only):
            calls.append(only)
            if len(calls) == 1:
                stub.start_media_check(only=['https://new.example/a'])  # added while the first check runs
        stub._check_media = check
        stub._check_media_guarded()
        self.assertEqual(calls, [None, {'https://new.example/a'}])
        self.assertFalse(stub._media_checking)

    def test_a_full_request_wins_over_queued_sources(self):
        stub = Stub()
        stub._media_checking = True
        stub._media_pending_all = True
        stub._media_pending = {'https://new.example/a'}
        stub._check_media = mock.Mock()
        stub._check_media_guarded()
        stub._check_media.assert_called_once_with(None)  # everything includes it

    def test_a_check_that_blows_up_lets_the_next_one_start(self):
        stub = Stub()
        stub._media_checking = True
        stub._media_pending_all = True
        stub._check_media = mock.Mock(side_effect=RuntimeError('boom'))
        with self.assertRaises(RuntimeError):
            stub._check_media_guarded()
        self.assertFalse(stub._media_checking)
        with mock.patch.object(rt.threading, 'Thread') as thread:
            stub.start_media_check()
        thread.return_value.start.assert_called_once_with()

    def test_only_the_asked_for_sources_are_read(self):
        self.sources = [(URL, None, None), (POD, None, None)]
        stub = Stub()
        stub._plan_media_downloads = mock.Mock()
        stub.media_registry.listing(URL, ('Show', [ep('a', 1)]))
        stub.media_registry.listing(POD, ('Pod', [ep('p', 1)]))
        stub._check_media(only={POD})
        stub.media_registry.by_source[URL].list_episodes.assert_not_called()
        self.assertEqual(list(stub.media['sources']), [POD])
        stub._plan_media_downloads.assert_called_once_with()

    def test_a_new_podcast_episode_plays_the_sound_and_does_not_open_a_closed_popup(self):
        stub = Stub()
        stub._refresh_media_rows = mock.Mock()
        with mock.patch.object(rt, 'play_notification_sound') as sound:
            self.assertFalse(stub._on_podcasts_new())
        sound.assert_called_once_with()
        stub.on_new_items.assert_not_called()
        stub._refresh_media_rows.assert_not_called()

    def test_with_the_popup_open_a_podcast_episode_sounds_and_the_rows_update(self):
        stub = Stub()
        stub.popup.get_visible.return_value = True
        stub._refresh_media_rows = mock.Mock()
        with mock.patch.object(rt, 'play_notification_sound') as sound:
            stub._on_podcasts_new()
        sound.assert_called_once_with()
        stub._refresh_media_rows.assert_called_once_with()
        stub.on_new_items.assert_not_called()


class TestDescribeError(unittest.TestCase):
    def test_a_message_from_a_driver_is_kept(self):
        self.assertEqual(rt.describe_media_error(ValueError('could not read x')), 'could not read x')
        self.assertEqual(rt.describe_media_error(rt.NoDriver('no source handler for y')), 'no source handler for y')

    def test_other_errors_name_their_kind(self):
        self.assertEqual(rt.describe_media_error(OSError('boom')), 'OSError: boom')
        self.assertEqual(rt.describe_media_error(TimeoutError()), 'TimeoutError')

    def test_an_empty_value_error_still_says_something(self):
        self.assertEqual(rt.describe_media_error(ValueError()), 'ValueError')

    def test_long_messages_are_cut(self):
        self.assertEqual(len(rt.describe_media_error(ValueError('x' * 1000))), 300)


class TestConfigWatcher(MediaCase):
    def test_it_remembers_the_sources_and_watches_the_config_file(self):
        self.sources = [(URL, None, None), (POD, None, None)]
        stub = Stub()
        with mock.patch.object(rt, 'Gio') as gio:
            stub.watch_media_config()
        self.assertEqual(stub._media_known_sources, {URL, POD})
        gio.File.new_for_path.assert_called_once_with(rt.CONFIG_FILE)
        monitor = gio.File.new_for_path.return_value.monitor_file.return_value
        monitor.connect.assert_called_once_with('changed', stub._on_media_config_event)
        self.assertIs(stub._media_config_monitor, monitor)  # kept, or it would stop

    def test_without_file_monitoring_nothing_breaks(self):
        stub = Stub()
        with mock.patch.object(rt, 'Gio') as gio, mock.patch.object(rt.GLib, 'Error', Exception):
            gio.File.new_for_path.return_value.monitor_file.side_effect = Exception('no inotify')
            stub.watch_media_config()
        self.assertIsNone(stub._media_config_monitor)
        self.assertEqual(stub._media_known_sources, {URL})

    def test_a_burst_of_events_is_one_reaction(self):
        stub = Stub()
        with mock.patch.object(rt.GLib, 'timeout_add', side_effect=[11, 12, 13]) as add, \
                mock.patch.object(rt.GLib, 'source_remove') as remove:
            for _ in range(3):
                stub._on_media_config_event(None, None, None, None)
        self.assertEqual(add.call_count, 3)
        add.assert_called_with(rt.MEDIA_CONFIG_DEBOUNCE_MS, stub._media_config_changed)
        self.assertEqual([c.args[0] for c in remove.call_args_list], [11, 12])  # each cancelled the one before
        self.assertEqual(stub._media_config_timer, 13)

    def test_a_new_source_is_checked_at_once_and_only_it(self):
        self.sources = [(URL, None, None), (POD, 'Pod', None)]
        stub = Stub()
        stub._media_known_sources = {URL}
        stub.start_media_check = mock.Mock()
        stub._plan_media_downloads = mock.Mock()
        self.assertFalse(stub._media_config_changed())
        stub.start_media_check.assert_called_once_with(only=[POD])
        self.assertEqual(stub._media_known_sources, {URL, POD})
        stub._plan_media_downloads.assert_not_called()

    def test_several_new_sources_are_checked_together(self):
        self.sources = [(URL, None, None), (POD, None, None), ('yt-dlp:https://v.example/x', None, None)]
        stub = Stub()
        stub._media_known_sources = {URL}
        stub.start_media_check = mock.Mock()
        stub._media_config_changed()
        stub.start_media_check.assert_called_once_with(only=[POD, 'yt-dlp:https://v.example/x'])

    def test_a_change_that_adds_no_source_updates_what_is_shown_and_downloaded(self):
        self.sources = [(URL, 'A new name', 'newest')]
        stub = Stub()
        stub._media_known_sources = {URL}
        stub.start_media_check = mock.Mock()
        stub._plan_media_downloads = mock.Mock()
        stub._refresh_media_rows = mock.Mock()
        stub._media_config_changed()
        stub.start_media_check.assert_not_called()
        stub._plan_media_downloads.assert_called_once_with()
        stub._refresh_media_rows.assert_called_once_with()

    def test_removing_a_source_checks_nothing_and_adding_it_back_does(self):
        stub = Stub()
        stub._media_known_sources = {URL, POD}
        stub.start_media_check = mock.Mock()
        stub._plan_media_downloads = mock.Mock()
        stub._refresh_media_rows = mock.Mock()
        stub._media_config_changed()  # only URL is left
        stub.start_media_check.assert_not_called()
        self.assertEqual(stub._media_known_sources, {URL})
        self.sources = [(URL, None, None), (POD, None, None)]
        stub._media_config_changed()
        stub.start_media_check.assert_called_once_with(only=[POD])

    def test_a_config_that_could_not_be_read_for_a_moment_is_not_a_new_source_later(self):
        stub = Stub()
        stub._media_known_sources = {URL}
        stub.start_media_check = mock.Mock()
        stub._plan_media_downloads = mock.Mock()
        stub._refresh_media_rows = mock.Mock()
        self.sources = []  # half-written file
        stub._media_config_changed()
        self.sources = [(URL, None, None)]
        stub._media_config_changed()
        stub.start_media_check.assert_called_once_with(only=[URL])  # checked again, which is harmless


class TestWatchingWhileItDownloads(MediaCase):
    def stub(self, status, size=3_000_000, *episodes):
        stub = Stub()
        stub.media['sources'][URL] = entry_with(*(episodes or (ep('a', 1),)))
        stub.media_status[(URL, 'a')] = status
        stub._enqueue_media = mock.Mock()
        stub._file_size = lambda path: size
        return stub

    DOWNLOADING = {'state': 'downloading', 'percent': 30, 'part': '/v/Show/Show - S01E01 - a.ts.part', 'length': 2501}

    def test_a_row_that_is_downloading_plays_the_partial_file_measured_against_the_playlist(self):
        stub = self.stub(dict(self.DOWNLOADING))
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(URL)
        self.assertEqual(play.call_args.args[0], '/v/Show/Show - S01E01 - a.ts.part')
        self.assertEqual(play.call_args.kwargs['total_seconds'], 2501)
        stub.popup.hide.assert_called_once_with()
        stub._enqueue_media.assert_not_called()  # the download carries on
        play.call_args.kwargs['on_finished'](95.0, 5.0)
        self.assertEqual(self.queued(stub, '_on_media_played'), [(URL, 'a', 95.0, 5.0, {}, None)])

    def test_with_too_little_downloaded_the_click_does_nothing(self):
        stub = self.stub(dict(self.DOWNLOADING), size=400_000)
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(URL)
        play.assert_not_called()
        stub._enqueue_media.assert_not_called()

    def test_without_a_length_it_plays_but_does_not_track(self):
        stub = self.stub({'state': 'downloading', 'percent': 0, 'part': '/v/x.ts.part'})
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(URL)
        play.assert_called_once()
        self.assertIsNone(play.call_args.kwargs['on_finished'])  # mpv's own length for a growing file would mislead
        self.assertIsNone(play.call_args.kwargs['total_seconds'])

    def test_a_download_that_cannot_be_watched_still_just_waits(self):
        stub = self.stub({'state': 'downloading', 'percent': 30})  # a plain file, or an mp4
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(URL)
        play.assert_not_called()
        stub._enqueue_media.assert_not_called()

    def test_a_queued_one_is_not_playable(self):
        stub = self.stub({'state': 'queued'})
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(URL)
        play.assert_not_called()

    def test_a_finished_download_plays_the_finished_file_as_before(self):
        path = self.touch('a.ts')
        stub = Stub()
        stub.media['sources'][URL] = entry_with(ep('a', 1), files={'a': {'video': path, 'subs': []}})
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(URL)
        self.assertEqual(play.call_args.args[0], path)
        self.assertIsNone(play.call_args.kwargs['total_seconds'])
        self.assertIsNotNone(play.call_args.kwargs['on_finished'])

    def test_the_row_says_it_can_be_watched(self):
        entry = entry_with(ep('a', 1))
        view = rt.media_row_view('Show', entry, 'oldest', False, dict(self.DOWNLOADING), is_playing=False)
        self.assertEqual(view[2], '30%')
        self.assertIn('Click to watch while it downloads', view[3])
        plain = rt.media_row_view('Show', entry, 'oldest', False, {'state': 'downloading', 'percent': 30}, is_playing=False)
        self.assertNotIn('Click to watch', plain[3])  # ("unwatched" is in there, so the whole word is not the test)
        self.assertIn('Downloading', plain[3])

    def test_the_download_publishes_its_partial_file_and_the_length_for_hls_only(self):
        stub = Stub()
        stub.media['sources'][URL] = entry_with(dict(ep('a', 1), driver='archive'))
        seen = []

        def fake_download(paths, files, progress=None, cancelled=None, screen=None):
            seen.append(dict(stub.media_status[(URL, 'a')]))
            progress(10, 100)
            seen.append(dict(stub.media_status[(URL, 'a')]))
            return {'video': paths['video'], 'subs': []}
        for url, ext, expect_part in (('https://cdn.example/x/master.m3u8?t=1', '.ts', True), ('https://cdn.example/x/index.m3u8', '.mkv', True),
                                      ('https://cdn.example/x/index.m3u8', '.mp4', False), ('https://cdn.example/x/video.mp4', '.mp4', False)):
            seen.clear()
            files = {'video': {'url': url, 'ext': ext}, 'subs': []}
            stub.media_registry.by_source[URL].resolve = lambda e, f=files: f
            with mock.patch.object(rt, 'download_episode', side_effect=fake_download):
                stub._download_media_episode(URL, 'a')
            has_part = 'part' in seen[0]
            self.assertEqual(has_part, expect_part, (url, ext))
            if expect_part:
                self.assertTrue(seen[0]['part'].endswith(ext + '.part'))
                self.assertEqual(seen[1]['length'], 100)
            else:
                self.assertNotIn('length', seen[1])


class TestMeasuringTheScreen(MediaCase):
    def test_the_monitor_is_measured_at_the_start_and_again_when_monitors_change(self):
        stub = Stub()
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
        stub = Stub()
        stub._measure_screen = rt.FluxTray._measure_screen.__get__(stub)
        with mock.patch.object(rt, 'primary_monitor_size', return_value=None), mock.patch.object(rt, 'remember_screen_size') as remember, \
                mock.patch.object(rt.Gdk.Screen, 'get_default', return_value=None):
            stub._measure_screen()
        remember.assert_called_once_with(None)


class TestPeriodicCheck(MediaCase):
    def test_it_checks_and_rearms_with_the_interval_now_in_the_config(self):
        stub = Stub()
        stub.start_media_check = mock.Mock()
        self.settings['interval'] = 1800
        with mock.patch.object(rt.GLib, 'timeout_add_seconds') as timer:
            self.assertFalse(stub_periodic(stub))
        stub.start_media_check.assert_called_once_with()
        timer.assert_called_once_with(1800, stub.periodic_media_check)

    def test_the_first_check_waits_for_the_network_without_blocking(self):
        stub = Stub()
        stub.start_media_check = mock.Mock()
        with mock.patch.object(rt, 'run_when_online') as run, mock.patch.object(rt, 'is_online') as probe:
            self.assertFalse(rt.FluxTray.initial_media_check(stub))
        run.assert_called_once_with(stub.start_media_check)
        probe.assert_not_called()


def stub_periodic(stub):
    stub.periodic_media_check = rt.FluxTray.periodic_media_check.__get__(stub)
    return stub.periodic_media_check()


class TestEffectiveOrder(MediaCase):
    def test_the_configured_order_wins(self):
        stub = Stub()
        self.assertEqual(stub._effective_order(URL, 'newest'), 'newest')
        self.assertEqual(stub._effective_order(POD, 'oldest'), 'oldest')

    def test_otherwise_the_drivers_default_applies(self):
        stub = Stub()
        self.assertEqual(stub._effective_order(URL, None), 'oldest')
        self.assertEqual(stub._effective_order(POD, None), 'newest')
        self.assertEqual(stub._effective_order(URL, 'sideways'), 'oldest')

    def test_a_source_nobody_handles_is_read_as_a_podcast(self):
        self.assertEqual(Stub()._effective_order('ftp://x', None), 'newest')

    def test_the_source_order_looks_up_the_configured_one(self):
        self.sources = [(URL, None, 'newest'), (POD, None, None)]
        stub = Stub()
        self.assertEqual(stub._media_source_order(URL), 'newest')
        self.assertEqual(stub._media_source_order(POD), 'newest')


class TestPlanning(MediaCase):
    def stub(self, entry, url=URL):
        stub = Stub()
        stub.media['sources'][url] = entry
        stub._enqueue_media = mock.Mock()
        return stub

    def test_the_next_unwatched_episodes_up_to_ahead_are_wanted(self):
        stub = self.stub(entry_with(ep('a', 1), ep('b', 2), ep('c', 3), ep('d', 4), watched=['a']))
        stub._plan_media_downloads()
        stub._enqueue_media.assert_called_once_with([(URL, 'b'), (URL, 'c')])

    def test_episodes_already_on_disk_are_not_wanted_again(self):
        path = self.touch('a.mp4')
        stub = self.stub(entry_with(ep('a', 1), ep('b', 2), ep('c', 3), files={'a': {'video': path, 'subs': []}}))
        stub._plan_media_downloads()
        stub._enqueue_media.assert_called_once_with([(URL, 'b')])  # ahead counts the one on disk

    def test_a_file_that_was_deleted_is_wanted_again(self):
        stub = self.stub(entry_with(ep('a', 1), files={'a': {'video': os.path.join(self.dir, 'gone.mp4'), 'subs': []}}))
        stub._plan_media_downloads()
        stub._enqueue_media.assert_called_once_with([(URL, 'a')])

    ADDED = 'fsonline_one:https://fsonline.one/serial/show-2024-online-subtitrat/'

    def test_a_source_added_by_a_click_is_planned_for_until_it_is_paused(self):
        self.sources = []
        stub = self.stub(entry_with(ep('a', 1), ep('b', 2)), url=self.ADDED)
        stub.media_registry.by_source[self.ADDED] = FakeDriver('fsonline_one', 'oldest')
        stub._plan_media_downloads()
        stub._enqueue_media.assert_called_once_with([(self.ADDED, 'a'), (self.ADDED, 'b')])
        stub._enqueue_media.reset_mock()
        stub.media['sources'][self.ADDED]['paused'] = True  # the person stopped following it
        stub._plan_media_downloads()
        stub._enqueue_media.assert_called_once_with([])

    def test_ahead_zero_downloads_nothing(self):
        self.settings['ahead'] = 0
        stub = self.stub(entry_with(ep('a', 1)))
        stub._plan_media_downloads()
        stub._enqueue_media.assert_called_once_with([])

    def test_a_podcast_wants_its_newest_unwatched_first(self):
        self.sources = [(POD, 'Pod', None)]
        stub = self.stub(entry_with(ep('a', 1), ep('b', 2), ep('c', 3), watched=['c']), url=POD)
        stub._plan_media_downloads()
        stub._enqueue_media.assert_called_once_with([(POD, 'b'), (POD, 'a')])

    def test_sources_not_read_yet_or_no_longer_configured_are_ignored(self):
        self.sources = [(URL, None, None), (POD, None, None)]
        stub = self.stub(entry_with(ep('x', 1)), url='https://gone.example/feed')
        stub._plan_media_downloads()
        stub._enqueue_media.assert_called_once_with([])


class TestQueue(MediaCase):
    def test_items_are_queued_with_a_status_and_a_worker_starts(self):
        stub = Stub()
        with mock.patch.object(rt.threading, 'Thread') as thread:
            stub._enqueue_media([(URL, 'a'), (URL, 'b')])
        self.assertEqual(stub._media_queue, [(URL, 'a'), (URL, 'b')])
        self.assertEqual(stub.media_status[(URL, 'a')], {'state': 'queued'})
        self.assertTrue(stub._media_worker_running)
        self.assertEqual(thread.call_args.kwargs['target'], stub._media_worker)
        thread.return_value.start.assert_called_once_with()
        self.assertEqual(len(self.queued(stub, '_refresh_media_rows')), 1)

    def test_a_running_worker_is_not_started_twice(self):
        stub = Stub()
        stub._media_worker_running = True
        with mock.patch.object(rt.threading, 'Thread') as thread:
            stub._enqueue_media([(URL, 'a')])
        thread.assert_not_called()

    def test_what_is_queued_or_downloading_is_not_queued_again(self):
        stub = Stub()
        stub._media_queue = [(URL, 'a')]
        stub._media_current = (URL, 'b')
        stub._media_worker_running = True
        stub._enqueue_media([(URL, 'a'), (URL, 'b'), (URL, 'c')])
        self.assertEqual(stub._media_queue, [(URL, 'a'), (URL, 'c')])
        self.assertNotIn((URL, 'b'), stub.media_status)  # the current download keeps its own status

    def test_a_click_goes_to_the_front(self):
        stub = Stub()
        stub._media_queue = [(URL, 'a')]
        stub._media_worker_running = True
        stub._enqueue_media([(URL, 'z')], front=True)
        self.assertEqual(stub._media_queue, [(URL, 'z'), (URL, 'a')])

    def test_nothing_new_means_no_refresh_and_no_worker(self):
        stub = Stub()
        with mock.patch.object(rt.threading, 'Thread') as thread:
            stub._enqueue_media([])
        thread.assert_not_called()
        self.assertEqual(self.idle, [])

    def test_the_worker_goes_through_the_queue_and_then_stops(self):
        stub = Stub()
        stub._media_queue = [(URL, 'a'), (URL, 'b')]
        stub._media_worker_running = True
        done = []

        def download(url, episode_id):
            done.append((episode_id, stub._media_current))
            if episode_id == 'a':
                stub._media_queue.append((URL, 'late'))  # queued while working
        stub._download_media_episode = download
        stub._media_worker()
        self.assertEqual(done, [('a', (URL, 'a')), ('b', (URL, 'b')), ('late', (URL, 'late'))])
        self.assertFalse(stub._media_worker_running)
        self.assertIsNone(stub._media_current)


class TestDownloading(MediaCase):
    def stub(self, *episodes, title='Show'):
        stub = Stub()
        stub.media['sources'][URL] = entry_with(*episodes, title=title)
        return stub

    def files(self):
        return {'video': {'url': 'http://h/a.mp4', 'ext': '.mp4'}, 'subs': []}

    def test_a_finished_download_is_recorded_and_its_status_cleared(self):
        stub = self.stub(ep('a', 1))
        saved = {'video': os.path.join(self.dir, 'Show', 'a.mp4'), 'subs': []}
        seen = []

        def download(paths, files, progress=None, cancelled=None, screen=None):
            seen.append(dict(stub.media_status[(URL, 'a')]))
            progress(50, 100)
            seen.append(dict(stub.media_status[(URL, 'a')]))
            progress(100, 100)
            seen.append(dict(stub.media_status[(URL, 'a')]))
            return saved
        with mock.patch.object(rt, 'resolve_files', return_value=self.files()), \
                mock.patch.object(rt, 'download_episode', side_effect=download):
            stub._download_media_episode(URL, 'a')
        self.assertEqual([s['percent'] for s in seen], [0, 50, 100])
        self.assertEqual(stub.media['sources'][URL]['files']['a'], saved)
        self.assertNotIn((URL, 'a'), stub.media_status)
        self.save_media.assert_called_with(stub.media)
        self.assertGreaterEqual(len(self.queued(stub, '_refresh_media_rows')), 3)

    def test_progress_is_only_reported_when_the_percent_moves(self):
        stub = self.stub(ep('a', 1))

        def download(paths, files, progress=None, cancelled=None, screen=None):
            for done in range(0, 1001, 1):  # a thousand blocks of a hundred percent
                progress(done, 1000)
            return {'video': 'v', 'subs': []}
        with mock.patch.object(rt, 'resolve_files', return_value=self.files()), \
                mock.patch.object(rt, 'download_episode', side_effect=download):
            stub._download_media_episode(URL, 'a')
        self.assertLessEqual(len(self.queued(stub, '_refresh_media_rows')), 103)

    def test_an_unknown_total_does_not_divide_by_zero(self):
        stub = self.stub(ep('a', 1))

        def download(paths, files, progress=None, cancelled=None, screen=None):
            progress(5000, None)
            return {'video': 'v', 'subs': []}
        with mock.patch.object(rt, 'resolve_files', return_value=self.files()), \
                mock.patch.object(rt, 'download_episode', side_effect=download):
            stub._download_media_episode(URL, 'a')
        self.assertIn('a', stub.media['sources'][URL]['files'])

    def test_the_download_is_told_the_size_of_the_screen(self):
        stub = self.stub(ep('a', 1))
        for size in ((1366, 768), None):
            with mock.patch.object(rt, 'resolve_files', return_value=self.files()), mock.patch.object(rt, 'media_target_size', return_value=size), \
                    mock.patch.object(rt, 'download_episode', return_value={'video': 'v', 'subs': []}) as fetch:
                stub._download_media_episode(URL, 'a')
            self.assertEqual(fetch.call_args.kwargs['screen'], size)

    def test_files_go_where_the_settings_say_named_after_the_display_name(self):
        self.sources = [(URL, 'My Show', None)]
        stub = self.stub(ep('a', 1, title='Real Name S01E01 Pilot'), title='Real Name')
        with mock.patch.object(rt, 'resolve_files', return_value=self.files()), \
                mock.patch.object(rt, 'episode_paths', return_value={'video': 'v', 'subs': []}) as paths, \
                mock.patch.object(rt, 'download_episode', return_value={'video': 'v', 'subs': []}):
            stub._download_media_episode(URL, 'a')
        args, kwargs = paths.call_args
        self.assertEqual(args[:2], (self.dir, 'My Show'))
        self.assertEqual(kwargs['names'], ('Real Name',))

    def test_names_that_other_files_already_use_are_passed_on(self):
        stub = self.stub(ep('a', 1), ep('b', 2))
        stub.media['sources'][URL]['files']['a'] = {'video': '/v/a.mp4', 'subs': []}
        with mock.patch.object(rt, 'resolve_files', return_value=self.files()), \
                mock.patch.object(rt, 'episode_paths', return_value={'video': 'v', 'subs': []}) as paths, \
                mock.patch.object(rt, 'download_episode', return_value={'video': 'v', 'subs': []}):
            stub._download_media_episode(URL, 'b')
        self.assertEqual(paths.call_args.args[4], {'/v/a.mp4'})

    def test_a_deleted_episode_comes_back_under_its_own_name(self):
        stub = self.stub(ep('a', 1))
        stub.media['sources'][URL]['files']['a'] = {'video': '/v/Show/a.mp4', 'subs': []}  # recorded, but gone from the disk
        with mock.patch.object(rt, 'resolve_files', return_value=self.files()), \
                mock.patch.object(rt, 'episode_paths', return_value={'video': 'v', 'subs': []}) as paths, \
                mock.patch.object(rt, 'download_episode', return_value={'video': 'v', 'subs': []}):
            stub._download_media_episode(URL, 'a')
        self.assertEqual(paths.call_args.args[4], set())

    def driver_stub(self, download=None, resolve=None, **kwargs):
        stub = self.stub(dict(ep('a', 1, title='Show S01E01 Pilot'), driver='archive'), **kwargs)  # listed by the URL's driver
        driver = stub.media_registry.by_source[URL]
        driver.download, driver.resolve = download, resolve
        return stub, driver

    def test_a_driver_that_downloads_itself_gets_the_base_path_and_the_progress_callback(self):
        saved = self.touch('video.mkv')
        sub = self.touch('video.en.vtt')
        calls = []

        def download(episode, base, progress, cancelled):
            calls.append((episode['id'], base, cancelled()))
            progress(50, 100)
            return {'video': saved, 'subs': [sub, os.path.join(self.dir, 'missing.srt')]}
        stub, _driver = self.driver_stub(download=download)
        with mock.patch.object(rt, 'download_episode') as standard, mock.patch.object(rt, 'resolve_files') as resolve:
            stub._download_media_episode(URL, 'a')
        self.assertEqual(calls, [('a', os.path.join(self.dir, 'Show', 'Show - S01E01 - Pilot'), False)])
        standard.assert_not_called()
        resolve.assert_not_called()
        self.assertEqual(stub.media['sources'][URL]['files']['a'], {'video': saved, 'subs': [sub]})  # only files that exist
        self.assertNotIn((URL, 'a'), stub.media_status)

    def test_the_base_path_avoids_names_other_episodes_use(self):
        saved = self.touch('video.mkv')
        seen = []
        stub, _driver = self.driver_stub(download=lambda e, base, p, c: seen.append(base) or {'video': saved, 'subs': []})
        stub.media['sources'][URL]['files']['other'] = {'video': os.path.join(self.dir, 'Show', 'Show - S01E01 - Pilot.mkv'), 'subs': []}
        stub._download_media_episode(URL, 'a')
        self.assertEqual(seen, [os.path.join(self.dir, 'Show', 'Show - S01E01 - Pilot (2)')])

    def test_a_driver_that_claims_a_download_it_did_not_make_fails_the_episode(self):
        stub, _driver = self.driver_stub(download=lambda e, base, p, c: {'video': os.path.join(self.dir, 'nothing.mkv'), 'subs': []})
        stub._download_media_episode(URL, 'a')
        self.assertEqual(stub.media_status[(URL, 'a')]['state'], 'failed')
        self.assertIn('did not leave the video file', stub.media_status[(URL, 'a')]['error'])
        self.assertEqual(stub.media['sources'][URL]['files'], {})

    def test_a_driver_that_returns_nonsense_fails_the_episode(self):
        for result in (None, 'path', {}, {'video': 5}):
            stub, _driver = self.driver_stub(download=lambda e, base, p, c, r=result: r)
            stub._download_media_episode(URL, 'a')
            self.assertEqual(stub.media_status[(URL, 'a')]['state'], 'failed', result)

    def test_an_error_in_a_drivers_download_is_shown_with_its_kind(self):
        def download(episode, base, progress, cancelled):
            raise ValueError('yt-dlp: Video unavailable')
        stub, _driver = self.driver_stub(download=download)
        stub._download_media_episode(URL, 'a')
        self.assertEqual(stub.media_status[(URL, 'a')], {'state': 'failed', 'error': 'yt-dlp: Video unavailable'})

    def test_a_drivers_own_resolve_replaces_the_standard_lookup(self):
        files = {'video': {'url': 'http://h/a.mp4', 'ext': '.mp4'}, 'subs': []}
        resolved = mock.Mock(return_value=files)
        stub, _driver = self.driver_stub(resolve=resolved)
        with mock.patch.object(rt, 'resolve_files') as standard, \
                mock.patch.object(rt, 'download_episode', return_value={'video': 'v', 'subs': []}) as fetch:
            stub._download_media_episode(URL, 'a')
        resolved.assert_called_once()
        standard.assert_not_called()
        self.assertEqual(fetch.call_args.args[1], {'video': {'url': 'http://h/a.mp4', 'ext': '.mp4'}, 'subs': []})  # checked on the way

    def test_an_episode_whose_driver_is_gone_fails_with_the_reason(self):
        stub = self.stub(dict(ep('a', 1), driver='gone-plugin'))
        stub._download_media_episode(URL, 'a')
        self.assertEqual(stub.media_status[(URL, 'a')]['state'], 'failed')
        self.assertIn('gone-plugin source plugin is not loaded', stub.media_status[(URL, 'a')]['error'])

    def test_a_failure_is_shown_and_nothing_is_recorded(self):
        stub = self.stub(ep('a', 1))
        with mock.patch.object(rt, 'resolve_files', return_value=self.files()), \
                mock.patch.object(rt, 'download_episode', side_effect=OSError('connection reset')):
            stub._download_media_episode(URL, 'a')
        self.assertEqual(stub.media_status[(URL, 'a')], {'state': 'failed', 'error': 'OSError: connection reset'})
        self.assertEqual(stub.media['sources'][URL]['files'], {})
        self.save_media.assert_not_called()

    def test_a_failure_without_a_message_names_the_error(self):
        stub = self.stub(ep('a', 1))
        with mock.patch.object(rt, 'resolve_files', return_value=self.files()), \
                mock.patch.object(rt, 'download_episode', side_effect=TimeoutError()):
            stub._download_media_episode(URL, 'a')
        self.assertEqual(stub.media_status[(URL, 'a')]['error'], 'TimeoutError')

    def test_an_episode_that_cannot_be_resolved_fails_too(self):
        stub = self.stub(ep('a', 1))
        with mock.patch.object(rt, 'resolve_files', side_effect=ValueError('no media file in this item')):
            stub._download_media_episode(URL, 'a')
        self.assertEqual(stub.media_status[(URL, 'a')]['error'], 'no media file in this item')

    def test_an_episode_that_left_the_list_is_forgotten(self):
        stub = self.stub(ep('a', 1))
        stub.media_status[(URL, 'gone')] = {'state': 'queued'}
        with mock.patch.object(rt, 'resolve_files') as resolve:
            stub._download_media_episode(URL, 'gone')
            stub._download_media_episode('https://nowhere.example/', 'x')
        resolve.assert_not_called()
        self.assertNotIn((URL, 'gone'), stub.media_status)

    def test_the_display_name_is_the_configured_one_else_the_title_else_the_url(self):
        stub = Stub()
        self.sources = [(URL, 'Mine', None)]
        self.assertEqual(stub._media_display_name(URL, {'title': 'Theirs'}), 'Mine')
        self.sources = [(URL, None, None)]
        self.assertEqual(stub._media_display_name(URL, {'title': 'Theirs'}), 'Theirs')
        self.assertEqual(stub._media_display_name(URL, {'title': ''}), URL)


class TestCancellingADownload(MediaCase):
    """A download that is cancelled while it runs (Stop tracking, Remove, a start that skips it) takes its unfinished files
    with it, and whatever one download raises never stops the queue behind it."""

    def stub(self, download):
        stub = Stub()
        stub.media['sources'][URL] = entry_with(dict(ep('a', 1, title='Show S01E01 Pilot'), driver='archive'),
                                                dict(ep('b', 2, title='Show S01E02 Next'), driver='archive'))
        stub.media_registry.by_source[URL].download = download
        folder = os.path.join(self.dir, 'Show')
        os.makedirs(folder, exist_ok=True)
        self.folder = folder
        return stub

    def part(self, name):
        path = os.path.join(self.folder, name)
        with open(path, 'w') as f:
            f.write('x')
        return path

    def test_a_cancelled_download_removes_its_unfinished_files_and_is_not_a_failure(self):
        made = []

        def download(episode, base, progress, cancelled):
            made.extend([self.part('Show - S01E01 - Pilot.mkv.part'), self.part('Show - S01E01 - Pilot.en.srt.part')])
            raise rt.DownloadCancelled()
        stub = self.stub(download)
        other = self.part('Show - S01E02 - Next.mkv.part')  # another episode's, still wanted
        stub._download_media_episode(URL, 'a')
        self.assertEqual(len(made), 2)
        self.assertEqual([p for p in made if os.path.exists(p)], [])
        self.assertTrue(os.path.exists(other))
        self.assertNotIn((URL, 'a'), stub.media_status)  # not 'failed'
        self.assertNotIn('a', stub.media['sources'][URL]['files'])

    def test_a_download_that_fails_keeps_its_unfinished_files_for_the_next_try(self):
        def download(episode, base, progress, cancelled):
            self.part('Show - S01E01 - Pilot.mkv.part')
            raise OSError('the connection went')
        stub = self.stub(download)
        stub._download_media_episode(URL, 'a')
        self.assertEqual(stub.media_status[(URL, 'a')]['state'], 'failed')
        self.assertTrue(os.path.exists(os.path.join(self.folder, 'Show - S01E01 - Pilot.mkv.part')))

    def test_a_download_that_raises_ends_only_itself(self):
        stub = Stub()
        stub._media_queue = [(URL, 'a'), (URL, 'b')]
        stub._media_worker_running = True
        done = []

        def download(url, episode_id):
            done.append(episode_id)
            if episode_id == 'a':
                raise KeyError('video')
        stub._download_media_episode = download
        stub._media_worker()
        self.assertEqual(done, ['a', 'b'])
        self.assertEqual(stub.media_status[(URL, 'a')]['state'], 'failed')
        self.assertFalse(stub._media_worker_running)
        self.assertIsNone(stub._media_current)

    def test_a_worker_that_is_ended_from_outside_lets_the_next_click_start_another(self):
        class Gone(BaseException):
            pass
        stub = Stub()
        stub._media_queue = [(URL, 'a'), (URL, 'b')]
        stub._media_worker_running = True
        stub._download_media_episode = mock.Mock(side_effect=Gone())
        with self.assertRaises(Gone):
            stub._media_worker()
        self.assertFalse(stub._media_worker_running)
        self.assertIsNone(stub._media_current)
        self.assertEqual(stub._media_queue, [(URL, 'b')])  # still queued, and the next _enqueue_media starts a worker for it

    def test_the_queue_still_works_after_a_cancel_through_the_real_worker_thread(self):
        running, finished = threading.Event(), threading.Event()
        folder = []

        def download(episode, base, progress, cancelled):
            if episode['id'] == 'b':  # queued after the cancelled one
                finished.set()
                return {'video': self.part('Show - S01E02 - Next.mkv'), 'subs': []}
            folder.append(self.part('Show - S01E01 - Pilot.mkv.part'))
            running.set()
            for _ in range(500):
                if cancelled():
                    raise rt.DownloadCancelled()
                threading.Event().wait(0.01)
            raise AssertionError('the cancel never reached the download')
        stub = self.stub(download)
        stub._enqueue_media([(URL, 'a')])
        self.assertTrue(running.wait(5))
        stub._cancel_source_downloads(URL)  # as Stop tracking does, on a thread of its own
        self.assertFalse(os.path.exists(folder[0]))
        stub._enqueue_media([(URL, 'b')])
        self.assertTrue(finished.wait(5), 'the download queued after the cancelled one never started')
        for _ in range(100):  # the worker clears its flag when it has run out of work
            if not stub._media_worker_running:
                break
            threading.Event().wait(0.02)
        self.assertFalse(stub._media_worker_running)
        self.assertIn('b', stub.media['sources'][URL]['files'])


class TestPlaying(MediaCase):
    def stub(self, *episodes, **kwargs):
        stub = Stub()
        stub.media['sources'][URL] = entry_with(*episodes, **kwargs)
        stub._enqueue_media = mock.Mock()
        return stub

    def test_a_ready_episode_plays_with_the_popup_out_of_the_way(self):
        path = self.touch('a.mp4')
        stub = self.stub(ep('a', 1, title='Show S01E01 Pilot'), files={'a': {'video': path, 'subs': []}})
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(URL)
        stub.popup.hide.assert_called_once_with()
        self.assertEqual(play.call_args.args, (path, 'Show \u00b7 S01E01 Pilot'))
        stub._enqueue_media.assert_not_called()

    def test_the_window_title_uses_the_configured_name(self):
        self.sources = [(URL, 'My Show', None)]
        path = self.touch('a.mp4')
        stub = self.stub(ep('a', 1, title='Show S01E01 Pilot'), files={'a': {'video': path, 'subs': []}})
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(URL)
        self.assertEqual(play.call_args.args[1], 'My Show \u00b7 S01E01 Pilot')

    def test_it_is_the_next_unwatched_episode_that_plays(self):
        a, b = self.touch('a.mp4'), self.touch('b.mp4')
        stub = self.stub(ep('a', 1), ep('b', 2), watched=['a'],
                         files={'a': {'video': a, 'subs': []}, 'b': {'video': b, 'subs': []}})
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(URL)
        self.assertEqual(play.call_args.args[0], b)

    def test_the_end_of_playback_comes_back_through_the_main_loop(self):
        path = self.touch('a.mp4')
        stub = self.stub(ep('a', 1), files={'a': {'video': path, 'subs': []}})
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(URL)
        play.call_args.kwargs['on_finished'](95.0, 3.0)  # called from the watcher thread
        self.assertEqual(self.queued(stub, '_on_media_played'), [(URL, 'a', 95.0, 3.0, {}, None)])

    def test_an_episode_that_is_not_downloaded_is_queued_at_the_front_not_played(self):
        stub = self.stub(ep('a', 1))
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(URL)
        play.assert_not_called()
        stub._enqueue_media.assert_called_once_with([(URL, 'a')], front=True)
        stub.popup.hide.assert_not_called()

    def test_a_download_that_is_already_going_is_left_alone(self):
        for state in ('queued', 'downloading'):
            stub = self.stub(ep('a', 1))
            stub.media_status[(URL, 'a')] = {'state': state}
            stub.on_media_row_clicked(URL)
            stub._enqueue_media.assert_not_called()

    def test_a_failed_download_is_retried_by_a_click(self):
        stub = self.stub(ep('a', 1))
        stub.media_status[(URL, 'a')] = {'state': 'failed', 'error': 'x'}
        stub.on_media_row_clicked(URL)
        stub._enqueue_media.assert_called_once_with([(URL, 'a')], front=True)

    def test_a_file_that_was_deleted_is_downloaded_again(self):
        stub = self.stub(ep('a', 1), files={'a': {'video': os.path.join(self.dir, 'gone.mp4'), 'subs': []}})
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(URL)
        play.assert_not_called()
        stub._enqueue_media.assert_called_once_with([(URL, 'a')], front=True)

    def test_nothing_left_to_watch_or_an_unknown_source_does_nothing(self):
        stub = self.stub(ep('a', 1), watched=['a'])
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(URL)
            stub.on_media_row_clicked('https://nowhere.example/')
        play.assert_not_called()
        stub._enqueue_media.assert_not_called()

    def test_a_podcast_plays_its_newest_unwatched(self):
        self.sources = [(POD, 'Pod', None)]
        a, c = self.touch('a.mp3'), self.touch('c.mp3')
        stub = Stub()
        stub.media['sources'][POD] = entry_with(ep('a', 1), ep('c', 3),
                                                files={'a': {'video': a, 'subs': []}, 'c': {'video': c, 'subs': []}})
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(POD)
        self.assertEqual(play.call_args.args[0], c)

    def test_watched_enough_marks_the_episode(self):
        stub = Stub()
        stub.mark_media_watched = mock.Mock()
        self.assertFalse(stub._on_media_played(URL, 'a', 96.0, 2.0))
        stub.mark_media_watched.assert_called_once_with(URL, 'a')

    def test_stopping_part_way_does_not(self):
        stub = Stub()
        stub.mark_media_watched = mock.Mock()
        stub._on_media_played(URL, 'a', 30.0, 700.0)
        stub._on_media_played(URL, 'a', None, None)
        stub.mark_media_watched.assert_not_called()


class TestPlayingThroughAPlaylist(MediaCase):
    """mpv goes on to the next downloaded episode by itself. That episode is followed like the first: it is shown
    as playing, marked watched (or remembered) when it ends, and a download that finishes meanwhile is appended."""

    def setUp(self):
        super().setUp()
        self.addCleanup(rt.clear_media_playing)
        self.paths = {i: self.touch(i + '.mp4') for i in 'ab'}
        self.stub = Stub()
        self.stub.media['sources'][URL] = entry_with(ep('a', 1), ep('b', 2), ep('c', 3),
                                                     files={i: {'video': p, 'subs': []} for i, p in self.paths.items()})
        self.stub._plan_media_downloads = mock.Mock()
        self.stub._enqueue_media = mock.Mock()

    def click(self, stub=None):
        """Left-clicks the row; returns the `follow` the watcher was given."""
        with mock.patch.object(rt, 'play_media_file') as play, mock.patch.object(rt, 'mpv_append_playlist'):
            (stub or self.stub).on_media_row_clicked(URL)
        return play.call_args.kwargs['follow']

    def test_the_next_episode_of_the_playlist_is_claimed_and_shown_as_playing(self):
        follow = self.click()
        self.assertEqual(rt._media_playing, (URL, 'a'))
        claimed = follow(self.paths['b'])
        self.assertTrue(callable(claimed['on_finished']) and callable(claimed['on_stopped']))
        self.assertEqual(rt._media_playing, (URL, 'b'))
        self.assertEqual(len(self.queued(self.stub, '_refresh_media_rows')), 1)

    def test_what_ends_after_the_hand_over_is_the_second_episode_and_it_is_marked_watched(self):
        follow = self.click()
        claimed = follow(self.paths['b'])
        claimed['on_stopped']({'position': 1316.0, 'played': 1300.0, 'duration': 1320.0})
        claimed['on_finished'](99.0, 4.0)  # called from the watcher thread
        (args,) = self.queued(self.stub, '_on_media_played')
        self.assertEqual(args, (URL, 'b', 99.0, 4.0, {'position': 1316.0, 'played': 1300.0, 'duration': 1320.0}, None))
        self.stub._on_media_played(*args)
        entry = self.stub.media['sources'][URL]
        self.assertEqual(entry['watched'], ['b'])
        self.assertEqual([e['id'] for e in rt.upcoming(entry['episodes'], entry['watched'], 'oldest', 1)], ['a'])
        self.assertFalse(rt.is_media_playing(URL))  # the last one that was followed: nothing is playing now

    def test_the_first_episode_ending_does_not_clear_the_mark_of_the_one_playing_now(self):
        follow = self.click()
        follow(self.paths['b'])
        self.stub._on_media_played(URL, 'a', 99.0, 4.0, {'position': 1316.0, 'played': 1300.0, 'duration': 1320.0}, None)
        self.assertEqual(self.stub.media['sources'][URL]['watched'], ['a'])
        self.assertTrue(rt.is_media_playing(URL))  # so a download that finishes now is appended to mpv's playlist
        self.assertEqual(rt._media_playing, (URL, 'b'))

    def test_a_file_that_is_not_an_unwatched_downloaded_episode_of_the_source_is_not_claimed(self):
        follow = self.click()
        self.assertIsNone(follow('/somewhere/else.mp4'))
        self.stub.media['sources'][URL]['watched'].append('b')
        self.assertIsNone(follow(self.paths['b']))
        self.assertEqual(rt._media_playing, (URL, 'a'))

    def test_a_click_made_afterwards_ends_the_following_of_the_one_before(self):
        first = self.click()
        second = self.click()
        self.assertIsNone(first(self.paths['b']))
        self.assertIsNotNone(second(self.paths['b']))

    def test_a_film_has_no_playlist_to_follow(self):
        self.movies = {URL}
        with mock.patch.object(rt, 'play_media_file') as play:
            self.stub.on_media_row_clicked(URL)
        self.assertIsNone(play.call_args.kwargs['follow'])


class TestTheDismissedTab(unittest.TestCase):
    """What was dismissed is listed (in the Dismissed tab) until the person puts it back on the watch list."""

    def setUp(self):
        isolate_media_caches(self)
        self.idle = []
        self.stub = Stub()
        self.stub.media_registry.finders = lambda: [object()]  # a site that can be looked on, so a left click watches a title
        self.charts = {MOVIES: [chart_episode('tt1', 'First Film'), chart_episode('tt2', 'Second Film')],
                       SERIES: [chart_episode('tt3', 'First Show')]}
        self.driver = FakeChartDriver(self.charts)
        self.stub.media_registry.driver_for = lambda source: (self.driver, source)
        self.settings = {'discovery_types': ('movies', 'series'), 'interval': 3600,
                         'discovery': [(MOVIES, 'movie'), (SERIES, 'series')]}
        for name, value in (('load_media_settings', mock.Mock(side_effect=lambda: dict(self.settings))),
                            ('save_state', mock.Mock()), ('save_media', mock.Mock()),
                            ('refresh_metadata_cache', mock.Mock(return_value=0)), ('get_cached_metadata', mock.Mock(return_value=None))):
            patcher = mock.patch.object(rt, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(rt.GLib, 'idle_add', side_effect=lambda f, *a: self.idle.append((f, a)))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.watched = []
        self.stub._watch_title = lambda item: (self.watched.append(item['title']),
                                               self.stub.media['watch'].__setitem__(item['_cache_key'], rt.new_watch_entry(item, 1, '')))
        self.stub._fetch_discovery_bg()

    def discover(self, title):
        return next(i for i in self.stub.get_discovery_items() if i['title'] == title)

    def dismissed(self):
        return [i['title'] for i in self.stub.get_dismissed_items()[0]]

    def test_nothing_is_dismissed_at_first(self):
        self.assertEqual(self.dismissed(), [])

    def test_a_title_dismissed_by_a_right_click_is_listed_and_leaves_discover(self):
        self.stub._on_discovery_dismiss(None, self.discover('First Film'), rebuild=False)
        self.assertEqual(self.dismissed(), ['First Film'])
        self.assertNotIn('First Film', [i['title'] for i in self.stub.get_discovery_items()])

    def test_what_was_dismissed_stays_listed_after_it_leaves_its_chart(self):
        self.stub._on_discovery_dismiss(None, self.discover('Second Film'), rebuild=False)
        self.charts[MOVIES] = [chart_episode('tt1', 'First Film')]
        self.stub._fetch_discovery_bg()
        self.assertEqual(self.dismissed(), ['Second Film'])

    def test_a_title_that_was_chosen_is_not_listed_but_one_that_is_no_longer_tracked_is(self):
        item = self.discover('First Show')
        self.stub._on_discovery_row_activated(item, rebuild=False)  # a left click in Discover
        self.assertEqual(self.watched, ['First Show'])
        self.assertEqual(self.dismissed(), [])  # it is in Track
        self.stub._stop_tracking(item['_cache_key'])
        self.assertEqual(self.dismissed(), ['First Show'])

    def test_the_seen_titles_are_in_alphabetical_order_whatever_the_case_or_the_accents(self):
        titles = ['zebra', 'Țara', 'The Matrix', 'apple', 'Émile', 'Zoo']
        cache = {f'imdb:tt{n}': {'title': t, 'type': 'movie', 'year': '2001', 'imdb_id': f'tt{n}', 'urls': {'imdb-charts': 'u'}, 'listed': True}
                 for n, t in enumerate(titles)}
        with mock.patch.object(rt, 'load_media_cache', return_value=cache):
            self.stub.state['media_discovery_seen'] = list(cache)
            self.stub._invalidate_discovery_cache()
            self.assertEqual(self.dismissed(), ['apple', 'Émile', 'Țara', 'The Matrix', 'zebra', 'Zoo'])

    def test_two_seen_titles_of_one_name_are_told_apart_by_their_year(self):
        cache = {f'imdb:tt{n}': {'title': 'Dune', 'type': 'movie', 'year': y, 'imdb_id': f'tt{n}', 'urls': {'imdb-charts': 'u'}, 'listed': True}
                 for n, y in ((1, '2021'), (2, '1984'))}
        with mock.patch.object(rt, 'load_media_cache', return_value=cache):
            self.stub.state['media_discovery_seen'] = list(cache)
            self.stub._invalidate_discovery_cache()
            self.assertEqual([i['year'] for i in self.stub.get_dismissed_items()[0]], ['1984', '2021'])

    def test_a_left_click_brings_a_title_back_to_the_watch_list_and_off_the_tab(self):
        self.stub._on_discovery_dismiss(None, self.discover('First Film'), rebuild=False)
        (item,) = self.stub.get_dismissed_items()[0]
        self.stub._on_discovery_row_activated(item, rebuild=False)  # what a click in the Dismissed tab calls
        self.assertEqual(self.watched, ['First Film'])
        self.assertIn(item['_cache_key'], self.stub.media['watch'])
        self.assertEqual(self.dismissed(), [])
        self.assertNotIn(f"discovery:{item['_cache_key']}", self.stub.discovery_source_urls())  # not back in the Discover tab

    def test_the_list_is_read_once_until_something_changes(self):
        self.stub._on_discovery_dismiss(None, self.discover('First Film'), rebuild=False)
        with mock.patch.object(rt, 'load_media_cache', wraps=rt.load_media_cache) as load:
            self.stub.get_dismissed_items()
            self.stub.get_dismissed_items()
            self.assertEqual(load.call_count, 1)
            self.stub._invalidate_discovery_cache()
            self.stub.get_dismissed_items()
            self.assertEqual(load.call_count, 2)


class TestRemovingWatchedSources(MediaCase):
    """Taking sources whose episodes are all watched off the list (right-click on the row)."""
    FILM = 'https://archive.org/details/film'

    def setUp(self):
        super().setUp()
        threads_run_at_once(self)
        self.sources = [(URL, None, None), (POD, 'The Podcast', None), (self.FILM, 'The Film', 'oldest')]
        self.config_lines = [url for url, _n, _o in self.sources]

        def remove(urls):  # what remove_media_sources does to config.conf, without touching one
            self.removed_calls.append(list(urls))
            if self.config_writable:
                self.sources = [s for s in self.sources if s[0] not in urls]
        self.removed_calls, self.config_writable = [], True
        patcher = mock.patch.object(rt, 'remove_media_sources', side_effect=remove)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.stub = Stub()
        self.stub._media_rows_removed = mock.Mock()
        self.stub.media['sources'] = {
            URL: entry_with(ep('a', 1), ep('b', 2), watched=['a', 'b'], title='Show'),   # all watched
            POD: entry_with(ep('p1', 1), ep('p2', 2), watched=['p1'], title='Pod'),      # one left
            self.FILM: entry_with(ep('f', 1), watched=['f'], title='Film'),              # all watched
        }

    def test_only_sources_with_everything_watched_are_offered_in_config_order(self):
        self.assertEqual(self.stub._consumed_media_sources(), [(URL, 'Show'), (self.FILM, 'The Film')])

    def test_a_source_never_read_or_without_episodes_is_not_consumed(self):
        self.stub.media['sources'][POD] = entry_with()  # read, but nothing in it
        del self.stub.media['sources'][self.FILM]       # configured, never read
        self.assertEqual(self.stub._consumed_media_sources(), [(URL, 'Show')])

    def test_a_source_that_is_no_longer_configured_is_not_offered(self):
        self.sources = [s for s in self.sources if s[0] != URL]
        self.assertEqual(self.stub._consumed_media_sources(), [(self.FILM, 'The Film')])

    def test_removing_takes_the_line_out_and_forgets_the_source(self):
        gone = self.stub.remove_consumed_media([URL])
        self.assertEqual(gone, [URL])
        self.assertEqual(self.removed_calls, [[URL]])
        self.assertNotIn(URL, self.stub.media['sources'])
        self.assertEqual(set(self.stub.media['sources']), {POD, self.FILM})
        self.save_media.assert_called_with(self.stub.media)
        self.assertEqual(self.queued(self.stub, '_media_rows_removed'), [([URL],)])  # the rows are the main loop's

    def test_removing_clears_what_was_in_memory_about_it_and_nothing_else(self):
        self.stub.media_errors = {URL: 'down', POD: 'down too'}
        self.stub.media_status = {(URL, 'a'): {'state': 'queued'}, (POD, 'p2'): {'state': 'queued'}}
        self.stub._media_queue = [(URL, 'a'), (POD, 'p2')]
        self.stub._media_known_sources = {URL, POD, self.FILM}
        self.stub.remove_consumed_media([URL])
        self.assertEqual(self.stub.media_errors, {POD: 'down too'})
        self.assertEqual(self.stub.media_status, {(POD, 'p2'): {'state': 'queued'}})
        self.assertEqual(self.stub._media_queue, [(POD, 'p2')])
        self.assertEqual(self.stub._media_known_sources, {POD, self.FILM})

    def test_several_at_once_in_one_edit_of_the_config(self):
        gone = self.stub.remove_consumed_media([URL, self.FILM])
        self.assertEqual(gone, [URL, self.FILM])
        self.assertEqual(self.removed_calls, [[URL, self.FILM]])
        self.assertEqual(set(self.stub.media['sources']), {POD})

    def test_a_source_with_something_unwatched_is_left_alone_even_if_asked(self):
        gone = self.stub.remove_consumed_media([POD, URL])
        self.assertEqual(gone, [URL])
        self.assertEqual(self.removed_calls, [[URL]])
        self.assertIn(POD, self.stub.media['sources'])

    def test_asking_for_nothing_consumed_changes_nothing(self):
        self.assertEqual(self.stub.remove_consumed_media([POD, 'https://nowhere.example/']), [])
        self.assertEqual(self.removed_calls, [])
        self.save_media.assert_not_called()
        self.assertEqual(self.queued(self.stub, '_media_rows_removed'), [])

    def test_a_config_that_cannot_be_written_leaves_everything_as_it_was(self):
        self.config_writable = False
        self.assertEqual(self.stub.remove_consumed_media([URL]), [])
        self.assertIn(URL, self.stub.media['sources'])
        self.assertEqual(self.stub.media['sources'][URL]['watched'], ['a', 'b'])
        self.save_media.assert_not_called()
        self.stub.refresh_list.assert_not_called()

    def list_with(self, *urls, header=True, extra=0):
        """A list box of fake rows: a Media heading, a row per url, then `extra` other rows."""
        rows = []
        self.heading = rt.types.SimpleNamespace(name='heading')
        if header:
            rows.append(self.heading)
            self.stub._media_header_row = self.heading
        rows += [rt.types.SimpleNamespace(media_source=url) for url in urls]
        rows += [rt.types.SimpleNamespace(name=f'other{i}') for i in range(extra)]
        box = mock.Mock()
        box.get_children.side_effect = lambda: list(rows)
        box.remove.side_effect = rows.remove
        self.stub.listbox = box
        return rows

    def test_with_unread_items_showing_the_list_is_rebuilt(self):
        self.stub.state = {'unread': [{'id': 'x'}]}
        rows = self.list_with(URL, POD)
        rt.FluxTray._media_rows_removed(self.stub, [URL])
        self.stub.refresh_list.assert_called_once_with(keep_open=True)
        self.assertEqual(len(rows), 3)  # rebuilding is refresh_list's job

    def test_with_only_media_showing_the_rows_go_in_place_and_the_others_stay(self):
        rows = self.list_with(URL, POD, self.FILM)
        rt.FluxTray._media_rows_removed(self.stub, [URL, self.FILM])
        self.assertEqual([getattr(r, 'media_source', 'heading') for r in rows], ['heading', POD])
        self.stub.refresh_list.assert_not_called()

    def test_the_heading_goes_with_the_last_media_row_but_other_rows_stay(self):
        rows = self.list_with(URL, extra=2)
        rt.FluxTray._media_rows_removed(self.stub, [URL])
        self.assertEqual([r.name for r in rows], ['other0', 'other1'])
        self.assertIsNone(self.stub._media_header_row)
        self.stub.refresh_list.assert_not_called()

    def test_when_nothing_at_all_is_left_the_list_is_rebuilt_to_say_so(self):
        self.list_with(URL)
        rt.FluxTray._media_rows_removed(self.stub, [URL])
        self.stub.refresh_list.assert_called_once_with(keep_open=True)

    def test_without_a_popup_there_is_no_list_to_fix(self):
        self.stub.popup = None
        self.list_with(URL)
        rt.FluxTray._media_rows_removed(self.stub, [URL])
        self.stub.listbox.remove.assert_not_called()
        self.stub.refresh_list.assert_not_called()

    def test_the_menu_button_closes_the_menu_before_it_removes(self):
        order = []
        popover = mock.Mock()
        popover.popdown.side_effect = lambda: order.append('popdown')
        self.stub.remove_consumed_media = mock.Mock(side_effect=lambda urls: order.append(('remove', urls)))
        self.stub._media_menu_remove(None, popover, [URL])
        self.assertEqual(order, ['popdown', ('remove', [URL])])


class TestWatched(MediaCase):
    def stub(self, *episodes, **kwargs):
        stub = Stub()
        stub.media['sources'][URL] = entry_with(*episodes, **kwargs)
        stub._plan_media_downloads = mock.Mock()
        stub._refresh_media_rows = mock.Mock()
        return stub

    def test_marking_remembers_the_episode_and_when(self):
        stub = self.stub(ep('a', 1, title='Show S01E01 Pilot'), ep('b', 2), new=['a', 'b'])
        with mock.patch.object(rt.time_module, 'time', return_value=1234.5):
            stub.mark_media_watched(URL, 'a')
        entry = stub.media['sources'][URL]
        self.assertEqual(entry['watched'], ['a'])
        self.assertEqual(entry['last_watched'], {'id': 'a', 'title': 'Show S01E01 Pilot', 'at': 1234.5})
        self.assertEqual(entry['new'], ['b'])
        self.save_media.assert_called_with(stub.media)

    def test_it_keeps_the_next_ones_ready_and_updates_the_rows(self):
        stub = self.stub(ep('a', 1))
        stub.mark_media_watched(URL, 'a')
        stub._plan_media_downloads.assert_called_once_with()
        stub._refresh_media_rows.assert_called_once_with()

    def test_watching_twice_lists_it_once(self):
        stub = self.stub(ep('a', 1))
        stub.mark_media_watched(URL, 'a')
        stub.mark_media_watched(URL, 'a')
        self.assertEqual(stub.media['sources'][URL]['watched'], ['a'])

    def test_an_episode_that_left_the_list_is_still_remembered(self):
        stub = self.stub(ep('a', 1))
        stub.mark_media_watched(URL, 'vanished')
        self.assertEqual(stub.media['sources'][URL]['last_watched']['title'], 'vanished')

    def test_an_unknown_source_is_ignored(self):
        stub = self.stub(ep('a', 1))
        stub.mark_media_watched('https://nowhere.example/', 'a')
        stub._plan_media_downloads.assert_not_called()

    def test_marking_moves_the_next_episode_on(self):
        stub = self.stub(ep('a', 1), ep('b', 2))
        stub._plan_media_downloads = rt.FluxTray._plan_media_downloads.__get__(stub)
        stub._enqueue_media = mock.Mock()
        stub.mark_media_watched(URL, 'a')
        stub._enqueue_media.assert_called_once_with([(URL, 'b')])


class TestRows(MediaCase):
    def row(self, url=URL):
        row = mock.Mock(media_source=url)
        return row

    def stub(self, *episodes, **kwargs):
        stub = Stub()
        stub.media['sources'][URL] = entry_with(*episodes, **kwargs)
        return stub

    def test_the_sources_listed_are_the_configured_ones_that_were_read(self):
        self.sources = [(URL, None, None), (POD, None, None), ('https://c.example/x', None, None)]
        stub = Stub()
        stub.media['sources'][POD] = entry_with(ep('a', 1))
        stub.media['sources'][URL] = entry_with(ep('a', 1))
        stub.media['sources']['https://c.example/x'] = entry_with()  # read, but nothing in it yet
        stub.media['sources']['https://removed.example/'] = entry_with(ep('a', 1))
        # Dynamic sources (from discovery clicks) prepended, then config sources in config order; the podcast has its own list
        self.assertEqual(stub.media_source_urls(), ['https://removed.example/', URL])
        self.assertEqual(stub.podcast_source_urls(), [POD])

    def test_a_source_that_could_not_be_read_is_listed_too(self):
        self.sources = [(URL, None, None), (POD, None, None)]
        stub = Stub()
        stub.media_errors[URL] = 'no source handler for x'
        self.assertEqual(stub.media_source_urls(), [URL])

    def test_a_podcast_is_a_source_of_the_config_in_newest_order(self):
        self.sources = [(URL, None, 'newest'), (POD, None, 'oldest')]  # the configured order wins over the driver's
        self.assertEqual(Stub()._podcast_set([URL, POD]), {URL})

    def test_a_film_is_never_a_podcast(self):
        self.sources = [(POD, None, None)]
        self.movies = {POD}
        self.assertEqual(Stub()._podcast_set([POD]), set())

    def test_a_title_added_by_a_click_is_never_a_podcast(self):
        stub = Stub()
        added = 'fsonline_one:https://fsonline.one/film/show-2024'
        stub.media_registry.by_source[added] = FakeDriver('fsonline_one', 'newest')
        stub.media['sources'][added] = entry_with(ep('x', 1), title='Added')
        self.assertEqual(stub._podcast_set([added]), set())

    def test_a_source_nobody_handles_is_not_a_podcast_so_its_error_stays_in_media(self):
        nobody = 'https://nobody.example/feed.xml'
        self.sources = [(nobody, None, None)]
        stub = Stub()
        stub.media_errors[nobody] = 'no source handler for x'
        self.assertEqual(stub._podcast_set([nobody]), set())
        self.assertEqual(stub.media_source_urls(), [nobody])
        self.assertEqual(stub.podcast_source_urls(), [])

    def test_the_podcasts_list_has_the_podcasts_with_something_to_watch_only(self):
        self.sources = [(POD, None, None)]
        stub = Stub()
        stub.media['sources'][POD] = entry_with(ep('a', 1), watched=['a'])
        self.assertEqual(stub.podcast_source_urls(), [])  # all watched: no Podcasts accordion
        stub.media['sources'][POD] = entry_with(ep('a', 1), ep('b', 2), watched=['a'])
        self.assertEqual(stub.podcast_source_urls(), [POD])
        self.assertEqual(stub.media_source_urls(), [])  # and nothing of it is left in Media

    def test_a_podcast_that_cannot_be_read_does_not_show_the_accordion_by_itself(self):
        self.sources = [(POD, None, None)]
        stub = Stub()
        stub.media_errors[POD] = 'timed out'
        self.assertEqual(stub.podcast_source_urls(), [])

    def test_a_podcast_that_cannot_be_read_is_listed_with_one_that_has_something_new(self):
        self.sources = [(POD, None, None), (POD2, None, None)]
        stub = Stub()
        stub.media_registry.by_source[POD2] = FakeDriver('feed', 'newest')
        stub.media_errors[POD] = 'timed out'
        stub.media['sources'][POD2] = entry_with(ep('a', 1), ep('b', 2), watched=['a'])
        self.assertEqual(stub.podcast_source_urls(), [POD, POD2])  # so the failure can be retried

    def test_a_row_for_a_source_that_never_read_shows_its_error(self):
        stub = Stub()
        stub.media_errors[URL] = 'yt-dlp is not installed'
        row = self.row()
        stub._update_media_row(row, {URL: ('My Show', None)})
        self.assertEqual(row.media_label.set_markup.call_args.args[0],
                         '<span foreground="#000000"><b>My Show</b> - cannot be read</span>')
        self.assertIn('#c0392b', row.media_marker.set_markup.call_args.args[0])
        self.assertIn('yt-dlp is not installed', row.set_tooltip_markup.call_args.args[0])
        self.assertNotIn(URL, stub.media['sources'])  # showing it creates no state

    def test_a_row_for_a_source_with_neither_state_nor_error_is_left_alone(self):
        stub = Stub()
        row = self.row()
        stub._update_media_row(row, {})
        row.media_label.set_markup.assert_not_called()

    def test_clicking_an_unreadable_source_checks_it_again(self):
        stub = Stub()
        stub.media_errors[URL] = 'OSError: offline'
        stub.start_media_check = mock.Mock()
        stub.on_media_row_clicked(URL)
        stub.start_media_check.assert_called_once_with()

    def test_clicking_a_source_that_just_has_nothing_to_watch_does_not_recheck(self):
        stub = Stub()
        stub.media['sources'][URL] = entry_with(ep('a', 1), watched=['a'])
        stub.media_errors[URL] = 'OSError: offline'  # but it has episodes, so no retry from the click
        stub.start_media_check = mock.Mock()
        stub.on_media_row_clicked(URL)
        stub.start_media_check.assert_not_called()

    def test_a_row_shows_the_name_the_episode_and_the_stats(self):
        path = self.touch('a.mp4')
        stub = self.stub(ep('a', 1, title='Show S01E01 Pilot'), ep('b', 2), new=['b'], files={'a': {'video': path, 'subs': []}})
        row = self.row()
        stub._update_media_row(row, {})
        row.media_label.set_markup.assert_called_with('<span foreground="#000000"><b>Show</b> - S01E01 Pilot</span>')
        row.media_stats.set_markup.assert_called_with('<span foreground="#000000">- ready - 1 new</span>')
        row.media_marker.set_markup.assert_called_with('<span foreground="#2e8b57">\u25cf</span>')
        self.assertIn('Click to play', row.set_tooltip_markup.call_args.args[0])

    def test_the_configured_name_and_order_are_used(self):
        stub = Stub()
        stub.media['sources'][POD] = entry_with(ep('a', 1, title='Old'), ep('b', 2, title='New'), title='Feed Title')
        row = self.row(POD)
        stub._update_media_row(row, {POD: ('My Pod', 'newest')})
        self.assertIn('<b>My Pod</b> - S01E02 New', row.media_label.set_markup.call_args.args[0])

    def test_the_feed_title_is_used_without_a_configured_name(self):
        stub = self.stub(ep('a', 1), title='Feed Title')
        row = self.row()
        stub._update_media_row(row, {})
        self.assertIn('<b>Feed Title</b>', row.media_label.set_markup.call_args.args[0])

    def test_status_colours(self):
        stub = self.stub(ep('a', 1))
        row = self.row()
        for status, color in (({'state': 'downloading', 'percent': 3}, '#d08000'), ({'state': 'queued'}, '#d08000'),
                              ({'state': 'failed', 'error': 'x'}, '#c0392b'), (None, '#808080')):
            stub.media_status.clear()
            if status:
                stub.media_status[(URL, 'a')] = status
            stub._update_media_row(row, {})
            self.assertIn(color, row.media_marker.set_markup.call_args.args[0])

    def test_markup_in_names_and_titles_is_escaped(self):
        stub = self.stub(ep('a', 1, title='Tom & <Jerry>'), title='A <b>')
        row = self.row()
        stub._update_media_row(row, {})
        markup = row.media_label.set_markup.call_args.args[0]
        self.assertIn('A &lt;b>', markup)
        self.assertIn('Tom &amp; &lt;Jerry>', markup)
        self.assertNotIn('<Jerry>', markup)

    def test_no_stats_means_an_empty_stats_label(self):
        stub = self.stub(ep('a', 1), watched=['a'])
        row = self.row()
        stub._update_media_row(row, {})
        row.media_stats.set_markup.assert_called_with('')

    def test_a_source_that_vanished_leaves_its_row_alone(self):
        stub = Stub()
        row = self.row()
        stub._update_media_row(row, {})
        row.media_label.set_markup.assert_not_called()

    def test_refreshing_updates_only_the_media_rows_in_place(self):
        stub = Stub()
        media_a, media_b, other = self.row(), self.row(POD), mock.Mock(spec=['set_tooltip_text'])
        stub.listbox.get_children.return_value = [media_a, other, media_b]
        stub._update_media_row = mock.Mock()
        self.sources = [(URL, 'Mine', 'oldest')]
        self.assertFalse(stub._refresh_media_rows())
        self.assertEqual([c.args[0] for c in stub._update_media_row.call_args_list], [media_a, media_b])
        self.assertEqual(stub._update_media_row.call_args.args[1], {URL: ('Mine', 'oldest')})
        stub.listbox.remove.assert_not_called()  # never rebuilt: that would collapse a media-only popup

    def test_without_a_popup_there_is_nothing_to_refresh(self):
        stub = Stub()
        stub.popup = None
        stub._update_media_row = mock.Mock()
        stub._refresh_media_rows()
        stub._update_media_row.assert_not_called()

    def test_a_row_is_clickable_and_remembers_its_source(self):
        stub = self.stub(ep('a', 1))
        stub._update_media_row = mock.Mock()
        with mock.patch.object(rt, 'Gtk', mock.MagicMock()) as gtk:
            row = stub.build_media_row(URL)
        self.assertEqual(row.media_source, URL)
        row.set_activatable.assert_called_with(True)
        row.set_selectable.assert_called_with(False)
        stub._update_media_row.assert_called_once_with(row, {URL: (None, None)})
        self.assertIs(row, gtk.ListBoxRow.return_value)


if __name__ == '__main__':
    unittest.main()


NOW = 1_793_000_000.0


class TestDurationText(unittest.TestCase):
    def test_the_largest_sensible_unit(self):
        for seconds, text in ((20, '1 min'), (45 * 60, '45 min'), (59 * 60, '59 min'), (60 * 60, '1 h'), (90 * 60, '2 h'),
                              (23 * 3600, '23 h'), (47 * 3600, '47 h'), (48 * 3600, '2 days'), (5 * 86400 + 3600, '5 days')):
            self.assertEqual(rt.duration_text(seconds), text, seconds)


class TestRowOfAMovieThatIsGoing(unittest.TestCase):
    def setUp(self):
        isolate_media_caches(self)

    def view(self, **fields):
        entry = entry_with(ep('f', 1), watched=['f'], title='Film')
        entry.update(fields)
        return rt.media_row_view('The Film', entry, None, False, None, now=NOW, is_playing=False)

    def test_a_watched_movie_that_is_to_be_removed_says_when_and_how_to_keep_it(self):
        _name, text, stats, tooltip, color = self.view(remove_at=NOW + 23 * 3600)
        self.assertEqual((text, stats, color), ('all watched', 'removed in 23 h', 'idle'))
        self.assertIn('Removed with its file in 23 h', tooltip)
        self.assertIn("I didn't finish it", tooltip)

    def test_a_removal_that_is_due_says_a_minute(self):
        self.assertEqual(self.view(remove_at=NOW - 500)[2], 'removed in 1 min')

    def test_without_a_removal_due_the_row_is_as_it_was(self):
        _name, text, stats, tooltip, _color = self.view()
        self.assertEqual((text, stats, tooltip), ('all watched', '', ''))

    def test_a_removal_is_not_mentioned_while_something_is_unwatched(self):
        entry = entry_with(ep('a', 1), ep('b', 2), watched=['a'])
        entry['remove_at'] = NOW + 3600
        _name, _text, stats, tooltip, _color = rt.media_row_view('Show', entry, 'oldest', True, None, now=NOW, is_playing=False)
        self.assertNotIn('removed in', stats + tooltip)


class TestPlayingFromWhereItStopped(TestWatchingWhileItDownloads):
    """Clicking a row plays on from where an unfinished episode stopped, and hands over the
    sleep timer; the end of playback is judged by what was played, not skipped."""

    def clicked(self, resume=None, sleep=0):
        stub = self.stub(None, 3_000_000)
        stub.media['sources'][URL]['files']['a'] = {'video': self.touch('a.mkv'), 'subs': []}
        stub.media['sources'][URL]['resume'] = {'a': resume} if resume else {}
        self.settings['sleep'] = sleep
        with mock.patch.object(rt, 'play_media_file') as play:
            stub.on_media_row_clicked(URL)
        return stub, play

    def test_an_episode_that_stopped_part_way_starts_there(self):
        _stub, play = self.clicked(resume=754.0)
        self.assertEqual(play.call_args.kwargs['start'], 754.0)

    def test_one_that_never_stopped_part_way_starts_where_it_always_did(self):
        _stub, play = self.clicked()
        self.assertIsNone(play.call_args.kwargs['start'])

    def test_the_sleep_timer_setting_goes_to_the_player(self):
        self.assertEqual(self.clicked(sleep=1800)[1].call_args.kwargs['sleep_seconds'], 1800)
        self.assertEqual(self.clicked(sleep=0)[1].call_args.kwargs['sleep_seconds'], 0)

    def test_where_it_stopped_reaches_the_end_of_playback_with_where_it_started(self):
        stub, play = self.clicked(resume=600.0)
        play.call_args.kwargs['on_stopped']({'position': 700.0, 'played': 95.0, 'duration': 1320.0})
        play.call_args.kwargs['on_finished'](53.0, 620.0)
        self.assertEqual(self.queued(stub, '_on_media_played'),
                         [(URL, 'a', 53.0, 620.0, {'position': 700.0, 'played': 95.0, 'duration': 1320.0}, 600.0)])


class TestWhatPlaybackLeavesBehind(MediaCase):
    def stub(self, url=URL, **fields):
        stub = Stub()
        stub.media['sources'][url] = entry_with(ep('a', 1), ep('b', 2), **fields)
        stub._plan_media_downloads = mock.Mock()
        stub._refresh_media_rows = mock.Mock()
        stub._schedule_movie_removal = mock.Mock()
        return stub

    def test_watched_through_is_marked_and_forgets_where_it_stopped(self):
        stub = self.stub()
        stub.media['sources'][URL]['resume'] = {'a': 600.0, 'b': 30.0}
        stub._on_media_played(URL, 'a', 99.0, 4.0, {'position': 1316.0, 'played': 1300.0, 'duration': 1320.0}, None)
        entry = stub.media['sources'][URL]
        self.assertEqual((entry['watched'], entry['resume']), (['a'], {'b': 30.0}))
        stub._schedule_movie_removal.assert_not_called()

    def test_stopping_part_way_remembers_the_place_a_few_seconds_back(self):
        stub = self.stub()
        stub._on_media_played(URL, 'a', 41.0, 780.0, {'position': 540.0, 'played': 540.0, 'duration': 1320.0}, None)
        entry = stub.media['sources'][URL]
        self.assertEqual((entry['watched'], entry['resume']), ([], {'a': 540.0 - rt.RESUME_REWIND_SECONDS}))
        self.save_media.assert_called_with(stub.media)

    def test_seeking_to_the_end_is_not_watching(self):
        stub = self.stub()
        stub._on_media_played(URL, 'a', 99.0, 20.0, {'position': 1500.0, 'played': 120.0, 'duration': 7200.0}, None)
        entry = stub.media['sources'][URL]
        self.assertEqual(entry['watched'], [])
        self.assertEqual(entry['resume'], {'a': 1495.0})

    def test_the_part_before_a_resume_counts_as_seen_when_the_rest_is_watched(self):
        stub = self.stub()
        stub._on_media_played(URL, 'a', 99.0, 10.0, {'position': 7190.0, 'played': 1100.0, 'duration': 7200.0}, 6000.0)
        self.assertEqual(stub.media['sources'][URL]['watched'], ['a'])

    def test_stopping_before_it_got_anywhere_forgets_an_old_place(self):
        stub = self.stub()
        stub.media['sources'][URL]['resume'] = {'a': 600.0}
        stub._on_media_played(URL, 'a', 1.0, 1300.0, {'position': 8.0, 'played': 8.0, 'duration': 1320.0}, None)
        self.assertEqual(stub.media['sources'][URL]['resume'], {})

    def test_playback_that_never_loaded_leaves_the_old_place_alone(self):
        stub = self.stub()
        stub.media['sources'][URL]['resume'] = {'a': 600.0}
        stub._on_media_played(URL, 'a', None, None, {'position': None, 'played': None, 'duration': None}, 600.0)
        self.assertEqual(stub.media['sources'][URL]['resume'], {'a': 600.0})
        self.save_media.assert_not_called()

    def test_an_unchanged_place_is_not_saved_again(self):
        stub = self.stub()
        stub.media['sources'][URL]['resume'] = {'a': 535.0}
        stub._on_media_played(URL, 'a', 41.0, 780.0, {'position': 540.0, 'played': 10.0, 'duration': 1320.0}, 535.0)
        self.save_media.assert_not_called()

    def test_without_the_details_the_furthest_point_alone_decides_as_before(self):
        stub = self.stub()
        stub._on_media_played(URL, 'a', 95.0, 30.0)
        self.assertEqual(stub.media['sources'][URL]['watched'], ['a'])

    def test_a_movie_watched_through_is_set_to_be_removed(self):
        self.movies = {URL}
        stub = self.stub()
        stub._on_media_played(URL, 'a', 99.0, 4.0, {'position': 1316.0, 'played': 1300.0, 'duration': 1320.0}, None)
        stub._schedule_movie_removal.assert_called_once_with(URL)

    def test_a_movie_that_was_not_watched_through_is_not(self):
        self.movies = {URL}
        stub = self.stub()
        stub._on_media_played(URL, 'a', 40.0, 800.0, {'position': 530.0, 'played': 530.0, 'duration': 1320.0}, None)
        stub._schedule_movie_removal.assert_not_called()


class TestPuttingAnEpisodeBack(MediaCase):
    def stub(self, **fields):
        stub = Stub()
        stub.media['sources'][URL] = entry_with(ep('a', 1), ep('b', 2), watched=['a', 'b'],
                                                last={'id': 'b', 'title': 'Show S01E02 b', 'at': 5.0}, **fields)
        stub._plan_media_downloads = mock.Mock()
        stub._refresh_media_rows = mock.Mock()
        return stub

    def test_the_episode_is_unwatched_and_next_in_line_again(self):
        stub = self.stub()
        self.assertTrue(stub.mark_media_unwatched(URL, 'b'))
        entry = stub.media['sources'][URL]
        self.assertEqual((entry['watched'], entry['last_watched']), (['a'], None))
        self.assertEqual(rt.upcoming(entry['episodes'], entry['watched'], 'oldest', 1)[0]['id'], 'b')
        self.save_media.assert_called_with(stub.media)
        stub._plan_media_downloads.assert_called_once_with()
        stub._refresh_media_rows.assert_called_once_with()

    def test_an_earlier_episode_leaves_the_last_watched_alone(self):
        stub = self.stub()
        stub.mark_media_unwatched(URL, 'a')
        self.assertEqual(stub.media['sources'][URL]['last_watched']['id'], 'b')

    def test_a_movie_waiting_to_be_removed_is_kept(self):
        stub = self.stub()
        stub.media['sources'][URL]['remove_at'] = NOW + 3600
        stub.mark_media_unwatched(URL, 'b')
        self.assertIsNone(stub.media['sources'][URL]['remove_at'])

    def test_an_episode_that_was_not_watched_changes_nothing(self):
        stub = self.stub()
        stub.media['sources'][URL]['watched'] = ['a']
        self.assertFalse(stub.mark_media_unwatched(URL, 'b'))
        self.assertFalse(stub.mark_media_unwatched('https://nowhere.example/', 'b'))
        self.save_media.assert_not_called()

    def test_the_menu_button_closes_the_menu_before_it_acts(self):
        order = []
        stub = self.stub()
        stub.mark_media_unwatched = mock.Mock(side_effect=lambda *a: order.append(('unwatch', a)))
        popover = mock.Mock()
        popover.popdown.side_effect = lambda: order.append('popdown')
        rt.FluxTray._media_menu_unwatch(stub, None, popover, URL, 'b')
        self.assertEqual(order, ['popdown', ('unwatch', (URL, 'b'))])


class TestKeepingOnlySomeWatchedFiles(MediaCase):
    """`behind`: only that many of the most recently watched episodes keep their files."""

    def setUp(self):
        super().setUp()
        self.trashed = []

        def trash(path, root):
            self.trashed.append((os.path.basename(path), root))
            os.remove(path)
            return path not in self.refuse
        self.refuse = set()
        patcher = mock.patch.object(rt, 'move_to_trash', side_effect=trash)
        patcher.start()
        self.addCleanup(patcher.stop)

    def stub(self, watched, episodes=('a', 'b', 'c', 'd', 'e'), url=URL):
        os.makedirs(os.path.join(self.dir, 'Show'), exist_ok=True)
        files = {i: {'video': self.touch(f'Show/{i}.mkv'), 'subs': [self.touch(f'Show/{i}.en.srt')]} for i in episodes}
        stub = Stub()
        stub.media['sources'][url] = entry_with(*(ep(i, n + 1) for n, i in enumerate(episodes)), watched=watched, files=files)
        stub._refresh_media_rows = mock.Mock()
        return stub

    def left(self):
        return sorted(os.listdir(os.path.join(self.dir, 'Show'))) if os.path.isdir(os.path.join(self.dir, 'Show')) else []

    def test_without_the_setting_nothing_is_ever_deleted(self):
        stub = self.stub(['a', 'b', 'c', 'd'])
        stub._prune_watched_files(URL)
        self.assertEqual(self.trashed, [])
        self.assertEqual(len(stub.media['sources'][URL]['files']), 5)

    def test_the_oldest_watched_go_to_the_trash_with_their_subtitles(self):
        self.settings['behind'] = 2
        stub = self.stub(['a', 'b', 'c', 'd'])
        stub._prune_watched_files(URL)
        self.assertEqual(sorted(name for name, _ in self.trashed), ['a.en.srt', 'a.mkv', 'b.en.srt', 'b.mkv'])
        self.assertEqual({root for _, root in self.trashed}, {self.dir})  # nothing outside the media folder is ever asked for
        self.assertEqual(set(stub.media['sources'][URL]['files']), {'c', 'd', 'e'})
        self.assertEqual(self.left(), ['c.en.srt', 'c.mkv', 'd.en.srt', 'd.mkv', 'e.en.srt', 'e.mkv'])
        self.save_media.assert_called_with(stub.media)

    def test_the_watched_order_decides_not_the_episode_order(self):
        self.settings['behind'] = 1
        stub = self.stub(['d', 'a', 'c'])  # watched in this order
        stub._prune_watched_files(URL)
        self.assertEqual(set(stub.media['sources'][URL]['files']), {'b', 'e', 'c'})

    def test_episodes_not_watched_yet_keep_their_files_whatever_the_setting(self):
        self.settings['behind'] = 0
        stub = self.stub(['a', 'b'])
        stub._prune_watched_files(URL)
        self.assertEqual(set(stub.media['sources'][URL]['files']), {'c', 'd', 'e'})

    def test_zero_keeps_no_watched_file(self):
        self.settings['behind'] = 0
        stub = self.stub(['a', 'b', 'c', 'd', 'e'])
        stub._prune_watched_files(URL)
        self.assertEqual(stub.media['sources'][URL]['files'], {})
        self.assertEqual(self.left(), [])

    def test_fewer_watched_than_the_setting_deletes_nothing(self):
        self.settings['behind'] = 3
        stub = self.stub(['a', 'b'])
        stub._prune_watched_files(URL)
        self.assertEqual(self.trashed, [])

    def test_they_stay_watched_so_they_are_not_downloaded_again(self):
        self.settings['behind'] = 1
        stub = self.stub(['a', 'b', 'c'])
        stub._prune_watched_files(URL)
        entry = stub.media['sources'][URL]
        self.assertEqual(entry['watched'], ['a', 'b', 'c'])
        self.assertEqual([e['id'] for e in rt.upcoming(entry['episodes'], entry['watched'], 'oldest', 5)], ['d', 'e'])

    def test_a_file_that_cannot_go_to_the_trash_is_kept_in_the_state_too(self):
        self.settings['behind'] = 1
        stub = self.stub(['a', 'b', 'c'])
        self.refuse = {os.path.join(self.dir, 'Show', 'a.mkv')}
        stub._prune_watched_files(URL)
        self.assertEqual(set(stub.media['sources'][URL]['files']), {'a', 'c', 'd', 'e'})

    def test_a_movie_is_not_pruned_it_has_its_own_removal(self):
        self.settings['behind'] = 0
        self.movies = {URL}
        stub = self.stub(['a', 'b'])
        stub._prune_watched_files(URL)
        self.assertEqual(self.trashed, [])

    def test_a_source_that_is_gone_is_nothing_to_prune(self):
        self.settings['behind'] = 0
        Stub()._prune_watched_files('https://nowhere.example/')
        self.assertEqual(self.trashed, [])

    def test_watching_an_episode_starts_the_pruning_in_the_background(self):
        stub = self.stub(['a'])
        stub._plan_media_downloads = mock.Mock()
        with mock.patch.object(rt.threading, 'Thread') as thread:
            stub.mark_media_watched(URL, 'b')
        self.assertEqual(thread.call_args.kwargs['target'], stub._prune_watched_files)
        self.assertEqual(thread.call_args.kwargs['args'], (URL,))
        thread.return_value.start.assert_called_once_with()


class TestARemovedMovie(MediaCase):
    FILM = 'https://archive.org/details/film'

    def setUp(self):
        super().setUp()
        threads_run_at_once(self)
        self.sources = [(self.FILM, 'The Film', None), (URL, None, None)]
        self.movies = {self.FILM}
        self.trashed, self.refuse = [], set()

        def trash(path, root):
            self.trashed.append(os.path.basename(path))
            if path in self.refuse:
                return False
            os.remove(path)
            return True
        patcher = mock.patch.object(rt, 'move_to_trash', side_effect=trash)
        patcher.start()
        self.addCleanup(patcher.stop)

        def remove(urls):
            self.sources = [s for s in self.sources if s[0] not in urls]
        patcher = mock.patch.object(rt, 'remove_media_sources', side_effect=remove)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.makedirs(os.path.join(self.dir, 'The Film'))
        self.video, self.subs = self.touch('The Film/film.mkv'), self.touch('The Film/film.en.srt')
        self.stub = Stub()
        self.stub.media['sources'] = {
            self.FILM: entry_with(ep('f', 1), watched=['f'], title='Film', files={'f': {'video': self.video, 'subs': [self.subs]}}),
            URL: entry_with(ep('a', 1), watched=['a'], title='Show'),
        }
        self.stub._media_rows_removed = mock.Mock()
        self.stub._refresh_media_rows = mock.Mock()

    def due(self, seconds_ago=10):
        self.stub.media['sources'][self.FILM]['remove_at'] = time_now() - seconds_ago

    def test_watching_it_through_sets_a_time_after_the_grace_period(self):
        self.settings['grace'] = 6 * 3600
        with mock.patch.object(rt.time_module, 'time', return_value=NOW):
            self.stub._schedule_movie_removal(self.FILM)
        self.assertEqual(self.stub.media['sources'][self.FILM]['remove_at'], NOW + 6 * 3600)
        self.assertEqual(self.trashed, [])
        self.save_media.assert_called_with(self.stub.media)
        self.stub._refresh_media_rows.assert_called_once_with()

    def test_without_a_grace_period_it_goes_at_once(self):
        self.settings['grace'] = 0
        self.stub._schedule_movie_removal(self.FILM)
        self.assertEqual(sorted(self.trashed), ['film.en.srt', 'film.mkv'])
        self.assertNotIn(self.FILM, self.stub.media['sources'])

    def test_when_the_time_has_come_the_file_the_line_and_the_memory_of_it_all_go(self):
        self.due()
        gone = self.stub.remove_due_movies()
        self.assertEqual(gone, [self.FILM])
        self.assertEqual(sorted(self.trashed), ['film.en.srt', 'film.mkv'])
        self.assertEqual([s[0] for s in self.sources], [URL])
        self.assertEqual(set(self.stub.media['sources']), {URL})
        self.assertEqual(self.queued(self.stub, '_media_rows_removed'), [([self.FILM],)])
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'The Film')))  # and the folder it leaves empty

    def test_before_the_time_nothing_happens(self):
        self.stub.media['sources'][self.FILM]['remove_at'] = time_now() + 3600
        self.assertEqual(self.stub.remove_due_movies(), [])
        self.assertEqual(self.trashed, [])
        self.assertIn(self.FILM, self.stub.media['sources'])

    def test_a_movie_not_watched_through_is_never_removed(self):
        self.due()
        self.stub.media['sources'][self.FILM]['watched'] = []
        self.assertEqual(self.stub.remove_due_movies(), [])
        self.assertEqual(self.trashed, [])

    def test_a_source_that_is_not_marked_a_movie_is_never_removed_this_way(self):
        self.stub.media['sources'][URL]['remove_at'] = time_now() - 10
        self.assertEqual(self.stub.remove_due_movies(), [])
        self.assertIn(URL, self.stub.media['sources'])

    def test_a_movie_whose_marker_was_taken_out_of_the_config_is_left(self):
        self.due()
        self.movies = set()
        self.assertEqual(self.stub.remove_due_movies(), [])
        self.assertEqual(self.trashed, [])

    def test_a_file_that_cannot_go_to_the_trash_keeps_the_movie_and_waits_an_hour(self):
        self.due()
        self.refuse = {self.video}
        with mock.patch.object(rt.time_module, 'time', return_value=NOW):
            self.stub.media['sources'][self.FILM]['remove_at'] = NOW - 5
            self.assertEqual(self.stub.remove_due_movies(), [])
        entry = self.stub.media['sources'][self.FILM]
        self.assertEqual(entry['remove_at'], NOW + 3600)
        self.assertIn(self.FILM, [s[0] for s in self.sources])
        self.assertEqual(entry['files'].keys(), {'f'})  # still listed: the video is still there

    def watched_title(self, source):
        self.stub.media['watch'] = {
            'imdb:tt1': dict(rt.new_watch_entry({'title': 'Film', 'imdb_id': 'tt1'}, 1), source=source),
            'imdb:tt2': rt.new_watch_entry({'title': 'Other', 'imdb_id': 'tt2'}, 2)}

    def test_a_film_removed_when_its_time_has_come_takes_its_watch_record_with_it(self):
        self.watched_title(self.FILM)
        self.due()
        self.assertEqual(self.stub.remove_due_movies(), [self.FILM])
        self.assertEqual(list(self.stub.media['watch']), ['imdb:tt2'])  # the title still looked for stays

    def test_removing_a_source_added_by_a_click_from_the_menu_takes_its_watch_record_with_it(self):
        self.watched_title(self.FILM)
        self.stub._dismiss_discovery = mock.Mock()
        self.stub._media_menu_remove_dynamic(None, mock.Mock(), self.FILM)
        self.assertNotIn(self.FILM, self.stub.media['sources'])
        self.assertEqual(list(self.stub.media['watch']), ['imdb:tt2'])

    def test_removing_by_hand_from_the_menu_takes_the_file_too(self):
        gone = self.stub.remove_consumed_media([self.FILM])
        self.assertEqual(gone, [self.FILM])
        self.assertEqual(sorted(self.trashed), ['film.en.srt', 'film.mkv'])
        self.assertEqual(self.queued(self.stub, '_media_rows_removed'), [([self.FILM],)])

    def test_removing_by_hand_a_movie_whose_file_cannot_go_leaves_it_as_it_is(self):
        self.refuse = {self.video}
        self.assertEqual(self.stub.remove_consumed_media([self.FILM]), [])
        self.assertIn(self.FILM, [s[0] for s in self.sources])
        self.assertIn(self.FILM, self.stub.media['sources'])

    def test_removing_a_series_by_hand_leaves_its_files_alone(self):
        self.stub.media['sources'][URL]['files'] = {'a': {'video': self.touch('a.mkv'), 'subs': []}}
        self.assertEqual(self.stub.remove_consumed_media([URL]), [URL])
        self.assertEqual(self.trashed, [])
        self.assertTrue(os.path.exists(os.path.join(self.dir, 'a.mkv')))

    def test_the_media_checks_start_by_removing_what_is_due(self):
        for method in ('initial_media_check', 'periodic_media_check'):
            stub = Stub()
            stub.remove_due_movies = mock.Mock()
            stub.start_media_check = stub.periodic_media_check = mock.Mock()
            with mock.patch.object(rt.threading, 'Thread') as thread, mock.patch.object(rt, 'run_when_online'), \
                    mock.patch.object(rt.GLib, 'timeout_add_seconds'):
                getattr(rt.FluxTray, method)(stub)
            self.assertEqual(thread.call_args.kwargs['target'], stub.remove_due_movies, method)
            thread.return_value.start.assert_called_once_with()


def time_now():
    return rt.time_module.time()


class TestTheHoverHandlersOfARow(MediaCase):
    def stub(self):
        stub = Stub()
        stub.media['sources'][URL] = entry_with(ep('a', 1), ep('b', 2))
        return stub

    def test_updating_a_row_connects_nothing(self):
        # a row is updated at every download tick: a handler added each time piles up
        stub, row = self.stub(), mock.MagicMock(media_source=URL)
        for _ in range(5):
            stub._update_media_row(row, {})
        row.get_child.return_value.connect.assert_not_called()
        self.assertEqual(row.get_child.return_value.popover_data['url'], URL)

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_a_real_row_has_one_enter_handler_however_often_it_is_updated(self):
        from gi.repository import GObject
        stub = self.stub()
        row = stub.build_media_row(URL)
        box = row.get_child()
        signal = GObject.signal_lookup('enter-notify-event', rt.Gtk.Box)

        def handlers():
            kind = GObject.SignalMatchType.ID
            n = GObject.signal_handlers_block_matched(box, kind, signal, 0, None, None, None)
            GObject.signal_handlers_unblock_matched(box, kind, signal, 0, None, None, None)
            return n
        self.assertEqual(handlers(), 1)
        for _ in range(50):
            stub._update_media_row(row, {})
        self.assertEqual(handlers(), 1)

    def test_a_built_row_connects_the_enter_and_leave_handlers_once_each(self):
        if not isinstance(rt.Gtk, mock.Mock):
            self.skipTest('counted on the real widgets by the test above')
        rt.Gtk.Box.return_value.connect.reset_mock()
        self.stub().build_media_row(URL)
        events = [c.args[0] for c in rt.Gtk.Box.return_value.connect.call_args_list]
        self.assertEqual(sorted(events), ['enter-notify-event', 'leave-notify-event'])

    def test_hovering_a_row_that_was_never_updated_does_nothing(self):
        stub = self.stub()
        self.assertFalse(stub._on_media_row_enter(mock.Mock(spec=[]), None))  # no popover_data on it


class RunsAtOnce:
    """Stands in for threading.Thread: start() runs the target there and then, so a test can look at the result."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None):
        self.target, self.args, self.kwargs = target, args, kwargs or {}

    def start(self):
        self.target(*self.args, **self.kwargs)


def threads_run_at_once(case):
    patcher = mock.patch.object(rt.threading, 'Thread', RunsAtOnce)
    patcher.start()
    case.addCleanup(patcher.stop)


class FakePlugin:
    def __init__(self, name, items=(), error=None):
        self.name = name
        self.module = mock.Mock()
        self.module.fetch_discovery = mock.Mock(side_effect=error, return_value=[dict(i) for i in items])


class TestDiscoveryCheck(unittest.TestCase):
    def setUp(self):
        isolate_media_caches(self)
        self.idle = []
        self.saved = []
        self.stub = Stub()
        self.stub.popup.get_visible.return_value = True
        # the state is saved under the lock, as everywhere else
        self.lock_held_when_saved = []
        for name, value in (
                ('load_media_settings', mock.Mock(return_value={'discovery_types': ('movies', 'series'), 'discovery': [], 'interval': 3600})),
                ('save_state', mock.Mock(side_effect=self.save)),
                ('refresh_metadata_cache', mock.Mock(return_value=0)),
                ('get_cached_metadata', mock.Mock(return_value=None))):
            patcher = mock.patch.object(rt, name, value)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(rt.GLib, 'idle_add', side_effect=lambda f, *a: self.idle.append((f, a)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self, state):
        self.lock_held_when_saved.append(self.stub.lock.locked())
        self.saved.append(dict(state))

    def check(self, *plugins):
        self.stub.media_registry.discovery = list(plugins)
        self.stub._fetch_discovery_bg()

    def keys(self):
        return sorted(rt.load_media_cache())

    FILM = {'title': 'Dune Part Two (2024)', 'type': 'movie', 'url': 'https://f/dune', 'date': '2026-11-06'}
    OTHER = {'title': 'Alien (1979)', 'type': 'movie', 'url': 'https://f/alien', 'date': '2026-11-06'}

    def test_what_a_plugin_finds_is_filed_and_makes_no_sound_or_popup(self):
        self.check(FakePlugin('fsonline', [self.FILM, self.OTHER]))
        self.assertEqual(self.keys(), ['fallback:movie:alien:1979', 'fallback:movie:dune part two:2024'])
        run_idle(self.idle).assert_not_called()
        self.stub.on_new_items.assert_not_called()
        self.assertEqual(rt.load_media_cache()['fallback:movie:alien:1979']['urls'], {'fsonline': 'https://f/alien'})

    def test_the_plugins_are_given_the_types_and_the_urls_already_in_the_media_list(self):
        self.stub.media['sources'][URL] = entry_with({**ep('a', 1), 'ref': 'https://f/have'})
        plugin = FakePlugin('fsonline')
        self.check(plugin)
        plugin.module.fetch_discovery.assert_called_once_with(types=('movies', 'series'), existing_media_urls={'https://f/have'})

    def test_a_dismissed_item_is_still_filed(self):
        seen = set()
        rt.mark_seen(seen, self.FILM)
        self.stub.state['media_discovery_seen'] = sorted(seen)
        self.check(FakePlugin('fsonline', [self.FILM]))
        self.assertEqual(len(self.keys()), 1)

    def test_a_plugin_that_fails_does_not_stop_the_others(self):
        self.check(FakePlugin('broken', error=OSError('down')), FakePlugin('fsonline', [self.FILM]))
        self.assertEqual(len(self.keys()), 1)

    def test_an_item_gets_the_ids_the_metadata_cache_already_has(self):
        self.get_cached_metadata.side_effect = lambda title, *a, **k: {'tmdb_id': '693134', 'imdb_id': 'tt15239678'} if 'Dune' in title else None
        self.check(FakePlugin('fsonline', [self.FILM, self.OTHER]))
        self.assertEqual(self.keys(), ['fallback:movie:alien:1979', 'tmdb:693134'])

    def test_titles_without_ids_are_looked_up_and_their_entries_re_keyed_with_their_dismissals(self):
        found = {}
        self.get_cached_metadata.side_effect = lambda title, *a, **k: found.get(title)
        self.refresh_metadata_cache.side_effect = lambda *a, **k: found.update({'Dune Part Two (2024)': {'tmdb_id': '693134'}})
        old = rt._cache_key(self.FILM)
        self.stub.state['media_discovery_seen'] = [old]
        self.check(FakePlugin('fsonline', [self.FILM]))
        titles, types = self.refresh_metadata_cache.call_args.args
        self.assertEqual((titles, types), (['Dune Part Two (2024)'], ['movie']))
        self.assertEqual(self.refresh_metadata_cache.call_args.kwargs, {'imdb_ids': [None]})
        self.assertEqual(self.keys(), ['tmdb:693134'])
        self.assertEqual(self.stub.state['media_discovery_seen'], ['tmdb:693134'])  # still dismissed
        self.assertEqual(self.lock_held_when_saved, [True])
        self.assertIn(self.stub._discovery_refresh, [f for f, _ in self.idle])

    def test_every_listed_title_is_given_to_the_lookup_with_its_imdb_id_which_skips_what_it_has(self):
        self.get_cached_metadata.return_value = {'tmdb_id': '1'}
        self.check(FakePlugin('fsonline', [dict(self.FILM, imdb_id='tt15239678')]))
        titles, types = self.refresh_metadata_cache.call_args.args
        self.assertEqual((titles, types, self.refresh_metadata_cache.call_args.kwargs), (['Dune Part Two (2024)'], ['movie'], {'imdb_ids': ['tt15239678']}))

    def test_the_main_loop_part_reads_and_writes_no_file(self):
        self.stub.popup.get_visible.return_value = True
        with mock.patch.object(rt, 'load_media_cache', side_effect=AssertionError('disk on the main loop')), \
                mock.patch.object(rt, 'update_media_cache', side_effect=AssertionError('disk on the main loop')):
            self.assertFalse(self.stub._discovery_refresh())
        self.stub.refresh_list.assert_called_once_with(keep_open=True)  # nobody asked for it: the popup stays
        self.stub.on_new_items.assert_not_called()

    def test_dismissing_saves_a_sorted_list_under_the_lock(self):
        self.stub._dismiss_discovery([self.FILM, self.OTHER])
        self.assertEqual(self.saved[-1]['media_discovery_seen'], sorted([rt._cache_key(self.FILM), rt._cache_key(self.OTHER)]))
        self.assertEqual(self.lock_held_when_saved, [True])

    def test_dismissing_one_keeps_the_dismissals_already_there_and_refreshes_the_list(self):
        self.stub.state['media_discovery_seen'] = ['older']
        self.stub._on_discovery_dismiss(None, self.FILM)
        self.assertEqual(self.stub.state['media_discovery_seen'], sorted(['older', rt._cache_key(self.FILM)]))
        self.assertEqual(self.idle[-1], (self.stub.refresh_list, (True,)))

    def test_a_broken_dismissal_list_in_the_state_is_ignored(self):
        self.stub.state['media_discovery_seen'] = ['ok', 5, None, ['x']]
        self.assertEqual(self.stub._discovery_seen(), {'ok'})

    def test_a_check_that_is_still_running_is_not_started_again(self):
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.stub.start_discovery_fetch()
            self.stub.start_discovery_fetch()
        self.assertEqual(thread.call_count, 1)
        rt._discovery_running.release()  # what the thread's end would do

    def test_the_guard_is_released_when_a_check_fails(self):
        with mock.patch.object(self.stub, '_fetch_discovery_bg', side_effect=RuntimeError('boom')):
            self.assertTrue(rt._discovery_running.acquire(blocking=False))
            self.stub._fetch_discovery_guarded()  # does not raise
        self.assertTrue(rt._discovery_running.acquire(blocking=False))
        rt._discovery_running.release()


class FakeChartDriver:
    """A plugin that lists a chart: `chart` is {source: [episodes]} or an Exception to raise."""
    name = 'imdb-charts'
    order = 'newest'

    def __init__(self, charts):
        self.charts = charts

    def list_episodes(self, target):
        result = self.charts[target]
        if isinstance(result, Exception):
            raise result
        return 'Chart', [dict(e) for e in result]


MOVIES = 'https://www.imdb.com/chart/moviemeter/'
SERIES = 'https://www.imdb.com/chart/tvmeter/'


def chart_episode(imdb_id, title, **extra):
    return {'id': imdb_id, 'title': title, 'date': '', 'url': f'https://www.imdb.com/title/{imdb_id}/', 'ref': 'chart', **extra}


class TestWhoRedrawsAfterAChoice(unittest.TestCase):
    ITEM = {'_cache_key': 'imdb:tt1', 'title': 'Film', 'type': 'movie', 'imdb_id': 'tt1', 'urls': {'imdb-charts': 'https://www.imdb.com/title/tt1/'}, '_plugin': 'imdb-charts'}

    def setUp(self):
        isolate_media_caches(self)
        self.stub = Stub()
        self.idle = []
        for name, value in (('save_state', mock.Mock()), ('save_media', mock.Mock()), ('get_cached_metadata', mock.Mock(return_value=None))):
            patcher = mock.patch.object(rt, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(rt.GLib, 'idle_add', side_effect=lambda f, *a: self.idle.append(f))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.stub.media_registry.finding = [FakeFinder('fsonline_one', None)]

    def test_by_default_the_whole_list_is_built_again_after_the_state_is_saved(self):
        with mock.patch.object(rt.threading, 'Thread'):
            self.stub._on_discovery_row_activated(dict(self.ITEM))
        self.stub._on_discovery_dismiss(None, dict(self.ITEM))
        self.assertEqual(self.idle.count(self.stub.refresh_list), 2)

    def test_a_caller_that_takes_the_row_away_itself_asks_for_no_rebuild(self):
        with mock.patch.object(rt.threading, 'Thread'):
            self.stub._on_discovery_row_activated(dict(self.ITEM), rebuild=False)
        self.stub._on_discovery_dismiss(None, dict(self.ITEM), rebuild=False)
        self.assertNotIn(self.stub.refresh_list, self.idle)
        self.assertEqual(self.stub.state['media_discovery_seen'], ['imdb:tt1'])  # but it is still dismissed and watched
        self.assertIn('imdb:tt1', self.stub.media['watch'])


class TestDiscoveryFromCharts(unittest.TestCase):
    """`discovery=` names the sources of the discovery list: charts, whose titles come in their order and
    already have IMDb ids."""

    def setUp(self):
        isolate_media_caches(self)
        self.idle = []
        self.stub = Stub()
        self.stub.popup.get_visible.return_value = True
        self.charts = {MOVIES: [chart_episode('tt1', 'First Film'), chart_episode('tt2', 'Second Film')],
                       SERIES: [chart_episode('tt3', 'First Show')]}
        self.driver = FakeChartDriver(self.charts)
        self.stub.media_registry.driver_for = lambda source: (self.driver, source)
        self.settings = {'discovery_types': ('movies', 'series'), 'interval': 3600,
                         'discovery': [(MOVIES, 'movie'), (SERIES, 'series')]}
        for name, value in (('load_media_settings', mock.Mock(side_effect=lambda: dict(self.settings))),
                            ('save_state', mock.Mock()), ('refresh_metadata_cache', mock.Mock(return_value=0)),
                            ('get_cached_metadata', mock.Mock(return_value=None))):
            patcher = mock.patch.object(rt, name, value)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(rt.GLib, 'idle_add', side_effect=lambda f, *a: self.idle.append((f, a)))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.plugin = FakePlugin('fsonline', [{'title': 'Site Film (2024)', 'type': 'movie', 'url': 'https://f/x'}])
        self.stub.media_registry.discovery = [self.plugin]

    def titles(self):
        return [i['title'] for i in rt.get_all_cached_items(rt.load_media_cache())]

    def test_the_titles_of_the_charts_are_the_list_in_the_order_of_the_charts(self):
        self.stub._fetch_discovery_bg()
        self.assertEqual(self.titles(), ['First Film', 'First Show', 'Second Film'])  # rank 1, rank 1, rank 2
        first = rt.load_media_cache()['imdb:tt1']
        self.assertEqual((first['type'], first['imdb_id'], first['rank'], first['urls']),
                         ('movie', 'tt1', 1, {'imdb-charts': 'https://www.imdb.com/title/tt1/'}))
        self.assertEqual(rt.load_media_cache()['imdb:tt3']['type'], 'series')

    def test_the_plugins_own_discovery_is_not_used_when_charts_are_named(self):
        self.stub._fetch_discovery_bg()
        self.plugin.module.fetch_discovery.assert_not_called()
        self.assertNotIn('Site Film (2024)', self.titles())

    def test_without_charts_named_the_plugins_are_asked_as_before(self):
        self.settings['discovery'] = []
        self.stub._fetch_discovery_bg()
        self.plugin.module.fetch_discovery.assert_called_once()
        self.assertEqual(self.titles(), ['Site Film (2024)'])

    def test_new_titles_are_listed_without_a_sound_or_the_popup(self):
        self.stub._fetch_discovery_bg()
        self.assertEqual(self.titles(), ['First Film', 'First Show', 'Second Film'])
        run_idle(self.idle).assert_not_called()
        self.stub.on_new_items.assert_not_called()

    def test_a_kind_that_is_not_in_discovery_types_is_not_read(self):
        self.settings['discovery_types'] = ('movies',)
        self.stub._fetch_discovery_bg()
        self.assertEqual(self.titles(), ['First Film', 'Second Film'])

    def test_a_title_that_leaves_the_chart_goes_from_the_list_and_returns_with_it(self):
        self.stub._fetch_discovery_bg()
        self.charts[MOVIES] = [chart_episode('tt2', 'Second Film')]
        self.stub._fetch_discovery_bg()
        self.assertEqual(self.titles(), ['Second Film', 'First Show'])  # rank 1 of the movies, rank 1 of the series
        self.charts[MOVIES] = [chart_episode('tt1', 'First Film'), chart_episode('tt2', 'Second Film')]
        self.stub._fetch_discovery_bg()
        self.assertIn('First Film', self.titles())

    def test_a_chart_that_cannot_be_read_leaves_its_titles_and_does_not_stop_the_other(self):
        self.stub._fetch_discovery_bg()
        self.charts[SERIES] = OSError('imdb is down')
        self.charts[MOVIES] = [chart_episode('tt9', 'Brand New Film')]
        self.stub._fetch_discovery_bg()
        self.assertIn('First Show', self.titles())          # not hidden by a failure
        self.assertIn('Brand New Film', self.titles())      # the movie chart was read
        self.assertNotIn('First Film', self.titles())       # and has moved on

    def test_a_chart_that_came_back_empty_hides_nothing(self):
        self.stub._fetch_discovery_bg()
        self.charts[MOVIES] = []
        self.stub._fetch_discovery_bg()
        self.assertEqual(sorted(self.titles()), ['First Film', 'First Show', 'Second Film'])

    def test_a_dismissed_title_is_not_announced_again_whatever_its_rank(self):
        seen = set()
        rt.mark_seen(seen, {'imdb_id': 'tt1', 'title': 'First Film'})
        self.stub.state['media_discovery_seen'] = sorted(seen)
        self.stub._fetch_discovery_bg()
        self.assertEqual([i['title'] for i in self.stub.get_discovery_items()], ['First Show', 'Second Film'])

    def test_every_listed_title_is_looked_up_by_its_imdb_id(self):
        self.stub._fetch_discovery_bg()
        titles, types = self.refresh_metadata_cache.call_args.args
        self.assertEqual(sorted(zip(titles, types, self.refresh_metadata_cache.call_args.kwargs['imdb_ids'])),
                         [('First Film', 'movie', 'tt1'), ('First Show', 'series', 'tt3'), ('Second Film', 'movie', 'tt2')])

    def test_the_titles_on_the_watch_list_are_looked_up_too(self):
        self.stub.media['watch']['imdb:tt7'] = rt.new_watch_entry({'title': 'Watched', 'type': 'movie', 'imdb_id': 'tt7'}, 1, year='2020')
        self.stub._fetch_discovery_bg()
        titles = self.refresh_metadata_cache.call_args.args[0]
        self.assertIn('Watched (2020)', titles)
        self.assertIn('tt7', self.refresh_metadata_cache.call_args.kwargs['imdb_ids'])

    def test_a_chart_item_takes_what_the_plugin_gives_of_its_year_but_not_the_date_it_was_read(self):
        self.charts[MOVIES] = [chart_episode('tt1', 'Dune', year='2021')]
        self.charts[SERIES] = [chart_episode('tt2', 'Show', year='soon')]
        self.stub._fetch_discovery_bg()
        cache = rt.load_media_cache()
        self.assertEqual((cache['imdb:tt1']['year'], cache['imdb:tt2']['year']), ('2021', ''))

    def test_what_is_not_an_imdb_id_is_not_taken_for_one(self):
        self.charts[MOVIES] = [chart_episode('some-slug', 'Odd One')]
        self.stub._fetch_discovery_bg()
        self.assertEqual([k for k in rt.load_media_cache() if 'odd one' in k], ['fallback:movie:odd one:'])


class TestWatchingATitle(unittest.TestCase):
    ITEM = {'_cache_key': 'imdb:tt15239678', 'title': 'Dune: Part Two', 'type': 'movie', 'imdb_id': 'tt15239678',
            'urls': {'imdb-charts': 'https://www.imdb.com/title/tt15239678/'}, '_plugin': 'imdb-charts',
            'id': 'https://www.imdb.com/title/tt15239678/'}

    def setUp(self):
        isolate_media_caches(self)
        self.idle = []
        self.stub = Stub()
        self.stub.start_media_check = mock.Mock()
        self.settings = {'discovery_types': ('movies', 'series'), 'interval': 3600, 'discovery': []}
        for name, value in (('load_media_settings', mock.Mock(side_effect=lambda: dict(self.settings))),
                            ('save_state', mock.Mock()), ('save_media', mock.Mock()),
                            ('load_media_movies', mock.Mock(return_value=set())),
                            ('get_cached_metadata', mock.Mock(return_value=None))):
            patcher = mock.patch.object(rt, name, value)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(rt.GLib, 'idle_add', side_effect=lambda f, *a: self.idle.append((f, a)))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.site = FakeFinder('fsonline_one', 'https://fsonline.one/film/dune-part-two-2024')
        self.stub.media_registry.finding = [self.site]

    def watch_entry(self, **extra):
        entry = rt.new_watch_entry(self.ITEM, 1000, year='2024')
        entry.update(extra)
        self.stub.media['watch'][self.ITEM['_cache_key']] = entry
        return entry

    # --- the left click

    def test_a_click_puts_the_title_on_the_watch_list_with_its_year_and_dismisses_it_from_discovery(self):
        self.get_cached_metadata.return_value = {'year': '2024'}
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.stub._on_discovery_row_activated(dict(self.ITEM))
        entry = self.stub.media['watch']['imdb:tt15239678']
        self.assertEqual((entry['title'], entry['year'], entry['type'], entry['imdb_id'], entry['source']),
                         ('Dune: Part Two', '2024', 'movie', 'tt15239678', None))
        self.assertEqual(self.stub.state['media_discovery_seen'], ['imdb:tt15239678'])
        self.save_media.assert_called()
        thread.assert_called_once()  # the first search starts at once, in a thread
        self.stub.start_media_check.assert_not_called()  # nothing to read yet

    def test_a_series_year_range_gives_its_first_year(self):
        self.get_cached_metadata.return_value = {'year': '2019–2024'}
        with mock.patch.object(rt.threading, 'Thread'):
            self.stub._on_discovery_row_activated(dict(self.ITEM, type='series'))
        self.assertEqual(self.stub.media['watch']['imdb:tt15239678']['year'], '2019')

    def test_a_year_that_is_not_known_is_empty(self):
        with mock.patch.object(rt.threading, 'Thread'):
            self.stub._on_discovery_row_activated(dict(self.ITEM))
        self.assertEqual(self.stub.media['watch']['imdb:tt15239678']['year'], '')

    def test_a_second_click_on_a_title_already_watched_does_not_start_it_over(self):
        entry = self.watch_entry(checked=5.0)
        with mock.patch.object(rt.threading, 'Thread'):
            self.stub._on_discovery_row_activated(dict(self.ITEM))
        self.assertEqual(self.stub.media['watch']['imdb:tt15239678'], entry)

    def test_a_title_that_is_already_looked_for_does_nothing_when_clicked(self):
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.stub._on_discovery_row_activated(dict(self.ITEM, watching=True))
        thread.assert_not_called()
        self.assertEqual(self.stub.media['watch'], {})

    def direct_item(self, kind):
        """A title of a site's own list: it is the page of the site already, there is nothing to look for."""
        item = dict(self.ITEM, imdb_id=None, _plugin='fsonline_one', id='https://fsonline.one/film/x', type=kind,
                    urls={'fsonline_one': 'https://fsonline.one/film/x'})
        item['_cache_key'] = rt._cache_key(item)  # 'fallback:...': the title has no IMDb id
        return item

    def test_without_a_plugin_that_can_find_titles_a_click_adds_the_page_as_a_source_and_a_film_is_not_tracked(self):
        self.stub.media_registry.finding = []
        item = self.direct_item('movie')
        self.stub._on_discovery_row_activated(item)
        source = 'fsonline_one:https://fsonline.one/film/x'
        self.assertEqual((self.stub.media['sources'][source]['title'], self.stub.media['sources'][source]['movie']), ('Dune: Part Two', True))
        self.assertEqual(self.stub.media['watch'][item['_cache_key']]['source'], source)  # on the list, with its site known
        self.assertEqual(self.stub.track_item_count(), 0)  # a film that a site has is in Watch, not in Track
        self.assertEqual(self.stub.state['media_discovery_seen'], [item['_cache_key']])
        self.stub.start_media_check.assert_called_once_with(only=[source])

    def test_a_click_on_a_series_that_is_a_page_of_a_site_puts_it_in_track_as_followed(self):
        item = self.direct_item('series')
        self.stub._on_discovery_row_activated(item)
        source = 'fsonline_one:https://fsonline.one/film/x'
        record = self.stub.media['watch'][item['_cache_key']]
        self.assertEqual((record['type'], record['source'], rt.is_following(record)), ('series', source, True))  # old code: no record, so not in Track
        self.assertEqual(self.stub.track_item_count(), 1)
        self.assertFalse(self.stub.media['sources'][source]['movie'])
        self.stub.start_media_check.assert_called_once_with(only=[source])

    def test_a_series_stays_in_track_until_it_is_removed_from_watch_and_then_never_comes_back_to_discover(self):
        item = self.direct_item('series')
        self.stub._on_discovery_row_activated(item)
        self.stub._media_rows_removed = mock.Mock()  # the main loop's, which idle_add does not run here
        source = 'fsonline_one:https://fsonline.one/film/x'
        self.stub.media['sources'][source]['episodes'] = [ep('a', 1)]
        self.stub.media['sources'][source]['watched'] = ['a']  # all watched: hidden from Watch, still followed
        self.assertEqual((self.stub.track_item_count(), self.stub.media_source_urls()), (1, []))
        self.stub._remove_dynamic_source(source)  # removed from the Watch tab's menu
        self.assertEqual((self.stub.track_item_count(), self.stub.media['watch']), (0, {}))
        self.assertEqual(self.stub.state['media_discovery_seen'], [item['_cache_key']])

    def test_a_film_leaves_track_for_watch_when_a_site_has_it_and_a_series_found_by_a_search_stays(self):
        self.watch_entry()
        series = rt.new_watch_entry(dict(self.ITEM, title='A Show', type='series'), 1000)
        self.stub.media['watch']['imdb:tt9'] = series
        self.assertEqual(self.stub.track_item_count(), 2)  # both are looked for
        self.stub._search_watched()
        self.assertEqual(self.stub.track_item_count(), 1)  # the film has a source: it is in the media list, not in Track
        self.assertEqual([k for k, w in self.stub.media['watch'].items() if rt.is_tracked(w)], ['imdb:tt9'])
        self.assertTrue(rt.is_following(self.stub.media['watch']['imdb:tt9']))

    # --- the episode a series is to be watched from

    START = {'season': 2, 'episode': 3}

    def test_the_start_of_a_series_still_looked_for_is_kept_and_goes_to_its_source_when_a_site_has_it(self):
        self.watch_entry(type='series')
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.assertTrue(self.stub._set_series_start('imdb:tt15239678', self.START))
        thread.assert_not_called()  # no source, nothing to download or cancel
        self.assertEqual(self.stub.media['watch']['imdb:tt15239678']['start'], self.START)
        self.stub._search_watched()
        source = 'fsonline_one:https://fsonline.one/film/dune-part-two-2024'
        self.assertEqual(self.stub.media['sources'][source]['start'], self.START)

    def test_a_start_set_while_the_sites_were_asked_is_not_lost(self):
        self.watch_entry(type='series')
        self.site.module.find.side_effect = lambda **kw: (
            self.stub._set_series_start('imdb:tt15239678', self.START), 'https://fsonline.one/film/x')[1]
        with mock.patch.object(rt.threading, 'Thread'):
            self.stub._search_watched()
        self.assertEqual(self.stub.media['sources']['fsonline_one:https://fsonline.one/film/x']['start'], self.START)

    def test_a_start_set_once_the_source_was_read_marks_the_earlier_episodes_watched_and_plans_again(self):
        source = 'fsonline_one:https://f/serial/x'
        self.stub.media['sources'][source] = entry_with(ep('a', 1), dict(ep('b', 2), season=2), dict(ep('c', 3), season=2))
        self.watch_entry(type='series', source=source)
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.stub._set_series_start('imdb:tt15239678', self.START)
        self.assertEqual(self.stub.media['sources'][source]['watched'], ['a', 'b'])
        self.assertEqual(thread.call_args.kwargs['target'], self.stub._replan_after_start)
        self.assertEqual(thread.call_args.kwargs['args'], (source, True))
        order = []
        self.stub._cancel_source_downloads = mock.Mock(side_effect=lambda url: order.append(('cancel', url)))
        self.stub._plan_media_downloads = mock.Mock(side_effect=lambda: order.append('plan'))
        self.stub._replan_after_start(source, True)
        self.assertEqual(order, [('cancel', source), 'plan'])
        self.assertIn((self.stub._refresh_media_accordions, ()), self.idle)

    def test_a_start_that_skips_nothing_new_cancels_nothing(self):
        source = 'fsonline_one:https://f/serial/x'
        self.stub.media['sources'][source] = entry_with(dict(ep('a', 1), season=2, episode=3))
        self.watch_entry(type='series', source=source)
        with mock.patch.object(rt.threading, 'Thread') as thread:
            self.stub._set_series_start('imdb:tt15239678', self.START)
        self.assertEqual(thread.call_args.kwargs['args'], (source, False))

    def test_the_start_can_be_taken_away(self):
        self.watch_entry(type='series', start=self.START)
        self.stub._set_series_start('imdb:tt15239678', None)
        self.assertIsNone(self.stub.media['watch']['imdb:tt15239678']['start'])

    def test_only_a_series_on_the_list_has_a_start(self):
        self.watch_entry()  # a film
        self.assertFalse(self.stub._set_series_start('imdb:tt15239678', self.START))
        self.assertFalse(self.stub._set_series_start('imdb:nobody', self.START))
        self.assertIsNone(self.stub.media['watch']['imdb:tt15239678']['start'])

    def test_what_is_not_a_start_is_no_start(self):
        self.watch_entry(type='series', start=self.START)
        self.stub._set_series_start('imdb:tt15239678', {'season': 'two', 'episode': 3})
        self.assertIsNone(self.stub.media['watch']['imdb:tt15239678']['start'])

    # --- the search

    def test_a_title_a_site_has_becomes_a_film_source_that_is_read_at_once(self):
        self.watch_entry()
        self.stub._search_watched()
        source = 'fsonline_one:https://fsonline.one/film/dune-part-two-2024'
        record = self.stub.media['watch']['imdb:tt15239678']
        self.assertEqual(record['source'], source)
        self.assertIsNotNone(record['checked'])
        entry = self.stub.media['sources'][source]
        self.assertEqual((entry['title'], entry['movie']), ('Dune: Part Two', True))
        self.stub.start_media_check.assert_called_once_with(only=[source])
        self.site.module.find.assert_called_once_with(title='Dune: Part Two', year='2024', imdb_id='tt15239678', kind='movie')

    def test_a_series_found_is_not_a_film(self):
        self.watch_entry(type='series')
        self.stub._search_watched()
        self.assertFalse(self.stub.media['sources']['fsonline_one:https://fsonline.one/film/dune-part-two-2024']['movie'])

    def test_a_title_no_site_has_stays_on_the_list_and_is_asked_again_only_after_the_wait(self):
        self.site.module.find.return_value = None
        self.watch_entry()
        self.stub._search_watched()
        self.assertIsNone(self.stub.media['watch']['imdb:tt15239678']['source'])
        self.stub.start_media_check.assert_not_called()
        self.stub._search_watched()  # at once again: not due
        self.assertEqual(self.site.module.find.call_count, 1)
        self.stub.media['watch']['imdb:tt15239678']['checked'] -= 3601
        self.stub._search_watched()
        self.assertEqual(self.site.module.find.call_count, 2)

    def test_a_title_that_is_found_is_not_looked_for_again(self):
        self.watch_entry()
        self.stub._search_watched()
        self.stub.media['watch']['imdb:tt15239678']['checked'] -= 10 ** 6
        self.stub._search_watched()
        self.assertEqual(self.site.module.find.call_count, 1)

    def test_without_a_plugin_that_can_find_titles_the_time_is_still_noted(self):
        self.stub.media_registry.finding = []
        self.watch_entry()
        self.stub._search_watched()
        self.assertIsNotNone(self.stub.media['watch']['imdb:tt15239678']['checked'])

    def test_a_title_stopped_while_the_sites_were_asked_is_left_stopped(self):
        self.watch_entry()
        self.site.module.find.side_effect = lambda **kw: (self.stub.media['watch'].clear(), 'https://fsonline.one/film/x')[1]
        self.stub._search_watched()
        self.assertEqual((self.stub.media['watch'], self.stub.media['sources']), ({}, {}))

    def test_the_sites_are_asked_outside_the_media_lock(self):
        self.watch_entry()
        held = []
        self.site.module.find.side_effect = lambda **kw: (held.append(self.stub._media_data_lock.locked()), None)[1]
        self.stub._search_watched()
        self.assertEqual(held, [False])

    def test_only_one_search_runs_at_a_time(self):
        self.watch_entry()
        self.assertTrue(rt._watch_searching.acquire(blocking=False))
        try:
            self.stub._search_watched()
        finally:
            rt._watch_searching.release()
        self.site.module.find.assert_not_called()

    def test_a_search_that_breaks_releases_its_guard(self):
        self.watch_entry()
        with mock.patch.object(rt, 'find_source', side_effect=RuntimeError('boom')):
            self.stub._search_watched()
        self.assertTrue(rt._watch_searching.acquire(blocking=False))
        rt._watch_searching.release()

    def test_a_full_media_check_looks_for_the_titles_and_one_of_particular_sources_does_not(self):
        self.stub._search_watched = mock.Mock()
        self.stub._plan_media_downloads = mock.Mock()
        self.stub._check_media(only=['x'])
        self.stub._search_watched.assert_not_called()
        self.stub._check_media()
        self.stub._search_watched.assert_called_once_with()

    # --- the pending rows and the right click

    def test_a_title_being_looked_for_is_the_first_row_of_the_discovery_list_the_newest_first(self):
        self.watch_entry()
        self.stub.media['watch']['imdb:tt2'] = rt.new_watch_entry({'title': 'Later', 'imdb_id': 'tt2'}, 2000)
        found = rt.new_watch_entry({'title': 'Found', 'imdb_id': 'tt3'}, 3000)
        found['source'] = 'p:u'
        self.stub.media['watch']['imdb:tt3'] = found
        rt.update_media_cache(lambda c: rt.get_or_create_entry(c, {'title': 'Listed', 'imdb_id': 'tt9', 'type': 'movie', '_plugin': 'p', 'url': 'u', 'rank': 1}))
        items = self.stub.get_discovery_items()
        self.assertEqual([(i['title'], bool(i.get('watching'))) for i in items], [('Later', True), ('Dune: Part Two', True), ('Listed', False)])
        # discovery_source_urls() now returns only cached discovery items (not watching items)
        # Watching items are shown in the Track tab of the MediaAccordion
        self.assertEqual(self.stub.discovery_source_urls(), ['discovery:imdb:tt9'])

    def test_a_dismissed_title_that_is_being_looked_for_still_shows_as_such(self):
        self.watch_entry()
        self.stub.state['media_discovery_seen'] = ['imdb:tt15239678']
        self.assertEqual([i['title'] for i in self.stub.get_discovery_items()], ['Dune: Part Two'])

    def test_a_right_click_on_a_title_being_looked_for_stops_it_and_it_never_comes_back(self):
        self.watch_entry()
        self.stub._on_discovery_dismiss(None, dict(self.ITEM, watching=True))
        self.assertEqual(self.stub.media['watch'], {})
        self.assertEqual(self.stub.state['media_discovery_seen'], ['imdb:tt15239678'])
        self.assertEqual(self.stub.get_discovery_items(), [])

    def test_a_right_click_on_a_listed_title_dismisses_it_for_good_and_does_not_watch_it(self):
        rt.update_media_cache(lambda c: rt.get_or_create_entry(c, {'title': 'Nope', 'imdb_id': 'tt5', 'type': 'movie', '_plugin': 'p', 'url': 'u'}))
        item = self.stub.get_discovery_items()[0]
        self.stub._on_discovery_dismiss(None, item)
        self.assertEqual(self.stub.get_discovery_items(), [])
        self.assertEqual(self.stub.media['watch'], {})
        # and the next time the chart lists it, it is not announced and not shown
        rt.update_media_cache(lambda c: rt.get_new_items(c, [{'title': 'Nope', 'imdb_id': 'tt5', 'type': 'movie', '_plugin': 'p', 'url': 'u'}],
                                                         set(self.stub.state['media_discovery_seen'])))
        self.assertEqual(self.stub.get_discovery_items(), [])

    # --- when the title has been found

    def test_a_source_taken_away_takes_its_watch_record_with_it(self):
        self.watch_entry(source='fsonline_one:https://x')
        self.stub.media['watch']['imdb:other'] = rt.new_watch_entry({'title': 'Other'}, 1)
        with self.stub._media_data_lock:
            self.stub._forget_watch_of({'fsonline_one:https://x'})
        self.assertEqual(list(self.stub.media['watch']), ['imdb:other'])

    def test_a_film_added_by_a_click_is_a_film_to_the_rest_of_the_app(self):
        self.stub.media['sources']['p:u'] = entry_with(ep('a', 1))
        self.stub.media['sources']['p:u']['movie'] = True
        self.load_media_movies.return_value = {'configured-film'}
        self.assertTrue(self.stub._is_movie('p:u'))
        self.assertTrue(self.stub._is_movie('configured-film'))
        self.assertFalse(self.stub._is_movie('other'))
        self.assertEqual(self.stub._movie_sources(), {'p:u', 'configured-film'})


class FakeFinder:
    def __init__(self, name, url):
        self.name = name
        self.module = mock.Mock()
        self.module.find = mock.Mock(return_value=url)


class TestATitleWhosePluginIsGone(MediaCase):
    """A title that a site was found to have is looked for again by the plugins that are loaded when the
    plugin of that site is not (removed, or parked by an underscore in its file name)."""

    GONE = 'sitefilme_com:https://sitefilme.example/online/1/'
    KEY = 'imdb:tt15239678'
    FOUND = 'https://fsonline.example/film/dune-part-two-2024'
    NEW = 'fsonline_one:' + FOUND

    def setUp(self):
        super().setUp()
        self.sources = []  # [media] holds nothing: only the watch list has sources
        self.stub = Stub()
        self.stub.start_media_check = mock.Mock()
        self.stub._plan_media_downloads = mock.Mock()
        self.stub._media_rows_removed = mock.Mock()  # the main loop's, which idle_add does not run here
        self.site = FakeFinder('fsonline_one', self.FOUND)
        self.stub.media_registry.finding = [self.site]

    def on_the_list(self, entry=None, source=None, kind='movie'):
        """A title on the watch list that `source` has, with what is known of that source."""
        source = source or self.GONE
        record = rt.new_watch_entry({'title': 'Dune: Part Two', 'type': kind, 'imdb_id': 'tt15239678'}, 1000, year='2024')
        record.update(source=source, checked=2000.0)
        self.stub.media['watch'][self.KEY] = record
        self.stub.media['sources'][source] = entry or entry_with(ep('m'), title='Dune: Part Two')
        return record

    def test_a_title_waiting_on_a_plugin_that_is_gone_is_found_again_by_the_one_that_is_loaded(self):
        record = self.on_the_list()
        self.stub._check_media()
        self.assertEqual(record['source'], self.NEW)
        self.assertNotIn(self.GONE, self.stub.media['sources'])
        self.assertIn(self.NEW, self.stub.media['sources'])
        self.assertNotIn(self.GONE, self.stub.media_errors)  # not read: no "no source handler" on its row
        self.site.module.find.assert_called_once()
        self.stub.start_media_check.assert_called_once_with(only=[self.NEW])
        self.assertEqual(self.queued(self.stub, '_media_rows_removed'), [([self.GONE],)])

    def test_when_no_plugin_has_it_the_title_is_looked_for_at_every_check_again(self):
        self.site.module.find.return_value = None
        record = self.on_the_list()
        self.stub._check_media()
        self.assertIsNone(record['source'])
        self.assertTrue(rt.is_searching(record))  # in Track as "Looking for a source..."
        self.assertNotIn(self.GONE, self.stub.media['sources'])
        self.assertIsNotNone(record['checked'])  # asked now, and again after the interval

    def test_its_queued_downloads_and_statuses_go(self):
        self.on_the_list()
        self.stub._media_queue = [(self.GONE, 'm'), (URL, 'a')]
        self.stub.media_status[(self.GONE, 'm')] = ('queued', 0)
        self.stub._check_media()
        self.assertEqual(self.stub._media_queue, [(URL, 'a')])
        self.assertNotIn((self.GONE, 'm'), self.stub.media_status)

    def test_a_download_in_flight_is_stopped_before_the_source_goes(self):
        self.on_the_list()
        order = []
        self.stub._cancel_source_downloads = lambda url: order.append(('cancel', url, self.GONE in self.stub.media['sources']))
        self.stub._check_media()
        self.assertEqual(order, [('cancel', self.GONE, True)])

    def test_the_start_of_a_series_is_kept_for_the_new_source(self):
        record = self.on_the_list(kind='series')
        record['start'] = {'season': 2, 'episode': 3}
        self.stub._check_media()
        self.assertEqual(self.stub.media['sources'][self.NEW]['start'], {'season': 2, 'episode': 3})

    def test_an_episode_on_disk_keeps_the_source_to_be_watched(self):
        entry = entry_with(ep('m'), title='Dune: Part Two', files={'m': {'video': self.touch('m.ts'), 'subs': []}})
        record = self.on_the_list(entry)
        self.stub._check_media()
        self.assertEqual(record['source'], self.GONE)
        self.assertIn(self.GONE, self.stub.media['sources'])
        self.site.module.find.assert_not_called()
        self.assertIn(self.GONE, self.stub.media_errors)  # as for any source no plugin understands

    def test_a_file_that_is_recorded_but_gone_from_the_disk_is_not_something(self):
        entry = entry_with(ep('m'), title='Dune: Part Two', files={'m': {'video': os.path.join(self.dir, 'gone.ts'), 'subs': []}})
        record = self.on_the_list(entry)
        self.stub._check_media()
        self.assertEqual(record['source'], self.NEW)

    def test_a_watched_episode_keeps_the_source(self):
        record = self.on_the_list(entry_with(ep('a', 1), ep('b', 2), watched=['a']), kind='series')
        self.stub._check_media()
        self.assertEqual(record['source'], self.GONE)
        self.site.module.find.assert_not_called()

    def test_an_episode_that_a_start_point_skipped_does_not(self):
        entry = entry_with(ep('a', 1), ep('b', 2), watched=['a'])
        entry['skipped'] = ['a']
        record = self.on_the_list(entry, kind='series')
        self.stub._check_media()
        self.assertEqual(record['source'], self.NEW)

    def test_nothing_is_done_while_a_plugin_failed_to_load_since_it_may_be_that_one(self):
        self.stub.media_registry.errors = {'sitefilme_com.py': 'SyntaxError: invalid syntax'}
        record = self.on_the_list()
        self.stub._check_media()
        self.assertEqual(record['source'], self.GONE)
        self.assertIn(self.GONE, self.stub.media['sources'])
        self.site.module.find.assert_not_called()

    def test_a_title_whose_plugin_is_loaded_is_left_alone(self):
        source = 'fsonline_one:https://fsonline.example/film/x'
        self.stub.media_registry.by_source[source] = FakeDriver('fsonline_one', 'oldest')
        record = self.on_the_list(source=source)
        self.stub._check_media()
        self.assertEqual(record['source'], source)
        self.assertIn(source, self.stub.media['sources'])
        self.site.module.find.assert_not_called()

    def test_a_check_of_particular_sources_leaves_it_to_the_next_full_one(self):
        record = self.on_the_list()
        self.stub._check_media(only=[URL])
        self.assertEqual(record['source'], self.GONE)

    # --- with the real registry: a file with a leading underscore is not a plugin

    def registry_with(self, **files):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        for name, text in files.items():
            with open(os.path.join(folder, name + '.py'), 'w') as f:
                f.write(text)
        return rt.MediaSources(folder)

    SITE_A = """NAME = 'sitea'
def list_episodes(source):
    return 'Dune', []
"""
    SITE_B = """NAME = 'siteb'
def find(title, year=None, imdb_id=None, kind='movie'):
    return 'https://siteb.example/dune'
def list_episodes(source):
    return 'Dune', []
"""

    def test_a_plugin_parked_by_an_underscore_is_gone_for_the_titles_it_found(self):
        self.stub.media_registry = self.registry_with(_sitea=self.SITE_A, siteb=self.SITE_B)
        record = self.on_the_list(source='sitea:https://sitea.example/1')
        self.stub._check_media()
        self.assertEqual(record['source'], 'siteb:https://siteb.example/dune')
        self.assertNotIn('sitea:https://sitea.example/1', self.stub.media['sources'])

    def test_the_same_plugin_with_its_own_name_is_not(self):
        self.stub.media_registry = self.registry_with(sitea=self.SITE_A, siteb=self.SITE_B)
        record = self.on_the_list(source='sitea:https://sitea.example/1')
        self.stub._check_media()
        self.assertEqual(record['source'], 'sitea:https://sitea.example/1')
        self.assertIn('sitea:https://sitea.example/1', self.stub.media['sources'])
        self.assertEqual(self.stub.media_registry.errors, {})


class TestTheOrderOfAddedSources(MediaCase):
    def make(self):
        stub = Stub()
        self.video = self.touch('v.mkv')
        stub.media['sources'] = {
            'p:old-ready': entry_with(ep('a', 1), files={'a': {'video': self.video, 'subs': []}}),
            'p:newer-downloading': entry_with(ep('b', 1)),
            'p:newest-ready': entry_with(ep('c', 1), files={'c': {'video': self.video, 'subs': []}}),
            'p:all-watched': entry_with(ep('d', 1), watched=['d'], files={'d': {'video': self.video, 'subs': []}}),
        }
        return stub

    def test_added_sources_come_before_the_configured_ones_those_that_can_be_watched_first_then_the_newest(self):
        self.sources = [(URL, None, None)]
        stub = self.make()
        stub.media['sources'][URL] = entry_with(ep('z', 1))
        self.assertEqual(stub.media_source_urls(), ['p:newest-ready', 'p:old-ready', 'p:newer-downloading', URL])

    def test_a_film_added_by_a_click_that_was_watched_and_is_due_is_removed_like_a_configured_one(self):
        self.sources = []
        stub = Stub()
        stub.media['sources']['p:film'] = entry_with(ep('f', 1), watched=['f'], title='Film',
                                                      files={'f': {'video': self.touch('film.mkv'), 'subs': []}})
        stub.media['sources']['p:film']['movie'] = True
        stub.media['sources']['p:film']['remove_at'] = time_now() - 10
        stub._media_rows_removed = mock.Mock()
        with mock.patch.object(rt, 'move_to_trash', return_value=True), mock.patch.object(rt, 'remove_media_sources'):
            self.assertEqual(stub.remove_due_movies(), ['p:film'])
        self.assertNotIn('p:film', stub.media['sources'])

    def test_a_series_added_by_a_click_is_not_removed_as_a_film(self):
        stub = Stub()
        stub.media['sources']['p:show'] = entry_with(ep('s', 1), watched=['s'])
        stub.media['sources']['p:show']['remove_at'] = time_now() - 10
        stub._media_rows_removed = mock.Mock()
        self.assertEqual(stub.remove_due_movies(), [])


class TestFromAChartToASource(unittest.TestCase):
    """The whole way, through the real plugin registry and two small plugins written here: a chart
    that lists a title, a site that can find it, and what the app does with a left click."""
    CHART_PLUGIN = (
        "NAME = 'charts-t'\nORDER = 'newest'\n"
        "def matches(source):\n    return source.startswith('https://charts.example/')\n"
        "def list_episodes(source):\n"
        "    return 'Chart', [{'id': 'tt15239678', 'title': 'Dune: Part Two', 'url': 'https://charts.example/title/tt15239678'},\n"
        "                     {'id': 'tt2', 'title': 'Not On The Site', 'url': 'https://charts.example/title/tt2'}]\n")
    SITE_PLUGIN = (
        "NAME = 'site_t'\nORDER = 'oldest'\nPAGES = {'https://site.example/film/dune-2024': 'Dune: Part Two'}\n"
        "def matches(source):\n    return 'site.example' in source\n"
        "def find(title, year, imdb_id, kind):\n"
        "    return next((url for url, name in PAGES.items() if name == title and kind == 'movie'), None)\n"
        "def list_episodes(source):\n    return PAGES[source], [{'id': source, 'title': PAGES[source], 'ref': source}]\n"
        "def resolve(episode):\n    return {'video': {'url': 'https://site.example/v.m3u8', 'ext': '.ts'}, 'subs': []}\n")

    def setUp(self):
        import tempfile
        isolate_media_caches(self)
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        for name, code in (('charts_t.py', self.CHART_PLUGIN), ('site_t.py', self.SITE_PLUGIN)):
            with open(os.path.join(folder, name), 'w') as f:
                f.write(code)
        self.stub = Stub()
        self.stub.media_registry = rt.MediaSources(folder)
        self.stub._plan_media_downloads = mock.Mock()
        self.stub.start_media_check = lambda only=None: self.stub._check_media(only)
        self.idle = []
        self.settings = {'discovery_types': ('movies', 'series'), 'interval': 3600, 'ahead': 2, 'behind': None,
                         'discovery': [('https://charts.example/movies', 'movie')]}
        for name, value in (('load_media_settings', mock.Mock(side_effect=lambda: dict(self.settings))),
                            ('load_media_sources', mock.Mock(return_value=[])),
                            ('load_media_movies', mock.Mock(return_value=set())),
                            ('save_state', mock.Mock()), ('save_media', mock.Mock()),
                            ('refresh_metadata_cache', mock.Mock(return_value=0)),
                            ('get_cached_metadata', mock.Mock(return_value=None))):
            patcher = mock.patch.object(rt, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(rt.GLib, 'idle_add', side_effect=lambda f, *a: self.idle.append((f, a)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_threads_now(self):
        class Now:
            def __init__(self, target=None, args=(), daemon=None):
                self.target, self.args = target, args

            def start(self):
                self.target(*self.args)
        patcher = mock.patch.object(rt.threading, 'Thread', Now)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_chart_lists_a_title_a_click_finds_it_on_the_site_and_it_becomes_a_film_source(self):
        self.run_threads_now()
        self.stub._fetch_discovery_bg()
        items = self.stub.get_discovery_items()
        self.assertEqual([(i['title'], i['imdb_id'], i['_plugin']) for i in items],
                         [('Dune: Part Two', 'tt15239678', 'charts-t'), ('Not On The Site', 'tt2', 'charts-t')])

        self.stub._on_discovery_row_activated(items[0])
        source = 'site_t:https://site.example/film/dune-2024'
        self.assertEqual(self.stub.media['watch']['imdb:tt15239678']['source'], source)
        entry = self.stub.media['sources'][source]
        self.assertEqual((entry['title'], entry['movie'], [e['id'] for e in entry['episodes']]),
                         ('Dune: Part Two', True, ['https://site.example/film/dune-2024']))
        self.assertEqual([i['title'] for i in self.stub.get_discovery_items()], ['Not On The Site'])  # it has left the list
        self.assertIn(source, self.stub.media_source_urls())  # and is in the media list, on top
        self.stub._plan_media_downloads.assert_called()  # the rules of [media] decide what is downloaded

    def test_a_title_no_site_has_waits_in_the_list_marked_as_being_looked_for_and_is_found_when_a_site_gets_it(self):
        self.run_threads_now()
        self.stub._fetch_discovery_bg()
        item = self.stub.get_discovery_items()[1]
        self.stub._on_discovery_row_activated(item)
        self.assertEqual([(i['title'], bool(i.get('watching'))) for i in self.stub.get_discovery_items()], [('Not On The Site', True), ('Dune: Part Two', False)])
        site = self.stub.media_registry.by_name('site_t').module
        site.PAGES['https://site.example/film/not-on-the-site'] = 'Not On The Site'
        self.stub.media['watch']['imdb:tt2']['checked'] -= 3601  # a media check later
        self.stub._check_media()
        self.assertEqual(self.stub.media['watch']['imdb:tt2']['source'], 'site_t:https://site.example/film/not-on-the-site')
        self.assertEqual([i['title'] for i in self.stub.get_discovery_items()], ['Dune: Part Two'])

    def test_a_right_click_on_a_chart_title_dismisses_it_for_good(self):
        self.stub._fetch_discovery_bg()
        item = self.stub.get_discovery_items()[0]
        self.stub._on_discovery_dismiss(None, item)
        self.stub._fetch_discovery_bg()
        self.stub._fetch_discovery_bg()
        self.assertEqual([i['title'] for i in self.stub.get_discovery_items()], ['Not On The Site'])
        self.assertEqual(self.stub.media['watch'], {})
        self.assertEqual(self.stub.media['sources'], {})


class TestMediaAccordion(TmpConfigCase):
    """Tests for the MediaAccordion class: four-tab slide-up accordion for Watch/Discover/Track/Seen."""

    def setUp(self):
        super().setUp()
        isolate_media_caches(self)
        self.idle = []
        self.sources = [(URL, 'Test Show', None)]
        self.settings = {'path': '/tmp', 'interval': 3600, 'ahead': 2, 'behind': None, 'grace': 24 * 3600,
                         'sleep': 0, 'screen': None}
        self.movies = set()
        for name, value in (('load_media_sources', mock.Mock(side_effect=lambda: list(self.sources))),
                            ('load_media_movies', mock.Mock(side_effect=lambda: set(self.movies))),
                            ('load_media_settings', mock.Mock(side_effect=lambda: dict(self.settings))),
                            ('save_media', mock.Mock()),
                            ('load_media_cache', mock.Mock(return_value={})),
                            ('get_all_cached_items', mock.Mock(return_value=[])),
                            ('refresh_metadata_cache', mock.Mock(return_value=0)),
                            ('get_cached_metadata', mock.Mock(return_value=None))):
            patcher = mock.patch.object(rt, name, value)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(rt.GLib, 'idle_add', side_effect=lambda f, *a: self.idle.append((f, a)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_stub(self):
        stub = Stub()
        stub.media = {'sources': {}, 'watch': {}}
        stub.media_status = {}
        stub.media_errors = {}
        stub.media_registry = FakeRegistry()
        stub._media_request_lock = threading.Lock()
        stub._media_checking = False
        stub._media_pending_all = False
        stub._media_pending = set()
        stub._media_known_sources = set()
        stub._media_config_monitor = None
        stub._media_config_timer = None
        stub._media_data_lock = threading.Lock()
        stub._media_queue_lock = threading.Lock()
        stub._media_queue = []
        stub._media_current = None
        stub._media_worker_running = False
        stub._media_cancel = set()
        stub._discovery_items_cache = None
        stub._media_session = None
        stub.popup = mock.MagicMock()
        stub.popup.get_visible.return_value = False
        stub.listbox = mock.MagicMock()
        stub.note_request_failure = mock.Mock()
        stub.on_new_items = mock.Mock()
        stub.refresh_list = mock.Mock()
        stub.lock = threading.Lock()
        stub.state = {}
        stub._media_header_row = None
        return stub

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_build_creates_header_button_revealer_notebook_and_four_tabs(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        header, revealer = accordion.build()

        self.assertIsInstance(header, rt.Gtk.Button)
        self.assertIsInstance(revealer, rt.Gtk.Revealer)
        self.assertIs(accordion.notebook, revealer.get_child())
        self.assertIsInstance(accordion.notebook, rt.Gtk.Notebook)
        # Four tabs: Watch, Discover, Track, Seen (the last)
        self.assertEqual(accordion.notebook.get_n_pages(), 4)
        self.assertEqual(accordion._tab_labels[0].get_text(), 'Watch')
        self.assertEqual(accordion._tab_labels[1].get_text(), 'Discover')
        self.assertEqual(accordion._tab_labels[2].get_text(), 'Track')
        self.assertEqual(accordion._tab_labels[3].get_text(), 'Seen')
        # all on one line, without arrows: the notebook does not scroll, the tabs share its width
        self.assertFalse(accordion.notebook.get_scrollable())
        self.assertTrue(accordion.notebook.get_style_context().has_class('media-tabs'))  # narrow tabs, in POPUP_CSS
        for page in range(4):
            self.assertTrue(accordion.notebook.child_get_property(accordion.notebook.get_nth_page(page), 'tab-expand'))
        # Revealer starts collapsed
        self.assertFalse(revealer.get_reveal_child())

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_rebuilding_the_popup_frees_the_rows_and_the_accordions_of_the_old_one(self):
        """Destroying the popup alone left the rows of the Discover, Watch, Track and Podcasts lists, and the
        accordions that the buttons' handlers hold, alive: about 30 kB per title in the Discover tab at every
        rebuild (the popup is rebuilt for each new item and each click on the icon), 1 GB in eight hours."""
        Gtk = rt.Gtk

        class Rebuilt:
            show_popup = rt.FluxTray.show_popup
            _cancel_timer_slide_close = rt.FluxTray._cancel_timer_slide_close

            def __init__(self):
                self.popup = None
                self._launcher_open = False
                self.weather_view = 'today'
                self.orphans_expanded = False
                self.probe_connectivity = mock.Mock()
                self.check_orphans_if_due = mock.Mock()
                self._update_scroller_max_height = mock.Mock()
                self.refresh_list = mock.Mock()
                self._fit_popup_width = mock.Mock()
                self.position_popup = mock.Mock()

            def build_popup_window(self):
                self.popup = Gtk.Window(type=Gtk.WindowType.POPUP)
                outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                self._media_accordion = rt.MediaAccordion(self)
                self._podcast_accordion = rt.PodcastAccordion(self)
                for accordion in (self._media_accordion, self._podcast_accordion):
                    header, revealer = accordion.build()
                    outer.pack_end(revealer, False, False, 0)
                    outer.pack_end(header, False, False, 0)
                for listbox in (self._media_accordion.watch_listbox, self._media_accordion.discover_listbox,
                                self._media_accordion.dismissed_listbox, self._media_accordion.track_listbox,
                                self._podcast_accordion.listbox):
                    for n in range(5):
                        row = Gtk.ListBoxRow()
                        row.discovery_item = {'n': n}  # as the rows of the Discover tab
                        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
                        box.popover_data = {'type': 'discovery', 'title': f'Title {n}'}
                        button = Gtk.Button(label='Stop tracking')
                        button.connect('clicked', self._media_accordion._on_stop_tracking_clicked, 'imdb:tt1', {})
                        box.pack_start(button, False, False, 0)
                        row.add(box)
                        listbox.add(row)
                self.popup.add(outer)

        holder = Rebuilt()
        holder.show_popup()
        first = holder._media_accordion
        refs = [weakref.ref(first), weakref.ref(holder._podcast_accordion),
                weakref.ref(first.discover_listbox.get_children()[0]),
                weakref.ref(first.watch_listbox.get_children()[0]),
                weakref.ref(holder._podcast_accordion.listbox.get_children()[0])]
        del first
        holder.show_popup()  # destroys the first window, builds a second
        gc.collect()
        self.assertEqual([ref() for ref in refs], [None] * 5)
        holder.popup.destroy()

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_header_button_has_centered_text_no_icon_no_chevron(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        header, revealer = accordion.build()

        # Header is a button
        self.assertIsInstance(header, rt.Gtk.Button)
        # Header has no icon child (no Image with video-display-symbolic)
        header_children = header.get_children()
        self.assertEqual(len(header_children), 1)  # Only the header_box
        header_box = header_children[0]
        self.assertIsInstance(header_box, rt.Gtk.Box)
        # Header box has centered alignment
        self.assertEqual(header_box.get_halign(), rt.Gtk.Align.CENTER)
        self.assertTrue(header_box.get_hexpand())
        # Header box has one child: the label
        box_children = header_box.get_children()
        self.assertEqual(len(box_children), 1)
        header_label = box_children[0]
        self.assertIsInstance(header_label, rt.Gtk.Label)
        # Label is centered
        self.assertEqual(header_label.get_xalign(), 0.5)
        self.assertTrue(header_label.get_hexpand())
        # Label has no markup initially (just "Media")
        self.assertEqual(header_label.get_text(), 'Media')
        # No chevron attribute
        self.assertFalse(hasattr(accordion, 'chevron'))

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_header_click_toggles_revealer(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()

        # Initially collapsed
        self.assertFalse(accordion.revealer.get_reveal_child())

        # Click header -> expands
        accordion._on_header_clicked(accordion.header_button)
        self.assertTrue(accordion.revealer.get_reveal_child())

        # Click again -> collapses
        accordion._on_header_clicked(accordion.header_button)
        self.assertFalse(accordion.revealer.get_reveal_child())

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_refresh_watch_tab_calls_build_media_row_for_each_source(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()

        # Mock build_media_row to return a mock Gtk.Widget
        fake_row = mock.MagicMock(spec=rt.Gtk.Widget)
        fake_row.media_source = URL
        stub.build_media_row = mock.Mock(return_value=fake_row)
        stub.media_source_urls = mock.Mock(return_value=[URL])
        # Mock listbox add
        accordion.watch_listbox.add = mock.Mock()

        accordion._refresh_watch_tab()

        stub.build_media_row.assert_called_once_with(URL)
        accordion.watch_listbox.add.assert_called_once_with(fake_row)

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_refresh_discover_tab_uses_cached_items(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()

        # Mock discovery items
        cache_key = 'imdb:tt123'
        item = {'title': 'Test Movie', 'type': 'movie', 'year': '2024', 'genre': ['Action'],
                'urls': {'imdb-charts': 'https://imdb.com/title/tt123'}, '_cache_key': cache_key}
        stub.discovery_source_urls = mock.Mock(return_value=[f'discovery:{cache_key}'])
        stub._get_discovery_items_cached = mock.Mock(return_value=({}, {cache_key: item}, {}))
        # Mock listbox add
        accordion.discover_listbox.add = mock.Mock()

        # Mock Gtk.ListBoxRow creation
        with mock.patch.object(rt.Gtk, 'ListBoxRow', return_value=mock.MagicMock()) as row_cls:
            row_instance = row_cls.return_value
            row_instance.discovery_item = None
            accordion._refresh_discover_tab()
            row_cls.assert_called()
            row_instance.add.assert_called()
            accordion.discover_listbox.add.assert_called()




    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_a_click_in_the_dismissed_tab_brings_the_title_back_to_track(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()
        items = [{'title': 'Old Film', 'type': 'movie', 'year': '1979', 'genre': [], 'urls': {'imdb-charts': 'u'},
                  '_cache_key': 'imdb:tt1', 'imdb_id': 'tt1'},
                 {'title': 'Other Film', 'type': 'movie', 'year': '1980', 'genre': [], 'urls': {'imdb-charts': 'u'},
                  '_cache_key': 'imdb:tt2', 'imdb_id': 'tt2'}]
        stub.get_dismissed_items = mock.Mock(return_value=(items, {}))
        stub._on_discovery_row_activated = mock.Mock()
        accordion._refresh_dismissed_tab()
        rows = accordion.dismissed_listbox.get_children()
        self.assertEqual([r.discovery_item['title'] for r in rows], ['Old Film', 'Other Film'])

        accordion._on_dismissed_row_activated(accordion.dismissed_listbox, rows[0])

        stub._on_discovery_row_activated.assert_called_once_with(items[0], rebuild=False)
        self.assertEqual([r.discovery_item['title'] for r in accordion.dismissed_listbox.get_children()], ['Other Film'])

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_the_dismissed_tab_is_refreshed_with_the_others(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()
        stub.media_source_urls = mock.Mock(return_value=[])
        stub.discovery_source_urls = mock.Mock(return_value=[])
        stub.get_dismissed_items = mock.Mock(return_value=([], {}))
        accordion.refresh()
        stub.get_dismissed_items.assert_called_once_with()

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_update_header_label_shows_watch_plus_discover_count(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()

        # No items initially - use get_text since get_markup doesn't exist on Label
        accordion._update_header_label()
        self.assertEqual(accordion.header_label.get_text(), 'Media')

        # Mock get_children to return items (watch=1, discover=1, seen=3, track=2)
        # Header should show watch + discover = 2 (not seen or track items)
        accordion.watch_listbox.get_children = mock.Mock(return_value=[mock.MagicMock()])
        accordion.discover_listbox.get_children = mock.Mock(return_value=[mock.MagicMock()])
        accordion.dismissed_listbox.get_children = mock.Mock(return_value=[mock.MagicMock()] * 3)
        accordion.track_listbox.get_children = mock.Mock(return_value=[mock.MagicMock(), mock.MagicMock()])

        # Mock header_label.set_markup
        accordion.header_label.set_markup = mock.Mock()

        accordion._update_header_label()
        # Header label uses set_markup, so check that it was called with count (watch + discover = 2)
        self.assertTrue(accordion.header_label.set_markup.called)
        markup = accordion.header_label.set_markup.call_args[0][0]
        self.assertIn('(2)', markup)

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_update_tab_counts_shows_counts_on_tab_labels(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()

        # Mock get_children to return items
        accordion.watch_listbox.get_children = mock.Mock(return_value=[mock.MagicMock()])
        accordion.discover_listbox.get_children = mock.Mock(return_value=[mock.MagicMock(), mock.MagicMock()])
        accordion.dismissed_listbox.get_children = mock.Mock(return_value=[mock.MagicMock()] * 3)
        accordion.track_listbox.get_children = mock.Mock(return_value=[])

        # Mock tab label set_markup
        for label in accordion._tab_labels.values():
            label.set_markup = mock.Mock()

        accordion._update_tab_counts()

        self.assertIn('(1)', accordion._tab_labels[0].set_markup.call_args[0][0])
        self.assertIn('(2)', accordion._tab_labels[1].set_markup.call_args[0][0])
        self.assertNotIn('(', accordion._tab_labels[2].set_markup.call_args[0][0])
        self.assertIn('Track', accordion._tab_labels[2].set_markup.call_args[0][0])
        self.assertIn('(3)', accordion._tab_labels[3].set_markup.call_args[0][0])
        self.assertIn('Seen', accordion._tab_labels[3].set_markup.call_args[0][0])


    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_a_row_of_the_discover_tab_has_no_button_a_left_click_chooses_the_title(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()
        item = {'title': 'New Series', 'type': 'series', 'imdb_id': 'tt456', '_cache_key': 'imdb:tt456', 'genre': [],
                'urls': {'fsonline_one': 'https://fsonline.one/serial/x'}, 'quality': None}
        stub._get_discovery_items_cached = mock.Mock(return_value=([item], {'imdb:tt456': item}, {'imdb:tt456': None}))
        row = accordion._build_discover_row('discovery:imdb:tt456')

        def buttons(widget):
            found = [widget.get_label()] if isinstance(widget, rt.Gtk.Button) else []
            for child in (widget.get_children() if isinstance(widget, rt.Gtk.Container) else ()):
                found += buttons(child)
            return found
        self.assertEqual(buttons(row), [])  # it used to have a Monitor button, which did what the click does
        self.assertTrue(row.get_activatable())
        self.assertIs(row.discovery_item, item)

    def discover_row(self, item, meta=None):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()
        item = {'title': 'A Film', 'type': 'movie', 'imdb_id': 'tt1', '_cache_key': 'imdb:tt1', 'genre': [],
                'urls': {'imdb-charts': 'https://www.imdb.com/title/tt1/'}, 'quality': None, **item}
        stub._get_discovery_items_cached = mock.Mock(return_value=([item], {'imdb:tt1': item}, {'imdb:tt1': meta}))
        return stub, accordion._build_discover_row('discovery:imdb:tt1')

    @staticmethod
    def labels(widget):
        found = [widget] if isinstance(widget, rt.Gtk.Label) else []
        for child in (widget.get_children() if isinstance(widget, rt.Gtk.Container) else ()):
            found += TestMediaAccordion.labels(child)
        return found

    def texts(self, row):
        return [label.get_text() for label in self.labels(row)]

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_a_row_names_no_source_not_the_chart_nor_the_site_that_listed_the_title(self):
        item = {'urls': {'imdb-charts': 'https://www.imdb.com/title/tt1/', 'tmdb-charts': 'https://www.themoviedb.org/movie/1',
                         'fsonline_one': 'https://fsonline.one/film/x'}, 'rating': 7.5, 'genre': ['Drama']}
        _, row = self.discover_row(item)
        shown = ' | '.join(self.texts(row))
        for source in ('imdb', 'tmdb', 'fsonline', 'charts'):
            self.assertNotIn(source, shown.lower())
        self.assertIn('A Film', shown)
        self.assertIn('⭐ 7.5', shown)  # the rest of the row is there
        self.assertIn('Drama', shown)

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_a_title_that_went_up_the_chart_has_a_green_arrow_and_one_that_went_down_a_red_one_in_place_of_the_icon(self):
        for moved, arrow, color in ((3, '▲3', '#2e8b57'), (-2, '▼2', '#c0392b'), (12, '▲12', '#2e8b57')):
            _, row = self.discover_row({'moved': moved})
            arrows = [label for label in self.labels(row) if label.get_text() == arrow]
            self.assertEqual(len(arrows), 1, arrow)
            self.assertIn(f'foreground="{color}"', arrows[0].get_label())
            self.assertFalse({'🎬', '📺'} & set(self.texts(row)))

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_a_title_that_has_not_moved_has_no_arrow_and_no_icon_but_the_title_stays_in_line(self):
        widths = set()
        for extra in ({}, {'moved': None}, {'moved': 0}, {'moved': 'junk'}, {'moved': True}, {'moved': 4}, {'moved': -1}):
            _, row = self.discover_row(extra)
            first = row.get_child().get_children()[0]
            widths.add(first.get_width_chars())
            if extra.get('moved') in (None, 0, 'junk', True) or not extra:
                self.assertFalse(any(ch in ''.join(self.texts(row)) for ch in '▲▼🎬📺'), extra)
        self.assertEqual(widths, {4})  # the cell is as wide with an arrow as without, so the titles do not move

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_the_second_line_starts_with_movie_or_series_before_the_stars_and_the_genre(self):
        _, row = self.discover_row({'type': 'movie', 'rating': 7.5, 'genre': ['Action']})
        self.assertIn('movie ⭐ 7.5 🎭 Action', self.texts(row))
        _, row = self.discover_row({'type': 'series', 'rating': 8.0, 'genre': ['Drama']})
        self.assertIn('series ⭐ 8.0 🎭 Drama', self.texts(row))
        _, row = self.discover_row({'type': 'series'})  # nothing known of it: the type is still said
        self.assertIn('series', self.texts(row))

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_the_rating_of_the_chart_is_shown_and_the_one_of_omdb_only_where_the_chart_gave_none(self):
        _, row = self.discover_row({'rating': 7.5}, meta={'imdb_rating': 7.4, 'genre': 'Drama'})
        self.assertIn('movie ⭐ 7.5 🎭 Drama', self.texts(row))
        _, row = self.discover_row({'rating': None}, meta={'imdb_rating': 7.4, 'genre': 'Drama'})
        self.assertIn('movie ⭐ 7.4 🎭 Drama', self.texts(row))

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_a_hover_over_a_title_of_a_chart_shows_the_charts_rating_and_poster_before_omdb_has_been_asked(self):
        stub, row = self.discover_row({'rating': 7.5, 'image': 'https://m.media-amazon.com/x.jpg'})
        box = row.get_child()
        stub._show_metadata_popover = mock.Mock()
        with mock.patch.object(rt, 'get_cached_metadata', return_value=None), \
                mock.patch.object(rt, 'create_metadata_tooltip', return_value=rt.Gtk.Label()) as tooltip:
            stub._on_media_row_enter(box, None)
        shown = tooltip.call_args.args[0]
        self.assertEqual((shown['imdb_rating'], shown['poster'], shown['imdb_id'], shown['title']),
                         (7.5, 'https://m.media-amazon.com/x.jpg', 'tt1', 'A Film'))
        stub._show_metadata_popover.assert_called_once()

    def test_what_the_chart_says_goes_in_front_of_what_omdb_gave_and_the_rest_of_it_stays(self):
        omdb = {'title': 'A Film', 'imdb_id': 'tt1', 'imdb_rating': 7.4, 'poster': 'https://omdb/p.jpg', 'plot': 'A plot.'}
        shown = rt.with_chart_data(omdb, 'A Film', 'tt1', 7.5, 'https://chart/p.jpg')
        self.assertEqual(shown, {**omdb, 'imdb_rating': 7.5, 'poster': 'https://chart/p.jpg'})
        self.assertEqual(omdb['imdb_rating'], 7.4)  # the cached dict is not changed
        self.assertEqual(rt.with_chart_data(omdb, 'A Film', 'tt1', None, None), omdb)
        self.assertIsNone(rt.with_chart_data(None, 'A Film', 'tt1', None, None))
        self.assertEqual(rt.with_chart_data(None, 'A Film', 'tt1', 7.5, None), {'title': 'A Film', 'imdb_id': 'tt1', 'imdb_rating': 7.5})

    def test_a_chart_item_carries_the_rating_and_poster_the_plugin_gave_and_none_that_are_not_one(self):
        episode = {'id': 'tt1', 'title': 'A Film', 'url': 'https://www.imdb.com/title/tt1/', 'rating': 7.5, 'image': 'https://x/p.jpg'}
        made = rt._chart_item(episode, 'movie', 4, 'imdb-charts')
        self.assertEqual((made['rating'], made['image'], made['rank']), (7.5, 'https://x/p.jpg', 4))
        for bad in ({'rating': 11, 'image': 'http://x/p.jpg'}, {'rating': True, 'image': 5}, {'rating': '7.5', 'image': ''}, {}):
            made = rt._chart_item({**episode, **{k: v for k, v in bad.items()}} if bad else {k: v for k, v in episode.items() if k not in ('rating', 'image')}, 'movie', 4, 'imdb-charts')
            self.assertEqual((made['rating'], made['image']), (None, None), bad)

    def test_a_left_click_on_a_title_puts_it_on_the_watch_list_dismisses_it_from_discover_and_looks_for_it_at_once(self):
        stub = self.make_stub()
        stub.media_registry.finding = [FakeFinder('fsonline_one', None)]
        item = {'title': 'New Series', 'type': 'series', 'year': '2023', 'imdb_id': 'tt456', 'genre': [], '_cache_key': 'imdb:tt456',
                'urls': {'imdb-charts': 'https://www.imdb.com/title/tt456/'}, '_plugin': 'imdb-charts'}
        stub.save_state = mock.Mock()
        with mock.patch.object(rt.threading, 'Thread') as thread, mock.patch.object(rt, 'save_state'):
            stub._on_discovery_row_activated(item, rebuild=False)
        entry = stub.media['watch']['imdb:tt456']
        self.assertEqual((entry['title'], entry['type'], entry['source'], 'monitoring' in entry), ('New Series', 'series', None, False))
        self.assertEqual(stub.state['media_discovery_seen'], ['imdb:tt456'])  # never shown in Discover again
        thread.assert_called_once()  # the first search starts now, not at the next media check

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_the_track_tab_lists_the_title_added_last_first_looked_for_or_followed_and_not_a_film_that_was_found(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()
        stub.media['watch'] = {
            'imdb:tt1': {'title': 'Followed Show', 'type': 'series', 'source': 'fsonline_one:https://f/serial/x', 'added': 1},
            'imdb:tt2': {'title': 'Looked For', 'type': 'movie', 'source': None, 'added': 2},
            'imdb:tt3': {'title': 'Found Film', 'type': 'movie', 'source': 'some:source', 'added': 3},
            'imdb:tt4': {'title': 'Followed Later', 'type': 'series', 'source': 'fsonline_one:https://f/serial/y', 'added': 4},
            'imdb:tt5': {'title': 'Looked For Last', 'type': 'series', 'source': None, 'added': 5},
        }
        accordion.track_listbox.add = mock.Mock()
        accordion._refresh_track_tab()
        rows = [c.args[0] for c in accordion.track_listbox.add.call_args_list]
        self.assertEqual([(r.track_key, r.track_type) for r in rows],
                         [('imdb:tt5', 'searching'), ('imdb:tt4', 'following'), ('imdb:tt2', 'searching'), ('imdb:tt1', 'following')])

    def widgets(self, widget, kind):
        found = [widget] if isinstance(widget, kind) else []
        for child in (widget.get_children() if isinstance(widget, rt.Gtk.Container) else ()):
            found += self.widgets(child, kind)
        return found

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_a_track_row_of_a_series_has_a_start_button_that_says_where_it_starts_and_a_film_has_none(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()
        labels = lambda entry: [b.get_label() for b in self.widgets(accordion._build_track_row('k', entry), rt.Gtk.Button)]
        series = {'title': 'Show', 'type': 'series', 'source': None, 'added': 1, 'start': None}
        self.assertEqual(labels(series), ['Start from…', 'Stop tracking'])
        self.assertEqual(labels(dict(series, start={'season': 2, 'episode': 3})), ['From S02E03', 'Stop tracking'])
        self.assertEqual(labels(dict(series, source='p:u')), ['Start from…', 'Stop tracking'])  # while it is followed too
        self.assertEqual(labels(dict(series, type='movie')), ['Stop tracking'])

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_the_start_popover_offers_the_start_or_season_one_episode_one_and_sets_what_is_chosen(self):
        stub = self.make_stub()
        stub._set_series_start = mock.Mock()
        accordion = rt.MediaAccordion(stub)
        accordion.build()
        entry = {'title': 'Show', 'type': 'series', 'source': None, 'added': 1, 'start': None}
        popover = mock.Mock()
        with mock.patch.object(rt.GLib, 'idle_add'):
            content = accordion._start_from_content('k', entry, popover)
            season, episode = self.widgets(content, rt.Gtk.SpinButton)
            self.assertEqual((season.get_value_as_int(), episode.get_value_as_int()), (1, 1))
            season.set_value(2)
            episode.set_value(4)
            here, beginning = self.widgets(content, rt.Gtk.Button)
            self.assertFalse(beginning.get_sensitive())  # nothing to take away
            here.clicked()
        stub._set_series_start.assert_called_once_with('k', {'season': 2, 'episode': 4})
        popover.popdown.assert_called_once()

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_the_start_popover_shows_the_start_there_is_and_can_take_it_away(self):
        stub = self.make_stub()
        stub._set_series_start = mock.Mock()
        accordion = rt.MediaAccordion(stub)
        accordion.build()
        entry = {'title': 'Show', 'type': 'series', 'source': 'p:u', 'added': 1, 'start': {'season': 3, 'episode': 5}}
        with mock.patch.object(rt.GLib, 'idle_add'):
            content = accordion._start_from_content('k', entry, mock.Mock())
            season, episode = self.widgets(content, rt.Gtk.SpinButton)
            self.assertEqual((season.get_value_as_int(), episode.get_value_as_int()), (3, 5))
            _here, beginning = self.widgets(content, rt.Gtk.Button)
            self.assertTrue(beginning.get_sensitive())
            beginning.clicked()
        stub._set_series_start.assert_called_once_with('k', None)

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_the_start_popover_keeps_the_popup_open_while_it_is_up_and_the_tab_is_redrawn_after_a_choice(self):
        stub = self.make_stub()
        stub.on_launcher_closed = mock.Mock()
        stub._launcher_open = False
        stub._set_series_start = mock.Mock()
        accordion = rt.MediaAccordion(stub)
        accordion.build()
        entry = {'title': 'Show', 'type': 'series', 'source': None, 'added': 1, 'start': None}
        with mock.patch.object(rt.Gtk, 'Popover') as popover_class:
            accordion._on_start_from_clicked(mock.Mock(), 'k', entry)
        popover = popover_class.new.return_value
        self.assertTrue(stub._launcher_open)
        popover.connect.assert_called_once_with('closed', stub.on_launcher_closed)
        popover.popup.assert_called_once()
        with mock.patch.object(rt.GLib, 'idle_add') as idle_add:
            accordion._start_changed('k', None)
        idle_add.assert_called_once_with(accordion.refresh)

    def test_the_track_count_is_what_is_looked_for_plus_what_is_followed(self):
        stub = self.make_stub()
        stub.media['watch'] = {
            'imdb:tt1': {'title': 'Followed', 'type': 'series', 'source': 'p:u'},
            'imdb:tt2': {'title': 'Looked for', 'type': 'series', 'source': None},
            'imdb:tt3': {'title': 'Found film', 'type': 'movie', 'source': 'p:u'},
        }
        self.assertEqual(stub.track_item_count(), 2)

    def test_stopping_a_title_still_looked_for_drops_it_and_it_never_comes_back_to_discover(self):
        stub = self.make_stub()
        stub.media['watch'] = {'imdb:tt2': {'title': 'Looked for', 'type': 'movie', 'source': None, 'added': 1}}
        with mock.patch.object(rt, 'save_state'), mock.patch.object(rt.threading, 'Thread') as thread:
            stub._stop_tracking('imdb:tt2')
        self.assertEqual(stub.media['watch'], {})
        self.assertEqual(stub.state['media_discovery_seen'], ['imdb:tt2'])
        thread.assert_not_called()  # no source, no download to cancel

    def test_stopping_a_followed_series_pauses_its_source_cancels_its_downloads_and_keeps_what_was_downloaded(self):
        stub = self.make_stub()
        source = 'fsonline_one:https://f/serial/x'
        stub.media['sources'][source] = entry_with(ep('a', 1), ep('b', 2), files={'a': {'video': '/v/a.mkv', 'subs': []}})
        stub.media['watch'] = {'imdb:tt1': {'title': 'Followed', 'type': 'series', 'source': source, 'added': 1}}
        with mock.patch.object(rt, 'save_state'), mock.patch.object(rt.threading, 'Thread') as thread:
            stub._stop_tracking('imdb:tt1')
        self.assertEqual(stub.media['watch'], {})
        entry = stub.media['sources'][source]
        self.assertTrue(entry['paused'])
        self.assertEqual(list(entry['files']), ['a'])  # nothing was deleted
        self.assertEqual(thread.call_args.kwargs['target'], stub._cancel_source_downloads)
        self.assertEqual(thread.call_args.kwargs['args'], (source,))

    def discover_rows(self, accordion, *titles):
        rows = []
        for n, title in enumerate(titles, start=1):
            row = rt.Gtk.ListBoxRow()
            row.discovery_item = {'title': title, '_cache_key': f'imdb:tt{n}', 'type': 'movie', 'imdb_id': f'tt{n}'}
            accordion.discover_listbox.add(row)
            rows.append(row)
        return rows

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_choosing_a_title_takes_its_row_away_shows_it_in_track_and_rebuilds_nothing_else(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()
        first, second = self.discover_rows(accordion, 'First', 'Second')
        stub._on_discovery_row_activated = mock.Mock()
        accordion._refresh_track_tab = mock.Mock()
        accordion._on_discover_row_activated(None, first)
        stub._on_discovery_row_activated.assert_called_once_with(first.discovery_item, rebuild=False)
        self.assertEqual(accordion.discover_listbox.get_children(), [second])
        accordion._refresh_track_tab.assert_called_once()

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_a_right_click_dismisses_the_title_and_takes_just_its_row_away(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()
        first, second = self.discover_rows(accordion, 'First', 'Second')
        stub._on_discovery_dismiss = mock.Mock()
        accordion.refresh = mock.Mock()  # a rebuild of the tabs is what must not happen
        accordion.discover_listbox.get_row_at_y = mock.Mock(return_value=second)
        event = mock.Mock(button=3, y=40)
        self.assertTrue(accordion._on_discover_button_press(None, event))
        stub._on_discovery_dismiss.assert_called_once_with(None, second.discovery_item, rebuild=False)
        self.assertEqual(accordion.discover_listbox.get_children(), [first])
        accordion.refresh.assert_not_called()

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_a_click_that_is_not_a_right_click_or_not_on_a_row_does_nothing(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()
        self.discover_rows(accordion, 'First')
        stub._on_discovery_dismiss = mock.Mock()
        accordion.discover_listbox.get_row_at_y = mock.Mock(return_value=None)
        self.assertFalse(accordion._on_discover_button_press(None, mock.Mock(button=3, y=999)))
        self.assertFalse(accordion._on_discover_button_press(None, mock.Mock(button=1, y=5)))
        stub._on_discovery_dismiss.assert_not_called()

    @unittest.skipIf(isinstance(rt.Gtk, mock.Mock), 'needs the real GTK bindings')
    def test_expand_and_collapse_methods(self):
        stub = self.make_stub()
        accordion = rt.MediaAccordion(stub)
        accordion.build()

        # Initially collapsed
        self.assertFalse(accordion.revealer.get_reveal_child())

        accordion.expand()
        self.assertTrue(accordion.revealer.get_reveal_child())

        accordion.collapse()
        self.assertFalse(accordion.revealer.get_reveal_child())


class TestRemovingDoesNotHoldUpTheMainLoop(MediaCase):
    """Cancelling a download waits up to five seconds for it to notice, and a film's file goes to the Trash:
    choosing Remove only hands that to a thread."""

    def check(self, call, target):
        stub = Stub()
        stub._cancel_source_downloads = mock.Mock()
        stub.remove_consumed_media = mock.Mock()
        stub._trash_source_files = mock.Mock()
        popover = mock.Mock()
        with mock.patch.object(rt.threading, 'Thread') as thread:
            call(stub, popover)
        popover.popdown.assert_called_once()
        thread.assert_called_once()
        self.assertEqual(thread.call_args.kwargs['target'], getattr(stub, target))
        thread.return_value.start.assert_called_once()
        for name in ('_cancel_source_downloads', 'remove_consumed_media', '_trash_source_files'):
            getattr(stub, name).assert_not_called()  # none of it ran here

    def test_removing_sources_from_the_menu(self):
        self.check(lambda stub, popover: stub._media_menu_remove(None, popover, [URL, POD]), '_remove_sources')

    def test_removing_a_source_added_by_a_click(self):
        self.check(lambda stub, popover: stub._media_menu_remove_dynamic(None, popover, 'p:u'), '_remove_dynamic_source')

    def test_what_the_thread_does_is_to_cancel_then_remove(self):
        stub = Stub()
        order = []
        stub._cancel_source_downloads = mock.Mock(side_effect=lambda url: order.append(('cancel', url)))
        stub.remove_consumed_media = mock.Mock(side_effect=lambda urls: order.append(('remove', tuple(urls))))
        stub._remove_sources([URL, POD])
        self.assertEqual(order, [('cancel', URL), ('cancel', POD), ('remove', (URL, POD))])


class TestTheMediaRowsStayCurrent(MediaCase):
    """A download reports its progress many times a second: the rows have to follow it where they are."""

    def test_the_rows_of_the_watch_tab_are_updated_in_place_as_well_as_those_of_the_news_list(self):
        stub = Stub()
        news_row, watch_row, other = (mock.Mock(media_source=URL), mock.Mock(media_source=POD), mock.Mock(spec=[]))
        stub.listbox = mock.Mock(**{'get_children.return_value': [news_row, other]})
        stub._media_accordion = mock.Mock(watch_listbox=mock.Mock(**{'get_children.return_value': [watch_row, other]}))
        stub._update_media_row = mock.Mock()
        stub._refresh_media_rows()
        self.assertEqual([c.args[0] for c in stub._update_media_row.call_args_list], [news_row, watch_row])

    def test_without_an_accordion_the_news_list_alone_is_updated(self):
        stub = Stub()
        row = mock.Mock(media_source=URL)
        stub.listbox = mock.Mock(**{'get_children.return_value': [row]})
        stub._update_media_row = mock.Mock()
        stub._refresh_media_rows()
        stub._update_media_row.assert_called_once()


class TestTheDiscoveryListIsBuiltOnce(unittest.TestCase):
    """The Discover tab asks for the list once per row, and each time used to ask for the metadata of every
    title: with 200 titles that was 40000 lookups and a popup that took seconds to open."""

    def setUp(self):
        isolate_media_caches(self)
        rt.update_media_cache(lambda c: [rt.get_or_create_entry(c, {'title': f'Film {i}', 'imdb_id': f'tt{i}', 'type': 'movie', '_plugin': 'p', 'url': f'u{i}', 'rank': i})
                                         for i in range(1, 201)])
        self.stub = Stub()
        self.stub._discovery_items_cache = None
        patcher = mock.patch.object(rt, 'get_cached_metadata', return_value=None)
        self.lookups = patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_metadata_of_each_title_is_asked_for_once_however_many_rows_ask(self):
        for _ in range(250):
            items, by_key, metadata = self.stub._get_discovery_items_cached()
        self.assertEqual((len(items), len(by_key), len(metadata)), (200, 200, 200))
        self.assertEqual(self.lookups.call_count, 200)

    def test_what_is_built_is_kept_until_it_is_dropped_and_then_built_again(self):
        first = self.stub._get_discovery_items_cached()
        self.assertIs(self.stub._get_discovery_items_cached()[0], first[0])
        self.stub._invalidate_discovery_cache()
        self.assertIsNot(self.stub._get_discovery_items_cached()[0], first[0])

    def test_a_title_being_looked_for_comes_first_shadows_its_twin_and_is_not_kept(self):
        self.stub.media['watch'] = {'imdb:tt7': rt.new_watch_entry({'title': 'Film 7', 'imdb_id': 'tt7'}, 1000)}
        items, by_key, _meta = self.stub._get_discovery_items_cached()
        self.assertEqual((items[0]['title'], bool(items[0].get('watching')), len(items)), ('Film 7', True, 200))
        self.assertEqual(sum(1 for i in items if i['_cache_key'] == 'imdb:tt7'), 1)
        self.assertNotIn('watching', by_key['imdb:tt7'])  # the cached one is untouched
        self.stub.media['watch'].clear()
        again = self.stub._get_discovery_items_cached()[0]
        self.assertEqual(len(again), 200)
        self.assertFalse(any(i.get('watching') for i in again))

    def test_dropping_it_from_another_thread_while_it_is_read_cannot_break_the_reader(self):
        self.stub._get_discovery_items_cached()
        original = self.stub._watching_items

        def drop_then_watch():
            self.stub._invalidate_discovery_cache()  # what a thread that finished a check does
            return original()
        self.stub._watching_items = drop_then_watch
        items, _by, _meta = self.stub._get_discovery_items_cached()
        self.assertEqual(len(items), 200)
