import os
import shutil
import sys
import tempfile
import textwrap
import types
import unittest
from unittest import mock

from facade import rt


def finder(name, find, **attributes):
    """A provider as `Providers.finders` gives it: a name with its plugin module."""
    return types.SimpleNamespace(name=name, module=types.SimpleNamespace(find=find, **attributes))


SHOW = {'type': 'tv', 'title': 'A Show', 'year': '2020', 'imdb_id': 'tt1', 'tmdb_id': 1}
FILM = {'type': 'movie', 'title': 'A Film', 'year': '2021', 'imdb_id': 'tt2', 'tmdb_id': 2}


class TestFindingATitleOnASite(unittest.TestCase):
    def test_the_provider_gets_what_is_known_of_the_title_in_its_own_words(self):
        asked = []
        found = rt.find_page([finder('one', lambda title, year, imdb_id, kind: asked.append((title, year, imdb_id, kind)) or 'https://one/x')], SHOW)
        self.assertEqual(found, ('one', 'https://one/x'))
        self.assertEqual(asked, [('A Show', '2020', 'tt1', 'series')])  # TMDb's `tv` is the plugins' `series`

    def test_a_film_is_asked_for_as_a_movie_and_no_year_is_none(self):
        asked = []
        rt.find_page([finder('one', lambda **kw: asked.append(kw) or None)], {**FILM, 'year': ''})
        self.assertEqual(asked, [{'title': 'A Film', 'year': None, 'imdb_id': 'tt2', 'kind': 'movie', 'tmdb_id': 2}])  # **kw takes it

    def test_the_tmdb_id_goes_to_the_provider_that_takes_it_and_to_no_other(self):
        asked = []
        take = finder('takes', lambda title, year=None, imdb_id=None, kind='movie', tmdb_id=None: asked.append(('takes', tmdb_id)))
        anything = finder('anything', lambda **kw: asked.append(('anything', kw.get('tmdb_id'))))
        old = finder('old', lambda title, year=None, imdb_id=None, kind='movie': asked.append(('old', 'no id')))
        rt.find_page([take, anything, old], SHOW)
        self.assertEqual(sorted(asked), [('anything', 1), ('old', 'no id'), ('takes', 1)])

    def test_the_providers_are_asked_by_priority_then_name_and_the_first_that_has_it_wins(self):
        order = []

        def has(name, answer):
            return finder(name, lambda **kw: order.append(name) or answer)
        late, early, none = has('b', 'https://b/x'), has('a', 'https://a/x'), has('c', None)
        late.module.FIND_PRIORITY = 10
        self.assertEqual(rt.find_page([none, early, late], SHOW), ('b', 'https://b/x'))
        self.assertEqual(order, ['b'])
        order.clear()
        self.assertEqual(rt.find_page([none, early], SHOW), ('a', 'https://a/x'))
        self.assertEqual(order, ['a'])

    def test_a_provider_that_only_does_films_is_not_asked_for_a_show(self):
        order = []
        films = finder('films', lambda **kw: order.append('films') or 'https://films/x', FIND_KINDS=('movie',))
        shows = finder('shows', lambda **kw: order.append('shows') or None, FIND_KINDS=('series',))
        self.assertIsNone(rt.find_page([films, shows], SHOW))
        self.assertEqual(order, ['shows'])
        self.assertEqual(rt.find_page([films, shows], FILM), ('films', 'https://films/x'))

    def test_a_provider_that_fails_or_answers_with_what_is_not_an_address_has_not_got_it_and_the_others_are_still_asked(self):
        def broken(**kw):
            raise RuntimeError('the site changed')
        bad = [finder('a', broken), finder('b', lambda **kw: 'not an address'), finder('c', lambda **kw: 'ftp://c/x'),
               finder('d', lambda **kw: 'https://d/x with spaces'), finder('e', lambda **kw: 42)]
        with _quiet():
            self.assertIsNone(rt.find_page(bad, SHOW))
            self.assertEqual(rt.find_page(bad + [finder('f', lambda **kw: 'http://f/x')], SHOW), ('f', 'http://f/x'))

    def test_a_provider_that_fails_is_logged_once_until_it_works_again_and_again_when_the_failure_changes(self):
        rt._find_failing.clear()
        self.addCleanup(rt._find_failing.clear)
        state = {'raises': OSError('connection reset')}

        def find(**kw):
            if state['raises']:
                raise state['raises']
            return None  # reachable, and it has no such title
        site = finder('quiet_one', find)
        with mock.patch.object(rt, '_log') as log:
            for title in (SHOW, FILM, SHOW):  # three titles, one outage: one line
                self.assertIsNone(rt.find_page([site], title))
            self.assertEqual(len(log.call_args_list), 1)
            self.assertIn('quiet_one', log.call_args_list[0].args[0])
            state['raises'] = ValueError('the site changed')  # another kind of failure: said again
            rt.find_page([site], SHOW)
            self.assertEqual(len(log.call_args_list), 2)
            state['raises'] = None  # it answers: said once that it works, and silence after that
            rt.find_page([site], SHOW)
            rt.find_page([site], FILM)
            self.assertEqual(len(log.call_args_list), 3)
            self.assertIn('works again', log.call_args_list[2].args[0])
            state['raises'] = OSError('down again')  # a new outage: said again
            rt.find_page([site], SHOW)
            self.assertEqual(len(log.call_args_list), 4)

    def test_a_provider_that_failed_and_is_a_different_one_is_logged_on_its_own(self):
        rt._find_failing.clear()
        self.addCleanup(rt._find_failing.clear)

        def down(**kw):
            raise OSError('down')
        with mock.patch.object(rt, '_log') as log:
            rt.find_page([finder('one_down', down), finder('two_down', down)], SHOW)
            self.assertEqual(len(log.call_args_list), 2)

    def test_no_provider_is_none(self):
        self.assertIsNone(rt.find_page([], SHOW))


