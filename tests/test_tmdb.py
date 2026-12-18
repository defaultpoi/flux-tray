import contextlib
import copy
import io
import pathlib
import sys
import unittest
from unittest import mock

from facade import rt
from fakes_tmdb import FakeApi, load_samples, result
from helpers import TmpConfigCase

TOKEN = 'eyJ.secret-read-access-token.sig'
SAMPLES = load_samples()


def serving(routes):
    """A local TMDb that the code under test is pointed at."""
    api = FakeApi(routes)

    class Case:
        def __enter__(self):
            api.__enter__()
            self.patches = [mock.patch.object(rt, 'TMDB_V3', api.v3), mock.patch.object(rt, 'TMDB_V4', api.v4)]
            for patch in self.patches:
                patch.start()
            return api

        def __exit__(self, *exc):
            for patch in self.patches:
                patch.stop()
            return api.__exit__(*exc)

    return Case()


class TestParsingWhatTmdbGives(unittest.TestCase):
    def test_the_owners_trending_sample_gives_its_titles_in_order_and_the_rest_is_not_a_title(self):
        titles = rt.parse_results(SAMPLES['/3/trending/all/day']['results'])  # ends with "... 18 more"
        self.assertEqual([t['key'] for t in titles], ['movie:1255833', 'movie:1003596'])
        first = titles[0]
        self.assertEqual((first['title'], first['year'], first['date'], first['type'], first['tmdb_id']),
                         ('Whalefall', '2026', '2026-10-14', 'movie', 1255833))
        self.assertEqual((first['vote'], first['votes'], first['genre_ids']), (6.587, 167, [53]))
        self.assertEqual(first['poster'], '/vjTYUTgh9nO88i6HZ4YPRhiFL05.jpg')

    def test_a_title_not_out_yet_has_its_date_and_no_votes(self):
        doomsday = rt.parse_results(SAMPLES['/3/trending/all/day']['results'])[1]
        self.assertEqual((doomsday['date'], doomsday['vote'], doomsday['votes']), ('2026-12-16', 0.0, 0))
        self.assertEqual(doomsday['genre_ids'], [878, 28])  # the "... 1 more" in the sample is not a genre

    def test_a_show_has_its_name_and_first_air_date(self):
        black_mirror = rt.parse_results(SAMPLES['/4/list/8721821']['results'])[0]
        self.assertEqual((black_mirror['key'], black_mirror['title'], black_mirror['year'], black_mirror['type']),
                         ('tv:42009', 'Black Mirror', '2011', 'tv'))

    def test_the_original_language_of_a_title_is_kept_in_lower_case_and_none_where_tmdb_gives_none(self):
        first = rt.parse_results(SAMPLES['/3/trending/all/day']['results'])[0]
        self.assertEqual(first['language'], 'en')  # the owner's own sample
        self.assertEqual(rt.parse_result(result('movie', 1, 'A', language='KO'))['language'], 'ko')
        self.assertIsNone(rt.parse_result(result('movie', 1, 'A'))['language'])
        self.assertIsNone(rt.parse_result({**result('movie', 1, 'A'), 'original_language': '  '})['language'])
        self.assertIsNone(rt.parse_result({**result('movie', 1, 'A'), 'original_language': 5})['language'])

    def test_a_person_a_result_without_an_id_or_a_name_and_a_junk_date_are_not_titles(self):
        good = result('movie', 1, 'Good')
        self.assertIsNone(rt.parse_result({'media_type': 'person', 'id': 5, 'name': 'Someone'}))
        self.assertIsNone(rt.parse_result({**good, 'id': None}))
        self.assertIsNone(rt.parse_result({**good, 'id': True}))
        self.assertIsNone(rt.parse_result({**good, 'title': '  '}))
        self.assertIsNone(rt.parse_result('... 18 more'))
        self.assertIsNone(rt.parse_result({**good, 'media_type': None}))
        self.assertEqual(rt.parse_result({**good, 'release_date': 'soon'})['date'], '')
        self.assertEqual(rt.parse_result({**good, 'media_type': None}, default_kind='movie')['key'], 'movie:1')

    def test_a_title_listed_twice_is_one(self):
        results = [result('movie', 1, 'A'), result('tv', 1, 'A show'), result('movie', 1, 'A again')]
        self.assertEqual([t['key'] for t in rt.parse_results(results)], ['movie:1', 'tv:1'])

    def test_a_poster_path_makes_an_address_and_none_makes_none(self):
        self.assertEqual(rt.poster_url('/abc.jpg'), 'https://image.tmdb.org/t/p/w300/abc.jpg')
        self.assertIsNone(rt.poster_url(None))
        self.assertIsNone(rt.poster_url('abc.jpg'))

    def test_the_details_of_the_owners_film_sample(self):
        details = rt.parse_details(SAMPLES['/3/movie/550'], 'movie')
        self.assertEqual((details['imdb_id'], details['runtime'], details['tagline'], details['language']),
                         ('tt0137523', 139, 'Mischief. Mayhem. Soap.', 'en'))
        self.assertEqual(details['genres'], ['Drama', 'Thriller'])
        self.assertIsNone(details['rated'])  # a film's age rating is OMDb's

    def test_the_details_of_the_owners_show_sample_have_its_imdb_id_and_age_rating_and_no_runtime_where_tmdb_gives_none(self):
        details = rt.parse_details(SAMPLES['/3/tv/1399'], 'tv')
        self.assertEqual((details['imdb_id'], details['rated'], details['total_seasons'], details['total_episodes']),
                         ('tt0944947', 'TV-MA', 8, 73))
        self.assertIsNone(details['runtime'])  # episode_run_time is empty in the sample, and the old hover showed none then
        self.assertEqual(details['genres'][:2], ['Sci-Fi & Fantasy', 'Drama'])

    def test_the_director_and_the_first_ten_of_the_cast_come_from_the_credits(self):
        data = copy.deepcopy(SAMPLES['/3/movie/550'])
        data['credits'] = {'cast': [{'name': f'Actor {n}'} for n in range(15)],
                           'crew': [{'name': 'A Writer', 'job': 'Writer'}, {'name': 'David Fincher', 'job': 'Director'}]}
        details = rt.parse_details(data, 'movie')
        self.assertEqual(details['director'], 'David Fincher')
        self.assertEqual(details['actors'], ', '.join(f'Actor {n}' for n in range(10)))
        self.assertIsNone(rt.parse_details(SAMPLES['/3/movie/550'], 'movie')['director'])  # no credits asked: none known

    def test_a_films_budget_and_revenue_are_dollars_and_a_zero_or_a_show_has_none(self):
        details = rt.parse_details(SAMPLES['/3/movie/550'], 'movie')
        self.assertEqual((details['budget'], details['revenue']), (63000000, 100853753))
        zero = rt.parse_details({**SAMPLES['/3/movie/550'], 'budget': 0, 'revenue': 0}, 'movie')
        self.assertEqual((zero['budget'], zero['revenue']), (None, None))  # TMDb's 0 is "not known"; the keys are still there
        show = rt.parse_details(SAMPLES['/3/tv/1399'], 'tv')
        self.assertEqual((show['budget'], show['revenue']), (None, None))
        self.assertEqual(rt.parse_details({'budget': 'junk', 'revenue': None}, 'movie')['budget'], None)

    def test_details_that_are_missing_things_are_not_a_crash(self):
        details = rt.parse_details({'external_ids': 'junk', 'genres': ['x', {'name': 'Drama'}], 'credits': []}, 'tv')
        self.assertEqual((details['imdb_id'], details['genres'], details['runtime'], details['actors']),
                         (None, ['Drama'], None, None))


