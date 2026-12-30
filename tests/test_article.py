"""article.py: what a feed sends of an item, which pages are downloaded, the download, and the process that reads the
article out of a page."""
import gzip
import http.server
import importlib.util
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

from facade import rt


class TestWhatTheFeedSends(unittest.TestCase):
    def test_the_longer_of_content_and_summary_a_line_per_block(self):
        entry = {'summary': '<p>Teaser.</p>',
                 'content': [{'value': '<p>First   one.</p><script>no()</script><p>Second<br>line &amp; more.</p>'}]}
        self.assertEqual(rt.entry_preview(entry)[0], 'First one.\n\nSecond\nline & more.')

    def test_preformatted_lines_stay(self):  # a commit message, as GitHub's feed sends it
        entry = {'content': [{'value': '<pre>lib: require ./\n\nReported-By: T</pre>'}]}
        self.assertEqual(rt.entry_preview(entry)[0], 'lib: require ./\n\nReported-By: T')

    def test_a_dropped_block_goes_with_all_in_it_and_what_follows_stays(self):
        block = ('<div class="x donate__instructions"><p><b>Give.</b></p><div><img src="https://a.example/bank.jpg">Account</div>'
                 '<p>At a bank.</p></div>')
        entry = {'content': [{'value': f'<div><p>Story.</p>{block}<p>After.</p></div>'}]}
        self.assertEqual(rt.entry_preview(entry), ('Story.\n\nAfter.', ''))

    def test_a_dropped_block_is_known_by_its_id_too(self):
        entry = {'summary': '<p>Story.</p><div id="bd-support"><p>Support us.</p><a href="https://a.example">Do</a></div><p>After.</p>'}
        self.assertEqual(rt.entry_preview(entry)[0], 'Story.\n\nAfter.')

    def test_biziday_s_photo_credit_goes_whatever_it_names(self):
        for credit in ('<p>Foto: <a href="https://a.example/x">Name</a><span> | </span><a href="https://a.example/">Agency</a></p>',
                       '<p>FOTO:&nbsp;Other Agency</p>'):
            entry = {'link': 'https://www.biziday.ro/a-story/', 'summary': f'<p>Story.</p>{credit}<p>After.</p>'}
            self.assertEqual(rt.entry_preview(entry)[0], 'Story.\n\nAfter.', credit)

    def test_that_line_stays_elsewhere_and_a_long_one_stays_there(self):
        summary = '<p>Foto: Name | Agency</p>'
        for link in ('https://news.example.com/a', 'https://notbiziday.ro/a', None):
            self.assertEqual(rt.entry_preview({'link': link, 'summary': summary})[0], 'Foto: Name | Agency', link)
        long = ('Foto: ' + 'a paragraph of the story ' * 10).strip()
        self.assertEqual(rt.without_photo_credit(long, 'https://biziday.ro/a'), long)

    def test_plain_text_and_nothing(self):
        self.assertEqual(rt.entry_preview({'summary': 'Rezumat: a < b.'}), ('Rezumat: a < b.', ''))
        self.assertEqual(rt.entry_preview({}), ('', ''))

    def test_the_picture_of_g1line_the_feed_s_media_then_the_text(self):
        img = {'summary': '<img src="https://a.example/in-text.jpg">'}
        media = {'media_content': [{'url': 'https://a.example/media.jpg'}], **img}
        self.assertEqual(rt.entry_preview(img)[1], 'https://a.example/in-text.jpg')
        self.assertEqual(rt.entry_preview(media)[1], 'https://a.example/media.jpg')
        self.assertEqual(rt.entry_preview({'image': 'https://a.example/g1.jpg', **media})[1], 'https://a.example/g1.jpg')
        enclosure = {'enclosures': [{'href': 'https://a.example/a.mp3', 'type': 'audio/mpeg'},
                                    {'href': 'https://a.example/e.jpg', 'type': 'image/jpeg'}]}
        self.assertEqual(rt.entry_preview(enclosure)[1], 'https://a.example/e.jpg')

    def test_no_avatar_no_tracking_pixel_no_video_no_local_address(self):
        for entry in ({'media_thumbnail': [{'url': 'https://a.example/u.png', 'width': '30', 'height': '30'}]},
                      {'summary': '<img src="https://a.example/p.gif" width="1" height="1">'},
                      {'media_content': [{'url': 'https://a.example/v.mp4', 'medium': 'video'}]},
                      {'summary': '<img src="file:///etc/x.png">'}):
            self.assertEqual(rt.entry_preview(entry)[1], '', entry)

    def test_one_read_is_keyed_by_item_id(self):
        entries = [{'link': 'https://a.example/1', 'summary': 'One'}, {'link': 'https://a.example/2'}]
        self.assertEqual(rt.entry_previews(entries, 'feed'), ({rt.entry_id(entries[0], 'feed'): 'One'}, {}))