class _quiet:
    """The log line of a failing provider is not the point of a test."""

    def __enter__(self):
        from unittest import mock
        self.patch = mock.patch.object(rt, '_log')
        self.patch.start()

    def __exit__(self, *exc):
        self.patch.stop()


class TestTheEpisodesASiteLists(unittest.TestCase):
    def test_the_rows_keep_the_whole_episode_for_the_download(self):
        rows = rt.episode_rows([{'id': 'u1', 'title': 'Pilot', 'season': 1, 'episode': 1, 'date': '2020-01-01', 'ref': 'u1', 'subs': []}])
        self.assertEqual(rows, [{'id': 'u1', 'name': 'Pilot', 'season': 1, 'episode': 1, 'date': '2020-01-01',
                                 'data': {'id': 'u1', 'title': 'Pilot', 'season': 1, 'episode': 1, 'date': '2020-01-01', 'ref': 'u1', 'subs': []}}])

    def test_a_number_the_site_did_not_give_is_read_from_the_title(self):
        rows = rt.episode_rows([{'id': 'a', 'title': 'Show S02E05 Name'}, {'id': 'b', 'title': 'Show 3x07'}, {'id': 'c', 'title': 'Just a name'}])
        self.assertEqual([(r['season'], r['episode']) for r in rows], [(2, 5), (3, 7), (None, None)])

    def test_the_number_the_site_gave_wins_over_the_title(self):
        rows = rt.episode_rows([{'id': 'a', 'title': 'S09E09 Name', 'season': 1, 'episode': 2}])
        self.assertEqual((rows[0]['season'], rows[0]['episode']), (1, 2))

    def test_an_episode_without_an_id_or_with_one_already_listed_is_dropped(self):
        rows = rt.episode_rows([{'id': 'a'}, {'id': 'a', 'title': 'again'}, {'title': 'no id'}, {'id': ''}, {'id': 5}])
        self.assertEqual([r['id'] for r in rows], ['a'])
        self.assertEqual(rows[0]['name'], 'a')  # no title: the id is its name


class TestAnEpisodeWithNoTitleOfItsOwn(unittest.TestCase):
    def test_a_numbered_one_stays_without_and_another_goes_by_its_id(self):
        listed = [{'id': 'https://example.com/e5', 'title': '', 'season': 1, 'episode': 5}, {'id': 'x', 'title': ''}]
        _title, episodes = rt.normalize_episodes('drv', ('Show', listed))
        self.assertEqual([e['title'] for e in episodes], ['', 'x'])
        self.assertEqual([r['name'] for r in rt.episode_rows(episodes)], ['', 'x'])


