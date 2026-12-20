"""Tests for the sitefilme_com plugin: finding a film on a search page, whatever charset the page is served with."""

import importlib.util
import os
import sys
import types
import unittest
from unittest import mock

HAVE_PLUGIN_DEPENDENCIES = all(importlib.util.find_spec(name) for name in ('requests', 'bs4'))

SEARCH_PAGE = ('<html><head><title>Căutare</title></head><body>'
               '<a href="/online/5291/">IMDb8.7Interstellar – Interstelar (2014)2014Sci-Fi</a>'
               '<a href="/online/77/">IMDb6.1Interstellar – Alt film (1999)1999Drama</a>'
               '<a href="/despre">Despre</a></body></html>')


# The cards of 2026-12 (the text the owner's machine printed: "★ 8.7720pInterstellar - Calatorind prin univers (2014)2014 ·
# Aventura · Drama"), as one element for each part and as one run of text, and a card with parts this code does not know.
NEW_PARTS = ('<html><body><a href="/online/5291/"><span>★ 8.7</span><span>720p</span>'
             '<h3>Interstellar - Calatorind prin univers (2014)</h3><p>2014 · Aventura · Drama</p></a>'
             '<a href="/online/77/"><span>★ 6.1</span><span>720p</span>'
             '<h3>Interstellar - Alt film (1999)</h3><p>1999 · Drama</p></a>'
             '<a href="/online/9/"><span>★ 7.9</span><span>720p</span>'
             '<h3>Star Wars: Episode IV - A New Hope - O noua speranta (1977)</h3><p>1977 · SF</p></a></body></html>')
NEW_RUN = ('<html><body><a href="/online/5291/">★ 8.7720pInterstellar - Calatorind prin univers (2014)2014 · Aventura · Drama</a>'
           '<a href="/online/77/">★ 6.1720pInterstellar - Alt film (1999)1999 · Drama</a>'
           '<a href="/online/300/">★ 7.7720p300 - 300 (2006)2006 · Actiune</a></body></html>')
NEW_UNKNOWN_PARTS = ('<html><body><a href="/online/5291/"><i>N/A</i><b>WEB-DL</b>'
                     '<h3>Interstellar - Calatorind prin univers (2014)</h3></a></body></html>')


def response(body, content_type):
    """A requests.Response as the library makes one from a header and bytes (so its `.text` decodes as it does for real)."""
    import requests
    resp = requests.Response()
    resp.status_code = 200
    resp._content = body.encode('utf-8')
    resp.headers['Content-Type'] = content_type
    resp.encoding = requests.utils.get_encoding_from_headers(resp.headers)
    return resp


@unittest.skipUnless(HAVE_PLUGIN_DEPENDENCIES, 'the site plugins need requests and beautifulsoup4 (CI installs them)')
class TestFindingAFilmOnSitefilme(unittest.TestCase):
    def setUp(self):
        plugin_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'addons', 'providers')
        if plugin_path not in sys.path:
            sys.path.insert(0, plugin_path)
        import sitefilme_com
        self.plugin = sitefilme_com

    def find(self, title, year, content_type='text/html; charset=utf-8', page=SEARCH_PAGE):
        with mock.patch.object(self.plugin._session, 'get', return_value=response(page, content_type)):
            return self.plugin.find(title, year)

    def test_a_film_is_found_on_the_cards_of_the_site_as_they_are_now(self):
        for page in (NEW_PARTS, NEW_RUN):
            with self.subTest(page=page[:60]):
                self.assertEqual(self.find('Interstellar', 2014, page=page), '/online/5291/')
                self.assertEqual(self.find('Interstellar', 1999, page=page), '/online/77/')
                self.assertIsNone(self.find('Interstellar', 2001, page=page))  # the year is not any of theirs
                self.assertIsNone(self.find('Dune', 2014, page=page))

    def test_a_film_is_found_on_a_card_with_a_rating_and_a_quality_this_code_does_not_know(self):
        self.assertEqual(self.find('Interstellar', 2014, page=NEW_UNKNOWN_PARTS), '/online/5291/')

    def test_a_title_with_a_dash_in_it_and_one_that_starts_with_digits_are_found(self):
        self.assertEqual(self.find('Star Wars: Episode IV - A New Hope', 1977, page=NEW_PARTS), '/online/9/')
        self.assertEqual(self.find('300', 2006, page=NEW_RUN), '/online/300/')
        self.assertEqual(self.find('Star Wars: Episode IV', 1977, page=NEW_PARTS), '/online/9/')  # the part before a dash

    def test_a_film_is_found_by_its_title_and_year(self):
        self.assertEqual(self.find('Interstellar', 2014, 'text/html; charset=utf-8'), '/online/5291/')
        self.assertEqual(self.find('Interstellar', 1999, 'text/html; charset=utf-8'), '/online/77/')

    def test_a_film_is_found_when_the_page_declares_no_charset(self):
        self.assertEqual(self.find('Interstellar', 2014, 'text/html'), '/online/5291/')  # requests reads it as Latin-1

    def test_a_film_the_site_has_no_page_for_is_not_found(self):
        self.assertIsNone(self.find('Dune', 2021, 'text/html'))
        self.assertIsNone(self.find('Dune', 2014, 'text/html'))  # another film of the same year is not it

    def test_a_page_keeps_its_romanian_letters_whatever_its_header_says(self):
        soup = self.plugin._soup(response(SEARCH_PAGE, 'text/html'))
        self.assertEqual(soup.title.get_text(), 'Căutare')


    def test_a_search_that_cannot_be_made_raises_so_the_app_can_say_why(self):
        import requests
        with mock.patch.object(self.plugin._session, 'get', side_effect=requests.ConnectionError('name resolution failed')):
            with self.assertRaises(requests.ConnectionError):
                self.plugin.find('Dune', 2021)
        blocked = response(SEARCH_PAGE, 'text/html')
        blocked.status_code = 403
        with mock.patch.object(self.plugin._session, 'get', return_value=blocked):
            with self.assertRaises(requests.HTTPError):
                self.plugin.find('Dune', 2021)

    def test_the_app_logs_a_failed_search_with_the_name_of_the_plugin_and_goes_on(self):
        import requests
        from facade import rt
        finders = [types.SimpleNamespace(name='sitefilme_com', module=self.plugin),
                   types.SimpleNamespace(name='zz_after', module=types.SimpleNamespace(find=lambda **kw: 'https://after/x'))]
        with mock.patch.object(self.plugin._session, 'get', side_effect=requests.ConnectionError('name resolution failed')), \
                mock.patch.object(rt, '_log') as log:
            self.assertEqual(rt.find_page(finders, {'title': 'Dune', 'type': 'movie', 'year': 2021}), ('zz_after', 'https://after/x'))
        logged = ' '.join(str(call.args[0]) for call in log.call_args_list)
        self.assertIn('sitefilme_com', logged)
        self.assertIn('name resolution failed', logged)

    def test_a_film_the_site_has_no_page_for_is_not_a_failure(self):
        self.assertIsNone(self.find('Dune', 2021))  # a 200 page without the film: None, and nothing raised


if __name__ == '__main__':
    unittest.main()
