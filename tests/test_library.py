import json
import sqlite3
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
        self.assertEqual(rt.track_status(row, '2026-12-04'), 'From S01E04')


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
        self.assertEqual(item['line'], 'movie ⭐ 8.4 🎭 Drama, Thriller')
        self.assertEqual((item['type'], item['title'], item['_cache_key'], item['moved']), ('movie', 'Fight Club', 'movie:1', 0))

    def test_the_imdb_rating_comes_before_tmdbs_once_omdb_was_asked(self):
        row = self.row(make_title('tv', 2, 'Show', vote=6.0), omdb=json.dumps({'imdb_rating': 9.04}))
        self.assertEqual(rt.discover_item(row, self.genres, '2026-12-04')['line'], 'series ⭐ 9.0 🎭 Drama')

    def test_a_title_not_out_yet_says_when_instead_of_a_rating(self):
        row = self.row(make_title('movie', 3, 'Soon', date='2026-12-16', vote=0.0, votes=0, genre_ids=(878,)))
        self.assertEqual(rt.discover_item(row, self.genres, '2026-12-04')['line'], 'movie 📅 2026-12-16 🎭 Science Fiction')
        self.assertEqual(rt.discover_item(row, self.genres, '2026-12-16')['line'], 'movie 🎭 Science Fiction')  # out that day

    def test_a_title_without_votes_or_genres_is_just_its_kind(self):
        row = self.row(make_title('tv', 4, 'Quiet', vote=0.0, votes=0, genre_ids=()))
        self.assertEqual(rt.discover_item(row, self.genres, '2026-12-04')['line'], 'series')

    def test_what_a_tracked_title_says_under_its_name(self):
        row = self.row(make_title('movie', 5, 'Later', date='2026-12-16'))
        row.update(start_season=None, start_episode=None)
        self.assertEqual(rt.track_status(row, '2026-12-04'), 'Out 2026-12-16')
        self.assertEqual(rt.track_status(row, '2026-12-16'), 'Tracked')  # out that day
        self.assertEqual(rt.track_status(row, '2026-12-20'), 'Tracked')
        row.update(start_season=2, start_episode=10)
        self.assertEqual(rt.track_status(row, '2026-12-04'), 'From S02E10')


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
        self.store.set_details('movie:550', {'imdb_id': 'tt0137523', 'genres': ['Drama'], 'director': 'David Fincher',
                                             'rated': None}, 5.0)
        self.store.set_omdb('movie:550', {'imdb_rating': 8.8, 'imdb_votes': '2,500,000', 'metascore': 67, 'rated': 'R',
                                          'director': 'Someone Else', 'writer': 'Chuck Palahniuk', 'awards': 'Nominated',
                                          'ratings': [{'Source': 'Rotten Tomatoes', 'Value': '79%'}]}, 6.0)
        meta = self.meta()
        self.assertEqual((meta['imdb_rating'], meta['imdb_votes'], meta['metascore'], meta['Rated']), (8.8, '2,500,000', 67, 'R'))
        self.assertEqual((meta['director'], meta['writer'], meta['awards']), ('David Fincher', 'Chuck Palahniuk', 'Nominated'))
        self.assertEqual(meta['genre'], 'Drama')  # TMDb's details name the genres; the ids were only the first guess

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


if __name__ == '__main__':
    unittest.main()
