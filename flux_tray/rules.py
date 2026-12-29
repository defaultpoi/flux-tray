"""Feed items: ids, ages, mute rules, highlight words and tooltip details."""

import calendar
import fnmatch
import hashlib
import re
import time as time_module
import urllib.parse
import urllib.request

from .config import _edit_config_section, _read_config_sections
from .state import SEEN_RETENTION_SECONDS
from .textutil import _fold_text


def parse_mute_rules(text):
    """'category=sports,golf; author=Some Name' -> [('category', 'sports'),
    ('category', 'golf'), ('author', 'some name')] (field lowercased, patterns
    folded). A comma lists alternatives for one field (write \\, for a literal
    comma); pieces without '=' or with an empty side are ignored."""
    rules = []
    for piece in (text or '').split(';'):
        field, sep, values = piece.partition('=')
        field = field.strip().lower()
        if not (sep and field):
            continue
        for value in re.split(r'(?<!\\),', values):
            pattern = _fold_text(value.replace('\\,', ','))
            if pattern:
                rules.append((field, pattern))
    return rules


FEED_MUTE_COLUMN = 3  # [feeds] lines: URL | name | interval | mute rules | read-later rules
FEED_READLATER_COLUMN = 4


def _load_feed_rules(column):
    rules = {}
    for line in _read_config_sections()['feeds']:
        parts = [p.strip() for p in line.split('|')]
        if len(parts) > column and parts[column]:
            parsed = parse_mute_rules(parts[column])
            if parsed:
                rules.setdefault(parts[0], []).extend(parsed)
    return rules


def load_feed_mute_rules():
    """{feed url: [(field, pattern), ...]} from the fourth field of [feeds] lines."""
    return _load_feed_rules(FEED_MUTE_COLUMN)


def load_feed_readlater_rules():
    """The same from the fifth field: items matching one go straight to Read later."""
    return _load_feed_rules(FEED_READLATER_COLUMN)


# A rule's field name -> the feedparser entry keys it reads ('category' is how
# RSS calls what feedparser exposes as `tags`).
MUTE_FIELD_KEYS = {
    'category': ('tags',), 'categories': ('tags',), 'tag': ('tags',), 'tags': ('tags',),
    'author': ('author', 'authors'), 'summary': ('summary',), 'description': ('summary',),
}


_VALUE_KEYS = ('term', 'label', 'name', 'value', 'href')


def _flatten_field_values(value):
    if value is None:
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, (int, float)):
        yield str(value)
    elif isinstance(value, dict):
        for key in _VALUE_KEYS:
            if value.get(key):
                yield str(value[key])
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _flatten_field_values(item)


def entry_field_values(entry, field):
    """Every string value the entry has for `field` (a feed with several
    <category> elements gives several)."""
    values = []
    for key in MUTE_FIELD_KEYS.get(field, (field,)):
        values.extend(_flatten_field_values(entry.get(key)))
    return values


def entry_matches_mute_rules(entry, rules):
    """True if ANY rule matches: any one of the field's values equals the
    pattern (glob wildcards * and ?, case and accents ignored)."""
    for field, pattern in rules:
        for value in entry_field_values(entry, field):
            if fnmatch.fnmatchcase(_fold_text(value), pattern):
                return True
    return False


def title_is_highlighted(title, words):
    """True if the title contains one of `words` as a whole word/phrase."""
    folded = _fold_text(title)
    return any(re.search(r'(?<!\w)' + re.escape(word) + r'(?!\w)', folded) for word in words)


def item_is_highlighted(item, words):
    """True when the item's title, or any of its categories, contains one of
    `words` as a whole word/phrase (see title_is_highlighted)."""
    if title_is_highlighted(item.get('title', ''), words):
        return True
    return any(title_is_highlighted(term, words) for term in entry_tag_terms(item))


def feed_source_url(feed_url, feed_links):
    """The website a feed belongs to: the link the feed itself declares, else
    the feed address's own origin (https://host/)."""
    link = (feed_links or {}).get(feed_url)
    if isinstance(link, str) and link.startswith(('http://', 'https://')):
        return link
    parts = urllib.parse.urlsplit(feed_url)
    return f'{parts.scheme}://{parts.netloc}/' if parts.scheme and parts.netloc else feed_url


FEED_TERMS_LIMIT = 40  # categories / authors listed in the right-click menu


def entry_tag_terms(entry):
    """The item's category names, in feed order, without repeats."""
    terms, seen = [], set()
    for tag in entry.get('tags') or []:
        term = (tag.get('term') if isinstance(tag, dict) else tag)
        if isinstance(term, str) and term.strip() and term.strip().casefold() not in seen:
            seen.add(term.strip().casefold())
            terms.append(term.strip())
    return terms


def entry_author_name(entry):
    author = entry.get('author')
    return author.strip() if isinstance(author, str) else ''


