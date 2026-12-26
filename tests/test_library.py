import json
import os
import sqlite3
import tempfile
import unittest

from facade import rt
from fakes_tmdb import load_samples, result

SAMPLES = load_samples()


def make_title(kind, ident, name, **kw):
    """A title as tmdb.parse_result gives it."""
    return rt.parse_result(result(kind, ident, name, **kw))


def new_store(case):
    db = rt.Db(':memory:', rt.MIGRATIONS + rt.LIBRARY_MIGRATIONS)
    case.addCleanup(db.close)
    return rt.LibraryStore(db)


def keys(rows):
    return [row['key'] for row in rows]


class TestTheCommentOfAnItem(unittest.TestCase):
    def test_no_word_is_track(self):
        for comment in (None, '', 'a great show', 123):
            self.assertEqual(rt.parse_comment(comment), {'state': 'track', 'start': None})

    def test_the_words_in_any_case(self):
        self.assertEqual(rt.parse_comment('Track')['state'], 'track')
        self.assertEqual(rt.parse_comment('SEEN')['state'], 'seen')
        self.assertEqual(rt.parse_comment('seen it twice')['state'], 'seen')

    def test_seen_beats_track_when_both_are_there(self):
        self.assertEqual(rt.parse_comment('track seen')['state'], 'seen')
        self.assertEqual(rt.parse_comment('seen, track')['state'], 'seen')

    def test_a_word_inside_another_is_not_the_word(self):
        self.assertEqual(rt.parse_comment('unseen')['state'], 'track')
        self.assertEqual(rt.parse_comment('foreseen')['state'], 'track')

    def test_from_says_where_a_show_is_started(self):
        self.assertEqual(rt.parse_comment('from S02E05')['start'], (2, 5))
        self.assertEqual(rt.parse_comment('track, From s2e5')['start'], (2, 5))
        self.assertEqual(rt.parse_comment('from S01 E10')['start'], (1, 10))
        self.assertIsNone(rt.parse_comment('S02E05')['start'])  # without `from` it is just text
        self.assertIsNone(rt.parse_comment('from the start')['start'])

    def test_the_snapshot_of_a_list_is_each_titles_words(self):
        titles = [make_title('movie', 1, 'A'), make_title('tv', 2, 'B'), make_title('tv', 3, 'C')]
        snapshot = rt.queue_snapshot(titles, {'movie:1': None, 'tv:2': 'seen', 'tv:3': 'from S02E01'})
        self.assertEqual(snapshot, {'movie:1': {'state': 'track', 'start': None}, 'tv:2': {'state': 'seen', 'start': None},
                                    'tv:3': {'state': 'track', 'start': (2, 1)}})


class TestWhatChangedOnTheQueueList(unittest.TestCase):
    track = {'state': 'track', 'start': None}
    seen = {'state': 'seen', 'start': None}

    def test_a_list_read_for_the_first_time_is_all_new(self):
        events = rt.queue_events({}, {'movie:1': self.track, 'movie:2': self.seen})
        self.assertEqual(events, [('movie:1', 'track', None), ('movie:2', 'seen', None)])

    def test_a_list_that_did_not_change_has_no_events(self):
        same = {'movie:1': self.track, 'tv:2': {'state': 'track', 'start': (1, 2)}}
        self.assertEqual(rt.queue_events(same, dict(same)), [])

    def test_a_word_that_changed_a_from_that_changed_and_a_title_that_went(self):
        before = {'movie:1': self.track, 'tv:2': {'state': 'track', 'start': (1, 2)}, 'tv:3': self.track}
        after = {'movie:1': self.seen, 'tv:2': {'state': 'track', 'start': (2, 1)}, 'tv:4': self.track}
        self.assertEqual(rt.queue_events(before, after),
                         [('movie:1', 'seen', None), ('tv:2', 'start', (2, 1)), ('tv:4', 'track', None), ('tv:3', 'stop', None)])

    def test_seen_changed_back_to_track_is_a_track_event(self):
        self.assertEqual(rt.queue_events({'movie:1': self.seen}, {'movie:1': self.track}), [('movie:1', 'track', None)])


class TestHowFarATitleMoved(unittest.TestCase):
    def test_up_is_positive_down_is_negative(self):
        self.assertEqual(rt.moved_places(5, 2, 0), 3)
        self.assertEqual(rt.moved_places(2, 5, 0), -3)

    def test_a_title_that_stayed_keeps_how_it_last_moved(self):
        self.assertEqual(rt.moved_places(4, 4, 3), 3)
        self.assertEqual(rt.moved_places(4, 4, -2), -2)

    def test_a_title_that_was_not_there_has_not_moved(self):
        self.assertEqual(rt.moved_places(None, 0, 0), 0)


class TestTheTimes(unittest.TestCase):
    def test_a_catalog_is_due_after_six_hours_or_never_read_or_when_the_clock_went_back(self):
        self.assertTrue(rt.catalog_due(None, 100000))
        self.assertFalse(rt.catalog_due(100000 - 5 * 3600, 100000))
        self.assertTrue(rt.catalog_due(100000 - 6 * 3600, 100000))
        self.assertTrue(rt.catalog_due(100001, 100000))

    def test_details_are_due_after_a_week(self):
        self.assertTrue(rt.details_due(None, 1e9))
        self.assertFalse(rt.details_due(1e9 - 6 * 86400, 1e9))
        self.assertTrue(rt.details_due(1e9 - 7 * 86400, 1e9))


class TestTheCatalogs(unittest.TestCase):
    def setUp(self):
        self.store = new_store(self)

    def read(self, catalog, names, when=1000.0, trend=True):
        titles = [make_title('movie', ident, name) for ident, name in names]
        self.store.replace_catalog(catalog, catalog, titles, when, trend=trend)

    def test_a_catalog_is_listed_in_its_own_order(self):
        self.read('trending', [(3, 'C'), (1, 'A'), (2, 'B')])
        self.assertEqual(keys(self.store.discover(['trending'])), ['movie:3', 'movie:1', 'movie:2'])
        self.assertEqual(self.store.catalog_read('trending'), 1000.0)
        self.assertEqual(self.store.discover_count(['trending']), 3)

    def test_a_title_that_went_up_shows_how_far_and_keeps_it_until_it_moves_again(self):
        self.read('trending', [(1, 'A'), (2, 'B'), (3, 'C')])
        self.read('trending', [(3, 'C'), (1, 'A'), (2, 'B')], 2000.0)
        moved = {r['key']: r['moved'] for r in self.store.discover(['trending'])}
        self.assertEqual(moved, {'movie:3': 2, 'movie:1': -1, 'movie:2': -1})  # B went down too: C went in front of it
        self.read('trending', [(3, 'C'), (2, 'B'), (1, 'A')], 3000.0)  # C stayed, B went up, A went down
        moved = {r['key']: r['moved'] for r in self.store.discover(['trending'])}
        self.assertEqual(moved, {'movie:3': 2, 'movie:2': 1, 'movie:1': -1})

    def test_a_title_new_to_the_catalog_has_not_moved(self):
        self.read('trending', [(1, 'A')])
        self.read('trending', [(2, 'B'), (1, 'A')], 2000.0)
        self.assertEqual({r['key']: r['moved'] for r in self.store.discover(['trending'])}, {'movie:2': 0, 'movie:1': -1})

    def test_a_title_that_left_the_catalog_and_came_back_has_not_moved(self):
        self.read('trending', [(1, 'A'), (2, 'B')])
        self.read('trending', [(2, 'B')], 2000.0)
        self.read('trending', [(1, 'A'), (2, 'B')], 3000.0)
        self.assertEqual({r['key']: r['moved'] for r in self.store.discover(['trending'])}, {'movie:1': 0, 'movie:2': -1})

    def test_a_list_does_not_move(self):
        self.read('list:5', [(1, 'A'), (2, 'B')], trend=False)
        self.read('list:5', [(2, 'B'), (1, 'A')], 2000.0, trend=False)
        self.assertEqual([r['moved'] for r in self.store.discover(['list:5'])], [0, 0])

    def test_a_catalog_read_again_replaces_what_was_kept_of_it(self):
        self.read('trending', [(1, 'A'), (2, 'B')])
        self.read('trending', [(2, 'B'), (3, 'C')], 2000.0)
        self.assertEqual(keys(self.store.discover(['trending'])), ['movie:2', 'movie:3'])

    def test_the_catalogs_come_in_the_order_given_and_a_title_in_two_is_listed_once(self):
        self.read('trending', [(1, 'A'), (2, 'B')])
        self.read('list:5', [(3, 'C'), (2, 'B')], trend=False)
        self.assertEqual(keys(self.store.discover(['list:5', 'trending'])), ['movie:3', 'movie:2', 'movie:1'])
        self.assertEqual(self.store.discover_count(['list:5', 'trending']), 3)
        self.assertEqual(self.store.discover_count([]), 0)

    def test_a_title_the_owner_marked_is_not_in_discover_but_stays_in_the_catalog(self):
        self.read('trending', [(1, 'A'), (2, 'B')])
        self.assertTrue(self.store.mark('movie:1', 'seen', 1.0))
        self.assertEqual(keys(self.store.discover(['trending'])), ['movie:2'])
        self.assertEqual(self.store.discover_count(['trending']), 1)
        self.read('trending', [(1, 'A'), (2, 'B')], 2000.0)
        self.assertEqual(keys(self.store.discover(['trending'])), ['movie:2'])

    def test_a_catalog_that_is_not_in_the_config_any_more_is_forgotten_with_its_places(self):
        self.read('trending', [(1, 'A')])
        self.read('list:5', [(2, 'B')], trend=False)
        self.store.keep_catalogs(['trending'])
        self.assertIsNone(self.store.catalog_read('list:5'))
        self.assertEqual(self.store.discover(['list:5']), [])
        self.assertEqual(keys(self.store.discover(['trending'])), ['movie:1'])
        self.assertIsNotNone(self.store.title('movie:2'))  # the title may be marked: it stays

    def test_a_title_read_again_has_its_new_rating_votes_and_date(self):
        self.store.replace_catalog('trending', 'T', [make_title('movie', 1, 'A', vote=5.0, votes=10, date='2030-01-01')], 1.0)
        self.store.replace_catalog('trending', 'T', [make_title('movie', 1, 'A', vote=7.5, votes=900, date='2024-01-01')], 2.0)
        row, = self.store.discover(['trending'])
        self.assertEqual((row['vote'], row['votes'], row['date']), (7.5, 900, '2024-01-01'))

    def test_details_that_have_no_imdb_id_do_not_forget_the_one_that_is_known(self):
        self.store.upsert_titles([make_title('movie', 1, 'A')], 1.0)
        self.store.set_details('movie:1', {'imdb_id': 'tt1'}, 2.0)
        self.store.set_details('movie:1', {'imdb_id': None, 'genres': ['Drama']}, 3.0)
        self.assertEqual(self.store.title('movie:1')['imdb_id'], 'tt1')
        self.store.set_details('movie:1', {'imdb_id': 'tt2'}, 4.0)  # a new one replaces it
        self.assertEqual(self.store.title('movie:1')['imdb_id'], 'tt2')

    def test_what_is_kept_of_a_title_survives_the_catalog_being_read_again(self):
        self.read('trending', [(1, 'A')])
        self.store.set_details('movie:1', {'imdb_id': 'tt1', 'genres': ['Drama']}, 5.0)
        self.store.set_omdb('movie:1', {'imdb_rating': 7.0}, 6.0)
        self.read('trending', [(1, 'A, renamed')], 2000.0)
        row = self.store.title('movie:1')
        self.assertEqual((row['title'], row['imdb_id'], row['details_at'], row['omdb_at']), ('A, renamed', 'tt1', 5.0, 6.0))
        self.assertEqual(json.loads(row['omdb']), {'imdb_rating': 7.0})

    def test_the_owners_trending_sample_fills_a_catalog(self):
        titles = rt.parse_results(SAMPLES['/3/trending/all/day']['results'])
        self.store.replace_catalog('trending', 'Trending', titles, 1.0)
        self.assertEqual(keys(self.store.discover(['trending'])), ['movie:1255833', 'movie:1003596'])