class TestNormalizeEpisodes(unittest.TestCase):
    def norm(self, episodes, title='Show', name='drv'):
        return rt.normalize_episodes(name, (title, episodes))

    def test_an_episode_is_checked_and_stamped_with_its_driver(self):
        title, eps = self.norm([{'id': 'a', 'title': 'A', 'date': '2020-01-02', 'url': 'http://h/a.mp4', 'ext': '.mp4', 'ref': 'r'}])
        self.assertEqual(title, 'Show')
        self.assertEqual(eps, [{'id': 'a', 'title': 'A', 'date': '2020-01-02', 'url': 'http://h/a.mp4', 'ext': '.mp4',
                                'ref': 'r', 'driver': 'drv', 'subs': []}])  # extra keys are kept for resolve()

    def test_ids_become_strings_and_must_be_there_and_unique(self):
        _, eps = self.norm([{'id': 5, 'title': 'five'}, {'id': 5, 'title': 'again'}, {'id': 0, 'title': 'zero'},
                            {'id': ''}, {'title': 'no id'}, {'id': None}, 'text', None, 7])
        self.assertEqual([(e['id'], e['title']) for e in eps], [('5', 'five'), ('0', 'zero')])

    def test_a_missing_title_is_the_id(self):
        self.assertEqual(self.norm([{'id': 'a'}, {'id': 'b', 'title': None}])[1][0]['title'], 'a')
        self.assertEqual(self.norm([{'id': 'a'}, {'id': 'b', 'title': None}])[1][1]['title'], 'b')

    def test_dates_are_year_month_day_or_nothing(self):
        dates = [e['date'] for e in self.norm([
            {'id': '1', 'date': '2020-01-02T10:00:00Z'}, {'id': '2', 'date': 'yesterday'}, {'id': '3', 'date': 20200102},
            {'id': '4'}, {'id': '5', 'date': None}, {'id': '6', 'date': '2020-1-2'}])[1]]
        self.assertEqual(dates, ['2020-01-02', '', '', '', '', ''])

    def test_the_extension_comes_from_the_url_when_not_given_or_not_valid(self):
        eps = self.norm([{'id': '1', 'url': 'http://h/a.mkv?x=1'}, {'id': '2', 'url': 'http://h/stream'},
                         {'id': '3', 'url': 'http://h/a.mp3', 'ext': 'mp3'}, {'id': '4', 'url': 'http://h/a.mp3', 'ext': '.ogg'}])[1]
        self.assertEqual([e['ext'] for e in eps], ['.mkv', '.mp4', '.mp3', '.ogg'])

    def test_an_episode_without_a_url_is_left_to_resolve(self):
        eps = self.norm([{'id': '1', 'ext': '.mp4', 'url': ''}, {'id': '2', 'url': None}, {'id': '3', 'url': 5}])[1]
        for episode in eps:
            self.assertNotIn('url', episode)
            self.assertNotIn('ext', episode)

    def test_subtitles_are_checked(self):
        subs = self.norm([{'id': 'a', 'url': 'http://h/a.mp4', 'subs': [
            {'url': 'http://h/a.en.srt', 'ext': '.srt', 'lang': 'en'}, {'url': 'http://h/a.vtt'}, {'ext': '.srt'},
            {'url': ''}, 'text', {'url': 'http://h/b', 'ext': 'srt', 'lang': ''}]}])[1][0]['subs']
        self.assertEqual(subs, [{'url': 'http://h/a.en.srt', 'ext': '.srt', 'lang': 'en'},
                                {'url': 'http://h/a.vtt', 'ext': '.vtt', 'lang': None},
                                {'url': 'http://h/b', 'ext': '.srt', 'lang': None}])

    def test_season_and_episode_are_kept_when_they_are_whole_numbers(self):
        eps = self.norm([{'id': 'a', 'season': 1, 'episode': 3}, {'id': 'b', 'season': '1', 'episode': 3.0},
                         {'id': 'c', 'season': True, 'episode': None}, {'id': 'd'}])[1]
        self.assertEqual([(e.get('season'), e.get('episode')) for e in eps], [(1, 3), (None, None), (None, None), (None, None)])

    def test_subtitle_headers_are_kept_when_valid(self):
        subs = self.norm([{'id': 'a', 'subs': [{'url': 'https://h/s.vtt', 'headers': {'Referer': 'https://e/'}},
                                               {'url': 'https://h/t.vtt', 'headers': 'nope'}]}])[1][0]['subs']
        self.assertEqual(subs[0]['headers'], {'Referer': 'https://e/'})
        self.assertNotIn('headers', subs[1])

    def test_subtitles_that_are_not_a_list_are_none(self):
        self.assertEqual(self.norm([{'id': 'a', 'subs': 'x'}])[1][0]['subs'], [])

    def test_the_input_is_not_modified(self):
        original = {'id': 5, 'title': None}
        self.norm([original])
        self.assertEqual(original, {'id': 5, 'title': None})

    def test_any_iterable_of_episodes_will_do(self):
        self.assertEqual(len(self.norm(iter([{'id': 'a'}, {'id': 'b'}]))[1]), 2)

    def test_a_missing_title_is_empty_and_a_result_of_the_wrong_shape_raises(self):
        self.assertEqual(self.norm([], title=None)[0], '')
        for bad in (None, 'text', 5, ('only a title',), ('t', 5), ('t', [], 'extra')):
            with self.assertRaises(ValueError, msg=bad):
                rt.normalize_episodes('mine', bad)
        with self.assertRaises(ValueError) as caught:
            rt.normalize_episodes('mine', None)
        self.assertIn('mine: list_episodes must return (title, [episodes])', str(caught.exception))