def group_unread_by_feed(items, feed_urls):
    """[(feed_url, [items])] for the popup's feed sections. The sections follow the order
    of the feeds in config.conf (`feed_urls`), so it never depends on which items happen
    to be unread: marking the newest item of a feed read must not move that feed below
    another. Feeds that are not in the config (one removed since) come after, in the
    order they first appear. Inside a section the items keep their order, newest first."""
    rank = {}
    for position, url in enumerate(feed_urls):
        rank.setdefault(url, position)
    groups = {}
    for item in items:
        groups.setdefault(item.get('feed_url', ''), []).append(item)
    # sorted() is stable, so feeds with the same rank (all unknown ones) keep their first-seen order
    return sorted(groups.items(), key=lambda group: rank.get(group[0], len(rank)))


def count_feed_terms(entries):
    """{'category': [[term, n], ...], 'author': [[name, n], ...]} over the
    given items (feed entries or stored unread items), most common first
    (capped), for the feed menu."""
    categories, authors = {}, {}
    for entry in entries:
        for term in entry_tag_terms(entry):
            categories[term] = categories.get(term, 0) + 1
        author = entry_author_name(entry)
        if author:
            authors[author] = authors.get(author, 0) + 1

    def top(counter):
        return [[k, v] for k, v in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0].casefold()))[:FEED_TERMS_LIMIT]]
    return {'category': top(categories), 'author': top(authors)}


def item_detail_text(item):
    """The category / author lines of a news item, shown in the window beside the popup ('' if the
    item has none stored)."""
    lines = []
    tags = [t for t in item.get('tags') or [] if isinstance(t, str)]
    if tags:
        lines.append('Categories: ' + ', '.join(tags))
    if item.get('author'):
        lines.append('Author: ' + str(item['author']))
    return '\n'.join(lines)


def item_summary(summaries, item):
    """What a feed gave for `item` when it last listed it ('' if nothing): `summaries` is {feed url: {item id: text}},
    its text or its picture's address, kept in memory and not in state.json."""
    text = ((summaries or {}).get(item.get('feed_url')) or {}).get(item.get('id'))
    return text if isinstance(text, str) else ''


def escape_mute_value(value):
    """`value` as a mute-rule pattern that matches exactly that text: glob
    characters are bracketed, commas escaped, and the two separators of the
    config syntax (; and |) become the single-character wildcard."""
    out = []
    for ch in str(value).strip():
        if ch in '*?[':
            out.append(f'[{ch}]')
        elif ch == ',':
            out.append('\\,')
        elif ch in ';|':
            out.append('?')
        else:
            out.append(ch)
    return ''.join(out)


def add_feed_mute_rule(feed_url, field, value):
    """Adds 'field=value' to the mute rules (fourth field) of feed_url's line
    in [feeds]; see _add_feed_rule."""
    return _add_feed_rule(feed_url, field, value, FEED_MUTE_COLUMN)


def add_feed_readlater_rule(feed_url, field, value):
    """The same for the read-later rules, the fifth field of the line."""
    return _add_feed_rule(feed_url, field, value, FEED_READLATER_COLUMN)


def _add_feed_rule(feed_url, field, value, column):
    """Adds 'field=value' to the rules in field number `column` of feed_url's
    line in [feeds]. If the line already has a rule for that field the value
    joins it ('category=a, b'); otherwise a new 'field=value' rule is appended.
    True if something was added, False if the feed line wasn't found or the
    value was already there."""
    escaped = escape_mute_value(value)
    wanted = _fold_text(escaped)
    result = {'added': False}

    def merge(rules_text):
        pieces = rules_text.split(';')
        for index, piece in enumerate(pieces):
            name, sep, _values = piece.partition('=')
            if sep and name.strip().lower() == field:
                if wanted in [pattern for _f, pattern in parse_mute_rules(piece)]:
                    return None  # already there
                pieces[index] = f'{piece.rstrip()}, {escaped}'
                return ';'.join(pieces)
        return f'{rules_text.strip()}; {field}={escaped}' if rules_text.strip() else f'{field}={escaped}'

    def transform(section):
        out = []
        for line in section:
            stripped = line.strip()
            parts = stripped.split('|') if stripped and not stripped.startswith('#') else None
            if parts is None or parts[0].strip() != feed_url or result['added']:
                out.append(line)
                continue
            parts += [''] * (column + 1 - len(parts))
            merged = merge(parts[column])
            if merged is None:
                out.append(line)
                continue
            parts[column] = merged
            out.append('|'.join(parts) + '\n')
            result['added'] = True
        return out
    _edit_config_section('feeds', transform)
    return result['added']


def unread_feed_terms(unread, feed_url):
    """Category / author counts over the feed's items that are still unread."""
    return count_feed_terms([item for item in unread if item.get('feed_url') == feed_url])


def is_muted(title, mute_phrases):
    """True when the title contains any phrase, ignoring case and accents (the
    same folding the per-feed mute rules use). A phrase that folds to nothing
    would match every title, so it never mutes."""
    folded_title = _fold_text(title)
    return any(folded and folded in folded_title for folded in map(_fold_text, mute_phrases))


def entry_id(entry, feed_url):
    """A stable id for entries with a real id/link. Entries lacking both
    (the fallback: title+published) are hashed together with feed_url, so the
    same title+date on two different feeds doesn't collide."""
    raw = entry.get('id') or entry.get('link')
    if raw:
        return hashlib.sha1(raw.encode('utf-8', 'ignore')).hexdigest()
    fallback = feed_url + '\x00' + entry.get('title', '') + entry.get('published', '')
    return hashlib.sha1(fallback.encode('utf-8', 'ignore')).hexdigest()


