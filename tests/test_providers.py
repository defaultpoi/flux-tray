import types
import unittest

from facade import rt


def finder(name, find, **attributes):
    """A provider as `MediaSources.finders` gives it: a driver with its plugin module."""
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


if __name__ == '__main__':
    unittest.main()