class TestAskingTmdb(unittest.TestCase):
    def setUp(self):
        rt._rate_limited_until[0] = 0.0
        self.addCleanup(rt._rate_limited_until.__setitem__, 0, 0.0)

    def test_the_token_is_sent_as_a_bearer_and_is_in_no_address(self):
        with serving({'/3/trending/all/day': {'results': []}}) as api:
            rt.tmdb_get(rt.TMDB_V3, '/trending/all/day', TOKEN, page=2)
        (path, query, headers), = api.requests
        self.assertEqual((path, query), ('/3/trending/all/day', {'page': '2'}))
        self.assertEqual(headers['authorization'], f'Bearer {TOKEN}')
        self.assertNotIn(TOKEN, path + str(query))

    def test_a_title_tmdb_does_not_know_is_none_not_an_error(self):
        with serving({}):
            self.assertIsNone(rt.tmdb_get(rt.TMDB_V3, '/movie/1', TOKEN))

    def test_a_key_it_refuses_is_an_error_that_does_not_say_the_key(self):
        with serving({'/3/movie/1': lambda q, h: (401, {'success': False}, {})}):
            with self.assertRaises(rt.TmdbError) as caught:
                rt.tmdb_get(rt.TMDB_V3, '/movie/1', TOKEN)
        self.assertIn('401', str(caught.exception))
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_a_rate_limit_is_waited_out_before_another_request_goes(self):
        with serving({'/3/movie/1': lambda q, h: (429, {}, {'Retry-After': '30'})}) as api:
            with self.assertRaises(rt.TmdbError):
                rt.tmdb_get(rt.TMDB_V3, '/movie/1', TOKEN)
            with self.assertRaises(rt.TmdbError) as caught:
                rt.tmdb_get(rt.TMDB_V3, '/movie/1', TOKEN)
            self.assertIn('rate limiting', str(caught.exception))
            self.assertEqual(len(api.requests), 1)  # the second was not sent
            rt._rate_limited_until[0] = 0.0
            with self.assertRaises(rt.TmdbError):
                rt.tmdb_get(rt.TMDB_V3, '/movie/1', TOKEN)
            self.assertEqual(len(api.requests), 2)

    def test_a_reply_that_is_not_json_or_too_large_is_an_error(self):
        with serving({'/3/a': lambda q, h: (200, b'<html>', {}), '/3/b': lambda q, h: (200, b'[' + b'0,' * 40 + b'0]', {})}):
            with self.assertRaises(rt.TmdbError):
                rt.tmdb_get(rt.TMDB_V3, '/a', TOKEN)
            with mock.patch.object(rt, 'MAX_TMDB_REPLY', 50):
                with self.assertRaises(rt.TmdbError) as caught:
                    rt.tmdb_get(rt.TMDB_V3, '/b', TOKEN)
            self.assertIn('more than', str(caught.exception))

    def test_no_server_is_an_error_not_a_verdict(self):
        with mock.patch.object(rt, 'TMDB_V3', 'http://127.0.0.1:9/3'):
            with self.assertRaises(rt.TmdbError):
                rt.tmdb_get(rt.TMDB_V3, '/movie/1', TOKEN)