class TestNormalizeFiles(unittest.TestCase):
    def test_a_file_with_everything_given(self):
        files = {'video': {'url': 'https://h/a.mp4', 'ext': '.mp4', 'headers': {'Referer': 'https://e/'}},
                 'subs': [{'url': 'https://h/a.vtt', 'ext': '.vtt', 'lang': 'ro', 'headers': {'Referer': 'https://e/'}}]}
        self.assertEqual(rt.normalize_files(files), files)

    def test_the_extension_comes_from_the_url_when_missing(self):
        self.assertEqual(rt.normalize_files({'video': {'url': 'https://h/a.mkv?x=1'}})['video']['ext'], '.mkv')
        self.assertEqual(rt.normalize_files({'video': {'url': 'https://h/stream', 'ext': 'mp4'}})['video']['ext'], '.mp4')

    def test_an_hls_video_defaults_to_mkv_and_keeps_ts_or_mp4_when_asked(self):
        for given, expected in ((None, '.mkv'), ('.ts', '.ts'), ('.mp4', '.mp4'), ('.mkv', '.mkv'), ('.avi', '.mkv'), ('ts', '.mkv')):
            video = {'url': 'https://h/master.m3u8?t=1'}
            if given:
                video['ext'] = given
            self.assertEqual(rt.normalize_files({'video': video})['video']['ext'], expected, given)

    def test_headers_are_checked(self):
        clean = rt.normalize_files({'video': {'url': 'https://h/a.mp4', 'headers': {'Referer': 'x', 'Bad\nName': 'y', 'N': 'a\nb', 5: 'z', 'Num': 7}}})
        self.assertEqual(clean['video']['headers'], {'Referer': 'x'})  # nothing that could add a header line of its own
        self.assertNotIn('headers', rt.normalize_files({'video': {'url': 'https://h/a.mp4', 'headers': 'x'}})['video'])
        self.assertNotIn('headers', rt.normalize_files({'video': {'url': 'https://h/a.mp4', 'headers': {}}})['video'])

    def test_subtitles_are_cleaned_like_an_episodes(self):
        files = rt.normalize_files({'video': {'url': 'https://h/a.mp4'}, 'subs': [{'url': 'https://h/s.vtt'}, {'ext': '.srt'}, 'x']})
        self.assertEqual(files['subs'], [{'url': 'https://h/s.vtt', 'ext': '.vtt', 'lang': None}])
        self.assertEqual(rt.normalize_files({'video': {'url': 'https://h/a.mp4'}})['subs'], [])

    def test_extra_keys_a_driver_added_are_dropped(self):
        files = rt.normalize_files({'video': {'url': 'https://h/a.mp4', 'note': 1}, 'subs': [], '_embed_url': 'https://e/'})
        self.assertEqual(files, {'video': {'url': 'https://h/a.mp4', 'ext': '.mp4'}, 'subs': []})

    def test_without_a_video_url_it_is_an_error(self):
        for bad in (None, 'x', {}, {'video': None}, {'video': {}}, {'video': {'url': ''}}, {'video': {'url': 5}}, {'subs': []}):
            with self.assertRaises(ValueError, msg=bad):
                rt.normalize_files(bad)


