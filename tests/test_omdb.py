import time
import unittest
from unittest import mock

from facade import rt
from fakes_tmdb import FakeApi

KEY = 'omdb-key-1234'
OMDB_HIT = {'Response': 'True', 'imdbID': 'tt0133093', 'Title': 'The Matrix', 'Year': '1999', 'Type': 'movie',
            'Rated': 'R', 'imdbRating': '8.7', 'imdbVotes': '2,000,000', 'Metascore': '73', 'Director': 'The Wachowskis',
            'Writer': 'Lilly Wachowski, Lana Wachowski', 'Actors': 'Keanu Reeves', 'Awards': 'Won 4 Oscars',
            'Plot': 'A hacker.', 'Genre': 'Action', 'Poster': 'N/A', 'totalSeasons': 'N/A', 'BoxOffice': '$172,076,928',
            'DVD': 'N/A', 'Production': 'N/A', 'Website': 'N/A',
            'Ratings': [{'Source': 'Internet Movie Database', 'Value': '8.7/10'}, {'Source': 'Rotten Tomatoes', 'Value': '83%'}]}


def quota(limit=1000, case=None):
    db = rt.Db(':memory:')
    (case.addCleanup if case else lambda f: None)(db.close)
    return rt.OmdbQuota(db, lambda: limit)


def serving(route):
    api = FakeApi({'/': route})

    class Case:
        def __enter__(self):
            api.__enter__()
            self.patch = mock.patch.object(rt, 'OMDB_URL', api.base + '/')
            self.patch.start()
            return api

        def __exit__(self, *exc):
            self.patch.stop()
            return api.__exit__(*exc)

    return Case()


class TestTheRecord(unittest.TestCase):
    def test_what_omdb_adds_is_kept_and_not_available_is_left_out(self):
        record = rt.omdb_record(OMDB_HIT)
        self.assertEqual((record['imdb_rating'], record['imdb_votes'], record['metascore'], record['rated']),
                         (8.7, '2,000,000', 73, 'R'))
        self.assertEqual((record['awards'], record['box_office'], record['writer']),
                         ('Won 4 Oscars', '$172,076,928', 'Lilly Wachowski, Lana Wachowski'))
        self.assertEqual(record['ratings'][1], {'Source': 'Rotten Tomatoes', 'Value': '83%'})
        for left_out in ('dvd_released', 'production', 'website'):
            self.assertNotIn(left_out, record)

    def test_a_rating_that_is_not_a_number_is_not_kept(self):
        record = rt.omdb_record({'imdbRating': 'N/A', 'Metascore': 'abc', 'Ratings': ['junk', {'Source': 'x'}]})
        self.assertEqual(record, {})


class TestTheDailyLimit(unittest.TestCase):
    def test_a_request_is_counted_until_the_limit_and_then_refused(self):
        counted = quota(2, self)
        self.assertEqual(counted.left(), 2)
        self.assertTrue(counted.spend())
        self.assertTrue(counted.spend())
        self.assertFalse(counted.spend())
        self.assertEqual(counted.left(), 0)

    def test_the_count_is_in_the_db_so_a_restart_does_not_forget_it(self):
        db = rt.Db(':memory:')
        self.addCleanup(db.close)
        rt.OmdbQuota(db, lambda: 5).spend()
        self.assertEqual(rt.OmdbQuota(db, lambda: 5).left(), 4)

    def test_a_new_day_starts_at_nothing(self):
        db = rt.Db(':memory:')
        self.addCleanup(db.close)
        db.put('omdb_quota', {'day': '2001-01-01', 'used': 999})
        self.assertEqual(rt.OmdbQuota(db, lambda: 1000).left(), 1000)

    def test_the_limit_in_the_config_now_is_the_one_that_counts(self):
        limit = [10]
        db = rt.Db(':memory:')
        self.addCleanup(db.close)
        counted = rt.OmdbQuota(db, lambda: limit[0])
        counted.spend()
        limit[0] = 1
        self.assertFalse(counted.spend())

    def test_omdb_saying_the_limit_is_reached_ends_the_day(self):
        counted = quota(1000, self)
        counted.spend()
        counted.used_up()
        self.assertEqual(counted.left(), 0)
        self.assertEqual(rt.Db.get(counted.db, 'omdb_quota')['day'], time.strftime('%Y-%m-%d', time.gmtime()))