class TestTheCalls(unittest.TestCase):
    def setUp(self):
        rt._rate_limited_until[0] = 0.0

    def trending_routes(self, pages):
        def page(query, headers):
            number = int(query['page'])
            return 200, {'page': number, 'total_pages': 500, 'results': pages[number - 1]}, {}
        return {'/3/trending/all/day': page}

    def test_trending_is_three_pages_in_order_each_title_once_and_people_left_out(self):
        pages = [[result('movie', 1, 'One'), {'media_type': 'person', 'id': 9, 'name': 'P'}, result('tv', 2, 'Two')],
                 [result('movie', 1, 'One again'), result('movie', 3, 'Three')], [result('tv', 4, 'Four')]]
        with serving(self.trending_routes(pages)) as api:
            titles = rt.read_trending(TOKEN)
        self.assertEqual([t['key'] for t in titles], ['movie:1', 'tv:2', 'movie:3', 'tv:4'])
        self.assertEqual([q['page'] for q, _ in api.asked('/3/trending/all/day')], ['1', '2', '3'])

    def test_a_catalog_whose_second_page_fails_is_not_given_half(self):
        def page(query, headers):
            if query['page'] == '2':
                return 500, {}, {}
            return 200, {'results': [result('movie', 1, 'One')], 'total_pages': 9}, {}
        with serving({'/3/trending/all/day': page}):
            with self.assertRaises(rt.TmdbError):
                rt.read_trending(TOKEN)

    def test_trending_that_has_fewer_pages_stops_there(self):
        route = {'/3/trending/all/day': {'results': [result('movie', 1, 'One')], 'total_pages': 1}}
        with serving(route) as api:
            self.assertEqual(len(rt.read_trending(TOKEN)), 1)
        self.assertEqual(len(api.requests), 1)

    def test_a_reply_without_results_is_an_error(self):
        with serving({'/3/trending/all/day': {'page': 1}}):
            with self.assertRaises(rt.TmdbError):
                rt.read_trending(TOKEN)

    def test_the_owners_list_sample_is_read_with_its_name_titles_and_comments(self):
        with serving({'/4/list/8721821': SAMPLES['/4/list/8721821']}) as api:
            data = rt.read_list(TOKEN, 8721821, 'vote_average.desc')
        self.assertEqual(data['name'], 'test')
        self.assertEqual([t['key'] for t in data['items']], ['tv:42009'])
        self.assertEqual(data['comments'], {'tv:42009': None})
        (query, _), = api.asked('/4/list/8721821')
        self.assertEqual(query, {'sort_by': 'vote_average.desc', 'page': '1'})

    def test_a_list_is_read_in_its_own_order_unless_told_and_page_by_page(self):
        def page(query, headers):
            number = int(query['page'])
            return 200, {'name': 'Queue', 'total_pages': 2, 'results': [result('movie', number, f'M{number}')],
                         'comments': {f'movie:{number}': 'seen' if number == 2 else None}}, {}
        with serving({'/4/list/7': page}) as api:
            data = rt.read_list(TOKEN, 7)
        self.assertEqual([t['key'] for t in data['items']], ['movie:1', 'movie:2'])
        self.assertEqual(data['comments'], {'movie:1': None, 'movie:2': 'seen'})
        self.assertEqual([q['sort_by'] for q, _ in api.asked('/4/list/7')], ['original_order.asc'] * 2)

    def test_a_list_tmdb_does_not_have_is_an_error_that_says_so(self):
        with serving({}):
            with self.assertRaises(rt.TmdbError) as caught:
                rt.read_list(TOKEN, 99)
        self.assertIn('no list 99', str(caught.exception))

    def test_details_ask_for_the_ids_and_credits_and_for_a_show_its_age_rating(self):
        routes = {'/3/movie/550': SAMPLES['/3/movie/550'], '/3/tv/1399': SAMPLES['/3/tv/1399']}
        with serving(routes) as api:
            self.assertEqual(rt.read_details(TOKEN, 'movie', 550)['imdb_id'], 'tt0137523')
            self.assertEqual(rt.read_details(TOKEN, 'tv', 1399)['rated'], 'TV-MA')
            self.assertIsNone(rt.read_details(TOKEN, 'movie', 1))
        self.assertEqual(api.asked('/3/movie/550')[0][0], {'append_to_response': 'external_ids,credits'})
        self.assertEqual(api.asked('/3/tv/1399')[0][0], {'append_to_response': 'external_ids,credits,content_ratings'})

    def test_the_genres_of_films_and_shows_are_one_table_of_names(self):
        routes = {'/3/genre/movie/list': {'genres': [{'id': 18, 'name': 'Drama'}, {'id': 878, 'name': 'Science Fiction'}]},
                  '/3/genre/tv/list': {'genres': [{'id': 18, 'name': 'Drama'}, {'id': 10765, 'name': 'Sci-Fi & Fantasy'}]}}
        with serving(routes):
            self.assertEqual(rt.read_genres(TOKEN), {18: 'Drama', 878: 'Science Fiction', 10765: 'Sci-Fi & Fantasy'})
        with serving({'/3/genre/movie/list': {}}):
            with self.assertRaises(rt.TmdbError):
                rt.read_genres(TOKEN)