class TestNormalizeResolution(unittest.TestCase):
    """What resolve() may return: a video to download, or a request for a browser window (BROWSER-STREAM-PLAN.md, S1)."""

    PAGE = 'https://player.example.com/embed/abc'
    FILM = 'https://film.example.com/film/x/'

    def test_a_video_is_what_normalize_files_makes_of_it(self):
        given = {'video': {'url': 'https://h/master.m3u8?t=1', 'headers': {'Referer': 'https://e/'}}, 'subs': [{'url': 'https://h/s.vtt', 'lang': 'ro'}]}
        kind, files = rt.normalize_resolution(given)
        self.assertEqual(kind, 'files')
        self.assertEqual(files, rt.normalize_files(given))

    def test_a_browser_request_with_everything_given(self):
        given = {'browser': {'page': self.PAGE, 'referer': self.FILM, 'match': r'/hls/.*\.m3u8', 'ext': '.ts'},
                 'subs': [{'url': 'https://h/a.vtt', 'ext': '.vtt', 'lang': 'ro'}]}
        self.assertEqual(rt.normalize_resolution(given),
                         ('browser', {'page': self.PAGE, 'referer': self.FILM, 'match': r'/hls/.*\.m3u8', 'ext': '.ts',
                                      'subs': [{'url': 'https://h/a.vtt', 'ext': '.vtt', 'lang': 'ro'}]}))

    def test_the_match_defaults_to_a_playlist_and_the_rest_to_nothing(self):
        kind, request = rt.normalize_resolution({'browser': {'page': self.PAGE}})
        self.assertEqual(kind, 'browser')
        self.assertEqual(request, {'page': self.PAGE, 'match': r'\.m3u8', 'subs': []})
        self.assertNotIn('referer', request)
        self.assertNotIn('ext', request)  # the video then gets the extension its address and the app's default decide
        self.assertEqual(rt.normalize_resolution({'browser': {'page': self.PAGE, 'match': None}})[1]['match'], r'\.m3u8')

    def test_the_page_must_be_an_http_address(self):
        for bad in (None, '', 5, [], 'player.example.com/embed', 'javascript:alert(1)', 'file:///etc/passwd', 'ftp://h/x',
                    'https://h/a b', 'https://h/a\nb', 'https://'):
            with self.assertRaises(ValueError, msg=bad) as caught:
                rt.normalize_resolution({'browser': {'page': bad}})
            self.assertIn("'page'", str(caught.exception))
        for good in ('http://h/x', 'https://h/x?a=1&b=2#c'):
            self.assertEqual(rt.normalize_resolution({'browser': {'page': good}})[1]['page'], good)

    def test_a_browser_that_is_not_a_dict_is_an_error(self):
        for bad in ('https://player.example.com/', 5, ['page'], True):
            with self.assertRaises(ValueError, msg=bad):
                rt.normalize_resolution({'browser': bad})

    def test_a_match_that_is_not_a_regular_expression_is_an_error_not_the_default(self):
        for bad in ('', '(', '[a-', 5, ['x'], True):
            with self.assertRaises(ValueError, msg=bad) as caught:
                rt.normalize_resolution({'browser': {'page': self.PAGE, 'match': bad}})
            self.assertIn("'match'", str(caught.exception))

    def test_a_referer_that_cannot_be_one_is_dropped(self):
        for bad in (None, '', 5, 'not an address', 'javascript:1', 'https://h/a\nb'):
            request = rt.normalize_resolution({'browser': {'page': self.PAGE, 'referer': bad}})[1]
            self.assertNotIn('referer', request, bad)

    def test_an_extension_the_video_is_to_be_saved_with_is_kept_if_it_starts_with_a_dot_else_dropped(self):
        for good in ('.ts', '.mkv', '.mp4'):
            self.assertEqual(rt.normalize_resolution({'browser': {'page': self.PAGE, 'ext': good}})[1]['ext'], good)
        for bad in (None, '', 'ts', 5, ['.ts'], True):
            self.assertNotIn('ext', rt.normalize_resolution({'browser': {'page': self.PAGE, 'ext': bad}})[1], bad)

    def test_subtitles_are_cleaned_like_an_episodes_and_kept_beside_the_request(self):
        _, request = rt.normalize_resolution({'browser': {'page': self.PAGE}, 'subs': [{'url': 'https://h/s.vtt'}, {'ext': '.srt'}, 'x']})
        self.assertEqual(request['subs'], [{'url': 'https://h/s.vtt', 'ext': '.vtt', 'lang': None}])
        self.assertEqual(rt.normalize_resolution({'browser': {'page': self.PAGE}, 'subs': 'x'})[1]['subs'], [])

    def test_extra_keys_a_driver_added_are_dropped(self):
        _, request = rt.normalize_resolution({'browser': {'page': self.PAGE, 'user_agent': 'x', 'script': 'y'}, 'note': 1})
        self.assertEqual(sorted(request), ['match', 'page', 'subs'])

    def test_a_video_it_already_has_needs_no_window(self):
        both = {'video': {'url': 'https://h/a.mp4'}, 'browser': {'page': self.PAGE}}
        self.assertEqual(rt.normalize_resolution(both), ('files', {'video': {'url': 'https://h/a.mp4', 'ext': '.mp4'}, 'subs': []}))

    def test_a_video_that_is_not_usable_is_not_mended_by_a_browser(self):
        with self.assertRaises(ValueError):
            rt.normalize_resolution({'video': {}, 'browser': {'page': self.PAGE}})

    def test_with_neither_it_is_an_error_that_names_both(self):
        for bad in (None, 'x', 5, [], {}, {'video': None}, {'browser': None}, {'video': None, 'browser': None}, {'subs': []}):
            with self.assertRaises(ValueError, msg=bad) as caught:
                rt.normalize_resolution(bad)
            self.assertIn("'video'", str(caught.exception))
            self.assertIn("'browser'", str(caught.exception))

    def test_normalize_files_alone_still_refuses_a_browser_request(self):
        with self.assertRaises(ValueError):
            rt.normalize_files({'browser': {'page': self.PAGE}})


