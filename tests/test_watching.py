import unittest

from facade import rt


def ep(season=1, number=5, title='Pilot', **more):
    return {'id': f'e{season}{number}', 'title': title, 'season': season, 'episode': number, 'date': '', **more}


def view(episode=None, counts=(1, 0, 3), state=None, ready=False, playing=False, error=None, removal='', last=None, total=None, name='A Show'):
    return rt.watch_row_view(name, episode, counts, state, ready, playing, error, removal, last, total)


class TestWhatTheWatchTabLists(unittest.TestCase):
    def test_something_to_watch_or_something_downloading_is_listed(self):
        self.assertTrue(rt.is_listed_in_watch((2, 0, 5), False, False))
        self.assertTrue(rt.is_listed_in_watch((0, 0, 5), False, True))

    def test_a_film_that_is_to_be_removed_is_listed_so_that_it_can_be_put_back(self):
        self.assertTrue(rt.is_listed_in_watch((0, 0, 1), True, False))

    def test_a_show_that_is_all_watched_is_not(self):
        self.assertFalse(rt.is_listed_in_watch((0, 0, 8), False, False))

    def test_a_title_a_site_lists_nothing_for_is_not(self):
        self.assertFalse(rt.is_listed_in_watch((0, 0, 0), True, True))


class TestTheRowOfATitleInWatch(unittest.TestCase):
    def test_the_next_episode_with_its_number_and_its_own_title_and_what_is_done_about_it(self):
        name, text, stats, tooltip, color = view(ep(2, 5, 'A Show S02E05 The Wedding'))
        self.assertEqual((name, text, stats, color), ('A Show', 'S02E05 The Wedding', 'not downloaded', 'idle'))
        self.assertEqual(tooltip, 'S02E05 The Wedding\nClick to download\n1 unwatched')

    def test_the_number_of_episodes_of_the_whole_show_follows_the_number_when_tmdb_said_it(self):
        self.assertEqual(view(ep(1, 2, 'Two'), total=73)[1], 'S01E02/73 Two')

    def test_an_episode_on_disk_is_ready(self):
        _n, _t, stats, tooltip, color = view(ep(), ready=True)
        self.assertEqual((stats, color), ('ready', 'ready'))
        self.assertIn('Click to play', tooltip)

    def test_a_download_shows_its_percent_and_says_when_it_can_be_watched_meanwhile(self):
        _n, _t, stats, tooltip, color = view(ep(), state={'state': 'downloading', 'percent': 40})
        self.assertEqual((stats, color), ('40%', 'busy'))
        self.assertIn('Downloading', tooltip)
        self.assertIn('watch while it downloads', view(ep(), state={'state': 'downloading', 'percent': 4, 'part': '/x.part'})[3])

    def test_a_queued_download(self):
        self.assertEqual(view(ep(), state={'state': 'queued'})[2:5:2], ('queued', 'busy'))

    def test_a_failed_download_says_why_and_that_it_is_retried(self):
        _n, _t, stats, tooltip, color = view(ep(), state={'state': 'failed', 'error': 'HTTP 404'})
        self.assertEqual((stats, color), ('failed', 'failed'))
        self.assertIn('Download failed: HTTP 404', tooltip)
        self.assertIn('retried at the next check', tooltip)

    def test_a_download_that_waits_for_a_browser_window_says_what_the_owner_is_to_do(self):
        _n, _t, stats, tooltip, color = view(ep(), state={'state': 'downloading', 'percent': 0, 'browser': 'starting'})
        self.assertEqual((stats, color), ('opening browser', 'busy'))
        self.assertIn('Opening the browser window', tooltip)
        _n, _t, stats, tooltip, color = view(ep(), state={'state': 'downloading', 'percent': 0, 'browser': 'waiting'})
        self.assertEqual((stats, color), ('press play', 'busy'))
        self.assertIn('Waiting for the browser: press play in its window', tooltip)
        self.assertNotIn('Downloading', tooltip)

    def test_when_the_window_is_done_with_the_row_shows_the_percent_again(self):
        _n, _t, stats, tooltip, _c = view(ep(), state={'state': 'downloading', 'percent': 12, 'browser': None})
        self.assertEqual(stats, '12%')
        self.assertNotIn('press play', tooltip)

    def test_a_download_that_only_a_click_tries_again_says_so_and_not_that_it_is_retried(self):
        _n, _t, stats, tooltip, color = view(ep(), state={'state': 'failed', 'error': 'The browser window was closed before the stream appeared.', 'by_hand': True})
        self.assertEqual((stats, color), ('failed', 'failed'))
        self.assertIn('Download failed: The browser window was closed before the stream appeared. (click to try again)', tooltip)
        self.assertNotIn('retried at the next check', tooltip)

    def test_what_is_playing_says_so_before_it_says_ready(self):
        self.assertEqual(view(ep(), ready=True, playing=True)[2:5:2], ('playing', 'playing'))

    def test_what_is_new_is_counted_on_every_kind_of_row(self):
        self.assertEqual(view(ep(), counts=(3, 2, 5), ready=True)[2], 'ready - 2 new')
        self.assertEqual(view(ep(), counts=(3, 1, 5), state={'state': 'queued'})[2], 'queued - 1 new')

    def test_all_watched_and_nothing_read_yet(self):
        self.assertEqual(view(None, counts=(0, 0, 8))[1:3], ('all watched', ''))
        self.assertEqual(view(None, counts=(0, 0, 0))[1], 'no episodes yet')

    def test_a_film_to_be_removed_says_when_and_how_to_keep_it(self):
        _n, text, stats, tooltip, color = view(None, counts=(0, 0, 1), removal='3h 0m')
        self.assertEqual((text, stats, color), ('all watched', 'removed in 3h 0m', 'idle'))
        self.assertIn('Removed with its file in 3h 0m', tooltip)
        self.assertIn("I didn't finish it", tooltip.replace('&#x27;', "'"))

    def test_the_last_watched_and_the_last_failure_are_in_the_tooltip(self):
        tooltip = view(ep(), last={'id': 'x', 'title': 'Before'}, error='the site changed')[3]
        self.assertIn('Last watched: Before', tooltip)
        self.assertIn('Last check failed: the site changed', tooltip)

    def test_a_title_the_markup_would_choke_on_is_escaped_in_the_tooltip(self):
        self.assertIn('Tom &amp; Jerry &lt;1&gt;', view(ep(title='Tom & Jerry <1>'))[3])