def rated(rating, votes):
    """What omdb.omdb_record keeps of the IMDb rating and votes of a title."""
    return {'imdb_rating': rating, 'imdb_votes': votes}


class TestWhatDiscoverHides(unittest.TestCase):
    """A title of trending that is in neither Romanian nor English is listed only once IMDb says 8.0 from 10,000 votes (until
    OMDb has said, it is not listed)."""

    def setUp(self):
        self.store = new_store(self)

    def trending(self, *specs):
        """specs: (id, original language or None, OMDb record or None for never asked)."""
        self.store.replace_catalog('trending', 'T', [make_title('movie', i, f'T{i}', language=lang) for i, lang, _ in specs], 1000.0)
        for ident, _, record in specs:
            if record is not None:
                self.store.set_omdb(f'movie:{ident}', record, 2.0)

    def listed(self, catalogs=('trending',)):
        found = keys(self.store.discover(list(catalogs)))
        self.assertEqual(self.store.discover_count(list(catalogs)), len(found))  # the count of the tab says what the list does
        return found

    def test_a_foreign_title_needs_8_stars_and_10_thousand_votes(self):
        self.trending((1, 'ko', rated(8.0, '10,000')), (2, 'ko', rated(7.9, '50,000')), (3, 'ko', rated(8.4, '9,999')),
                      (4, 'ja', rated(9.1, '2,500,000')))
        self.assertEqual(self.listed(), ['movie:1', 'movie:4'])

    def test_a_title_in_romanian_or_english_is_listed_whatever_imdb_says(self):
        self.trending((1, 'en', rated(3.0, '5')), (2, 'ro', rated(2.0, '1,000')), (3, 'en', {}))
        self.assertEqual(self.listed(), ['movie:1', 'movie:2', 'movie:3'])

    def test_a_foreign_title_that_is_not_rated_yet_is_not_listed_and_one_with_no_language_is(self):
        self.trending((1, 'ko', None), (2, None, rated(3.0, '5')), (3, 'ko', rated(9.0, '99,999')), (4, 'fr', None), (5, None, None))
        self.assertEqual(self.listed(), ['movie:2', 'movie:3', 'movie:5'])  # 1 and 4 wait for OMDb; 2 and 5 are not known to be foreign

    def test_once_omdb_has_answered_a_foreign_title_with_no_rating_or_no_votes_is_not_listed(self):
        self.trending((1, 'ko', {}), (2, 'ko', {'imdb_rating': 8.5}), (3, 'ko', {'imdb_votes': '50,000'}),
                      (4, 'ko', {'imdb_rating': 8.5, 'imdb_votes': 'many'}))
        self.assertEqual(self.listed(), [])

    def test_a_list_is_not_judged_and_a_hidden_title_of_trending_that_a_list_has_is_listed_there(self):
        self.trending((1, 'ko', rated(5.0, '100')), (2, 'en', None))
        self.store.replace_catalog('list:5', 'Mine', [make_title('movie', 1, 'T1', language='ko'), make_title('movie', 3, 'T3', language='ja')],
                                   1000.0, trend=False)
        self.store.set_omdb('movie:3', rated(4.0, '10'), 2.0)
        self.assertEqual(self.listed(['trending']), ['movie:2'])
        self.assertEqual(self.listed(['list:5']), ['movie:1', 'movie:3'])
        self.assertEqual(self.listed(['trending', 'list:5']), ['movie:2', 'movie:1', 'movie:3'])
        self.assertEqual(self.listed(['list:5', 'trending']), ['movie:1', 'movie:3', 'movie:2'])

    def test_a_title_in_trending_and_in_a_list_is_counted_once(self):
        self.trending((1, 'en', None), (2, 'en', None))
        self.store.replace_catalog('list:5', 'Mine', [make_title('movie', 2, 'T2'), make_title('movie', 3, 'T3')], 1000.0, trend=False)
        self.assertEqual(self.listed(['list:5', 'trending']), ['movie:2', 'movie:3', 'movie:1'])

    def test_a_title_the_owner_marked_is_not_listed_or_counted(self):
        self.trending((1, 'ko', rated(9.0, '99,999')), (2, 'ko', rated(8.0, '10,000')))
        self.store.mark('movie:1', 'seen', 3.0)
        self.assertEqual(self.listed(), ['movie:2'])

    def test_the_rating_that_comes_brings_the_title_in_and_a_lower_one_later_takes_it_out(self):
        self.trending((1, 'ko', None))
        self.assertEqual(self.listed(), [])
        self.store.set_omdb('movie:1', rated(7.5, '30,000'), 5.0)
        self.assertEqual(self.listed(), [])
        self.store.set_omdb('movie:1', rated(8.1, '31,000'), 6.0)
        self.assertEqual(self.listed(), ['movie:1'])
        self.store.set_omdb('movie:1', rated(7.9, '32,000'), 7.0)
        self.assertEqual(self.listed(), [])

    def test_the_rule_in_words(self):
        for language, record, hidden in (('ko', rated(8.0, '10,000'), False), ('ko', rated(7.9, '10,000'), True),
                                         ('ko', rated(8.0, '9,999'), True), ('KO', rated(8.0, '9,999'), True), ('ro', rated(1.0, '1'), False),
                                         ('en', rated(1.0, '1'), False), ('ko', None, True), (None, rated(1.0, '1'), False),
                                         ('', rated(1.0, '1'), False), ('fr', rated(8.5, 12000), False)):
            row = {'lang': language, 'omdb': None if record is None else json.dumps(record)}
            self.assertEqual(rt.hidden_in_discover(row), hidden, (language, record))

    def test_the_votes_are_the_number_omdb_writes_with_commas(self):
        self.assertEqual([rt.parse_votes(v) for v in ('2,500,000', '12', 7, None, 'N/A', '', True)], [2500000, 12, 7, None, None, None, None])

    def test_the_language_is_kept_when_a_later_reading_has_none(self):
        self.trending((1, 'ko', None))
        self.store.replace_catalog('trending', 'T', [make_title('movie', 1, 'T1')], 2000.0)
        self.assertEqual(self.store.title('movie:1')['lang'], 'ko')
        self.store.replace_catalog('trending', 'T', [make_title('movie', 1, 'T1', language='ja')], 3000.0)
        self.assertEqual(self.store.title('movie:1')['lang'], 'ja')

    def test_the_titles_of_every_catalog_without_an_answer_or_with_a_day_old_one_are_to_be_rated(self):
        now = 1e9
        self.trending((1, 'ko', None), (2, 'en', None), (3, 'ja', rated(8.5, '20,000')), (4, 'fr', rated(7.0, '1,000')),
                      (5, None, None), (6, 'de', None))
        self.store.replace_catalog('list:5', 'Mine', [make_title('movie', 7, 'T7', language='ko')], 1000.0, trend=False)
        self.store.mark('movie:6', 'seen', 3.0)
        self.store.db.run("UPDATE lib_titles SET imdb_id = 'tt' || tmdb_id WHERE omdb IS NOT NULL")  # an answered title has its id
        self.store.set_omdb('movie:3', rated(8.5, '20,000'), now - 20 * 3600)  # a recent answer stays
        self.store.set_omdb('movie:4', rated(7.0, '1,000'), now - 30 * 3600)  # one a day old is asked again
        self.assertEqual(keys(self.store.to_rate(now)), ['movie:1', 'movie:7', 'movie:2', 'movie:5', 'movie:4'])
        self.assertEqual(set(self.store.to_rate(now)[0]), {'key', 'type', 'tmdb_id', 'imdb_id', 'title', 'lang', 'omdb_at'})

    def test_the_foreign_titles_of_trending_that_are_hidden_until_rated_come_first(self):
        self.trending((1, 'en', None), (2, None, None), (3, 'ko', None), (4, 'fr', None))
        self.assertEqual(keys(self.store.to_rate(1e9)), ['movie:3', 'movie:4', 'movie:1', 'movie:2'])  # not in the chart's order

    def test_the_oldest_answer_is_asked_first(self):
        now = 1e9
        self.trending((1, 'en', rated(7.0, '1')), (2, 'en', rated(7.0, '1')), (3, 'en', rated(7.0, '1')))
        self.store.db.run("UPDATE lib_titles SET imdb_id = 'tt' || tmdb_id")
        for ident, days in ((1, 3), (2, 5), (3, 2)):
            self.store.set_omdb(f'movie:{ident}', rated(7.0, '1'), now - days * 86400)
        self.assertEqual(keys(self.store.to_rate(now)), ['movie:2', 'movie:1', 'movie:3'])

    def test_a_title_answered_with_nothing_because_it_has_no_imdb_id_is_asked_again_in_a_week_not_a_day(self):
        now = 1e9
        self.trending((1, 'en', {}))  # TMDb had no IMDb id for it: an answer of nothing
        self.store.set_omdb('movie:1', {}, now - 2 * 86400)
        self.assertEqual(self.store.to_rate(now), [])
        self.store.set_omdb('movie:1', {}, now - 8 * 86400)
        self.assertEqual(keys(self.store.to_rate(now)), ['movie:1'])

    def test_a_title_in_two_catalogs_is_to_be_rated_once(self):
        self.trending((1, 'en', None), (2, 'en', None))
        self.store.replace_catalog('list:5', 'Mine', [make_title('movie', 2, 'T2'), make_title('movie', 3, 'T3')], 1000.0, trend=False)
        self.assertEqual(sorted(keys(self.store.to_rate(1e9))), ['movie:1', 'movie:2', 'movie:3'])

    def test_a_library_made_before_the_language_column_gets_it_and_keeps_what_it_had(self):
        migrations = rt.MIGRATIONS + rt.LIBRARY_MIGRATIONS
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'media.db')
            old = rt.Db(path, migrations[:-2])  # (the language column is the library's third migration, the favourites' table the fourth)
            old.run("INSERT INTO lib_titles (key, type, tmdb_id, title, first_seen) VALUES ('movie:1', 'movie', 1, 'Old', 1.0)")
            old.close()
            db = rt.Db(path, migrations)
            self.addCleanup(db.close)
            row = rt.LibraryStore(db).title('movie:1')
            self.assertEqual((row['title'], row['lang']), ('Old', None))
            self.assertEqual(db.value('PRAGMA user_version'), len(migrations))


