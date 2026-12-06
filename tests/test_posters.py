import json
import os
import shutil
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from facade import rt


class FakeNet:
    """Stands in for urlopen: `routes` is a list of (text that is in the address, reply), a reply being bytes or an
    exception to raise."""

    def __init__(self, *routes):
        self.routes = list(routes)
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        for part, reply in self.routes:
            if part in request.full_url:
                if isinstance(reply, Exception):
                    raise reply
                response = mock.MagicMock()
                response.__enter__.return_value = response
                response.read.side_effect = lambda n=-1, body=reply: body[:n] if n and n > 0 else body
                return response
        raise urllib.error.URLError('no route for ' + request.full_url)


class TestThePosterCache(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        patcher = mock.patch.object(rt, 'POSTER_CACHE_DIR', self.folder / 'posters')
        patcher.start()
        self.addCleanup(patcher.stop)
        rt._memo.clear()

    def net(self, *routes):
        fake = FakeNet(*routes)
        patcher = mock.patch.object(rt.urllib.request, 'urlopen', fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def test_a_poster_is_fetched_once_and_kept_under_the_title_id(self):
        net = self.net(('image.tmdb.org', b'\x89PNG-bytes'))
        path = rt._cache_poster_image('https://image.tmdb.org/t/p/w300/p.jpg', 'movie:a:2000', tmdb_id='603')
        self.assertTrue(path.endswith('.jpg'))
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), b'\x89PNG-bytes')
        self.assertEqual(rt._cache_poster_image('https://image.tmdb.org/t/p/w300/p.jpg', 'movie:b:2000', tmdb_id='603'), path)
        self.assertEqual(len(net.requests), 1)
        self.assertEqual(rt.get_cached_poster('anything', tmdb_id='603'), path)
        self.assertIsNone(rt.get_cached_poster('anything', tmdb_id='604'))
        self.assertEqual(sorted(p.name for p in rt.POSTER_CACHE_DIR.iterdir() if p.name != 'index.json' and p.name != path.rsplit('/', 1)[-1]), [])

    def test_only_http_and_https_addresses_are_fetched(self):
        net = self.net()
        for bad in (None, '', 'N/A', 'file:///etc/passwd', 'ftp://x/p.jpg'):
            self.assertIsNone(rt._cache_poster_image(bad, 'k'), bad)
        self.assertEqual(net.requests, [])

    def test_a_poster_that_is_too_large_or_fails_is_not_kept(self):
        self.net(('big', b'x' * (rt.MAX_POSTER_BYTES + 5)), ('down', urllib.error.URLError('down')))
        self.assertIsNone(rt._cache_poster_image('https://image.tmdb.org/big.jpg', 'k1'))
        self.assertIsNone(rt._cache_poster_image('https://image.tmdb.org/down.jpg', 'k2'))
        self.assertFalse(list(rt.POSTER_CACHE_DIR.glob('*.jpg')) if rt.POSTER_CACHE_DIR.exists() else [])

    def test_the_file_of_an_expired_poster_is_deleted(self):
        self.net(('image.tmdb.org', b'bytes'))
        path = rt._cache_poster_image('https://image.tmdb.org/a.jpg', 'k1')
        index = rt.POSTER_CACHE_DIR / 'index.json'
        data = json.loads(index.read_text())
        data['k1']['cached_at'] -= (rt.POSTER_CACHE_TTL_DAYS + 1) * 86400
        index.write_text(json.dumps(data))
        rt._cache_poster_image('https://image.tmdb.org/b.jpg', 'k2')  # any change to the index sweeps
        self.assertFalse(os.path.exists(path))

    def test_the_poster_is_found_by_title_when_there_is_no_id(self):
        self.net(('image.tmdb.org', b'bytes'))
        path = rt._cache_poster_image('https://image.tmdb.org/a.jpg', 'movie:alien:1979')
        self.assertEqual(rt.get_cached_poster('Alien (1979)'), path)