class TestAskingOmdb(unittest.TestCase):
    def test_a_title_is_asked_by_its_imdb_id_and_the_request_is_counted(self):
        counted = quota(case=self)
        with serving(lambda q, h: (200, OMDB_HIT, {})) as api:
            record = rt.read_omdb(KEY, 'tt0133093', counted)
        self.assertEqual(record['imdb_rating'], 8.7)
        (query, _), = api.asked('/')
        self.assertEqual(query, {'apikey': KEY, 'i': 'tt0133093'})
        self.assertEqual(counted.left(), 999)

    def test_a_title_omdb_does_not_have_is_an_answer_to_keep(self):
        with serving(lambda q, h: (200, {'Response': 'False', 'Error': 'Incorrect IMDb ID.'}, {})):
            self.assertEqual(rt.read_omdb(KEY, 'tt1', quota()), {})
        with serving(lambda q, h: (200, {'Response': 'False', 'Error': 'Movie not found!'}, {})):
            self.assertEqual(rt.read_omdb(KEY, 'tt1', quota()), {})

    def test_a_title_it_cannot_get_is_an_error_of_that_title_and_not_of_omdb(self):
        counted = quota(case=self)
        with serving(lambda q, h: (200, {'Response': 'False', 'Error': 'Error getting data.'}, {})):
            with self.assertRaises(rt.OmdbTitleError) as caught:
                rt.read_omdb(KEY, 'tt39379537', counted)
        self.assertEqual(str(caught.exception), 'OMDb: Error getting data.')
        self.assertIsInstance(caught.exception, rt.OmdbError)  # it is still no verdict on the title
        self.assertEqual(counted.left(), 999)  # the request was counted, and the day goes on
        with serving(lambda q, h: (200, {'Response': 'False', 'Error': 'Invalid API key!'}, {})):
            with self.assertRaises(rt.OmdbError) as other:
                rt.read_omdb(KEY, 'tt1', quota())
        self.assertNotIsInstance(other.exception, rt.OmdbTitleError)  # a key it refuses is OMDb's, not the title's

    def test_a_key_it_refuses_is_an_error_and_does_not_end_the_day(self):
        counted = quota(case=self)
        with serving(lambda q, h: (200, {'Response': 'False', 'Error': 'Invalid API key!'}, {})):
            with self.assertRaises(rt.OmdbError) as caught:
                rt.read_omdb(KEY, 'tt1', counted)
        self.assertNotIn(KEY, str(caught.exception))
        self.assertGreater(counted.left(), 0)

    def test_the_limit_reached_is_an_error_and_ends_the_day(self):
        counted = quota(case=self)
        with serving(lambda q, h: (200, {'Response': 'False', 'Error': 'Request limit reached!'}, {})):
            with self.assertRaises(rt.OmdbError):
                rt.read_omdb(KEY, 'tt1', counted)
        self.assertEqual(counted.left(), 0)

    def test_with_the_limit_used_up_nothing_is_asked(self):
        with serving(lambda q, h: (200, OMDB_HIT, {})) as api:
            with self.assertRaises(rt.OmdbError):
                rt.read_omdb(KEY, 'tt1', quota(0))
        self.assertEqual(api.requests, [])

    def test_a_failure_is_an_error_that_does_not_say_where_it_asked(self):
        for route in (lambda q, h: (500, {}, {}), lambda q, h: (200, b'<html>', {}), lambda q, h: (200, [1], {})):
            with serving(route):
                with self.assertRaises(rt.OmdbError) as caught:
                    rt.read_omdb(KEY, 'tt1', quota())
            self.assertNotIn(KEY, str(caught.exception))
            self.assertNotIn('127.0.0.1', str(caught.exception))

    def test_a_reply_that_is_too_large_is_an_error(self):
        with serving(lambda q, h: (200, b'{"x": "' + b'a' * 100 + b'"}', {})):
            with mock.patch.object(rt, 'MAX_OMDB_REPLY', 50):
                with self.assertRaises(rt.OmdbError):
                    rt.read_omdb(KEY, 'tt1', quota())


if __name__ == '__main__':
    unittest.main()