class TestFavouriteFilms(unittest.TestCase):
    """docs/FAVOURITES-PLAN.md, F1: the heart is a flag on a film (`lib_favourites`), whichever place it sits in."""

    def setUp(self):
        self.store = new_store(self)
        self.store.upsert_titles([make_title('movie', 1, 'Zorro'), make_title('movie', 2, 'Émile'), make_title('movie', 3, 'Alpha'),
                                  make_title('tv', 4, 'Dark')], 1.0)
        for key in ('movie:1', 'movie:2', 'movie:3', 'tv:4'):
            self.store.mark(key, 'seen', 2.0)

    def test_a_film_is_a_favourite_once_it_is_made_one_and_not_after_the_heart_is_taken_off(self):
        self.assertFalse(self.store.is_favourite('movie:1'))
        self.assertTrue(self.store.set_favourite('movie:1', 10.0))
        self.assertTrue(self.store.is_favourite('movie:1'))
        self.assertEqual(self.store.favourite_keys(), {'movie:1'})
        self.assertTrue(self.store.clear_favourite('movie:1'))
        self.assertFalse(self.store.is_favourite('movie:1'))
        self.assertFalse(self.store.clear_favourite('movie:1'))  # (it was not one any more)

    def test_a_show_can_be_one_but_is_not_in_the_list_of_films(self):
        self.assertTrue(self.store.set_favourite('tv:4', 10.0))
        self.assertEqual(self.store.favourite_keys(), {'tv:4'})
        self.assertEqual((self.store.favourites(), self.store.favourites('seen')), ([], []))

    def test_the_favourite_shows_that_are_not_tracked_are_told(self):
        for key in ('movie:1', 'tv:4'):
            self.store.set_favourite(key, 10.0)
        self.assertEqual(self.store.untracked_show_favourites(), ['tv:4'])  # (a film keeps its heart in Seen)
        self.store.mark('tv:4', 'track', 11.0)
        self.assertEqual(self.store.untracked_show_favourites(), [])

    def test_a_title_that_is_not_here_cannot_have_a_heart(self):
        self.assertFalse(self.store.set_favourite('movie:99', 10.0))
        self.assertEqual((self.store.favourite_keys(), self.store.favourites()), (set(), []))

    def test_a_film_made_a_favourite_again_keeps_its_day_and_its_plays(self):
        self.store.set_favourite('movie:1', 10.0)
        self.store.note_play('movie:1', 50.0)
        self.assertTrue(self.store.set_favourite('movie:1', 99.0))
        row, = self.store.favourites()
        self.assertEqual((row['added'], row['last_played'], row['plays']), (10.0, 50.0, 1))

    def test_the_film_replayed_least_recently_comes_first_and_one_never_replayed_counts_from_the_day_it_was_favourited(self):
        for key, day in (('movie:1', 30.0), ('movie:2', 10.0), ('movie:3', 20.0)):
            self.store.set_favourite(key, day)
        self.store.note_play('movie:2', 40.0)  # favourited first, but replayed last
        self.assertEqual(keys(self.store.favourites()), ['movie:3', 'movie:1', 'movie:2'])
        self.store.note_play('movie:3', 35.0)
        self.assertEqual(keys(self.store.favourites()), ['movie:1', 'movie:3', 'movie:2'])

    def test_films_that_tie_are_in_alphabetical_order(self):
        for key in ('movie:1', 'movie:2', 'movie:3'):
            self.store.set_favourite(key, 10.0)
        self.assertEqual([r['title'] for r in self.store.favourites()], ['Alpha', 'Émile', 'Zorro'])

    def test_a_play_is_counted_and_dated_and_only_a_favourite_has_them(self):
        self.store.set_favourite('movie:1', 10.0)
        self.assertEqual(self.store.favourites()[0]['plays'], 0)
        self.assertIsNone(self.store.favourites()[0]['last_played'])
        self.assertTrue(self.store.note_play('movie:1', 20.0))
        self.assertTrue(self.store.note_play('movie:1', 30.0))
        row, = self.store.favourites()
        self.assertEqual((row['plays'], row['last_played']), (2, 30.0))
        self.assertFalse(self.store.note_play('movie:2', 30.0))

    def test_the_list_can_be_asked_for_by_what_the_films_are_marked(self):
        self.store.set_favourite('movie:1', 10.0)
        self.store.set_favourite('movie:2', 10.0)
        self.store.mark('movie:2', 'track', 3.0)
        self.assertEqual(keys(self.store.favourites('seen')), ['movie:1'])
        self.assertEqual(keys(self.store.favourites('track')), ['movie:2'])
        self.assertEqual(sorted(keys(self.store.favourites())), ['movie:1', 'movie:2'])

    def test_taking_the_heart_off_touches_nothing_else_of_the_film(self):
        self.store.set_favourite('movie:1', 10.0)
        self.store.set_page('movie:1', 'one', 'https://site.example/film/zorro/', 'Zorro', 3.0)
        self.store.merge_episodes('movie:1', rt.episode_rows([{'id': 'e1', 'title': 'Zorro', 'date': '', 'ref': 'e1', 'driver': 'one',
                                                               'subs': []}]))
        self.store.clear_favourite('movie:1')
        self.assertEqual(self.store.mark_of('movie:1')['state'], 'seen')
        self.assertEqual(self.store.counts('movie:1')[2], 1)
        self.assertEqual(self.store.page_title('movie:1'), 'Zorro')

    def test_forgetting_what_is_kept_of_following_a_film_leaves_its_heart(self):
        self.store.set_favourite('movie:1', 10.0)
        self.store.set_page('movie:1', 'one', 'https://site.example/film/zorro/', 'Zorro', 3.0)
        self.store.forget('movie:1')
        self.assertTrue(self.store.is_favourite('movie:1'))
        self.assertEqual(self.store.page_title('movie:1'), '')

    def test_a_favourite_goes_with_its_title(self):
        self.store.set_favourite('movie:1', 10.0)
        self.store.db.run("DELETE FROM lib_titles WHERE key = 'movie:1'")
        self.assertFalse(self.store.is_favourite('movie:1'))

    def test_a_film_that_was_waiting_to_be_removed_goes_to_seen_when_the_grace_goes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'media.db')
            old = rt.Db(path, rt.MIGRATIONS + rt.LIBRARY_MIGRATIONS[:4])
            for n, remove_at in ((1, 500.0), (2, 500.0), (3, None)):  # 1 waits, 2 waits and is a favourite, 3 does not wait
                key = f'movie:{n}'
                old.run("INSERT INTO lib_titles (key, type, tmdb_id, title, first_seen) VALUES (?, 'movie', ?, 'F', 1.0)", (key, n))
                old.run("INSERT INTO lib_marks (key, state, changed) VALUES (?, 'track', 2.0)", (key,))
                old.run("INSERT INTO lib_follow (key, page, remove_at) VALUES (?, 'https://site.example/f', ?)", (key, remove_at))
                old.run("INSERT INTO lib_episodes (title, id, pos, data, played, video) VALUES (?, 'e', 0, '{}', 3.0, '/f.mp4')", (key,))
            old.run("INSERT INTO lib_favourites (key, added) VALUES ('movie:2', 4.0)")
            old.close()
            db = rt.Db(path, rt.MIGRATIONS + rt.LIBRARY_MIGRATIONS)
            self.addCleanup(db.close)
            store = rt.LibraryStore(db)
            self.assertEqual([store.mark_of(f'movie:{n}')['state'] for n in (1, 2, 3)], ['seen', 'seen', 'track'])
            self.assertEqual([len(store.episodes(f'movie:{n}')) for n in (1, 2, 3)], [0, 1, 1])
            self.assertEqual(store.files_of('movie:2')[0][1]['video'], '/f.mp4')

    def test_a_library_made_before_the_watched_time_takes_it_from_the_episodes_of_what_is_tracked(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'media.db')
            old = rt.Db(path, rt.MIGRATIONS + rt.LIBRARY_MIGRATIONS[:5])
            for n, state in ((1, 'track'), (2, 'seen'), (3, 'track')):
                key = f'tv:{n}'
                old.run("INSERT INTO lib_titles (key, type, tmdb_id, title, first_seen) VALUES (?, 'tv', ?, 'S', 1.0)", (key, n))
                old.run('INSERT INTO lib_marks (key, state, changed) VALUES (?, ?, 2.0)', (key, state))
                for ident, played in (('a', 7.0), ('b', 9.0)):
                    old.run("INSERT INTO lib_episodes (title, id, pos, data, played) VALUES (?, ?, 0, '{}', ?)",
                            (key, ident, played if n != 3 else None))
            old.close()
            db = rt.Db(path, rt.MIGRATIONS + rt.LIBRARY_MIGRATIONS)
            self.addCleanup(db.close)
            self.assertEqual([tuple(r) for r in db.all('SELECT key, watched FROM lib_marks ORDER BY key')],
                             [('tv:1', 9.0), ('tv:2', None), ('tv:3', None)])

    def test_a_library_made_before_the_favourites_gets_the_table_and_keeps_what_it_had(self):
        migrations = rt.MIGRATIONS + rt.LIBRARY_MIGRATIONS
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'media.db')
            old = rt.Db(path, rt.MIGRATIONS + rt.LIBRARY_MIGRATIONS[:3])
            old.run("INSERT INTO lib_titles (key, type, tmdb_id, title, first_seen) VALUES ('movie:1', 'movie', 1, 'Old', 1.0)")
            old.run("INSERT INTO lib_marks (key, state, changed) VALUES ('movie:1', 'seen', 2.0)")
            self.assertIsNone(old.one("SELECT name FROM sqlite_master WHERE name = 'lib_favourites'"))
            old.close()
            db = rt.Db(path, migrations)
            self.addCleanup(db.close)
            store = rt.LibraryStore(db)
            self.assertEqual((store.title('movie:1')['title'], store.mark_of('movie:1')['state']), ('Old', 'seen'))
            self.assertEqual(store.favourites(), [])
            self.assertTrue(store.set_favourite('movie:1', 5.0))
            self.assertEqual(db.value('PRAGMA user_version'), len(migrations))


class TestTheWordsOfAFavourite(unittest.TestCase):
    def test_how_long_ago_is_said_in_a_few_words(self):
        day = 86400
        self.assertEqual([rt.ago(seconds) for seconds in (-5, 0, day - 1, day, 2 * day, 13 * day, 14 * day, 62 * day, 63 * day,
                                                         729 * day, 730 * day)],
                         ['today', 'today', 'today', 'yesterday', '2 days ago', '13 days ago', '2 weeks ago', '8 weeks ago',
                          '2 months ago', '24 months ago', '2 years ago'])

    def test_a_row_says_how_often_and_when_last(self):
        now, day = 1_000_000.0, 86400
        self.assertEqual(rt.favourite_line(1, now - 3 * day, now - 90 * day, now), 'played once, last 3 days ago')
        self.assertEqual(rt.favourite_line(4, now - 20 * day, now - 90 * day, now), 'played 4 times, last 2 weeks ago')

    def test_a_film_never_played_says_since_when_it_is_a_favourite(self):
        now, day = 1_000_000.0, 86400
        self.assertEqual(rt.favourite_line(0, None, now - 3 * day, now), 'never played, added 3 days ago')
        self.assertEqual(rt.favourite_line(0, None, now - 100, now), 'never played, added today')


