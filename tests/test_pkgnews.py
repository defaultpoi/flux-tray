"""pkgnews.py: what the news window adds for a void-packages commit. A script stands in for xbps-query (its answers are
those of the real one, tried on packages made with xbps-create: empty and 0 for a property a package has not, 2 for a
package that is not installed) and a local server for GitHub."""
import functools
import http.server
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

from facade import rt

COMMIT = 'a' * 40
NEWS = '''1.2.1 (2026-12-22)
=====
- Shift-Enter

1.2.0 (2026-03-08)
=====
- Sessions

1.1.5 (2025-03-26)
=====
- Meson
'''
KEEP_A_CHANGELOG = '''# Changelog
The format is based on Keep a Changelog.

| Date | All Changes |
| 2026-12-29 | [0.20.4] |

[0.20.4]: NEWS.md#0204
[0.20.0]: NEWS.md#0200

## [unreleased]
- not yet

## 0.20.4 - 2026-12-29
- new

## 0.20.0 - 2026-05-25
- old
'''


def news(title, commit=COMMIT):
    return {'title': title, 'link': f'https://github.com/void-linux/void-packages/commit/{commit}'}


class TestWhichCommitsNameAPackage(unittest.TestCase):
    def test_updates_new_packages_and_other_commits_of_a_package(self):
        for title, want in (('xfce4-terminal: update to 1.2.1.', ('xfce4-terminal', '1.2.1')),
                            ('vivaldi: update to 8.3.4191.69+1.', ('vivaldi', '8.3.4191.69+1')),
                            ('txr: update to 307, adopt', ('txr', '307')),
                            ('New package: python3-foo-1.2.', ('python3-foo', None)),
                            ('glow: rebuild for go 1.30', ('glow', None))):
            self.assertEqual(rt.package_commit(news(title)), (COMMIT, *want), title)

    def test_what_is_not_one(self):
        self.assertIsNone(rt.package_commit(news('Merge pull request #1')))
        self.assertIsNone(rt.package_commit({'title': 'a: update to 1', 'link': 'https://example.com/a'}))
        self.assertIsNone(rt.package_commit(news('../x: update to 1')))


class TestWhatARowAsksFor(unittest.TestCase):
    def test_a_commit_and_an_update_row(self):
        self.assertEqual(rt.package_of(news('a: update to 1.2.')), (COMMIT, 'a', '1.2'))
        self.assertEqual(rt.package_of({'pkgname': 'a', 'version': '1.2_1'}), (None, 'a', '1.2_1'))

    def test_an_update_saved_without_its_version(self):
        self.assertIsNone(rt.package_of({'pkgname': 'a', 'title': 'Update available for a', 'link': ''}))


class TestWhatAChangelogSaysAboveAVersion(unittest.TestCase):
    def test_everything_above_the_installed_version(self):
        self.assertEqual(rt.changes_since(NEWS, '1.1.5'), '1.2.1 (2026-12-22)\n- Shift-Enter\n\n1.2.0 (2026-03-08)\n- Sessions')

    def test_the_preamble_and_the_links_are_not_part_of_it(self):
        found = rt.changes_since(KEEP_A_CHANGELOG, '0.20.0')
        self.assertEqual(found, '## 0.20.4 - 2026-12-29\n- new')

    def test_headings_of_other_shapes(self):
        for heading in ('mate-terminal 1.2', '### v1.2 (today)', 'Version: 1.2 - 2026', 'libass (1.2)', 'NEW in 1.2',
                        'Changes in version 1.2', 'Changelog for rest-server 1.2'):
            self.assertEqual(rt.changes_since(f'## 1.3\n- x\n{heading}\n- y', '1.2'), '## 1.3\n- x', heading)

    def test_nothing_above_it(self):
        self.assertEqual(rt.changes_since('# Log\nAll notable changes.\n\n## 1.2.1\n- x', '1.2.1'), '')

    def test_a_version_that_is_not_there_or_only_begins_like_it(self):
        self.assertIsNone(rt.changes_since(NEWS, '1.1'))
        self.assertIsNone(rt.changes_since('1.1.5.1\n- x\n1.1.5-rc1\n- y', '1.1.5'))

    def test_a_file_that_runs_oldest_first(self):
        self.assertIsNone(rt.changes_since('## 1.0.0\n- a\n## 1.1.0\n- b\n', '1.1.0'))


class TestWhereTheChangelogIs(unittest.TestCase):
    def test_pages_that_show_a_file_or_a_list_of_releases(self):
        for url, want in (
                ('https://github.com/o/r/releases', 'https://github.com/o/r/releases.atom'),
                ('https://github.com/o/r/releases/tag/v2', 'https://github.com/o/r/releases.atom'),
                ('https://github.com/o/r/blob/main/NEWS.md#top', 'https://raw.githubusercontent.com/o/r/main/NEWS.md'),
                ('https://gitlab.com/o/r/-/blob/main/NEWS', 'https://gitlab.com/o/r/-/raw/main/NEWS'),
                ('https://codeberg.org/o/r/src/branch/main/NEWS', 'https://codeberg.org/o/r/raw/branch/main/NEWS'),
                ('https://example.com/NEWS', 'https://example.com/NEWS')):
            self.assertEqual(rt.changelog_address(url), want)


