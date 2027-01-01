"""What the window beside the popup adds for a void-packages commit or a row of Updates available: for an installed
package, what its changelog says above the installed version; for any other, its description and homepage. No GTK.

xbps itself has the changelog address, homepage and description of an installed package (so subpackages count by their
own names); for one that is not installed they are read from the template at the commit."""

import functools
import re
import shlex
import shutil
import urllib.error

import feedparser

from .article import ITEM_TEXT_MAX_CHARS, ArticleError, download_bytes, entry_preview
from .links import is_web_url
from .updates import get_installed_property, get_installed_version

PKG_PAGE_MAX_BYTES = 1_000_000  # of a changelog; the newest entries come first, so a cut one still serves
PKG_TEMPLATE_URL = 'https://raw.githubusercontent.com/void-linux/void-packages/{commit}/srcpkgs/{name}/template'

_PKG_COMMIT_LINK = re.compile(r'https://github\.com/void-linux/void-packages/commit/([0-9a-f]{40})')
_PKG_NEW = re.compile(r'New package: ([A-Za-z0-9][\w.+-]*)-\d[^\s-]*')
_PKG_SUBJECT = re.compile(r'([A-Za-z0-9][\w.+-]*): (.*)')
_PKG_UPDATE = re.compile(r'[Uu]pdate to (?:version )?v?(\d[^\s,;]*)')
# what may stand before the version in a changelog's heading: Markdown or wiki marks, then a word or a phrase
_PKG_HEADING = (r'(?:#{1,6}\s*|=+\s+|\*+\s+)?(?:(?i:version:?|release|changes (?:in|for|with)(?: version)?|overview of '
                r'changes in|changelog for|new in|news (?:in|for))\s+)?(?:[A-Za-z][\w+.\-]*?[ -])??[\[(]?[Vv]?')
# not shown: the line under (or over) a heading, and a Markdown link's definition
_PKG_NOISE = re.compile(r'\s*[=\-~^*#]{3,}\s*|\[[^\]]+\]:\s+\S+\s*')
# the commit hash that starts a line of release notes: "1a2b3c4 ...", "1a2b3c4: ..." or "1a2b3c4 - ..."
_PKG_HASH = re.compile(r'^([ \t]*(?:[-*\u2022][ \t]+)?)(?=[0-9a-f]*\d)[0-9a-f]{7,40}(?::|[ \t]+[-\u2013])?[ \t]+', re.MULTILINE)


def package_commit(item):
    """(commit, package, the version an update brings or None) for a news item that is a void-packages commit naming a
    package, else None."""
    link = _PKG_COMMIT_LINK.fullmatch(item.get('link') or '')
    title = item.get('title') or ''
    new_package = _PKG_NEW.match(title)
    subject = new_package or _PKG_SUBJECT.match(title)
    if not (link and subject):
        return None
    update = None if new_package else _PKG_UPDATE.match(subject.group(2))
    return link.group(1), subject.group(1), update.group(1).rstrip('.:') if update else None


def package_of(item):
    """What package_note is asked for a row, (commit, package, new version), else None. A row of Updates available has
    no commit, and its version carries the revision; one saved before the versions were kept has none."""
    if item.get('pkgname'):
        return (None, item['pkgname'], item['version']) if item.get('version') else None
    return package_commit(item)


def _older(one, other):
    """Whether `one` is a lower version than `other`; False when they are not both plain numbers."""
    try:
        return tuple(map(int, one.split('.'))) < tuple(map(int, other.split('.')))
    except ValueError:
        return False


def _number_like(version):
    return r'\d+(?:\.\d+)+' if '.' in version else r'\d+'


def changes_since(text, version):
    """What a changelog, newest first, says above the heading of `version`, from its first heading on: '' when nothing
    is above it, None when there is no such heading or the file runs oldest first."""
    own = re.compile(_PKG_HEADING + re.escape(version) + r'(?![.\-]?\w|\]:)')  # "[1.2]: url" is no heading
    any_heading = re.compile(_PKG_HEADING + f'({_number_like(version)})' + r'(?![\d.]*\]:)')
    lines = text.splitlines()
    first = None  # (line number, version) of the first heading
    for at, line in enumerate(lines):
        if first is None:
            found = any_heading.match(line)
            if found:
                first = at, found.group(1)
        if own.match(line):
            if first and _older(first[1], version):
                return None
            above = lines[first[0]:at] if first else []
            return '\n'.join(kept for kept in above if not _PKG_NOISE.fullmatch(kept)).strip()
    return None


def releases_since(feed, version):
    """(text, whether the list reaches back to `version`) of the releases newer than it in a GitHub releases.atom, None
    if its tags name no versions."""
    number = re.compile(rf'(?<![\d.]){_number_like(version)}$')
    newer, reaches, named = [], False, False
    for entry in feedparser.parse(feed).entries:
        found = number.search(entry.get('link', '').rsplit('/', 1)[-1])
        named = named or bool(found)
        if found and found.group() == version:
            return '\n\n'.join(newer), True
        if found and _older(found.group(), version):
            reaches = True  # a fix of an older line, released later, does not end the list
        else:
            body = re.sub(r'\n{2,}', '\n', entry_preview(entry)[0])  # a blank line only between releases
            body = _PKG_HASH.sub(r'\1', body)
            newer.append(f"{entry.get('title', '')}\n{body}".strip())
    return ('\n\n'.join(newer), reaches) if named else None


