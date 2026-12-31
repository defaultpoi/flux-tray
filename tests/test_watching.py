import unittest

from facade import rt


def ep(season=1, number=5, title='Pilot', **more):
    return {'id': f'e{season}{number}', 'title': title, 'season': season, 'episode': number, 'date': '', **more}


def view(episode=None, counts=(1, 0, 3), state=None, ready=False, playing=False, error=None, last=None, total=None, name='A Show'):
    return rt.watch_row_view(name, episode, counts, state, ready, playing, error, last, total)


class TestWhatTheWatchTabLists(unittest.TestCase):
    def test_something_to_watch_or_something_downloading_is_listed(self):
        self.assertTrue(rt.is_listed_in_watch((2, 0, 5), False))
        self.assertTrue(rt.is_listed_in_watch((0, 0, 5), True))

    def test_a_show_that_is_all_watched_is_not(self):
        self.assertFalse(rt.is_listed_in_watch((0, 0, 8), False))

    def test_a_title_a_site_lists_nothing_for_is_not(self):
        self.assertFalse(rt.is_listed_in_watch((0, 0, 0), True))


class TestTheRowOfATitleInWatch(unittest.TestCase):
    def test_an_episode_with_no_title_of_its_own_is_its_number(self):
        name, text, _stats, tooltip, _color = view(ep(1, 5, ''), last=ep(1, 4, ''))
        self.assertEqual((name, text), ('A Show', 'S01E05'))
        self.assertIn('Last watched: S01E04', tooltip)
        self.assertNotIn('e14', tooltip)  # its id

    def test_a_film_is_named_once_however_the_site_writes_its_title(self):
        site = 'Delta - Delta Partea III'  # a title and its translation, which is also the site's name of the page
        name, text, _stats, tooltip, _color = rt.watch_row_view('Delta', ep(None, None, site), (1, 0, 1), None, False, False, None, None,
                                                                 names=(site,), film=True)
        self.assertEqual((name, text), ('Delta', ''))
        self.assertNotIn('Partea', tooltip)

    def test_the_next_episode_with_its_number_and_its_own_title_and_what_is_done_about_it(self):
        name, text, stats, tooltip, color = view(ep(2, 5, 'A Show S02E05 The Wedding'))
        self.assertEqual((name, text, stats, color), ('A Show', 'S02E05 The Wedding', '', 'ready'))
        self.assertEqual(tooltip, 'S02E05 The Wedding\nClick to play from the site\n1 unwatched')

    def test_the_number_of_episodes_of_the_whole_show_follows_the_number_when_tmdb_said_it(self):
        self.assertEqual(view(ep(1, 2, 'Two'), total=73)[1], 'S01E02/73 Two')

    def test_an_episode_on_disk_is_ready(self):
        _n, _t, stats, tooltip, color = view(ep(), ready=True)
        self.assertEqual((stats, color), ('ready', 'ready'))
        self.assertIn('Click to play', tooltip)

    def test_a_download_shows_its_percent_and_that_a_click_streams_meanwhile(self):
        _n, _t, stats, tooltip, color = view(ep(), state={'state': 'downloading', 'percent': 40})
        self.assertEqual((stats, color), ('40%', 'busy'))
        self.assertIn('Downloading', tooltip)
        self.assertIn('a click plays it from the site', view(ep(), state={'state': 'downloading', 'percent': 4})[3])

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
        self.assertIn('Download failed: The browser window was closed before the stream appeared. (not tried again by itself; a click plays it from the site)', tooltip)
        self.assertNotIn('retried at the next check', tooltip)

    def test_what_is_playing_says_so_before_it_says_ready(self):
        self.assertEqual(view(ep(), ready=True, playing=True)[2:5:2], ('playing', 'playing'))

    def test_what_is_new_is_counted_on_every_kind_of_row(self):
        self.assertEqual(view(ep(), counts=(3, 2, 5), ready=True)[2], 'ready - 2 new')
        self.assertEqual(view(ep(), counts=(3, 1, 5), state={'state': 'queued'})[2], 'queued - 1 new')

    def test_all_watched_and_nothing_read_yet(self):
        self.assertEqual(view(None, counts=(0, 0, 8))[1:3], ('all watched', ''))
        self.assertEqual(view(None, counts=(0, 0, 0))[1], 'no episodes yet')

    def test_the_last_watched_and_the_last_failure_are_in_the_tooltip(self):
        tooltip = view(ep(), last={'id': 'x', 'title': 'Before'}, error='the site changed')[3]
        self.assertIn('Last watched: Before', tooltip)
        self.assertIn('Last check failed: the site changed', tooltip)

    def test_a_title_the_markup_would_choke_on_is_escaped_in_the_tooltip(self):
        self.assertIn('Tom &amp; Jerry &lt;1&gt;', view(ep(title='Tom & Jerry <1>'))[3])