class TestWhatTheOwnerDid(unittest.TestCase):
    def setUp(self):
        self.store = new_store(self)
        self.store.upsert_titles([make_title('movie', 1, 'Zorro'), make_title('movie', 2, 'Émile'), make_title('tv', 3, 'amelie'),
                                  make_title('tv', 4, 'Dark')], 1.0)

    def test_a_title_that_is_not_here_cannot_be_marked(self):
        self.assertFalse(self.store.mark('movie:99', 'track', 1.0))
        self.assertIsNone(self.store.mark_of('movie:99'))

    def test_tracked_titles_come_the_one_marked_last_first(self):
        for when, key in ((1.0, 'movie:1'), (3.0, 'tv:3'), (2.0, 'movie:2')):
            self.store.mark(key, 'track', when)
        self.assertEqual(keys(self.store.marked('track')), ['tv:3', 'movie:2', 'movie:1'])
        self.assertEqual(self.store.marked_count('track'), 3)

    def test_seen_titles_come_in_alphabetical_order_without_capitals_and_accents(self):
        for key in ('movie:1', 'movie:2', 'tv:3', 'tv:4'):
            self.store.mark(key, 'seen', 1.0)
        self.assertEqual([r['title'] for r in self.store.marked('seen')], ['amelie', 'Dark', 'Émile', 'Zorro'])

    def test_an_accent_does_not_move_a_title_in_the_order_of_a_letter_it_was_written_with(self):
        self.store.upsert_titles([make_title('movie', 20, 'Eve'), make_title('movie', 21, 'Éva')], 1.0)
        for key in ('movie:20', 'movie:21'):
            self.store.mark(key, 'seen', 1.0)
        self.assertEqual([r['title'] for r in self.store.marked('seen')], ['Éva', 'Eve'])  # as eva before eve

    def test_seen_by_last_watched_is_newest_first_then_the_rest_alphabetically(self):
        self.store.upsert_titles([make_title('movie', n, name) for n, name in ((30, 'Zed'), (31, 'Bee'), (32, 'Old'), (33, 'Ant'))], 1.0)
        for n, when in ((30, 50.0), (31, 90.0), (32, None), (33, None)):
            self.store.mark(f'movie:{n}', 'track', 1.0)
            if when:
                self.store.mark_watched(f'movie:{n}', 'e', when)
            self.store.mark(f'movie:{n}', 'seen', 2.0)  # a later mark keeps the time
        self.assertEqual([r['title'] for r in self.store.marked('seen', last_watched=True)], ['Bee', 'Zed', 'Ant', 'Old'])
        self.assertEqual([r['title'] for r in self.store.marked('seen')], ['Ant', 'Bee', 'Old', 'Zed'])

    def test_marking_again_changes_the_state_and_a_start_only_means_something_for_track(self):
        self.store.mark('tv:3', 'track', 1.0, (2, 5))
        self.assertEqual(self.store.mark_of('tv:3'), {'state': 'track', 'start': (2, 5)})
        self.store.mark('tv:3', 'seen', 2.0, (2, 5))
        self.assertEqual(self.store.mark_of('tv:3'), {'state': 'seen', 'start': None})
        self.assertEqual(self.store.marked_count('track'), 0)

    def test_a_marked_title_keeps_its_start_in_the_rows(self):
        self.store.mark('tv:3', 'track', 1.0, (1, 4))
        row, = self.store.marked('track')
        self.assertEqual((row['start_season'], row['start_episode']), (1, 4))


class TestTheQueueList(unittest.TestCase):
    def setUp(self):
        self.store = new_store(self)
        self.titles = [make_title('movie', 1, 'A'), make_title('tv', 2, 'B'), make_title('movie', 3, 'C')]

    def read(self, comments, titles=None, when=10.0):
        titles = self.titles if titles is None else titles
        return self.store.apply_queue(titles, rt.queue_snapshot(titles, comments), when)

    def states(self):
        return {key: self.store.mark_of(key) for key in ('movie:1', 'tv:2', 'movie:3')}

    def test_the_first_read_takes_everything_that_is_there_as_new(self):
        self.read({'movie:1': None, 'tv:2': 'seen', 'movie:3': 'from S02E01'})
        self.assertEqual(self.states(), {'movie:1': {'state': 'track', 'start': None},
                                         'tv:2': {'state': 'seen', 'start': None},
                                         'movie:3': {'state': 'track', 'start': (2, 1)}})
        self.assertEqual(keys(self.store.marked('seen')), ['tv:2'])

    def test_what_the_owner_did_in_the_tray_holds_while_the_list_stays_as_it_was(self):
        self.read({})
        self.store.mark('movie:1', 'seen', 20.0)  # stopped tracking in the tray; the list still says track
        self.assertEqual(self.read({}, when=30.0), [])
        self.assertEqual(self.store.mark_of('movie:1')['state'], 'seen')

    def test_a_title_tracked_in_the_tray_is_not_on_the_list_and_stays_when_the_list_is_read(self):
        self.read({}, self.titles[:1])
        self.store.upsert_titles([make_title('movie', 9, 'Nine')], 1.0)
        self.store.mark('movie:9', 'track', 20.0)
        self.read({}, self.titles[:1], when=30.0)
        self.assertEqual(self.store.mark_of('movie:9')['state'], 'track')

    def test_a_change_on_the_list_wins_over_the_tray_because_it_is_later(self):
        self.read({})
        self.store.mark('movie:1', 'seen', 20.0)
        self.read({'movie:1': 'seen'}, when=30.0)  # the owner wrote `seen` on the site too: nothing new to say, seen holds
        self.assertEqual(self.store.mark_of('movie:1')['state'], 'seen')
        self.read({'movie:1': None}, when=40.0)  # then took the word off: the list changed
        self.assertEqual(self.store.mark_of('movie:1')['state'], 'track')

    def test_a_comment_that_gets_the_word_seen_dismisses_a_tracked_title(self):
        self.read({})
        self.read({'tv:2': 'seen'}, when=20.0)
        self.assertEqual(self.store.mark_of('tv:2')['state'], 'seen')
        self.assertEqual(self.store.mark_of('movie:1')['state'], 'track')

    def test_a_from_that_changes_moves_the_start_of_a_tracked_show(self):
        self.read({'tv:2': 'from S01E02'})
        self.read({'tv:2': 'from S03E04'}, when=20.0)
        self.assertEqual(self.store.mark_of('tv:2'), {'state': 'track', 'start': (3, 4)})

    def test_a_from_that_changes_for_a_title_stopped_in_the_tray_does_nothing(self):
        self.read({'tv:2': 'from S01E02'})
        self.store.mark('tv:2', 'seen', 15.0)
        self.read({'tv:2': 'from S03E04'}, when=20.0)
        self.assertEqual(self.store.mark_of('tv:2'), {'state': 'seen', 'start': None})

    def test_a_title_that_leaves_the_list_stops_being_tracked_and_goes_to_seen(self):
        self.read({})
        self.read({}, self.titles[:2], when=20.0)
        self.assertEqual(self.store.mark_of('movie:3')['state'], 'seen')
        self.assertEqual(self.store.mark_of('movie:1')['state'], 'track')

    def test_a_title_that_leaves_the_list_after_it_was_stopped_in_the_tray_stays_seen(self):
        self.read({})
        self.store.mark('movie:3', 'seen', 15.0)
        self.assertEqual(self.read({}, self.titles[:2], when=20.0), [('movie:3', 'stop', None)])
        self.assertEqual(self.store.mark_of('movie:3')['state'], 'seen')

    def test_a_title_that_is_back_on_the_list_is_tracked_again(self):
        self.read({})
        self.read({}, self.titles[:2], when=20.0)
        self.read({}, when=30.0)
        self.assertEqual(self.store.mark_of('movie:3')['state'], 'track')

    def test_after_a_wipe_of_the_snapshot_everything_on_the_list_is_new_again(self):
        self.read({'movie:1': 'seen'})
        self.store.db.run('DELETE FROM lib_queue')
        self.store.db.run('DELETE FROM lib_marks')
        self.read({'movie:1': 'seen'}, when=20.0)
        self.assertEqual(self.store.mark_of('movie:1')['state'], 'seen')

    def test_the_titles_of_the_list_are_filed_so_they_can_be_marked(self):
        self.read({})
        self.assertEqual(self.store.title('tv:2')['title'], 'B')

    def test_a_read_that_fails_half_way_changes_nothing(self):
        self.read({})
        bad = [make_title('movie', 1, 'A'), {**make_title('movie', 5, 'E'), 'genre_ids': object()}]
        with self.assertRaises((TypeError, sqlite3.Error)):
            self.store.apply_queue(bad, {'movie:1': {'state': 'seen', 'start': None}}, 20.0)
        self.assertEqual(self.store.mark_of('movie:1')['state'], 'track')


class TestTheGenres(unittest.TestCase):
    def test_the_names_are_kept_by_their_ids(self):
        store = new_store(self)
        self.assertEqual((store.genres(), store.genres_read()), ({}, None))
        store.set_genres({18: 'Drama', 53: 'Thriller'}, 5.0)
        self.assertEqual((store.genres(), store.genres_read()), ({18: 'Drama', 53: 'Thriller'}, 5.0))
        self.assertEqual(rt.genre_names([53, 99, 18], store.genres()), ['Thriller', 'Drama'])


