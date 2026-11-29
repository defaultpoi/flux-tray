"""The tmdb-charts plugin lists TMDb's trending and popular titles for the discovery list, each with the IMDb id
TMDb has for it (so a film that IMDb's charts list too is one row) and its poster, and asks only for the
IMDb ids of titles it has not seen."""
import io
import json
import sys
import unittest
import urllib.error
from unittest import mock

import facade  # puts flux_tray on the path

sys.path.insert(0, str(facade.ROOT / 'addons' / 'media-plugins'))
import tmdb_charts  # noqa: E402
from flux_tray import metadata  # noqa: E402

TRENDING_MOVIES = {'page': 1, 'results': [
    {'id': 603, 'title': 'The Matrix', 'release_date': '1999-03-30', 'poster_path': '/m.jpg', 'vote_average': 8.2},
    {'id': 1, 'title': 'No Poster', 'release_date': '', 'poster_path': None},
    {'id': 2, 'title': 'No Imdb Id', 'release_date': '2026-05-01', 'poster_path': '/n.jpg'},
]}
TRENDING_TV = {'results': [{'id': 1396, 'name': 'Breaking Bad', 'first_air_date': '2008-01-20', 'poster_path': '/b.jpg'}]}
IDS = {'/movie/603/external_ids': {'imdb_id': 'tt0133093'}, '/movie/1/external_ids': {'imdb_id': 'tt0000001'},
       '/movie/2/external_ids': {'imdb_id': None}, '/tv/1396/external_ids': {'imdb_id': 'tt0903747'}}


class Net:
    """urlopen as TMDb answers it: `routes` maps the end of the path to a dict (sent as JSON) or an exception."""

    def __init__(self, routes):
        self.routes, self.requests = routes, []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        path = request.full_url.split('api.themoviedb.org/3', 1)[1].split('?')[0]
        reply = self.routes.get(path)
        if isinstance(reply, Exception):
            raise reply
        if reply is None:
            raise urllib.error.HTTPError(request.full_url, 404, 'Not Found', {}, io.BytesIO(b''))
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.read.side_effect = lambda n=-1: json.dumps(reply).encode()
        return response

    def paths(self):
        return [r.full_url.split('api.themoviedb.org/3', 1)[1] for r in self.requests]