def stream_view(episode=None, stream=None, **more):
    """What the row says of a title with no file and no download, and of what a click asked the site for."""
    counts, name = more.pop('counts', (1, 0, 3)), more.pop('name', 'A Show')
    return rt.watch_row_view(name, episode, counts, more.pop('state', None), more.pop('ready', False), more.pop('playing', False),
                             more.pop('error', None), more.pop('last', None), more.pop('total', None), stream=stream)


class TestTheRowOfATitleThatStreams(unittest.TestCase):
    """docs/STREAM-PLAN.md, fork 8 and M2: no status word in the colour of ready, `Looking…` while the site is asked, one sentence
    when it fails, `playing` as before."""

    def test_the_row_has_no_status_word_and_the_hover_says_a_click_plays_it_from_the_site(self):
        name, text, stats, tooltip, color = stream_view(ep(2, 5, 'A Show S02E05 The Wedding'))
        self.assertEqual((name, text, stats, color), ('A Show', 'S02E05 The Wedding', '', 'ready'))
        self.assertEqual(tooltip, 'S02E05 The Wedding\nClick to play from the site\n1 unwatched')

    def test_a_file_or_a_download_is_said_instead(self):
        for more, said in (({'ready': True}, 'ready'), ({'state': {'state': 'downloading', 'percent': 40}}, '40%'),
                           ({'state': {'state': 'queued'}}, 'queued'), ({'state': {'state': 'failed', 'error': 'HTTP 404'}}, 'failed')):
            self.assertEqual(stream_view(ep(), **more)[2], said, more)

    def test_what_a_click_asked_the_site_for_goes_before_the_download(self):
        self.assertEqual(stream_view(ep(), ('looking', None), state={'state': 'queued'})[2], 'Looking…')

    def test_while_the_site_is_asked_the_row_says_looking(self):
        _n, _t, stats, tooltip, color = stream_view(ep(), ('looking', None))
        self.assertEqual((stats, color), ('Looking…', 'busy'))
        self.assertIn('Asking the site', tooltip)

    def test_while_a_browser_window_is_wanted_it_says_what_the_owner_is_to_do(self):
        self.assertEqual(stream_view(ep(), ('starting', None))[2:5:2], ('opening browser', 'busy'))
        _n, _t, stats, tooltip, color = stream_view(ep(), ('waiting', None))
        self.assertEqual((stats, color), ('press play', 'busy'))
        self.assertIn('press play in its window', tooltip)

    def test_a_failure_is_failed_with_its_sentence_in_the_hover_and_a_click_tries_again(self):
        _n, _t, stats, tooltip, color = stream_view(ep(), ('failed', 'No source has this film.'))
        self.assertEqual((stats, color), ('failed', 'failed'))
        self.assertIn('Could not play it from the site: No source has this film. (click to try again)', tooltip)

    def test_a_sentence_is_escaped_for_the_markup_of_the_tooltip(self):
        self.assertIn('Could not play it from the site: a &lt;b&gt; &amp; c', stream_view(ep(), ('failed', 'a <b> & c'))[3])

    def test_what_plays_says_playing_and_what_is_being_got_says_that_first(self):
        self.assertEqual(stream_view(ep(), playing=True)[2:5:2], ('playing', 'playing'))
        self.assertEqual(stream_view(ep(), ('looking', None), playing=True)[2:5:2], ('Looking…', 'busy'))  # another episode is asked for

    def test_new_episodes_are_still_counted_after_the_words(self):
        self.assertEqual(stream_view(ep(), counts=(3, 2, 8))[2], '2 new')
        self.assertEqual(stream_view(ep(), ('looking', None), counts=(3, 2, 8))[2], 'Looking… - 2 new')

    def test_a_title_with_nothing_to_watch_says_nothing_of_the_site(self):
        self.assertEqual(stream_view(None, ('failed', 'x'), counts=(0, 0, 8))[1:3], ('all watched', ''))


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