class TestTheRowOfATitle(unittest.TestCase):
    def setUp(self):
        self.store = new_store(self)
        self.genres = {18: 'Drama', 53: 'Thriller', 878: 'Science Fiction'}

    def row(self, title, **update):
        self.store.upsert_titles([title], 1.0)
        for column, value in update.items():
            self.store.db.run(f'UPDATE lib_titles SET {column} = ? WHERE key = ?', (value, title['key']))
        return dict(self.store.db.one('SELECT * FROM lib_titles WHERE key = ?', (title['key'],)))

    def test_a_film_has_its_kind_tmdbs_rating_and_genres(self):
        row = self.row(make_title('movie', 1, 'Fight Club', vote=8.437, votes=33478, genre_ids=(18, 53)))
        item = rt.discover_item(row, self.genres, '2026-12-04')
        self.assertEqual(item['line'], '⭐ 8.4 🎭 Drama, Thriller')  # the kind is the tag in front of the line, not a word in it
        self.assertEqual(item['stars'], 8.4)
        self.assertEqual((item['type'], item['title'], item['_cache_key'], item['moved']), ('movie', 'Fight Club', 'movie:1', 0))

    def test_the_imdb_rating_comes_before_tmdbs_once_omdb_was_asked(self):
        row = self.row(make_title('tv', 2, 'Show', vote=6.0), omdb=json.dumps({'imdb_rating': 9.04}))
        item = rt.discover_item(row, self.genres, '2026-12-04')
        self.assertEqual((item['line'], item['type'], item['stars']), ('⭐ 9.0 🎭 Drama', 'series', 9.0))

    def test_a_title_not_out_yet_says_when_instead_of_a_rating(self):
        row = self.row(make_title('movie', 3, 'Soon', date='2026-12-16', vote=0.0, votes=0, genre_ids=(878,)))
        item = rt.discover_item(row, self.genres, '2026-12-04')
        self.assertEqual((item['line'], item['stars']), ('📅 2026-12-16 🎭 Science Fiction', None))
        item = rt.discover_item(row, self.genres, '2026-12-16')
        self.assertEqual((item['line'], item['stars']), ('🎭 Science Fiction', None))  # out that day, and no votes yet

    def test_a_title_not_out_yet_shows_no_stars_even_with_a_vote(self):
        row = self.row(make_title('movie', 5, 'Early', date='2026-12-16', vote=8.0, votes=9, genre_ids=(18,)))
        self.assertEqual(rt.discover_item(row, self.genres, '2026-12-04')['stars'], None)  # as the row: it shows the day

    def test_the_stars_are_the_number_the_row_shows(self):
        row = self.row(make_title('movie', 6, 'Nearly', vote=6.96, votes=500, genre_ids=()))
        item = rt.discover_item(row, self.genres, '2026-12-04')
        self.assertEqual((item['line'], item['stars']), ('⭐ 7.0', 7.0))  # a 7+ minimum lists what the row calls 7.0

    def test_a_title_without_votes_or_genres_has_an_empty_line(self):
        row = self.row(make_title('tv', 4, 'Quiet', vote=0.0, votes=0, genre_ids=()))
        item = rt.discover_item(row, self.genres, '2026-12-04')
        self.assertEqual((item['line'], item['stars'], item['genre']), ('', None, []))


class TestTheOmdbDay(unittest.TestCase):
    """The IMDb ratings are asked again after a day, and the day's requests keep a reserve for the hover."""

    def test_a_rating_is_due_after_a_day_or_when_never_asked_or_when_the_clock_went_back(self):
        now = 1e9
        self.assertEqual([rt.rating_due(at, now) for at in (None, now - 86399, now - 86400, now + 5)], [True, False, True, True])

    def test_the_reserve_is_a_hundred_or_a_tenth_of_a_smaller_limit(self):
        self.assertEqual([rt.omdb_reserve(limit) for limit in (1000, 2000, 500, 50, 5, 0)], [100, 100, 50, 5, 0, 0])

    def test_a_reached_limit_is_said_whatever_waits(self):
        self.assertIn("limit for today is reached", rt.omdb_limit_notice(0, 1000, 0))
        self.assertIn("limit for today is reached", rt.omdb_limit_notice(0, 1000, 7))

    def test_titles_that_wait_for_the_reserve_are_counted(self):
        self.assertIn('nearly used: the IMDb ratings of 3 titles are asked again after midnight UTC', rt.omdb_limit_notice(90, 1000, 3))
        self.assertIn('of 1 title are', rt.omdb_limit_notice(100, 1000, 1))

    def test_nothing_is_said_without_a_reason(self):
        self.assertIsNone(rt.omdb_limit_notice(500, 1000, 5))  # a pass that stopped at its cap, not at the limit
        self.assertIsNone(rt.omdb_limit_notice(90, 1000, 0))  # the reserve is in use and nothing waits
        self.assertIsNone(rt.omdb_limit_notice(0, 0, 0))  # a limit of 0 is the owner's: no requests at all


class TestTheGenresOfAShowInTheFilter(unittest.TestCase):
    ITEMS = [{'type': 'series', 'stars': 8.0, 'genre': ['Action & Adventure', 'Sci-Fi & Fantasy', 'War & Politics']}]

    def test_a_pair_is_offered_as_its_two_film_genres(self):
        self.assertEqual(rt.find_genres(self.ITEMS, 'all'), ['Action', 'Adventure', 'Fantasy', 'Science Fiction', 'War & Politics'])

    def test_a_show_is_listed_under_each_of_them(self):
        narrowed = rt.FindFilter()
        for genre in ('Action', 'Adventure', 'Science Fiction', 'Fantasy', 'War & Politics'):
            narrowed.genre = genre
            self.assertTrue(narrowed.matches(self.ITEMS[0]), genre)
        narrowed.genre = 'Drama'
        self.assertFalse(narrowed.matches(self.ITEMS[0]))


class TestTheFindFilter(unittest.TestCase):
    """What Find is narrowed to: the kind, one genre, a minimum of stars; the three together."""

    def setUp(self):
        def item(kind, stars, *genre):
            return {'type': kind, 'stars': stars, 'genre': list(genre)}
        self.items = [item('movie', 8.4, 'Drama', 'Thriller'), item('movie', 6.5, 'Comedy'), item('movie', None, 'Drama'),
                      item('series', 9.0, 'Drama'), item('series', 7.0, 'Comedy', 'Crime')]
        self.filter = rt.FindFilter()

    def listed(self):
        return [n for n, item in enumerate(self.items) if self.filter.matches(item)]

    def test_nothing_is_set_at_first(self):
        self.assertEqual((self.listed(), self.filter.active, self.filter.label()), ([0, 1, 2, 3, 4], False, 'Filter'))

    def test_the_kind_narrows_to_movies_or_to_series(self):
        self.filter.kind = 'movie'
        self.assertEqual((self.listed(), self.filter.active), ([0, 1, 2], True))
        self.filter.kind = 'series'
        self.assertEqual(self.listed(), [3, 4])

    def test_a_genre_matches_a_title_with_it_among_its_genres(self):
        self.filter.genre = 'Drama'
        self.assertEqual(self.listed(), [0, 2, 3])
        self.filter.genre = 'Crime'
        self.assertEqual(self.listed(), [4])

    def test_a_minimum_of_stars_is_met_by_the_number_itself_and_hides_what_shows_none(self):
        self.filter.stars = 7
        self.assertEqual(self.listed(), [0, 3, 4])  # 7.0 is in; 6.5 is out; the title with no stars is out

    def test_the_three_narrow_together(self):
        self.filter.kind, self.filter.genre, self.filter.stars = 'series', 'Comedy', 7
        self.assertEqual(self.listed(), [4])
        self.filter.stars = 7.5
        self.assertEqual(self.listed(), [])

    def test_the_button_says_the_genre_and_the_stars_that_are_set_but_not_the_kind(self):
        self.filter.kind = 'movie'
        self.assertEqual(self.filter.label(), 'Filter')  # the switch shows the kind
        self.filter.stars = 7.5
        self.assertEqual(self.filter.label(), '⭐7.5+')
        self.filter.genre = 'Drama'
        self.assertEqual(self.filter.label(), 'Drama · ⭐7.5+')

    def test_clearing_takes_off_the_genre_and_the_stars_and_leaves_the_kind(self):
        self.filter.kind, self.filter.genre, self.filter.stars = 'series', 'Drama', 8
        self.filter.clear_extras()
        self.assertEqual((self.filter.kind, self.filter.genre, self.filter.stars, self.filter.active), ('series', None, None, True))

    def test_the_chart_order_is_kept_unless_sorted_by_stars(self):
        self.assertEqual(self.filter.ordered(self.items), self.items)
        self.filter.sort = 'stars'
        self.assertEqual([self.items.index(i) for i in self.filter.ordered(self.items)], [3, 0, 4, 1, 2])  # 9.0 8.4 7.0 6.5, none last

    def test_titles_with_the_same_stars_keep_the_chart_order(self):
        items = [{'type': 'movie', 'stars': 7.0, 'genre': [], 'n': n} for n in (1, 2, 3)]
        items.insert(1, {'type': 'movie', 'stars': 8.0, 'genre': [], 'n': 0})
        self.filter.sort = 'stars'
        self.assertEqual([i['n'] for i in self.filter.ordered(items)], [0, 1, 2, 3])

    def test_a_sort_narrows_nothing_and_clearing_leaves_it(self):
        self.filter.sort = 'stars'
        self.assertEqual((self.listed(), self.filter.active, self.filter.label()), ([0, 1, 2, 3, 4], False, 'Filter'))
        self.filter.genre = 'Drama'
        self.filter.clear_extras()
        self.assertEqual(self.filter.sort, 'stars')

    def test_a_library_type_is_of_a_kind(self):
        self.assertEqual([rt.is_kind(kind, kind_of) for kind in ('all', 'movie', 'series') for kind_of in ('movie', 'tv', 'series')],
                         [True, True, True, True, False, False, False, True, True])  # Track says `tv`, Find says `series`

    def test_the_genres_offered_are_those_of_the_kind_in_alphabetical_order(self):
        self.items.append({'type': 'movie', 'stars': 7.0, 'genre': ['Épopée', 'Action']})
        self.assertEqual(rt.find_genres(self.items, 'all'), ['Action', 'Comedy', 'Crime', 'Drama', 'Épopée', 'Thriller'])
        self.assertEqual(rt.find_genres(self.items, 'series'), ['Comedy', 'Crime', 'Drama'])