class TestWhatFollowingATitleAsksOfTmdb(unittest.TestCase):
    def test_the_owners_show_sample_has_ended_and_its_seasons_without_the_specials(self):
        follow = rt.parse_follow(SAMPLES['/3/tv/1399'], 'tv')
        self.assertEqual((follow['imdb_id'], follow['status'], follow['next_air']), ('tt0944947', 'Ended', ''))
        self.assertEqual(follow['seasons'][0], [1, 10])  # season 0 (300 specials) is not a season to follow
        self.assertNotIn(0, [number for number, _count in follow['seasons']])

    def test_the_next_air_date_of_a_show_that_is_still_running(self):
        data = {'status': 'Returning Series', 'next_episode_to_air': {'air_date': '2026-12-12', 'episode_number': 4},
                'seasons': [{'season_number': 1, 'episode_count': 8}, {'season_number': 2, 'episode_count': 4}]}
        follow = rt.parse_follow(data, 'tv')
        self.assertEqual((follow['status'], follow['next_air'], follow['seasons']), ('Returning Series', '2026-12-12', [[1, 8], [2, 4]]))

    def test_a_film_has_its_status_and_no_seasons(self):
        follow = rt.parse_follow(SAMPLES['/3/movie/550'], 'movie')
        self.assertEqual((follow['imdb_id'], follow['status'], follow['next_air'], follow['seasons']), ('tt0137523', 'Released', '', []))

    def test_what_is_not_what_tmdb_documents_is_left_out_not_a_crash(self):
        data = {'status': 7, 'next_episode_to_air': {'air_date': 'soon'}, 'external_ids': 'junk',
                'seasons': ['... 7 more', {'season_number': True, 'episode_count': 3}, {'season_number': 2}, None,
                            {'season_number': 3, 'episode_count': 6}, {'season_number': 1, 'episode_count': 9}]}
        follow = rt.parse_follow(data, 'tv')
        self.assertEqual((follow['imdb_id'], follow['status'], follow['next_air'], follow['seasons']), (None, '', '', [[1, 9], [3, 6]]))

    def test_one_request_with_the_ids_and_no_credits_and_none_for_a_title_tmdb_does_not_know(self):
        routes = {'/3/tv/1399': SAMPLES['/3/tv/1399']}
        with serving(routes) as api:
            self.assertEqual(rt.read_follow(TOKEN, 'tv', 1399)['status'], 'Ended')
            self.assertIsNone(rt.read_follow(TOKEN, 'tv', 1))
        self.assertEqual(api.asked('/3/tv/1399')[0][0], {'append_to_response': 'external_ids'})