class TestNormalizeSaved(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def file(self, name):
        path = os.path.join(self.dir, name)
        open(path, 'w').close()
        return path

    def test_existing_files_pass(self):
        video, sub = self.file('a.mp4'), self.file('a.en.srt')
        self.assertEqual(rt.normalize_saved({'video': video, 'subs': [sub]}), {'video': video, 'subs': [sub]})

    def test_subtitles_that_are_not_there_or_not_paths_are_dropped(self):
        video, sub = self.file('a.mp4'), self.file('a.srt')
        saved = rt.normalize_saved({'video': video, 'subs': [sub, os.path.join(self.dir, 'gone.srt'), 5, None]})
        self.assertEqual(saved['subs'], [sub])

    def test_missing_subs_are_an_empty_list(self):
        video = self.file('a.mp4')
        self.assertEqual(rt.normalize_saved({'video': video}), {'video': video, 'subs': []})
        self.assertEqual(rt.normalize_saved({'video': video, 'subs': 'x'}), {'video': video, 'subs': []})

    def test_a_video_that_is_not_there_is_an_error(self):
        for bad in (None, 'a.mp4', {}, {'video': 5}, {'video': os.path.join(self.dir, 'gone.mp4')}, {'video': self.dir}):
            with self.assertRaises(ValueError, msg=bad):
                rt.normalize_saved(bad)


class PluginCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.registry = rt.Providers(self.dir)
        self.addCleanup(self.cleanup_modules)

    def cleanup_modules(self):
        for name in [n for n in sys.modules if n.startswith('flux_tray_media_plugin_')]:
            del sys.modules[name]

    def plugin(self, name, source, bump=False):
        path = os.path.join(self.dir, name)
        with open(path, 'w') as f:
            f.write(textwrap.dedent(source))
        if bump:  # a later modification time, as a real edit would have
            stat = os.stat(path)
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
        return path

    GOOD = '''
        NAME = 'mysite'
        def list_episodes(source):
            return 'My Show', [{'id': 1, 'title': 'One', 'date': '2021-02-03T00:00:00', 'url': 'http://h/1.mp4'}]
    '''

    def names(self):
        return [d.name for d in self.registry.providers()]


class TestLoadingPlugins(PluginCase):
    def test_without_a_plugin_folder_no_provider_is_there(self):
        self.registry = rt.Providers(os.path.join(self.dir, 'nope'))
        self.registry.refresh()
        self.assertEqual(self.names(), [])
        self.assertEqual(self.registry.errors, {})

    def test_a_plugin_is_loaded_with_its_declared_name(self):
        self.plugin('mysite.py', self.GOOD)
        self.registry.refresh()
        self.assertEqual(self.names(), ['mysite'])
        self.assertTrue(callable(self.registry.by_name('mysite').module.list_episodes))

    def test_the_name_defaults_to_the_file_name(self):
        self.plugin('another.py', 'def list_episodes(source):\n    return "T", []\n')
        self.registry.refresh()
        self.assertEqual(self.names(), ['another'])

    def test_plugins_are_loaded_in_name_order(self):
        for name in ('b.py', 'c.py', 'a.py'):
            self.plugin(name, 'def list_episodes(source):\n    return "T", []\n')
        self.registry.refresh()
        self.assertEqual(self.names()[:3], ['a', 'b', 'c'])

    def test_files_that_are_not_plugins_are_ignored(self):
        for name in ('_helper.py', '.hidden.py', 'notes.txt', 'plugin.py~', 'data.json'):
            self.plugin(name, 'raise RuntimeError("must not be imported")\n')
        os.mkdir(os.path.join(self.dir, 'sub.py'))  # a directory
        self.registry.refresh()
        self.assertEqual(self.names(), [])
        self.assertEqual(self.registry.errors, {})

    def test_a_plugin_that_breaks_is_reported_and_the_others_still_load(self):
        self.plugin('good.py', self.GOOD)
        self.plugin('syntax.py', 'def list_episodes(:\n')
        self.plugin('raises.py', 'raise RuntimeError("no network at import")\n')
        self.plugin('nolist.py', 'NAME = "nolist"\n')
        self.plugin('notfunc.py', 'find = 5\ndef list_episodes(source):\n    return "T", []\n')
        self.plugin('badresolve.py', 'resolve = "x"\ndef list_episodes(source):\n    return "T", []\n')
        self.registry.refresh()
        self.assertIn('mysite', self.names())
        self.assertEqual(sorted(self.registry.errors), ['badresolve.py', 'nolist.py', 'notfunc.py', 'raises.py', 'syntax.py'])
        self.assertIn('SyntaxError', self.registry.errors['syntax.py'])
        self.assertIn('RuntimeError: no network at import', self.registry.errors['raises.py'])
        self.assertIn('no list_episodes(source) function', self.registry.errors['nolist.py'])
        self.assertIn('find is not a function', self.registry.errors['notfunc.py'])
        self.assertIn('resolve is not a function', self.registry.errors['badresolve.py'])

    def test_a_declared_name_that_cannot_be_used_falls_back_to_the_file_name(self):
        self.plugin('fine.py', 'NAME = "Not Valid!"\ndef list_episodes(source):\n    return "T", []\n')
        self.registry.refresh()
        self.assertIsNotNone(self.registry.by_name('fine'))

    def test_a_file_name_that_cannot_be_a_name_is_reported(self):
        self.plugin('My Site.py', 'def list_episodes(source):\n    return "T", []\n')
        self.registry.refresh()
        self.assertIn('cannot be used as a name', self.registry.errors['My Site.py'])

    def test_an_unchanged_plugin_is_not_loaded_again_but_an_edited_one_is(self):
        self.plugin('mysite.py', self.GOOD)
        self.registry.refresh()
        first = self.registry.by_name('mysite')
        self.registry.refresh()
        self.assertIs(self.registry.by_name('mysite'), first)
        self.plugin('mysite.py', self.GOOD.replace("'My Show'", "'Renamed Show'"), bump=True)
        self.registry.refresh()
        edited = self.registry.by_name('mysite')
        self.assertIsNot(edited, first)
        self.assertEqual(edited.list_episodes('x')[0], 'Renamed Show')

    def test_fixing_a_broken_plugin_clears_its_error(self):
        self.plugin('mysite.py', 'def list_episodes(:\n')
        self.registry.refresh()
        self.assertIn('mysite.py', self.registry.errors)
        self.plugin('mysite.py', self.GOOD, bump=True)
        self.registry.refresh()
        self.assertEqual(self.registry.errors, {})
        self.assertIsNotNone(self.registry.by_name('mysite'))

    def test_breaking_a_working_plugin_removes_it_and_says_why(self):
        self.plugin('mysite.py', self.GOOD)
        self.registry.refresh()
        self.plugin('mysite.py', 'def list_episodes(:\n', bump=True)
        self.registry.refresh()
        self.assertIsNone(self.registry.by_name('mysite'))
        self.assertIn('mysite.py', self.registry.errors)

    def test_a_removed_plugin_file_removes_the_driver_and_its_error(self):
        self.plugin('mysite.py', self.GOOD)
        self.plugin('broken.py', 'def list_episodes(:\n')
        self.registry.refresh()
        os.remove(os.path.join(self.dir, 'mysite.py'))
        os.remove(os.path.join(self.dir, 'broken.py'))
        self.registry.refresh()
        self.assertEqual(self.names(), [])
        self.assertEqual(self.registry.errors, {})

    def test_a_plugin_may_use_dataclasses_and_the_apps_own_helpers(self):
        self.plugin('fancy.py', '''
            from dataclasses import dataclass
            from flux_tray.mediafiles import season_episode

            @dataclass
            class Item:
                id: str
                title: str

            def list_episodes(source):
                item = Item('a', 'Show S01E02')
                return 'Fancy', [{'id': item.id, 'title': item.title, 'extra': season_episode(item.title)}]
        ''')
        self.registry.refresh()
        _, episodes = self.registry.by_name('fancy').list_episodes('x')
        self.assertEqual(episodes[0]['extra'], (1, 2))

    def test_two_plugins_do_not_see_each_others_names(self):
        self.plugin('one.py', 'VALUE = 1\ndef list_episodes(source):\n    return str(VALUE), []\n')
        self.plugin('two.py', 'VALUE = 2\ndef list_episodes(source):\n    return str(VALUE), []\n')
        self.registry.refresh()
        self.assertEqual(self.registry.by_name('one').list_episodes('x')[0], '1')
        self.assertEqual(self.registry.by_name('two').list_episodes('x')[0], '2')

    def test_a_plugin_that_cannot_be_read_is_skipped(self):
        path = self.plugin('mysite.py', self.GOOD)
        real_stat = os.stat

        def stat(p, *a, **k):
            if p == path:
                raise OSError('vanished')
            return real_stat(p, *a, **k)
        with mock.patch.object(rt.os, 'stat', side_effect=stat):
            self.registry.refresh()
        self.assertIsNone(self.registry.by_name('mysite'))


class TestTwoPluginFolders(PluginCase):
    """A registry can read several folders, the later one replacing a file of the same name (the app now
    gives it only the folder of the repo: TestTheAppsPluginFolder)."""

    def setUp(self):
        super().setUp()
        self.user_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.user_dir, ignore_errors=True)
        self.registry = rt.Providers([self.dir, self.user_dir])

    def user_plugin(self, name, source):
        with open(os.path.join(self.user_dir, name), 'w') as f:
            f.write(textwrap.dedent(source))

    def site(self, name, order=None):
        return f"""
            NAME = '{name}'
            def list_episodes(source):
                return '{name}', []
        """

    def test_the_plugins_of_both_folders_are_loaded(self):
        self.plugin('builtin.py', self.site('builtin', 'oldest'))
        self.user_plugin('mine.py', self.site('mine', 'newest'))
        self.registry.refresh()
        self.assertEqual({'builtin', 'mine'} & set(self.names()), {'builtin', 'mine'})
        self.assertEqual(self.registry.errors, {})

    def test_a_file_of_the_later_folder_with_the_name_of_one_of_the_earlier_replaces_it(self):
        self.plugin('site.py', self.site('theirs', 'oldest'))
        self.user_plugin('site.py', self.site('replacement', 'newest'))
        self.registry.refresh()
        self.assertIn('replacement', self.names())
        self.assertNotIn('theirs', self.names())

    def test_taking_the_replacement_away_brings_the_earlier_one_back(self):
        self.plugin('site.py', self.site('theirs', 'oldest'))
        self.user_plugin('site.py', self.site('replacement', 'newest'))
        self.registry.refresh()
        os.unlink(os.path.join(self.user_dir, 'site.py'))
        self.registry.refresh()
        self.assertIn('theirs', self.names())
        self.assertNotIn('replacement', self.names())

    def test_a_file_that_is_edited_in_either_folder_is_loaded_again(self):
        self.user_plugin('mine.py', self.site('mine', 'newest'))
        self.registry.refresh()
        path = os.path.join(self.user_dir, 'mine.py')
        with open(path, 'w') as f:
            f.write(textwrap.dedent(self.site('mine_edited', 'newest')))
        stat = os.stat(path)
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
        self.registry.refresh()
        self.assertIn('mine_edited', self.names())
        self.assertNotIn('mine', self.names())

    def test_a_folder_that_is_not_there_is_no_error(self):
        self.registry = rt.Providers([os.path.join(self.dir, 'nope'), self.dir])
        self.plugin('builtin.py', self.site('builtin', 'oldest'))
        self.registry.refresh()
        self.assertIn('builtin', self.names())

    def test_a_single_folder_still_works(self):
        self.assertEqual(rt.Providers(self.dir).plugin_dirs, [self.dir])