class TestWhatTheHoverShows(unittest.TestCase):
    def setUp(self):
        self.store = new_store(self)
        self.genres = {18: 'Drama', 53: 'Thriller'}
        self.store.upsert_titles([make_title('movie', 550, 'Fight Club', date='1999-10-15', vote=8.437, votes=33478,
                                             genre_ids=(18, 53))], 1.0)

    def meta(self):
        return rt.hover_meta(self.store.title('movie:550'), self.genres)

    def test_what_the_catalog_said_is_there_before_anything_is_asked(self):
        meta = self.meta()
        self.assertEqual((meta['title'], meta['year'], meta['type'], meta['released'], meta['genre']),
                         ('Fight Club', '1999', 'movie', '1999-10-15', 'Drama, Thriller'))
        self.assertEqual((meta['tmdb_rating'], meta['tmdb_votes'], meta['tmdb_id']), (8.437, 33478, '550'))
        self.assertEqual(meta['poster'], 'https://image.tmdb.org/t/p/w300/p.jpg')
        self.assertEqual(meta['overview'], 'About Fight Club.')
        self.assertIsNone(meta['imdb_rating'])

    def test_a_show_is_a_series(self):
        self.store.upsert_titles([make_title('tv', 7, 'A Show')], 1.0)
        self.assertEqual(rt.hover_meta(self.store.title('tv:7'), self.genres)['type'], 'series')

    def test_the_details_fill_in_what_the_old_hover_showed(self):
        details = rt.parse_details(SAMPLES['/3/movie/550'], 'movie')
        details.update(director='David Fincher', actors='Brad Pitt, Edward Norton')
        self.store.set_details('movie:550', details, 5.0)
        meta = self.meta()
        self.assertEqual((meta['runtime'], meta['tagline'], meta['language'], meta['imdb_id']),
                         ('139 min', 'Mischief. Mayhem. Soap.', 'en', 'tt0137523'))
        self.assertEqual((meta['director'], meta['actors']), ('David Fincher', 'Brad Pitt, Edward Norton'))

    def test_omdb_adds_the_imdb_rating_and_what_tmdb_lacks_and_tmdb_wins_where_both_have_it(self):
        self.store.set_details('movie:550', {'imdb_id': 'tt0137523', 'genres': ['Drama'], 'director': 'David Fincher'}, 5.0)
        self.store.set_omdb('movie:550', {'imdb_rating': 8.8, 'imdb_votes': '2,500,000', 'metascore': 67, 'rated': 'R',
                                          'director': 'Someone Else', 'writer': 'Chuck Palahniuk', 'awards': 'Nominated',
                                          'ratings': [{'Source': 'Rotten Tomatoes', 'Value': '79%'}]}, 6.0)
        meta = self.meta()
        self.assertEqual((meta['imdb_rating'], meta['imdb_votes'], meta['metascore']), (8.8, '2,500,000', 67))
        self.assertEqual((meta['director'], meta['writer'], meta['awards']), ('David Fincher', 'Chuck Palahniuk', 'Nominated'))
        self.assertEqual(meta['genre'], 'Drama')  # TMDb's details name the genres; the ids were only the first guess

    def test_the_hover_has_the_budget_and_the_worldwide_revenue_of_tmdb_as_dollars(self):
        self.store.set_details('movie:550', rt.parse_details(SAMPLES['/3/movie/550'], 'movie'), 5.0)
        meta = self.meta()
        self.assertEqual((meta['budget'], meta['box_office']), ('$63,000,000', '$100,853,753'))

    def test_without_a_revenue_of_tmdb_the_box_office_is_omdbs_and_a_zero_is_not_shown(self):
        self.store.set_details('movie:550', {'imdb_id': 'tt0137523', 'genres': [], 'budget': None, 'revenue': None}, 5.0)
        self.store.set_omdb('movie:550', {'box_office': '$37,030,102', 'dvd_released': '2005-01-01', 'rated': 'R'}, 6.0)
        meta = self.meta()
        self.assertEqual((meta['budget'], meta['box_office']), (None, '$37,030,102'))
        for gone in ('Rated', 'rated', 'dvd_released', 'DVD'):
            self.assertNotIn(gone, meta)  # not in the hover's dict: the age rating and the DVD date are not shown

    def test_money_is_dollars_with_thousands_separators_or_nothing(self):
        self.assertEqual([rt.money(n) for n in (63000000, 950, 0, None, -5, 'x', True)],
                         ['$63,000,000', '$950', None, None, None, None, None])

    def test_a_title_tmdb_gave_no_votes_has_no_tmdb_rating(self):
        self.store.upsert_titles([make_title('movie', 8, 'Unreleased', date='2027-01-01', vote=0.0, votes=0)], 1.0)
        meta = rt.hover_meta(self.store.title('movie:8'), self.genres)
        self.assertIsNone(meta['tmdb_rating'])
        self.assertIsNone(meta['tmdb_votes'])