if __name__ == '__main__':
    unittest.main()


class TestTheToolsReadTheTokenOfEitherSection(TmpConfigCase):
    """tools/tmdb_samples.py and tools/tmdb_probe.py run on the owner's file as it is: `[movies]`, or `[media]` while the app
    has not renamed it yet."""

    def setUp(self):
        super().setUp()
        tools = str(pathlib.Path(__file__).resolve().parent.parent / 'tools')
        if tools not in sys.path:
            sys.path.insert(0, tools)
        import tmdb_probe
        import tmdb_samples
        self.samples, self.probe = tmdb_samples, tmdb_probe

    def test_movies_is_read_first_then_media(self):
        for text, token in (('[movies]\ntmdb_key=NEW\n', 'NEW'), ('[media]\ntmdb_key=OLD # note\n', 'OLD'),
                            ('[media]\ntmdb_key=OLD\n[movies]\ntmdb_key=NEW\n', 'NEW'),
                            ('[Media]\nahead=1\nTMDB_KEY = OLD\n', 'OLD')):
            with self.subTest(text=text):
                self.conf(text)
                self.assertEqual(self.samples.read_token(), token)

    def test_no_key_where_there_is_none_to_read(self):
        self.assertIsNone(self.samples.read_token())  # no file
        for text in ('[feeds]\ntmdb_key=X\n', '[media]\n# tmdb_key=X\n', '[media]\ntmdb_key=\n', '[media]\nomdb_key=X\n'):
            with self.subTest(text=text):
                self.conf(text)
                self.assertIsNone(self.samples.read_token())

    def test_both_tools_use_it(self):
        self.conf('[media]\ntmdb_key=OLD\n')
        with mock.patch.object(self.samples, 'get', return_value={}) as get, mock.patch.object(sys, 'argv', ['tmdb_samples']), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.samples.main(), 0)
        self.assertEqual({call.args[1] for call in get.call_args_list}, {'OLD'})
        with mock.patch.object(self.probe, 'call', return_value=(401, {})) as call, \
                mock.patch.object(sys, 'argv', ['tmdb_probe', '--only', 'direct']), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.probe.main(), 0)
        self.assertEqual({c.args[3] for c in call.call_args_list}, {'OLD'})

    def test_without_a_key_they_say_which_section_to_put_it_in(self):
        for module, argv in ((self.samples, ['tmdb_samples']), (self.probe, ['tmdb_probe'])):
            err = io.StringIO()
            with mock.patch.object(sys, 'argv', argv), contextlib.redirect_stderr(err):
                self.assertEqual(module.main(), 1)
            self.assertIn('tmdb_key in [movies]', err.getvalue())