class TestTheAppsPluginFolder(unittest.TestCase):
    """The app reads the plugins in the repo and nothing in the person's config folder (app.py hands
    Providers the one constant there is; the real run is in HISTORY.md)."""

    def test_there_is_one_folder_and_it_is_the_one_in_the_repo(self):
        self.assertTrue(rt.PROVIDER_DIR.endswith(os.path.join('addons', 'providers')))
        self.assertTrue(os.path.isdir(rt.PROVIDER_DIR))
        self.assertFalse(hasattr(rt, 'USER_PROVIDER_DIR'))
        self.assertFalse(hasattr(rt, 'PROVIDER_DIRS'))


class TestProviderOfAnEpisode(PluginCase):
    def test_the_driver_that_listed_it(self):
        self.plugin('mysite.py', self.GOOD)
        self.registry.refresh()
        self.assertEqual(self.registry.provider_of({'id': 'a', 'driver': 'mysite'}).name, 'mysite')

    def test_a_driver_that_is_gone_says_so(self):
        self.registry.refresh()
        with self.assertRaises(rt.NoProvider) as caught:
            self.registry.provider_of({'id': 'a', 'driver': 'removed-plugin'})
        self.assertIn('the removed-plugin source plugin is not loaded', str(caught.exception))

    def test_an_episode_that_names_no_provider_says_so_too(self):
        self.registry.refresh()
        with self.assertRaises(rt.NoProvider):
            self.registry.provider_of({'id': 'a'})

    def test_the_resolve_and_download_of_a_plugin_are_found(self):
        self.plugin('full.py', '''
            def list_episodes(s):
                return "T", []
            def resolve(episode):
                return {"video": {"url": "http://h/x.mp4", "ext": ".mp4"}, "subs": []}
            def download(episode, base, progress, cancelled):
                return {"video": base + ".mp4", "subs": []}
        ''')
        self.plugin('plain.py', 'def list_episodes(s):\n    return "T", []\n')
        self.registry.refresh()
        full, plain = self.registry.by_name('full'), self.registry.by_name('plain')
        self.assertTrue(callable(full.resolve) and callable(full.download))
        self.assertIsNone(plain.resolve)
        self.assertIsNone(plain.download)


