"""Tests for the sitefilme_com plugin: finding a film on a search page, whatever charset the page is served with."""

import importlib.util
import os
import sys
import unittest
from unittest import mock

HAVE_PLUGIN_DEPENDENCIES = all(importlib.util.find_spec(name) for name in ('requests', 'bs4'))

SEARCH_PAGE = ('<html><head><title>Căutare</title></head><body>'
               '<a href="/online/5291/">IMDb8.7Interstellar – Interstelar (2014)2014Sci-Fi</a>'
               '<a href="/online/77/">IMDb6.1Interstellar – Alt film (1999)1999Drama</a>'
               '<a href="/despre">Despre</a></body></html>')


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

    def find(self, title, year, content_type):
        with mock.patch.object(self.plugin._session, 'get', return_value=response(SEARCH_PAGE, content_type)):
            return self.plugin.find(title, year)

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


if __name__ == '__main__':
    unittest.main()