class TestTheArticleOfAPage(unittest.TestCase):
    def test_biziday_s_photo_credit_is_left_out_of_it(self):
        with mock.patch.object(rt, 'download_bytes', return_value=b''), \
                mock.patch.object(rt, 'extract_article', return_value='One.\n\nFoto: Name | Agency\n\nTwo.'):
            self.assertEqual(rt.fetch_article('https://www.biziday.ro/a-story/'), 'One.\n\nTwo.')


class TestWhichPagesAreDownloaded(unittest.TestCase):
    def test_articles(self):
        for link in ('https://news.example.com/2026/a-story', 'https://news.example.com/?p=7', 'http://a.example/index.php?id=2'):
            self.assertTrue(rt.wants_article_page(link), link)

    def test_not_a_front_page_nor_a_site_whose_feed_is_the_text_nor_no_address(self):
        for link in ('https://g1line.ro/index.php', 'https://a.example', 'https://a.example/', 'file:///etc/passwd', '',
                     None, 'https://github.com/o/r/commit/abc', 'https://www.reddit.com/r/x/comments/1/t/'):
            self.assertFalse(rt.wants_article_page(link), link)

    def test_the_page_must_give_more_than_the_feed_did(self):
        long = 'x' * (rt.MIN_ARTICLE_CHARS + 1)
        self.assertEqual(rt.better_article('teaser', long), long)
        self.assertEqual(rt.better_article(long + 'y', long), '')
        self.assertEqual(rt.better_article('', 'Accept our cookies.'), '')


class TestTheHeadlineOfThePage(unittest.TestCase):
    def test_a_first_line_that_is_the_title_again_goes(self):
        article = 'Harbour reopens after the storm\n\nText.'
        for title in ('Harbour reopens after the storm', 'Local: HARBOUR REOPENS after the storm'):
            self.assertEqual(rt.without_headline(article, title), 'Text.')

    def test_any_other_first_line_stays(self):
        for article in ('The first ferries left at nine.\n\nText.', 'Harbour\n\nText.', 'Harbour reopens after the storm'):
            self.assertEqual(rt.without_headline(article, 'Harbour reopens after the storm'), article)


class TestThePictureAPageNames(unittest.TestCase):
    def test_og_image_before_the_others_made_absolute(self):
        page = (b'<html><head><link rel="image_src" href="/l.jpg"><meta name="twitter:image" content="https://a.example/t.jpg">'
                b'<meta property="og:image" content="/og.jpg?w=1&amp;h=2"></head><body></body></html>')
        self.assertEqual(rt.picture_in_page(page, 'https://news.example.com/a/story'), 'https://news.example.com/og.jpg?w=1&h=2')

    def test_twitter_s_or_image_src_when_there_is_no_og(self):
        self.assertEqual(rt.picture_in_page(b'<meta name="twitter:image" content="https://a.example/t.jpg">', 'https://a.example/x'),
                         'https://a.example/t.jpg')
        self.assertEqual(rt.picture_in_page(b'<link rel="image_src" href="l.jpg">', 'https://a.example/x/y'), 'https://a.example/x/l.jpg')

    def test_none_named_and_nothing_but_the_web(self):
        for page in (b'<html><head></head><body><img src="a.jpg"></body></html>', b'<meta property="og:image" content="">',
                     b'<meta property="og:image" content="file:///etc/x.png">', b'<meta charset="utf-8">'):
            self.assertEqual(rt.picture_in_page(page, 'https://a.example/x'), '', page)

    def test_a_page_is_asked_once_also_when_it_fails(self):
        self.addCleanup(rt.page_picture.cache_clear)
        for answer in (b'<meta property="og:image" content="/p.jpg">', rt.ArticleError('no')):
            rt.page_picture.cache_clear()
            with mock.patch.object(rt, 'download_bytes', side_effect=[answer]) as asked:
                first = rt.page_picture('https://a.example/x')
                self.assertEqual(rt.page_picture('https://a.example/x'), first)
            asked.assert_called_once_with('https://a.example/x', rt.PAGE_PICTURE_MAX_BYTES, until=b'</head>')