def atom(*tags):
    entries = ''.join(f'<entry><title>{tag}</title><link href="https://github.com/o/r/releases/tag/{tag}"/>'
                      f'<content type="html">&lt;p&gt;in {tag}&lt;/p&gt;&lt;p&gt;more&lt;/p&gt;</content></entry>'
                      for tag in tags)
    return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'


class TestWhatIsNewInReleases(unittest.TestCase):
    def test_up_to_the_installed_one(self):
        self.assertEqual(rt.releases_since(atom('v2.1.0', 'v2.0.0'), '2.0.0'), ('v2.1.0\nin v2.1.0\nmore', True))

    def test_a_later_fix_of_an_older_line_does_not_end_the_list(self):
        text, reaches = rt.releases_since(atom('v1.9.9', 'v2.1.0', 'v2.0.0'), '2.0.0')
        self.assertEqual((text, reaches), ('v2.1.0\nin v2.1.0\nmore', True))

    def test_a_list_that_does_not_go_back_far_enough(self):
        text, reaches = rt.releases_since(atom('v2.2.0', 'v2.1.0'), '1.0.0')
        self.assertFalse(reaches)
        self.assertIn('in v2.1.0', text)

    def test_the_commit_hash_that_starts_a_line_is_left_out(self):
        lines = ('a3c5bc0 feat: one', '070426c: fix: two', 'ee89cec - nix: three', '* ' + 'f' * 39 + '1 four',
                 'acceded to a request', 'fixed in a3c5bc0 again', 'a3c5bc0')
        feed = atom('v2.0.0').replace('&lt;p&gt;in v2.0.0&lt;/p&gt;&lt;p&gt;more&lt;/p&gt;',
                                      ''.join(f'&lt;p&gt;{line}&lt;/p&gt;' for line in lines))
        self.assertEqual(rt.releases_since(feed, '1.0.0')[0].split('\n')[1:],
                         ['feat: one', 'fix: two', 'nix: three', '* four', 'acceded to a request',
                          'fixed in a3c5bc0 again', 'a3c5bc0'])

    def test_tags_that_name_no_version(self):
        self.assertIsNone(rt.releases_since(atom('nightly'), '1.0.0'))