class TestTheLineUnderATrackedTitle(unittest.TestCase):
    def row(self, **more):
        return {'type': 'tv', 'date': '2020-01-01', 'start': None, 'page': None, 'provider': None, 'status': '', 'next_air': '',
                **more}

    def line(self, row, listed=0, today='2026-12-05', error=None):
        return rt.track_line(row, listed, today, error)

    def test_a_title_that_is_not_out_yet_says_when_it_is(self):
        self.assertEqual(self.line(self.row(date='2026-12-16')), 'Out 2026-12-16')
        self.assertEqual(self.line(self.row(date='2026-12-16', start=(2, 5))), 'Out 2026-12-16 - from S02E05')
        self.assertEqual(self.line(self.row(date='2026-12-05')), 'Looking for a site…')  # out that day

    def test_a_title_no_site_has_is_looked_for(self):
        self.assertEqual(self.line(self.row()), 'Looking for a site…')
        self.assertEqual(self.line(self.row(start=(1, 4))), 'Looking for a site… (from S01E04)')

    def test_a_show_a_site_has(self):
        row = self.row(page='https://x/y', provider='fsonline_one')
        self.assertEqual(self.line(row, 8), 'On fsonline.one')
        self.assertEqual(self.line({**row, 'start': (2, 1)}, 8), 'On fsonline.one - from S02E01')

    def test_what_tmdb_says_of_how_the_show_goes_on(self):
        row = self.row(page='https://x/y', provider='fsonline_one')
        self.assertEqual(self.line({**row, 'status': 'Ended'}, 8), 'On fsonline.one - ended')
        self.assertEqual(self.line({**row, 'status': 'Canceled'}, 8), 'On fsonline.one - cancelled')
        self.assertEqual(self.line({**row, 'status': 'Returning Series', 'next_air': '2026-12-12'}, 8),
                         'On fsonline.one - next episode 2026-12-12')
        self.assertEqual(self.line({**row, 'status': 'Returning Series', 'next_air': '2026-12-01'}, 8), 'On fsonline.one')  # long past

    def test_a_film_a_site_has_without_an_hd_copy(self):
        row = self.row(type='movie', page='https://x/y', provider='fsonline_one')
        self.assertEqual(self.line(row, 0), 'On fsonline.one - no HD copy yet')

    def test_a_failure_is_said_before_anything_else(self):
        self.assertEqual(self.line(self.row(date='2026-12-16'), error='HTTP 500'), 'Last check failed: HTTP 500')

    def test_the_name_of_a_site_is_its_plugin_with_dots(self):
        self.assertEqual(rt.site_name('fsonline_one'), 'fsonline.one')
        self.assertEqual(rt.site_name(None), '')


if __name__ == '__main__':
    unittest.main()