class PluginCase(unittest.TestCase):
    def setUp(self):
        tmdb_charts._imdb_ids.clear()
        for patcher in (mock.patch.object(tmdb_charts, 'tmdb_key', return_value='TOKEN'),
                        mock.patch.object(metadata, '_tmdb_rate_limit_until', 0.0)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def net(self, routes):
        net = Net(routes)
        patcher = mock.patch.object(metadata.urllib.request, 'urlopen', net)
        patcher.start()
        self.addCleanup(patcher.stop)
        return net


class TestWhatTheChartGives(PluginCase):
    def test_the_titles_come_in_the_order_of_the_chart_with_their_imdb_ids_and_posters(self):
        self.net({'/trending/movie/week': TRENDING_MOVIES, **IDS})
        title, episodes = tmdb_charts.list_episodes('trending-movie')
        self.assertEqual(title, 'TMDb Trending Movies')
        self.assertEqual([e['title'] for e in episodes], ['The Matrix', 'No Poster', 'No Imdb Id'])
        self.assertEqual([e['id'] for e in episodes], ['tt0133093', 'tt0000001', 'https://www.themoviedb.org/movie/2'])
        self.assertEqual(episodes[0], {'id': 'tt0133093', 'title': 'The Matrix', 'date': '', 'url': 'https://www.themoviedb.org/movie/603',
                                       'year': '1999', 'image': 'https://image.tmdb.org/t/p/w300/m.jpg', 'ref': 'trending-movie'})
        self.assertEqual((episodes[1]['year'], episodes[1]['image']), ('', None))  # nothing made up

    def test_a_series_is_named_and_dated_the_way_tmdb_does_it(self):
        net = self.net({'/trending/tv/week': TRENDING_TV, **IDS})
        title, episodes = tmdb_charts.list_episodes('trending-tv')
        self.assertEqual((title, episodes[0]['title'], episodes[0]['year'], episodes[0]['id']),
                         ('TMDb Trending TV Shows', 'Breaking Bad', '2008', 'tt0903747'))
        self.assertEqual(net.paths(), ['/trending/tv/week', '/tv/1396/external_ids'])

    def test_each_chart_reads_its_own_list(self):
        for name, path in (('trending-movie', '/trending/movie/week'), ('trending-tv', '/trending/tv/week'),
                           ('popular-movie', '/movie/popular'), ('popular-tv', '/tv/popular')):
            net = self.net({path: {'results': []}})
            self.assertEqual(tmdb_charts.list_episodes(name)[1], [])
            self.assertEqual(net.paths(), [path], name)

    def test_the_name_of_the_plugin_may_come_with_the_chart(self):
        self.net({'/movie/popular': {'results': []}})
        self.assertEqual(tmdb_charts.list_episodes('tmdb-charts:popular-movie')[0], 'TMDb Popular Movies')

    def test_matches_only_its_own_charts(self):
        self.assertTrue(tmdb_charts.matches('tmdb-charts:trending-movie'))
        self.assertFalse(tmdb_charts.matches('tmdb-charts:best-of'))
        self.assertFalse(tmdb_charts.matches('https://www.imdb.com/chart/moviemeter/'))
        self.assertFalse(tmdb_charts.matches('trending-movie'))


class TestAskingTMDb(PluginCase):
    def test_the_key_is_a_bearer_token_and_never_in_the_address(self):
        net = self.net({'/trending/movie/week': TRENDING_MOVIES, **IDS})
        tmdb_charts.list_episodes('trending-movie')
        self.assertTrue(net.requests)
        for request in net.requests:
            self.assertEqual(request.get_header('Authorization'), 'Bearer TOKEN')
            self.assertNotIn('TOKEN', request.full_url)

    def test_a_title_is_asked_about_once_while_the_app_runs(self):
        net = self.net({'/trending/movie/week': TRENDING_MOVIES, **IDS})
        tmdb_charts.list_episodes('trending-movie')
        tmdb_charts.list_episodes('trending-movie')
        self.assertEqual(net.paths().count('/movie/603/external_ids'), 1)
        self.assertEqual(net.paths().count('/trending/movie/week'), 2)  # the chart itself is read at every check

    def test_a_title_tmdb_does_not_know_has_no_imdb_id(self):
        self.net({'/trending/movie/week': {'results': [{'id': 9, 'title': 'Gone'}]}})  # no route: 404
        _title, episodes = tmdb_charts.list_episodes('trending-movie')
        self.assertEqual(episodes[0]['id'], 'https://www.themoviedb.org/movie/9')

    def test_a_chart_that_cannot_be_read_raises_and_says_why_without_the_key(self):
        for failure, said in ((urllib.error.HTTPError('https://x', 401, 'Unauthorized', {}, io.BytesIO(b'')), 'HTTP 401'),
                              (urllib.error.URLError('down'), 'down')):
            self.net({'/trending/movie/week': failure})
            with self.assertRaises(metadata.LookupFailed) as caught:
                tmdb_charts.list_episodes('trending-movie')
            self.assertIn(said, str(caught.exception))
            self.assertNotIn('TOKEN', str(caught.exception))

    def test_a_title_whose_imdb_id_could_not_be_asked_leaves_the_chart_unread(self):
        self.net({'/trending/movie/week': TRENDING_MOVIES, '/movie/603/external_ids': urllib.error.URLError('down')})
        with self.assertRaises(metadata.LookupFailed):
            tmdb_charts.list_episodes('trending-movie')
        self.assertEqual(tmdb_charts._imdb_ids, {})  # nothing was remembered from the failure

    def test_an_answer_that_is_not_a_list_is_an_error(self):
        self.net({'/trending/movie/week': {'status_message': 'Invalid API key'}})
        with self.assertRaises(metadata.LookupFailed):
            tmdb_charts.list_episodes('trending-movie')


class TestWhatItNeeds(PluginCase):
    def test_no_key_is_said_in_a_line_and_nothing_is_asked(self):
        net = self.net({})
        with mock.patch.object(tmdb_charts, 'tmdb_key', return_value=None):
            with self.assertRaises(ValueError) as caught:
                tmdb_charts.list_episodes('trending-movie')
        self.assertIn('tmdb_key', str(caught.exception))
        self.assertEqual(net.requests, [])

    def test_an_unknown_chart_names_the_ones_there_are(self):
        with self.assertRaises(ValueError) as caught:
            tmdb_charts.list_episodes('best-of')
        self.assertIn('trending-movie', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