class Pages(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'<html>' + b'a' * 100
        if self.path == '/long':
            body = b'<html></head>' + b'a' * 200_000
        self.send_response(404 if self.path == '/gone' else 200)
        if self.path == '/gzip':
            self.send_header('Content-Encoding', 'gzip')
            body = gzip.compress(body)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class TestDownloadingAPage(unittest.TestCase):
    """Against a real server on this machine."""

    def setUp(self):
        server = http.server.HTTPServer(('127.0.0.1', 0), Pages)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f'http://127.0.0.1:{server.server_address[1]}'

    def test_it_is_cut_at_the_limit_and_an_unasked_gzip_is_opened(self):
        self.assertEqual(rt.download_bytes(self.base + '/a', 10), b'<html>aaaa')
        self.assertEqual(rt.download_bytes(self.base + '/gzip', 1000), b'<html>' + b'a' * 100)

    def test_it_stops_once_what_was_asked_for_has_come(self):
        body = rt.download_bytes(self.base + '/long', 500_000, until=b'</head>')
        self.assertIn(b'</head>', body)
        self.assertLess(len(body), 40_000)
        self.assertEqual(len(rt.download_bytes(self.base + '/long', 500_000)), 200_013)

    def test_an_address_with_letters_that_are_not_ascii(self):
        self.assertTrue(rt.download_bytes(self.base + '/\u0219tire', 1000))

    def test_a_failed_request_says_why_and_starts_a_connection_check(self):
        with mock.patch.object(rt, 'request_failed') as failed, self.assertRaisesRegex(rt.ArticleError, 'HTTP 404'):
            rt.download_bytes(self.base + '/gone', 1000)
        failed.assert_called_once_with()

    def test_nothing_but_a_web_address_is_opened(self):
        with self.assertRaises(rt.ArticleError):
            rt.download_bytes('file:///etc/hostname', 1000)


class TestReadingTheArticleInAChildProcess(unittest.TestCase):
    """A real child process; `trafilatura` is a stand-in on PYTHONPATH, so this runs where it is not installed."""

    def extract(self, module, page=b'<html></html>'):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        with open(os.path.join(folder, 'trafilatura.py'), 'w') as handle:
            handle.write(module)
        with mock.patch.dict(os.environ, {'PYTHONPATH': folder}), mock.patch.object(rt, 'VENV_PYTHON', folder + '/none'):
            return rt.extract_article(page)

    def test_its_paragraphs_come_back_and_comments_are_not_asked_for(self):
        module = ('def extract(page, include_comments=True, prune_xpath=None):\n'
                  '    return f"{page.decode()}\\n \\nDou\\u0103 {include_comments}"\n')
        self.assertEqual(self.extract(module, b'Unu'), 'Unu\n\nDou\u0103 False')

    def test_nothing_found(self):
        self.assertEqual(self.extract('def extract(page, include_comments=True, prune_xpath=None):\n    return None\n'), '')

    def test_not_installed(self):
        with self.assertRaisesRegex(rt.ArticleError, 'needs trafilatura'):
            self.extract('raise ImportError("no")\n')

    def test_it_crashed(self):
        with mock.patch.object(rt, '_log') as log, self.assertRaisesRegex(rt.ArticleError, 'could not be read'):
            self.extract('def extract(page, include_comments=True, prune_xpath=None):\n    raise ValueError("bad page")\n')
        self.assertIn('bad page', log.call_args[0][0])

    def test_the_venv_of_the_readme_is_the_python_used_when_it_is_there(self):
        with mock.patch.object(rt, 'VENV_PYTHON', '/bin/true'), mock.patch.object(rt.subprocess, 'run') as run:
            run.return_value = mock.Mock(returncode=0, stdout=b'')
            rt.extract_article(b'')
        self.assertEqual(run.call_args[0][0][0], '/bin/true')

    def test_the_dropped_blocks_are_named_to_trafilatura(self):
        module = 'def extract(page, include_comments=True, prune_xpath=None):\n    return " ".join(prune_xpath)\n'
        named = self.extract(module)
        self.assertIn('donate__instructions', named)
        self.assertIn('bd-support', named)

    @unittest.skipUnless(importlib.util.find_spec('trafilatura'), 'trafilatura is not installed')
    def test_the_real_trafilatura(self):
        story = ''.join(f'<p>Paragraph {n} of the story says something about the river and the town.</p>' for n in range(8))
        appeal = ('<div class="donate__instructions"><p>Readers, support a free press with a donation today.</p></div>'
                  '<div id="bd-support"><p>Our team took no government money, so help the newsroom.</p></div>')
        page = f'<html><body><nav><a href="/">Home</a></nav><article><h1>River</h1>{story}{appeal}</article></body></html>'
        with mock.patch.object(rt, 'VENV_PYTHON', '/nonexistent'):
            text = rt.extract_article(page.encode())
        self.assertIn('Paragraph 0 of the story', text)
        self.assertIn('Paragraph 7 of the story', text)
        self.assertNotIn('Home', text)
        self.assertNotIn('donation', text)
        self.assertNotIn('newsroom', text)


if __name__ == '__main__':
    unittest.main()