def bare(kind, ident, name, **kw):
    """A result as `/search/movie` and `/search/tv` give it: no `media_type`."""
    return {k: v for k, v in result(kind, ident, name, **kw).items() if k != 'media_type'}


class TestSearching(unittest.TestCase):
    """What the search box of Find asks TMDb (`read_search`)."""

    def setUp(self):
        rt._rate_limited_until[0] = 0.0

    def test_all_asks_for_films_and_shows_together_in_tmdbs_order_and_leaves_people_out(self):
        found = [result('movie', 1, 'Dune'), {'media_type': 'person', 'id': 9, 'name': 'Dune Fan'}, result('tv', 2, 'Dune: Prophecy')]
        with serving({'/3/search/multi': {'page': 1, 'results': found}}) as api:
            titles = rt.read_search(TOKEN, 'The Dune \u00e9', 'all')
        self.assertEqual([t['key'] for t in titles], ['movie:1', 'tv:2'])
        (query, headers), = api.asked('/3/search/multi')
        self.assertEqual(query, {'query': 'The Dune \u00e9', 'include_adult': 'false', 'page': '1'})
        self.assertEqual(headers['authorization'], f'Bearer {TOKEN}')

    def test_movies_ask_for_films_only_and_series_for_shows_only_and_a_result_without_a_kind_is_of_it(self):
        routes = {'/3/search/movie': {'results': [bare('movie', 1, 'Dune'), bare('movie', 3, 'Dune: Part Two')]},
                  '/3/search/tv': {'results': [bare('tv', 2, 'Dune: Prophecy')]}}
        with serving(routes) as api:
            films = rt.read_search(TOKEN, 'dune', 'movie')
            shows = rt.read_search(TOKEN, 'dune', 'series')
        self.assertEqual(([t['key'] for t in films], [t['type'] for t in films]), (['movie:1', 'movie:3'], ['movie', 'movie']))
        self.assertEqual([t['key'] for t in shows], ['tv:2'])
        self.assertEqual([len(api.asked(path)) for path in ('/3/search/movie', '/3/search/tv', '/3/search/multi')], [1, 1, 0])

    def test_an_answer_that_is_no_list_or_a_title_that_tmdb_does_not_know_is_an_error(self):
        with serving({'/3/search/multi': {'page': 1}}):
            with self.assertRaises(rt.TmdbError):
                rt.read_search(TOKEN, 'dune', 'all')
        with serving({}):  # 404
            with self.assertRaises(rt.TmdbError):
                rt.read_search(TOKEN, 'dune', 'all')

    def test_a_search_nothing_matches_is_an_empty_list_not_an_error(self):
        with serving({'/3/search/multi': {'page': 1, 'results': [], 'total_results': 0}}):
            self.assertEqual(rt.read_search(TOKEN, 'zzzz', 'all'), [])
