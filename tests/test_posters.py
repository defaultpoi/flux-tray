import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from facade import rt


class TestThePosterCache(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        patcher = mock.patch.object(rt, 'POSTER_CACHE_DIR', self.folder / 'posters')
        patcher.start()
        self.addCleanup(patcher.stop)
        rt._memo.clear()

    def save(self, key, data=b'bytes', url='https://image.tmdb.org/t/p/w300/p.jpg'):
        return rt._save_poster_data(data, url, key)

    def test_a_saved_poster_is_found_by_title_and_year_and_is_the_bytes_saved(self):
        path = self.save(rt._make_key('Alien', '1979', 'movie'), b'\x89PNG-bytes')
        self.assertTrue(path.endswith('.jpg'))
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), b'\x89PNG-bytes')
        self.assertEqual(rt.get_cached_poster('Alien (1979)'), path)
        self.assertIsNone(rt.get_cached_poster('Alien (1980)'))
        self.assertIsNone(rt.get_cached_poster('Alien (1979)', media_type='series'))

    def test_it_is_found_by_its_tmdb_id_or_its_imdb_id_before_the_title(self):
        by_tmdb = self.save('tmdb:603', b'a')
        by_imdb = self.save('imdb:tt0133093', b'b')
        self.assertEqual(rt.get_cached_poster('anything', tmdb_id='603'), by_tmdb)
        self.assertEqual(rt.get_cached_poster('anything', imdb_id='tt0133093'), by_imdb)
        self.assertEqual(rt.get_cached_poster('anything', imdb_id='tt0133093', tmdb_id='603'), by_tmdb)
        self.assertIsNone(rt.get_cached_poster('anything', tmdb_id='604'))

    def test_finding_one_never_goes_to_the_network(self):
        with mock.patch('urllib.request.urlopen', side_effect=AssertionError('the network')):
            self.assertIsNone(rt.get_cached_poster('Nothing Cached (2001)'))

    def test_a_poster_that_is_too_large_is_not_kept(self):
        self.assertIsNone(self.save('k', b'x' * (rt.MAX_POSTER_BYTES + 5)))
        self.assertFalse(list(rt.POSTER_CACHE_DIR.glob('*.jpg')) if rt.POSTER_CACHE_DIR.exists() else [])

    def test_a_file_that_is_gone_is_not_found_and_the_extension_follows_the_address(self):
        path = self.save('tmdb:5', url='https://image.tmdb.org/a.png')
        self.assertTrue(path.endswith('.png'))
        self.assertEqual(rt.get_cached_poster('anything', tmdb_id='5'), path)
        os.remove(path)
        self.assertIsNone(rt.get_cached_poster('anything', tmdb_id='5'))

    def test_the_file_of_an_expired_poster_is_deleted_when_the_index_changes(self):
        path = self.save('k1')
        index = rt.POSTER_CACHE_DIR / 'index.json'
        data = json.loads(index.read_text())
        data['k1']['cached_at'] -= (rt.POSTER_CACHE_TTL_DAYS + 1) * 86400
        index.write_text(json.dumps(data))
        self.save('k2', url='https://image.tmdb.org/b.jpg')  # any change to the index sweeps
        self.assertFalse(os.path.exists(path))


if __name__ == '__main__':
    unittest.main()
