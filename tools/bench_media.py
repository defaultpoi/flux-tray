#!/usr/bin/env python3
"""Measures the media module on made-up data, in a temporary HOME (the person's own files are never read or written).
The numbers in docs/MEDIA-PLAN.md come from here. It needs a display and the GTK bindings:

    xvfb-run -a -s '-screen 0 1368x768x24' python3 tools/bench_media.py [popup | big | cancel | library | all]

popup   a popup with 230 Discover rows, 100 Seen, 20 Track, 8 sources: what a rebuild costs, how often config.conf is
        parsed, the memory left behind by 20 rebuilds
big     the same with 1000 episodes in each source: the cost of a download tick and of saving media.json
library the popup with `engine=new` and the same numbers of titles kept in media.db (230 Discover, 100 Seen, 20 Track): what a
        rebuild costs with the accordion closed, what opening it costs, the memory left behind by 20 rebuilds
cancel  a download is cancelled while it runs: does the queue still work afterwards, and is the unfinished file gone?
        (prints `queue wedged: yes/no` and `partial file left: yes/no`; exit status 1 if either is bad)
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORDS = 'Night Dawn River Glass Iron Silent Harbor Ember Paper Crown Orbit Lantern Valley Echo Cobalt'.split()


def seed(home, episodes, engine_new=False):
    """Made-up config, discovery cache, metadata cache, media.json and state.json under `home`."""
    config = os.path.join(home, '.config', 'flux-tray')
    os.makedirs(config)
    os.makedirs(os.path.join(home, 'videos'))
    now, stamp = time.time(), '2026-11-29T10:00:00+00:00'
    cache, meta, seen = {}, {}, []
    for i in range(1, 351):
        imdb = f'tt{1000000 + i}'
        key, kind = f'imdb:{imdb}', 'series' if i % 3 == 0 else 'movie'
        title = f'{WORDS[i % 15]} {WORDS[(i * 7) % 15]} {i}'
        cache[key] = {'key': key, 'title': title, 'type': kind, 'year': '2025', 'tmdb_id': None, 'imdb_id': imdb,
                      'urls': {'imdb_charts': f'https://example.com/title/{imdb}/'}, 'image': f'https://example.com/{imdb}.jpg',
                      'genre': ['Drama', 'Thriller'], 'date': '', 'quality': 'HD' if i % 5 == 0 else None,
                      'first_seen': stamp, 'last_seen': stamp, 'rank': i % 100 + 1, 'rating': 5 + (i % 40) / 10, 'listed': True}
        meta[key] = {'title': title, 'year': '2025', 'imdb_id': imdb, 'imdb_rating': '7.1', 'genre': 'Drama, Thriller',
                     'plot': 'x' * 400, 'actors': 'A B, C D, E F', 'director': 'G H', 'runtime': '112 min',
                     'poster': f'https://example.com/{imdb}.jpg', 'total_episodes': 24, 'cached_at': now}
        if i > 250:
            seen.append(key)
    sources = {}
    for s in range(8):
        url = f'https://example.com/feed{s}.xml' if s < 3 else f'fsonline_one:https://example.com/show-{s}-2024-online-subtitrat'
        eps = [{'id': f'{s}-{e}', 'title': f'Show {s} S01E{e % 99:02d} Title number {e}', 'date': '2026-10-01', 'kind': 'feed',
                'ref': 'x', 'url': 'https://example.com/a.mp4', 'ext': '.mp4', 'subs': [], 'season': 1 + e // 30,
                'episode': e % 30, 'driver': 'feed'} for e in range(episodes)]
        sources[url] = {'title': f'Show {s}', 'episodes': eps, 'known': [e['id'] for e in eps], 'new': [],
                        'watched': [e['id'] for e in eps[:episodes // 2]], 'files': {}, 'last_watched': None, 'resume': {},
                        'remove_at': None, 'baselined': True, 'movie': False, 'paused': False, 'start': None, 'skipped': []}
    watch = {f'imdb:tt{1000001 + w}': {'title': f'Tracked {w}', 'year': '2025', 'type': 'series' if w % 2 else 'movie',
                                      'imdb_id': f'tt{1000001 + w}', 'added': now - w * 100, 'checked': now, 'source': None,
                                      'start': None} for w in range(20)}
    for name, data in (('media_cache.json', cache), ('metadata_cache.json', meta), ('media.json', {'sources': sources, 'watch': watch}),
                       ('state.json', {'unread': [], 'media_discovery_seen': seen})):
        with open(os.path.join(config, name), 'w') as f:
            json.dump(data, f)
    with open(os.path.join(config, 'config.conf'), 'w') as f:
        f.write('[feeds]\nhttps://example.com/news.xml | News\n\n[media]\npath = ~/videos\nahead = 2\n' + ('engine=new\n' if engine_new else '')
                + ''.join(f'https://example.com/feed{s}.xml | Podcast {s} | newest\n' for s in range(3)))


def seed_library():
    """media.db with a trending catalog of 350 titles, 100 of them seen and 20 tracked (so Discover lists 230): in the child,
    where HOME is the made-up one."""
    from flux_tray.constants import MEDIA_DB_FILE
    from flux_tray.db import MIGRATIONS, open_db
    from flux_tray.library import LIBRARY_MIGRATIONS, LibraryStore
    from flux_tray.music import MUSIC_MIGRATIONS
    from flux_tray.podcasts import PODCAST_MIGRATIONS
    db = open_db(MEDIA_DB_FILE, MIGRATIONS + PODCAST_MIGRATIONS + MUSIC_MIGRATIONS + LIBRARY_MIGRATIONS)
    store = LibraryStore(db)
    now = time.time()
    titles = []
    for i in range(1, 351):
        kind = 'tv' if i % 3 == 0 else 'movie'
        titles.append({'key': f'{kind}:{i}', 'type': kind, 'tmdb_id': i, 'title': f'{WORDS[i % 15]} {WORDS[(i * 7) % 15]} {i}',
                       'year': '2025', 'date': '2025-05-05', 'poster': f'/{i}.jpg', 'overview': 'x' * 400,
                       'genre_ids': [18, 53], 'vote': 5 + (i % 40) / 10, 'votes': 1000 + i})
    store.set_genres({18: 'Drama', 53: 'Thriller'}, now)
    store.replace_catalog('trending', 'Trending', titles, now - 100)
    store.replace_catalog('trending', 'Trending', titles[10:] + titles[:10], now)
    for title in titles[250:]:
        store.mark(title['key'], 'seen', now)
    for n, title in enumerate(titles[230:250]):
        store.mark(title['key'], 'track', now - n)
    db.close()


# ---- the child: runs with HOME pointing at the made-up data ------------------

def child(mode):
    import collections
    import gc
    import threading
    import types
    sys.path.insert(0, ROOT)
    import flux_tray.config as config
    from flux_tray.gi_env import GLib, Gtk
    parses = collections.Counter()
    real_read, real_parse = config._read_config_sections, config._parse_config_text

    def counted_read():
        parses['reads'] += 1
        return real_read()

    def counted_parse(text):
        parses['n'] += 1
        return real_parse(text)
    config._read_config_sections, config._parse_config_text = counted_read, counted_parse  # (a reader that imported the name keeps the real one: `reads` undercounts, `n` does not)
    GLib.timeout_add_seconds = GLib.timeout_add = lambda *a, **k: 0  # no check of anything starts by itself
    from flux_tray.app import FluxTray

    def pump(seconds=0.0):
        end = time.time() + seconds
        while True:
            while Gtk.events_pending():
                Gtk.main_iteration()
            if time.time() >= end:
                return
            time.sleep(0.01)

    def rss_mb():
        with open('/proc/self/status') as f:
            return next(int(line.split()[1]) for line in f if line.startswith('VmRSS')) / 1024

    if mode == 'library':
        seed_library()
    app = FluxTray()
    app.probe_connectivity = lambda *a, **k: None  # nothing here asks the network
    app.check_orphans_if_due = lambda *a, **k: None
    pump()

    def timed(label, fn, n):
        parses.clear()
        start = time.perf_counter()
        for _ in range(n):
            fn()
            pump()
        print(f'{label:58s} {(time.perf_counter() - start) / n * 1000:8.1f} ms   config.conf reads per run: '
              f'{parses["reads"] / n:4.1f}, parses: {parses["n"] / n:4.1f}')

    if mode in ('popup', 'big'):
        app.show_popup()
        pump()
        acc = app._media_accordion
        print(f'rows: Discover {len(acc.discover_listbox.get_children())}, Seen {len(acc.dismissed_listbox.get_children())}, '
              f'Track {len(acc.track_listbox.get_children())}, Watch {len(acc.watch_listbox.get_children())}')
        if mode == 'big':
            from flux_tray.state import save_media, MEDIA_FILE
            start = time.perf_counter()
            save_media(app.media)
            print(f'media.json {os.path.getsize(MEDIA_FILE) / 1024:.0f} KB; save_media (the whole file) '
                  f'{(time.perf_counter() - start) * 1000:.1f} ms')
        timed('refresh_list (the popup list, keep_open)', lambda: app.refresh_list(keep_open=True), 5)
        timed('  _refresh_media_accordions (four tabs and podcasts)', app._refresh_media_accordions, 5)
        timed('    Discover tab', acc._refresh_discover_tab, 5)
        timed('    Seen tab', acc._refresh_dismissed_tab, 5)
        timed('    Watch tab', acc._refresh_watch_tab, 5)
        timed('    Track tab', acc._refresh_track_tab, 5)
        timed('_refresh_media_rows (one download tick)', app._refresh_media_rows, 20)
        if mode == 'popup':
            gc.collect()
            before = rss_mb()
            for _ in range(20):
                app.show_popup()
                pump()
            gc.collect()
            pump()
            print(f'20 popup rebuilds: {(rss_mb() - before) * 1024 / 20:.0f} KB of memory kept per rebuild, '
                  f'MediaAccordion objects alive: {sum(1 for o in gc.get_objects() if type(o).__name__ == "MediaAccordion")}')
    elif mode == 'library':
        app.show_popup()
        pump()
        acc = app._media_accordion
        built = lambda: (f'Discover {len(acc.discover_listbox.get_children())}, Seen {len(acc.dismissed_listbox.get_children())}, '  # noqa: E731
                         f'Track {len(acc.track_listbox.get_children())}')
        print(f'{type(acc).__name__}; rows built while it is closed: {built()}; the tabs say '
              f'{[acc._tab_labels[i].get_text() for i in range(4)]}')
        timed('refresh_list, accordion closed (the popup list, keep_open)', lambda: app.refresh_list(keep_open=True), 10)
        acc = app._media_accordion
        timed('  accordion.refresh, closed (counts only)', acc.refresh, 10)
        acc._refresh_discover_tab(), acc._refresh_dismissed_tab(), acc._refresh_track_tab()  # (what opening makes)
        timed('opening it (the rows of Discover, Seen and Track)', lambda: (acc._refresh_discover_tab(), acc._refresh_dismissed_tab(),
                                                                          acc._refresh_track_tab()), 5)
        print(f'rows built when it is open: {built()}')
        timed('    Discover tab', acc._refresh_discover_tab, 5)
        timed('    Seen tab', acc._refresh_dismissed_tab, 5)
        timed('    Track tab', acc._refresh_track_tab, 5)
        gc.collect()
        before = rss_mb()
        for _ in range(20):
            app.show_popup()
            pump()
        gc.collect()
        pump()
        print(f'20 popup rebuilds: {(rss_mb() - before) * 1024 / 20:.0f} KB of memory kept per rebuild, '
              f'LibraryAccordion objects alive: {sum(1 for o in gc.get_objects() if type(o).__name__ == "LibraryAccordion")}')
    elif mode == 'cancel':
        from flux_tray.hls import DownloadCancelled
        from flux_tray.mediasources import Driver
        from flux_tray.state import new_media_entry
        started = threading.Event()
        part = []

        def download(episode, base, progress, cancelled):
            os.makedirs(os.path.dirname(base), exist_ok=True)
            if episode['id'] == 'e2':  # the one queued after the cancelled one: it works, at once
                with open(base + '.mp4', 'wb') as f:
                    f.write(b'x')
                return {'video': base + '.mp4', 'subs': []}
            with open(base + '.mp4.part', 'wb') as f:  # e1: what a download that is cut off leaves
                f.write(b'x' * 100)
            part.append(base + '.mp4.part')
            started.set()
            for i in range(1000):
                if cancelled():
                    raise DownloadCancelled()
                progress(i, 1000)
                time.sleep(0.01)
            raise RuntimeError('was never cancelled')

        fake = types.SimpleNamespace(NAME='fake', ORDER='oldest', matches=lambda s: False, list_episodes=lambda s: ('F', []), download=download)
        app.media_registry._builtins.insert(0, Driver('fake', fake))
        url = 'fake:series-one'
        entry = app.media['sources'].setdefault(url, new_media_entry())
        entry['title'] = 'Fake'
        entry['episodes'] = [{'id': f'e{i}', 'title': f'Fake S01E0{i} T', 'date': '', 'kind': 'x', 'ref': 'x', 'driver': 'fake',
                              'subs': [], 'season': 1, 'episode': i} for i in (1, 2)]
        app._enqueue_media([(url, 'e1')])
        started.wait(5)
        pump(0.3)
        canceller = threading.Thread(target=app._cancel_source_downloads, args=(url,), daemon=True)
        canceller.start()
        canceller.join(8)
        pump(0.5)
        app._enqueue_media([(url, 'e2')])  # a download that would work, queued after the cancelled one
        pump(2.0)
        wedged = 'e2' not in app.media['sources'][url]['files']
        print(f'after the cancel: worker_running={app._media_worker_running}, current={app._media_current}, '
              f'status of the next episode={app.media_status.get((url, "e2"))}')
        left = bool(part) and os.path.exists(part[0])
        print(f'queue wedged: {"yes" if wedged else "no"}')
        print(f'partial file left: {"yes" if left else "no"}')
        return 1 if wedged or left else 0
    return 0


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else 'all'
    if os.environ.get('FLUX_BENCH_CHILD'):
        return child(mode)
    if not os.environ.get('DISPLAY'):
        print('needs a display: xvfb-run -a -s "-screen 0 1368x768x24" python3 tools/bench_media.py', file=sys.stderr)
        return 2
    worst = 0
    for name in (['popup', 'big', 'cancel'] if mode == 'all' else [mode]):
        home = tempfile.mkdtemp(prefix='flux-bench-')
        try:
            seed(home, 1000 if name == 'big' else 40, engine_new=name == 'library')
            print(f'== {name}')
            sys.stdout.flush()
            run = subprocess.run([sys.executable, os.path.abspath(__file__), name],
                                 env={**os.environ, 'HOME': home, 'FLUX_BENCH_CHILD': '1'}, check=False)
            worst = max(worst, run.returncode)
        finally:
            shutil.rmtree(home, ignore_errors=True)
    return worst


if __name__ == '__main__':
    sys.exit(main())