XBPS_QUERY = '''#!/bin/sh
[ -d "$FAKE_XBPS/$3" ] || exit 2
[ -f "$FAKE_XBPS/$3/$2" ] && cat "$FAKE_XBPS/$3/$2"
exit 0
'''


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class TestTheNoteOfAPackage(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.installed = os.path.join(self.dir, 'installed')
        self.site = os.path.join(self.dir, 'site')
        os.makedirs(self.installed)
        os.makedirs(self.site)
        command = self.write(os.path.join(self.dir, 'xbps-query'), XBPS_QUERY)
        os.chmod(command, 0o755)
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=self.site))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f'http://127.0.0.1:{server.server_port}'
        for patch in (mock.patch.dict(os.environ, {'PATH': self.dir + os.pathsep + os.environ['PATH'],
                                                   'FAKE_XBPS': self.installed}),
                      mock.patch.object(rt, 'PKG_TEMPLATE_URL', self.base + '/{commit}-{name}'),
                      mock.patch.object(rt, 'request_failed')):
            patch.start()
            self.addCleanup(patch.stop)
        rt._page.cache_clear()

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write(text)
        return path

    def install(self, name, version, **properties):
        for prop, value in dict(properties, pkgver=f'{name}-{version}').items():
            self.write(os.path.join(self.installed, name, prop), value + '\n')

    def serve(self, path, text):
        self.write(os.path.join(self.site, path), text)
        return f'{self.base}/{path}'

    def test_an_installed_package_gets_what_is_new_in_its_changelog(self):
        url = self.serve('NEWS', NEWS)
        self.install('term', '1.1.5_1', changelog=url)
        note = rt.package_note(COMMIT, 'term', '1.2.1')
        self.assertEqual((note['heading'], note['link'], note['button']), ('Changes since 1.1.5', url, 'Open changelog'))
        self.assertTrue(note['text'].startswith('1.2.1 (2026-12-22)'))
        self.assertNotIn('Meson', note['text'])

    def test_an_address_that_names_the_version_is_read_for_the_new_one(self):
        url = self.serve('v1.2.1/NEWS', NEWS)
        self.install('term', '1.1.5_1', changelog=url.replace('1.2.1', '1.1.5'))
        self.assertIn('Shift-Enter', rt.package_note(COMMIT, 'term', '1.2.1')['text'])

    def test_already_at_that_version_or_past_it(self):
        self.install('term', '1.2.1_2', changelog=self.base + '/none')
        for new in ('1.2.1', '1.2.0'):
            self.assertEqual(rt.package_note(COMMIT, 'term', new),
                             {'heading': 'You have 1.2.1', 'text': '', 'link': '', 'button': ''})

    def test_installed_with_a_commit_that_brings_no_version(self):
        self.install('term', '1.2.1_2')
        self.assertIsNone(rt.package_note(COMMIT, 'term', None))

    def test_installed_without_a_changelog_shows_its_homepage(self):
        self.install('glow', '2.1.1_1', short_desc=r'A \"nice\" reader', homepage='https://example.com/glow')
        note = rt.package_note(COMMIT, 'glow', '3.0')
        self.assertEqual(note['heading'], 'You have 2.1.1; the package names no changelog')
        self.assertEqual(note['text'], 'A "nice" reader\nhttps://example.com/glow')
        self.assertEqual((note['link'], note['button']), ('https://example.com/glow', 'Open homepage'))

    def test_what_cannot_be_read_says_so_and_can_still_be_opened(self):
        for path, body, said in (('page', '<!DOCTYPE html><p>1.1.5', 'cannot be picked out'),
                                 ('short', '## 1.2.1\n- x', 'cannot be picked out'), (None, '', 'HTTP 404')):
            url = self.serve(path, body) if path else self.base + '/missing'
            self.install('term', '1.1.5_1', changelog=url)
            note = rt.package_note(COMMIT, 'term', '1.2.1')
            self.assertEqual((note['heading'], note['link'], note['button']), ('You have 1.1.5', url, 'Open changelog'))
            self.assertIn(said, note['text'])

    def test_nothing_newer_in_the_file(self):
        self.install('term', '1.1.5_1', changelog=self.serve('old', '## 1.1.5\n- x'))
        self.assertEqual(rt.package_note(COMMIT, 'term', '1.2.1')['heading'], 'The changelog lists nothing newer than 1.1.5')

    def test_a_package_that_is_not_installed_is_described_by_its_template(self):
        self.serve(f'{COMMIT}-rofi', '# Template file\npkgname=rofi\nversion=2.0\nshort_desc="A \\"menu\\""\n'
                                     'homepage="https://example.com/${pkgname}/v${version}"\n')
        note = rt.package_note(COMMIT, 'rofi', '2.0')
        self.assertEqual(note['heading'], 'Not installed')
        self.assertEqual(note['text'], 'A "menu"\nhttps://example.com/rofi/v2.0')
        self.assertEqual((note['link'], note['button']), ('https://example.com/rofi/v2.0', 'Open homepage'))

    def test_an_address_with_another_variable_is_left_out(self):
        self.serve(f'{COMMIT}-x', 'short_desc="X"\nhomepage="$SOURCEFORGE_SITE/x"\n')
        self.assertEqual(rt.package_note(COMMIT, 'x', None), {'heading': 'Not installed', 'text': 'X', 'link': '', 'button': ''})

    def test_a_subject_that_names_no_package_adds_nothing(self):
        self.assertIsNone(rt.package_note(COMMIT, 'srcpkgs', None))

    def test_an_update_row_gets_what_the_update_brings(self):
        url = self.serve('NEWS', NEWS)
        self.install('term', '1.1.5_1', changelog=url)
        note = rt.package_note(None, 'term', '1.2.1_1')
        self.assertEqual(note['heading'], 'Changes since 1.1.5')
        self.assertIn('Shift-Enter', note['text'])

    def test_an_update_that_is_only_a_rebuild_says_so(self):
        self.install('term', '1.2.1_1')
        self.assertEqual(rt.package_note(None, 'term', '1.2.1_2')['heading'],
                         'A rebuild of 1.2.1 (1.2.1_1 \u2192 1.2.1_2): no new version upstream')
        self.assertEqual(rt.package_note(None, 'term', '1.2.1_1')['heading'], 'You have 1.2.1')

    def test_an_update_row_of_a_package_removed_since_adds_nothing(self):
        with mock.patch.object(rt, '_page') as download:  # there is no commit to read a template at
            self.assertIsNone(rt.package_note(None, 'gone', '1.0_1'))
        download.assert_not_called()

    def test_a_click_opens_the_homepage_only_of_a_package_that_is_not_installed(self):
        self.serve(f'{COMMIT}-rofi', 'homepage="https://example.com/rofi"\n')
        item = news('rofi: update to 2.0.')
        self.assertEqual(rt.click_page(item), 'https://example.com/rofi')
        self.install('rofi', '1.9_1')
        self.assertEqual(rt.click_page(item), item['link'])

    def test_a_click_falls_back_to_the_commit_when_there_is_no_homepage_to_open(self):
        self.serve(f'{COMMIT}-x', 'homepage="$SOURCEFORGE_SITE/x"\n')
        for title in ('x: update to 1', 'gone: remove package', 'srcpkgs: orphan packages'):
            self.assertEqual(rt.click_page(news(title)), news(title)['link'], title)
        with mock.patch.object(rt.shutil, 'which', return_value=None):
            self.assertEqual(rt.click_page(news('x: update to 1'))[:19], 'https://github.com/')

    def test_without_xbps_nothing_is_added(self):
        with mock.patch.object(rt.shutil, 'which', return_value=None):
            self.assertIsNone(rt.package_note(COMMIT, 'rofi', '2.0'))


if __name__ == '__main__':
    unittest.main()