class TestTheTables(unittest.TestCase):
    def test_a_title_is_one_per_kind_and_id(self):
        store = new_store(self)
        store.upsert_titles([make_title('movie', 1, 'A')], 1.0)
        with self.assertRaises(sqlite3.IntegrityError):
            store.db.run("INSERT INTO lib_titles (key, type, tmdb_id, title, first_seen) VALUES ('other', 'movie', 1, 'A', 1)")

    def test_a_mark_needs_its_title_and_goes_with_it(self):
        store = new_store(self)
        with self.assertRaises(sqlite3.IntegrityError):
            store.db.run("INSERT INTO lib_marks (key, state, changed) VALUES ('movie:1', 'track', 1)")
        store.upsert_titles([make_title('movie', 1, 'A')], 1.0)
        store.mark('movie:1', 'track', 1.0)
        store.db.run("DELETE FROM lib_titles WHERE key = 'movie:1'")
        self.assertEqual(store.marked_count('track'), 0)

    def test_a_mark_is_track_or_seen(self):
        store = new_store(self)
        store.upsert_titles([make_title('movie', 1, 'A')], 1.0)
        with self.assertRaises(sqlite3.IntegrityError):
            store.db.run("INSERT INTO lib_marks (key, state, changed) VALUES ('movie:1', 'maybe', 1)")

    def test_the_library_migration_comes_after_the_others_and_the_file_reopens(self):
        migrations = rt.MIGRATIONS + rt.PODCAST_MIGRATIONS + rt.MUSIC_MIGRATIONS + rt.LIBRARY_MIGRATIONS
        db = rt.Db(':memory:', migrations)
        self.addCleanup(db.close)
        tables = {r['name'] for r in db.all("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertTrue({'meta', 'podcasts', 'lib_titles', 'lib_catalogs', 'lib_entries', 'lib_marks', 'lib_queue'} <= tables)
        self.assertEqual(db.value('PRAGMA user_version'), len(migrations))


def episode(season, number, name=None, date='', ident=None):
    """An episode as providers.episode_rows gives it."""
    ident = ident or f'https://site/s{season}-e{number}'
    return {'id': ident, 'name': name or f'Episode {number}', 'season': season, 'episode': number, 'date': date,
            'data': {'id': ident, 'ref': ident, 'title': name or f'Episode {number}'}}


def tracked_show(case, key='tv:1', name='A Show', start=None):
    store = new_store(case)
    store.upsert_titles([make_title('tv', int(key.partition(':')[2]), name)], 1.0)
    store.mark(key, 'track', 2.0, start)
    return store


class TestWhenToAskAgain(unittest.TestCase):
    def test_tmdb_is_asked_a_day_later_about_a_show_and_a_week_later_about_a_film_or_an_ended_show(self):
        now = 10 * rt.WEEK
        self.assertTrue(rt.follow_due(None, '', 'tv', now))
        self.assertFalse(rt.follow_due(now - 3600, 'Returning Series', 'tv', now))
        self.assertTrue(rt.follow_due(now - rt.DAY, 'Returning Series', 'tv', now))
        self.assertFalse(rt.follow_due(now - rt.DAY, 'Ended', 'tv', now))
        self.assertFalse(rt.follow_due(now - 6 * rt.DAY, '', 'movie', now))
        self.assertTrue(rt.follow_due(now - rt.WEEK, '', 'movie', now))
        self.assertTrue(rt.follow_due(now + 5, 'Ended', 'tv', now))  # a clock that went back is not trusted

    def test_a_show_is_looked_for_at_every_check_and_a_show_a_site_has_by_its_air_date(self):
        interval = 3600
        self.assertEqual(rt.look_wait('Returning Series', '', '2026-12-05', interval), rt.DAY)
        self.assertEqual(rt.look_wait('Ended', '', '2026-12-05', interval), rt.WEEK)
        self.assertEqual(rt.look_wait('Canceled', '2026-12-05', '2026-12-05', interval), rt.WEEK)  # nothing more is coming
        # the day before the next episode, the day itself and three days after it: at every check
        for day in ('2026-12-06', '2026-12-05', '2026-12-04', '2026-12-02'):
            self.assertEqual(rt.look_wait('Returning Series', day, '2026-12-05', interval), interval, day)
        for day in ('2026-12-07', '2026-12-01', '2027-01-01'):
            self.assertEqual(rt.look_wait('Returning Series', day, '2026-12-05', interval), rt.DAY, day)

    def test_look_due(self):
        now, interval = 1_000_000.0, 3600
        found = {'page': 'https://site/x', 'looked': now - 7200, 'status': 'Returning Series', 'next_air': ''}
        self.assertTrue(rt.look_due(None, '2026-12-05', now, interval))
        self.assertTrue(rt.look_due({}, '2026-12-05', now, interval))
        self.assertFalse(rt.look_due({'page': None, 'looked': now - 60}, '2026-12-05', now, interval))  # not found: every check
        self.assertTrue(rt.look_due({'page': None, 'looked': now - 3600}, '2026-12-05', now, interval))
        self.assertFalse(rt.look_due(found, '2026-12-05', now, interval))  # found: a day apart
        self.assertTrue(rt.look_due({**found, 'looked': now - rt.DAY}, '2026-12-05', now, interval))
        self.assertTrue(rt.look_due({**found, 'next_air': '2026-12-05'}, '2026-12-05', now, interval))
        self.assertTrue(rt.look_due({**found, 'looked': now + 100}, '2026-12-05', now, interval))

    def test_a_film_a_site_has_a_page_for_and_no_hd_copy_of_is_looked_at_again_after_six_hours(self):
        interval = 3600
        self.assertEqual(rt.look_wait('Released', '', '2026-12-05', interval, no_copy=True), 6 * 3600)
        self.assertEqual(rt.look_wait('Released', '', '2026-12-05', interval), rt.DAY)  # one with a copy: a day, as before
        self.assertEqual(rt.look_wait('Canceled', '', '2026-12-05', interval, no_copy=True), rt.WEEK)  # none will come
        now = 1_000_000.0
        film = {'type': 'movie', 'page': 'https://site/x', 'status': 'Released', 'next_air': ''}
        self.assertFalse(rt.look_due({**film, 'looked': now - 3600 * 5}, '2026-12-05', now, interval, listed=0))
        self.assertTrue(rt.look_due({**film, 'looked': now - 3600 * 6}, '2026-12-05', now, interval, listed=0))
        self.assertFalse(rt.look_due({**film, 'looked': now - 3600 * 6}, '2026-12-05', now, interval, listed=1))  # has a copy
        self.assertFalse(rt.look_due({**film, 'looked': now - 3600 * 6}, '2026-12-05', now, interval))  # not known
        show = {**film, 'type': 'tv', 'status': 'Returning Series'}
        self.assertFalse(rt.look_due({**show, 'looked': now - 3600 * 6}, '2026-12-05', now, interval, listed=0))  # a show: a day

    def test_an_ended_show_that_lacks_an_episode_or_subtitles_is_looked_at_like_a_running_one(self):
        now, interval = 1_000_000.0, 3600
        show = {'type': 'tv', 'page': 'https://site/x', 'status': 'Ended', 'next_air': '', 'seasons': [[1, 8]]}

        def due(ago, listed, **more):
            return rt.look_due({**show, 'looked': now - ago, **more}, '2026-12-05', now, interval, listed=listed)

        self.assertFalse(due(rt.DAY - 60, 7))
        self.assertTrue(due(rt.DAY, 7))
        self.assertFalse(due(rt.DAY, 8))  # all there: a week
        self.assertTrue(due(rt.WEEK, 8))
        self.assertFalse(due(rt.DAY, None))  # not known: as before
        self.assertFalse(due(rt.DAY, 7, seasons=[]))  # TMDb counts nothing: as before
        self.assertTrue(due(6 * 3600, 7, no_subs=1))
        self.assertFalse(due(6 * 3600 - 60, 7, no_subs=1))

    def test_a_title_that_is_not_out_yet_is_not_looked_for(self):
        self.assertFalse(rt.is_released('2026-12-16', '2026-12-05'))
        self.assertTrue(rt.is_released('2026-12-05', '2026-12-05'))
        self.assertTrue(rt.is_released('', '2026-12-05'))


class TestWhereAShowIsStarted(unittest.TestCase):
    SEASONS = [[1, 10], [2, 8]]

    def test_a_start_inside_the_seasons_is_fine(self):
        for start in ((1, 1), (1, 10), (2, 8)):
            self.assertEqual(rt.check_start(start, self.SEASONS), '', start)

    def test_a_season_or_an_episode_that_is_not_there_says_so(self):
        self.assertEqual(rt.check_start((3, 1), self.SEASONS), 'The show has 2 seasons, not 3.')
        self.assertEqual(rt.check_start((2, 9), self.SEASONS), 'Season 2 has 8 episodes, not 9.')
        self.assertEqual(rt.check_start((2, 0), self.SEASONS), 'Episodes are numbered from 1.')
        self.assertIn('specials', rt.check_start((0, 3), self.SEASONS))
        self.assertEqual(rt.check_start((4, 1), [[1, 1]]), 'The show has 1 season, not 4.')
        self.assertEqual(rt.check_start((1, 2), [[1, 1]]), 'Season 1 has 1 episode, not 2.')

    def test_before_the_seasons_are_known_nothing_is_checked_but_the_numbers_themselves(self):
        self.assertEqual(rt.check_start((7, 70), []), '')
        self.assertNotEqual(rt.check_start((0, 1), []), '')

    def test_before(self):
        self.assertTrue(rt.is_before(1, 9, (2, 1)))
        self.assertFalse(rt.is_before(2, 1, (2, 1)))
        self.assertFalse(rt.is_before(None, None, (2, 1)))  # an episode that is not numbered cannot be placed
        self.assertFalse(rt.is_before(True, 1, (2, 1)))

    def test_the_words_for_a_start(self):
        self.assertEqual(rt.start_label((3, 5)), 'S03E05')
        self.assertEqual(rt.start_label(None), '')

    def test_the_watching_order_is_by_number_then_date_and_the_rest_as_listed(self):
        order = rt.watch_order([episode(2, 1), episode(1, 2), episode(1, 1), episode(None, None, 'x', '2020-01-01'),
                                episode(None, None, 'y', '')])
        self.assertEqual([e['name'] for e in order], ['y', 'x', 'Episode 1', 'Episode 2', 'Episode 1'])


class TestWhatWatchNowPlays(unittest.TestCase):
    """docs/FAVOURITES-PLAN.md, F3: the episode played of a title that is not tracked."""

    def test_a_show_plays_the_lowest_season_then_the_lowest_episode_whatever_the_order_of_the_site(self):
        listed = [episode(2, 1), episode(1, 10), episode(1, 3), episode(1, 2), episode(3, 1)]
        for order in (listed, list(reversed(listed))):
            self.assertEqual(rt.preview_episode(order, True)['id'], 'https://site/s1-e2')

    def test_a_season_0_is_left_out_even_when_it_is_listed_first(self):
        listed = [episode(0, 1, 'A special'), episode(0, 2, 'Another'), episode(2, 4), episode(2, 3)]
        self.assertEqual(rt.preview_episode(listed, True)['id'], 'https://site/s2-e3')

    def test_a_show_that_has_only_specials_or_nothing_has_nothing_to_preview(self):
        self.assertIsNone(rt.preview_episode([episode(0, 1), episode(0, 2)], True))
        self.assertIsNone(rt.preview_episode([], True))

    def test_numbered_episodes_come_before_those_that_are_not_and_those_keep_the_order_of_the_site(self):
        loose = [episode(None, None, 'x', '2020-01-02', ident='x'), episode(None, None, 'y', '2020-01-01', ident='y')]
        self.assertEqual(rt.preview_episode(loose + [episode(1, 5)], True)['id'], 'https://site/s1-e5')
        self.assertEqual(rt.preview_episode(loose, True)['id'], 'x')
        self.assertEqual(rt.preview_episode(list(reversed(loose)), True)['id'], 'y')

    def test_a_film_plays_what_tracking_would_play_first(self):
        listed = [episode(None, None, 'Part 2', '2021-01-01', ident='two'), episode(None, None, 'Part 1', '2020-01-01', ident='one')]
        self.assertEqual(rt.preview_episode(listed, False)['id'], 'one')
        self.assertIsNone(rt.preview_episode([], False))


class TestTheEpisodesOfATrackedShow(unittest.TestCase):
    def test_the_first_reading_sets_what_there_is_and_nothing_is_new(self):
        store = tracked_show(self)
        new = store.merge_episodes('tv:1', [episode(1, 2), episode(1, 1)])
        self.assertEqual(new, [])
        self.assertEqual([(e['season'], e['episode']) for e in store.episodes('tv:1')], [(1, 1), (1, 2)])
        self.assertEqual(store.counts('tv:1'), (2, 0, 2))
        self.assertEqual([e['episode'] for e in store.next_unwatched('tv:1', 5)], [1, 2])

    def test_the_episodes_to_watch_can_be_counted_from_the_one_that_is_playing(self):
        store = tracked_show(self)
        store.merge_episodes('tv:1', [episode(1, n) for n in (1, 2, 3, 4)])
        ids = {n: f'https://site/s1-e{n}' for n in (1, 2, 3, 4)}
        self.assertEqual([e['episode'] for e in store.next_unwatched('tv:1', 2)], [1, 2])
        self.assertEqual([e['episode'] for e in store.next_unwatched('tv:1', 2, ids[2])], [2, 3])  # 1 was left behind, unwatched
        self.assertEqual([e['episode'] for e in store.next_unwatched('tv:1', 9, ids[3])], [3, 4])
        self.assertEqual([e['episode'] for e in store.next_unwatched('tv:1', 2, 'https://site/not-there')], [1, 2])
        self.assertEqual([e['episode'] for e in store.next_unwatched('tv:1', 2, None)], [1, 2])
        store.mark_watched('tv:1', ids[2], 1.0)
        self.assertEqual([e['episode'] for e in store.next_unwatched('tv:1', 3, ids[2])], [3, 4])  # (it is not offered again)

    def test_an_episode_that_appears_later_is_new_until_it_is_watched(self):
        store = tracked_show(self)
        store.merge_episodes('tv:1', [episode(1, 1)])
        new = store.merge_episodes('tv:1', [episode(1, 1), episode(1, 2)])
        self.assertEqual([e['episode'] for e in new], [2])
        self.assertEqual(store.counts('tv:1'), (2, 1, 2))
        self.assertEqual(store.merge_episodes('tv:1', [episode(1, 1), episode(1, 2)]), [])  # not new again
        store.mark_watched('tv:1', 'https://site/s1-e2', 5.0)
        self.assertEqual(store.counts('tv:1'), (1, 0, 2))

    def test_what_the_site_gave_comes_back_with_what_is_kept_over_it(self):
        store = tracked_show(self)
        store.merge_episodes('tv:1', [episode(1, 1, 'Pilot', '2020-01-02')])
        got = store.episodes('tv:1')[0]
        self.assertEqual((got['id'], got['title'], got['season'], got['episode'], got['date'], got['ref']),
                         ('https://site/s1-e1', 'Pilot', 1, 1, '2020-01-02', 'https://site/s1-e1'))
        self.assertEqual((got['new'], got['skipped'], got['played'], got['resume'], got['video'], got['subs_files']),
                         (False, False, None, None, None, []))

    def test_the_episodes_before_a_start_are_skipped_and_are_no_news(self):
        store = tracked_show(self, start=(2, 1))
        store.merge_episodes('tv:1', [episode(1, 1), episode(2, 1)], start=(2, 1))
        new = store.merge_episodes('tv:1', [episode(1, 1), episode(1, 2), episode(2, 1), episode(2, 2)], start=(2, 1))
        self.assertEqual([(e['season'], e['episode']) for e in new], [(2, 2)])  # (1, 2) is before the start
        self.assertEqual([(e['season'], e['episode']) for e in store.next_unwatched('tv:1', 9)], [(2, 1), (2, 2)])
        self.assertEqual(store.counts('tv:1'), (2, 1, 4))

    def test_changing_the_start_skips_and_gives_back_and_leaves_what_was_watched(self):
        store = tracked_show(self)
        store.merge_episodes('tv:1', [episode(1, 1), episode(1, 2), episode(2, 1)])
        store.mark_watched('tv:1', 'https://site/s1-e1', 5.0)
        self.assertTrue(store.set_start('tv:1', (2, 1)))
        self.assertEqual([(e['season'], e['episode']) for e in store.next_unwatched('tv:1', 9)], [(2, 1)])
        self.assertEqual(store.mark_of('tv:1')['start'], (2, 1))
        self.assertTrue(store.set_start('tv:1', (1, 2)))
        self.assertEqual([(e['season'], e['episode']) for e in store.next_unwatched('tv:1', 9)], [(1, 2), (2, 1)])  # (1, 1) was watched
        self.assertTrue(store.set_start('tv:1', None))
        self.assertIsNone(store.mark_of('tv:1')['start'])
        self.assertEqual(store.counts('tv:1')[0], 2)

    def test_a_start_set_by_the_queue_list_is_applied_by_the_sync(self):
        store = tracked_show(self)
        store.merge_episodes('tv:1', [episode(1, 1), episode(1, 2)])
        store.mark('tv:1', 'track', 3.0, (1, 2))  # what the queue list does
        self.assertEqual(store.counts('tv:1')[0], 2)  # not yet
        self.assertEqual(store.sync_start('tv:1'), 1)
        self.assertEqual(store.counts('tv:1')[0], 1)
        self.assertEqual(store.sync_start('tv:1'), 0)

    def test_a_start_is_not_set_on_a_title_that_is_not_tracked(self):
        store = tracked_show(self)
        store.mark('tv:1', 'seen', 3.0)
        self.assertFalse(store.set_start('tv:1', (2, 1)))
        self.assertFalse(store.set_start('tv:404', (2, 1)))

    def test_an_episode_the_site_stops_listing_is_kept_out_of_sight_and_is_not_new_if_it_comes_back(self):
        store = tracked_show(self)
        store.merge_episodes('tv:1', [episode(1, 1), episode(1, 2)])
        store.merge_episodes('tv:1', [episode(1, 1)])
        self.assertEqual([e['episode'] for e in store.episodes('tv:1')], [1])
        self.assertEqual(store.merge_episodes('tv:1', [episode(1, 1), episode(1, 2)]), [])
        self.assertEqual(store.counts('tv:1'), (2, 0, 2))

    def test_watching_one_through_remembers_nothing_to_resume_and_putting_it_back_does_not_bring_back_the_news(self):
        store = tracked_show(self)
        store.merge_episodes('tv:1', [episode(1, 1)])
        ident = 'https://site/s1-e1'
        store.set_resume('tv:1', ident, 120.0)
        self.assertEqual(store.episode('tv:1', ident)['resume'], 120.0)
        store.mark_watched('tv:1', ident, 9.0)
        self.assertIsNone(store.episode('tv:1', ident)['resume'])
        self.assertEqual(store.last_watched('tv:1')['id'], ident)
        self.assertTrue(store.mark_unwatched('tv:1', ident))
        self.assertFalse(store.mark_unwatched('tv:1', ident))
        self.assertEqual(store.counts('tv:1')[0], 1)

    def test_the_time_a_title_was_last_watched_follows_what_is_watched_and_taken_back(self):
        store = new_store(self)
        store.upsert_titles([make_title('tv', 1, 'S')], 1.0)
        store.mark('tv:1', 'track', 1.0)
        store.merge_episodes('tv:1', [{'id': i, 'name': i, 'season': 1, 'episode': n, 'date': '', 'data': {}}
                                      for n, i in enumerate(('a', 'b'), 1)])

        def watched():
            return store.db.value("SELECT watched FROM lib_marks WHERE key = 'tv:1'")
        store.mark_watched('tv:1', 'a', 5.0)
        store.mark_watched('tv:1', 'b', 8.0)
        self.assertEqual(watched(), 8.0)
        store.mark_unwatched('tv:1', 'b')
        self.assertEqual(watched(), 5.0)
        store.mark_unwatched('tv:1', 'a')
        self.assertIsNone(watched())
        store.mark_watched('tv:1', 'a', 6.0, viewed=False)
        self.assertIsNone(watched())

    def test_the_files_an_episode_has(self):
        store = tracked_show(self)
        store.merge_episodes('tv:1', [episode(1, 1), episode(1, 2)])
        store.set_file('tv:1', 'https://site/s1-e1', '/v/a.mp4', ['/v/a.srt'])
        store.set_file('tv:1', 'https://site/s1-e2', '/v/b.mp4')
        self.assertEqual(store.taken_paths('tv:1'), {'/v/a.mp4', '/v/b.mp4'})
        self.assertEqual(store.taken_paths('tv:1', except_id='https://site/s1-e1'), {'/v/b.mp4'})
        self.assertEqual(store.episode('tv:1', 'https://site/s1-e1')['subs_files'], ['/v/a.srt'])
        store.mark_watched('tv:1', 'https://site/s1-e2', 1.0)
        store.mark_watched('tv:1', 'https://site/s1-e1', 2.0)
        self.assertEqual([i for i, _f in store.files_watched('tv:1')], ['https://site/s1-e2', 'https://site/s1-e1'])
        self.assertEqual(len(store.files_of('tv:1')), 2)
        store.clear_files('tv:1', ['https://site/s1-e1'])
        self.assertEqual(store.taken_paths('tv:1'), {'/v/b.mp4'})

    def test_forgetting_a_title_takes_its_episodes_and_what_was_found(self):
        store = tracked_show(self)
        store.set_page('tv:1', 'fsonline_one', 'https://site/show', 'The Show', 5.0)
        store.merge_episodes('tv:1', [episode(1, 1)])
        store.forget('tv:1')
        self.assertEqual(store.episodes('tv:1'), [])
        self.assertTrue(store.following()[0]['has_follow'] is False)


class TestWhatIsKeptOfFollowingATitle(unittest.TestCase):
    def test_a_tracked_title_that_nothing_was_asked_about(self):
        store = tracked_show(self, start=(2, 3))
        found = store.following()
        self.assertEqual([f['key'] for f in found], ['tv:1'])
        self.assertEqual((found[0]['has_follow'], found[0]['page'], found[0]['start'], found[0]['seasons']), (False, None, (2, 3), []))

    def test_titles_that_are_not_tracked_are_not_followed(self):
        store = tracked_show(self)
        store.upsert_titles([make_title('movie', 2, 'A Film')], 1.0)
        store.mark('movie:2', 'seen', 2.0)
        self.assertEqual([f['key'] for f in store.following()], ['tv:1'])

    def test_what_tmdb_said_and_what_a_site_said(self):
        store = tracked_show(self)
        store.set_follow('tv:1', {'imdb_id': 'tt1', 'status': 'Returning Series', 'next_air': '2026-12-12', 'seasons': [[1, 8]]}, 100.0)
        store.set_page('tv:1', 'fsonline_one', 'https://site/show', 'The Show', 200.0)
        found = store.following()[0]
        self.assertEqual((found['status'], found['next_air'], found['seasons'], found['asked']),
                         ('Returning Series', '2026-12-12', [[1, 8]], 100.0))
        self.assertEqual((found['provider'], found['page'], found['page_title'], found['looked']),
                         ('fsonline_one', 'https://site/show', 'The Show', 200.0))
        self.assertEqual(store.title('tv:1')['imdb_id'], 'tt1')
        store.set_looked('tv:1', 300.0)
        self.assertEqual(store.following()[0]['looked'], 300.0)

    def test_an_imdb_id_that_is_known_is_not_overwritten(self):
        store = tracked_show(self)
        store.set_details('tv:1', {'imdb_id': 'tt1'}, 1.0)
        store.set_follow('tv:1', {'imdb_id': 'tt2', 'status': '', 'next_air': '', 'seasons': []}, 2.0)
        self.assertEqual(store.title('tv:1')['imdb_id'], 'tt1')

    def test_the_watch_tab_has_the_tracked_titles_a_site_lists_episodes_for_the_one_marked_last_first(self):
        store = tracked_show(self)
        store.upsert_titles([make_title('movie', 2, 'A Film'), make_title('tv', 3, 'Another')], 1.0)
        store.mark('movie:2', 'track', 4.0)
        store.mark('tv:3', 'track', 5.0)  # tracked, and nothing listed
        store.merge_episodes('tv:1', [episode(1, 1)])
        store.merge_episodes('movie:2', [episode(None, None, 'A Film', ident='https://site/film')])
        self.assertEqual(store.watch_keys(), ['movie:2', 'tv:1'])
        store.mark('movie:2', 'seen', 6.0)
        self.assertEqual(store.watch_keys(), ['tv:1'])


class TestWhatTheTabsCount(unittest.TestCase):
    def test_what_is_to_watch_new_and_listed_for_every_title_that_has_episodes(self):
        store = tracked_show(self)
        store.upsert_titles([make_title('tv', 2, 'Other')], 1.0)
        store.merge_episodes('tv:1', [episode(1, 1)])
        store.merge_episodes('tv:1', [episode(1, 1), episode(1, 2), episode(1, 3)])
        store.mark_watched('tv:1', 'https://site/s1-e1', 5.0)
        store.merge_episodes('tv:2', [episode(1, 1)])
        store.merge_episodes('tv:2', [])  # gone: not counted
        self.assertEqual(store.watch_counts(), {'tv:1': (2, 2, 3)})

    def test_track_lists_what_is_tracked_but_for_a_film_a_site_has(self):
        store = tracked_show(self)
        store.upsert_titles([make_title('movie', 2, 'A Film'), make_title('movie', 3, 'Another')], 1.0)
        store.mark('movie:2', 'track', 3.0)
        store.mark('movie:3', 'track', 4.0)
        self.assertEqual(store.track_count(), 3)
        store.merge_episodes('movie:2', [episode(None, None, 'A Film', ident='https://site/film')])
        self.assertEqual(store.track_count(), 2)
        store.merge_episodes('tv:1', [episode(1, 1)])  # a show stays, whatever a site has
        self.assertEqual(store.track_count(), 2)
        store.mark('movie:3', 'seen', 5.0)
        self.assertEqual(store.track_count(), 1)

    def test_how_many_episodes_tmdb_says_a_show_has(self):
        store = tracked_show(self)
        self.assertIsNone(store.total_episodes('tv:1'))
        store.set_details('tv:1', {'total_episodes': 73}, 1.0)
        self.assertEqual(store.total_episodes('tv:1'), 73)
        self.assertIsNone(store.total_episodes('tv:404'))
        store.set_details('tv:1', {'total_episodes': 0}, 1.0)
        self.assertIsNone(store.total_episodes('tv:1'))

    def test_what_the_site_calls_the_title(self):
        store = tracked_show(self)
        self.assertEqual(store.page_title('tv:1'), '')
        store.set_page('tv:1', 'fsonline_one', 'https://site/show', 'The Show (online)', 5.0)
        self.assertEqual(store.page_title('tv:1'), 'The Show (online)')
        self.assertEqual(store.page_title('tv:404'), '')



class TestWhatTheSearchBoxKeeps(unittest.TestCase):
    """The titles Find's search box found are the catalog `search`: kept between checks, left to the hover for their ratings, and
    never counted with the charts."""

    def setUp(self):
        self.store = new_store(self)

    def found(self, *idents):
        self.store.replace_catalog(rt.SEARCH_CATALOG, 'dune', [make_title('movie', i, f'S{i}') for i in idents], 1000.0, trend=False)

    def test_a_check_forgets_the_catalogs_that_are_not_wanted_but_not_the_last_search(self):
        self.store.replace_catalog('list:5', 'Mine', [make_title('movie', 1, 'One')], 1000.0, trend=False)
        self.found(2, 3)
        self.store.keep_catalogs(['trending'])
        self.assertIsNone(self.store.catalog_read('list:5'))
        self.assertEqual(keys(self.store.discover([rt.SEARCH_CATALOG])), ['movie:2', 'movie:3'])

    def test_a_title_only_the_search_found_is_not_rated_in_the_background_one_a_chart_has_too_is(self):
        self.store.replace_catalog('trending', 'T', [make_title('movie', 1, 'T1', language='en')], 1000.0)
        self.found(1, 2, 3)
        self.assertEqual(keys(self.store.to_rate(1e9)), ['movie:1'])

    def test_the_search_is_not_counted_with_the_charts_and_leaves_out_what_is_marked(self):
        self.store.replace_catalog('trending', 'T', [make_title('movie', 1, 'T1')], 1000.0)
        self.found(1, 2, 3, 4)
        self.store.mark('movie:2', 'track', 5.0)
        self.store.mark('movie:3', 'seen', 6.0)
        self.assertEqual(keys(self.store.discover([rt.SEARCH_CATALOG])), ['movie:1', 'movie:4'])
        self.assertEqual((self.store.search_left_out(), self.store.discover_count(['trending'])), (2, 1))

    def test_a_title_marked_only_in_trending_is_not_left_out_of_a_search_that_does_not_have_it(self):
        self.store.replace_catalog('trending', 'T', [make_title('movie', 1, 'T1')], 1000.0)
        self.store.mark('movie:1', 'seen', 5.0)
        self.found(2)
        self.assertEqual(self.store.search_left_out(), 0)

    def test_a_new_search_replaces_the_old_one(self):
        self.found(1, 2)
        self.found(3)
        self.assertEqual(keys(self.store.discover([rt.SEARCH_CATALOG])), ['movie:3'])

    def test_what_find_says_of_a_search(self):
        self.assertEqual(rt.search_notice('dune', 0, 0), 'TMDb has no title for \u201cdune\u201d.')
        self.assertIsNone(rt.search_notice('dune', 5, 0))
        self.assertEqual(rt.search_notice('dune', 5, 1), '1 more is already in Track or Seen.')
        self.assertEqual(rt.search_notice('dune', 5, 3), '3 more are already in Track or Seen.')
        self.assertEqual(rt.search_notice('dune', 0, 1), 'The only title found is already in Track or Seen.')
        self.assertEqual(rt.search_notice('dune', 0, 4), 'All 4 titles found are already in Track or Seen.')

    def test_the_search_of_the_filter_is_not_a_narrowing(self):
        flt = rt.FindFilter()
        self.assertEqual((flt.query, flt.typed), ('', ''))
        flt.query, flt.typed = 'dune', 'dune 2'
        self.assertFalse(flt.active)
        flt.genre = 'Drama'
        flt.clear_extras()
        self.assertEqual((flt.query, flt.typed), ('dune', 'dune 2'))


if __name__ == '__main__':
    unittest.main()