def entry_age_seconds(entry):
    """Returns seconds since publish/update time, or None if no date info available."""
    parsed = entry.get('published_parsed') or entry.get('updated_parsed')
    if not parsed:
        return None
    try:
        entry_time = calendar.timegm(parsed)
        return time_module.time() - entry_time
    except Exception:
        return None


def entry_updated_timestamp(entry):
    """Returns the updated_parsed timestamp as epoch seconds, or None if not available."""
    parsed = entry.get('updated_parsed')
    if not parsed:
        return None
    try:
        return calendar.timegm(parsed)
    except (TypeError, ValueError, OverflowError):
        return None


FEED_RETRY_SECONDS = 120  # retry a feed this soon after a failed fetch (instead of a full interval)


MAX_ITEM_AGE_SECONDS = 24 * 3600  # ignore entries older than this on first sight


def feeds_due(feeds, last_checked, now, force=False):
    """[(url, interval_seconds)] of the feeds to fetch now: every one when forced,
    otherwise those not checked for a full interval (a feed never checked is due)."""
    return [(url, interval) for url, _name, interval in feeds
            if force or (now - last_checked.get(url, 0)) >= interval]


def failed_fetch_checked_at(now, interval_seconds):
    """The 'last checked' time to record for a feed whose fetch failed, so that it is
    due again in FEED_RETRY_SECONDS (or sooner, for an interval shorter than that)."""
    return now - interval_seconds + min(interval_seconds, FEED_RETRY_SECONDS)


UPDATE_REANNOUNCE_SECONDS = 3600  # an entry that is updated again is announced again at most this often


def keep_listed(seen, eid, now):
    """An entry that its feed still lists is not forgotten: a record is pruned by age (state.merge_feed_check), and a
    forgotten entry with no date would come back as new."""
    record = seen.get(eid)
    if record and now - record.get('seen_at', 0) > SEEN_RETENTION_SECONDS / 2:
        seen[eid] = {**record, 'seen_at': now}


def items_from_entries(entries, feed_url, seen, mute_phrases, mute_rules, later_rules):
    """Turns the entries of one fetched feed into (new_items, later_items, newly_seen_ids).

    `seen` is {entry id: {'seen_at': when first seen (moved on while its feed lists it, see `keep_listed`),
    'updated': the entry's updated time when last looked at (None if it has none), 'announced_at': when it was last
    announced as updated (absent until then)}}, and is changed in place, so a second feed in the same round
    sees it too. An entry in it is skipped, with two exceptions: its 'updated' time is noted
    when this is the first time it has one (no announcement: there is nothing to compare
    with), and an entry whose updated time has moved on becomes an item again, marked
    'live', unless it was announced less than UPDATE_REANNOUNCE_SECONDS ago (a feed that
    stamps every entry with the time of its fetch would otherwise announce them all at every
    check). An entry counts as seen, but is not surfaced, when it matches a mute phrase or
    rule or is older than MAX_ITEM_AGE_SECONDS. What is left goes to later_items when a
    read-later rule matches it (no badge, sound or popup for those), otherwise to
    new_items."""
    new_items, later_items, newly_seen_ids = [], [], set()
    now = time_module.time()
    for entry in entries:
        eid = entry_id(entry, feed_url)
        updated = entry_updated_timestamp(entry)
        record = seen.get(eid)
        is_update = False
        if record is None:
            seen[eid] = {'seen_at': now, 'updated': updated}
        else:
            stored = record.get('updated')
            if updated is None or (stored is not None and updated <= stored):
                keep_listed(seen, eid, now)
                continue
            if stored is None:
                seen[eid] = {**record, 'updated': updated}
                continue
            last = record.get('announced_at', record.get('seen_at', 0))
            if now - last < UPDATE_REANNOUNCE_SECONDS:
                seen[eid] = {**record, 'updated': updated}  # noted, not announced
                continue
            seen[eid] = {**record, 'updated': updated, 'announced_at': now}
            is_update = True
        newly_seen_ids.add(eid)
        title = entry.get('title', '(untitled)')
        if is_muted(title, mute_phrases) or entry_matches_mute_rules(entry, mute_rules):
            continue  # matches mute filters: counts as seen, is not surfaced
        age = entry_age_seconds(entry)
        if age is not None and age > MAX_ITEM_AGE_SECONDS:
            continue  # too old: counts as seen, is not surfaced
        item = {
            'id': eid,
            'title': title,
            'link': entry.get('link', ''),
            'feed_url': feed_url,
            'pkg_match': None,
        }
        if is_update:
            item['live'] = True
        tags, author = entry_tag_terms(entry), entry_author_name(entry)
        if tags:
            item['tags'] = tags
        if author:
            item['author'] = author
        if entry_matches_mute_rules(entry, later_rules):
            later_items.append(item)
        else:
            new_items.append(item)
    return new_items, later_items, newly_seen_ids