class TestTheBundledPlugins(unittest.TestCase):
    """The plugins in the repo, loaded the way the app loads them: fsonline.one is asked for a title first and
    sitefilme.com, which has films only, after it."""

    def setUp(self):
        self.registry = rt.Providers(rt.PROVIDER_DIR)
        self.registry.refresh()

    def test_they_all_load(self):
        self.assertEqual(self.registry.errors, {})
        self.assertIsNotNone(self.registry.by_name('fsonline_one'))

    def test_sitefilme_is_loaded_and_not_parked(self):
        self.assertIsNotNone(self.registry.by_name('sitefilme_com'))
        self.assertFalse(os.path.exists(os.path.join(rt.PROVIDER_DIR, '_sitefilme_com.py')))

    def test_fsonline_is_asked_for_a_film_first_and_sitefilme_after_it(self):
        self.assertEqual({f.name for f in self.registry.finders()}, {'fsonline_one', 'sitefilme_com'})
        asked = []
        for name in ('fsonline_one', 'sitefilme_com'):
            module = self.registry.by_name(name).module
            patcher = mock.patch.object(module, 'find', side_effect=lambda *a, _n=name, **k: asked.append(_n))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.assertIsNone(rt.find_page(self.registry.finders(), {'title': 'Dune', 'type': 'movie'}))
        self.assertEqual(asked, ['fsonline_one', 'sitefilme_com'])

    def test_a_series_is_not_looked_for_on_sitefilme(self):
        module = self.registry.by_name('sitefilme_com').module
        with mock.patch.object(module, 'find', return_value='https://sitefilme.example/x') as find, \
                mock.patch.object(self.registry.by_name('fsonline_one').module, 'find', return_value=None):
            self.assertIsNone(rt.find_page(self.registry.finders(), {'title': 'Dune', 'type': 'tv'}))
            self.assertEqual(find.call_count, 0)

    def test_a_movie_and_a_series_are_both_looked_for_on_fsonline(self):
        module = self.registry.by_name('fsonline_one').module
        with mock.patch.object(module, 'find', return_value='https://fsonline.example/x') as find:
            for kind in ('movie', 'series'):
                found = rt.find_page(self.registry.finders(), {'title': 'Dune', 'type': kind})
                self.assertEqual(found, ('fsonline_one', 'https://fsonline.example/x'))
        self.assertEqual(find.call_count, 2)


if __name__ == '__main__':
    unittest.main()