def changelog_address(url):
    """Where the text of the changelog at `url` is read: the feed of a page of releases, the raw file behind a page that
    shows one, else `url`."""
    releases = re.match(r'(https://github\.com/[^/]+/[^/]+/releases)(?:[/?#]|$)', url)
    if releases:
        return releases.group(1) + '.atom'
    url = url.split('#')[0]
    url = re.sub(r'^https://github\.com/([^/]+/[^/]+)/blob/', r'https://raw.githubusercontent.com/\1/', url)
    url = url.replace('/-/blob/', '/-/raw/')
    return re.sub(r'^(https://codeberg\.org/[^/]+/[^/]+)/src/', r'\1/raw/', url)


@functools.lru_cache(maxsize=8)
def _page(url):
    """The text at `url`, kept while the app runs; a failure raises ArticleError and is not kept."""
    return download_bytes(url, PKG_PAGE_MAX_BYTES).decode('utf-8', 'replace')


def _pkg_note(heading, text='', link='', button=''):
    return {'heading': heading, 'text': text[:ITEM_TEXT_MAX_CHARS], 'link': link, 'button': button}


def _about(heading, description, homepage):
    return _pkg_note(heading, '\n'.join(filter(None, (description, homepage))), homepage,
                 'Open homepage' if homepage else '')


def _template_value(template, name):
    line = re.search(rf'^{name}=(.*)$', template, re.MULTILINE)
    try:
        return shlex.split(line.group(1), comments=True)[0] if line else ''
    except (ValueError, IndexError):
        return ''


def _about_from_template(commit, name):
    try:
        template = _page(PKG_TEMPLATE_URL.format(commit=commit, name=name))
    except ArticleError as error:
        cause = error.__cause__
        if isinstance(cause, urllib.error.HTTPError) and cause.code == 404:
            return None  # "srcpkgs: ..." and the like name no package, and a removed one has no template
        return _pkg_note('Not installed', str(error))
    known = {'pkgname': name, 'version': _template_value(template, 'version')}
    homepage = re.sub(r'\$\{?(pkgname|version)\}?', lambda m: known[m.group(1)], _template_value(template, 'homepage'))
    return _about('Not installed', _template_value(template, 'short_desc'), '' if '$' in homepage else homepage)


def _changes(url, installed, new):
    if '.' in installed:
        url = url.replace(installed, new)  # an address that names the version: the new one's file

    def unread(heading, why=''):
        return _pkg_note(heading, why, url, 'Open changelog')

    address = changelog_address(url)
    try:
        page = _page(address)
    except ArticleError as error:
        return unread(f'You have {installed}', str(error))
    text, heading = None, f'Changes since {installed}'
    if address.endswith('.atom'):
        found = releases_since(page, installed)
        if found:
            text, reaches = found
            if not reaches:
                heading += ' (the latest releases only; there may be more)'
    elif not page.lstrip()[:15].lower().startswith(('<!doctype', '<html')):
        text = changes_since(page, installed)
    if text is None:
        return unread(f'You have {installed}', 'What is newer cannot be picked out of the changelog.')
    if not text:
        return unread(f'The changelog lists nothing newer than {installed}')
    return _pkg_note(heading, text, url, 'Open changelog')


def click_page(item):
    """The address a left click opens for a void-packages commit naming a package: its homepage when it is not
    installed, else (or when there is none to be had) the commit's own page. Runs xbps-query and may download: for a
    worker thread."""
    commit, name, _new = package_commit(item)
    if shutil.which('xbps-query') and get_installed_version(name) is None:
        about = _about_from_template(commit, name)
        if about and is_web_url(about['link']):
            return about['link']
    return item['link']


def package_note(commit, name, new):
    """What the window adds for a commit of `name`, or with no commit for its update to `new`: {'heading', 'text', 'link', 'button'} ('' for what there is none
    of), or None for nothing. Runs xbps-query and may download: for a worker thread."""
    if not shutil.which('xbps-query'):
        return None
    pkgver = get_installed_version(name)
    if pkgver is None:
        return _about_from_template(commit, name) if commit else None
    if new is None:
        return None  # installed, and the commit brings no new version
    have = pkgver.removeprefix(name + '-')
    installed = re.sub(r'_\d+$', '', have)
    if not commit:
        if new != have and re.sub(r'_\d+$', '', new) == installed:
            return _pkg_note(f'A rebuild of {installed} ({have} \u2192 {new}): no new version upstream')
        new = re.sub(r'_\d+$', '', new)
    if installed == new or _older(new, installed):
        return _pkg_note(f'You have {installed}')
    url = get_installed_property(name, 'changelog')
    if url:
        return _changes(url, installed, new)
    description = re.sub(r'\\(["\\])', r'\1', get_installed_property(name, 'short_desc') or '')  # xbps escapes quotes
    return _about(f'You have {installed}; the package names no changelog', description,
                  get_installed_property(name, 'homepage') or '')
