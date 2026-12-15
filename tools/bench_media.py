#!/usr/bin/env python3
"""Measures the media module on made-up data, in a temporary HOME (the person's own files are never read or written).
The numbers in docs/MEDIA-PLAN.md come from here. It needs a display and the GTK bindings:

    xvfb-run -a -s '-screen 0 1368x768x24' python3 tools/bench_media.py

The popup with the library's titles kept in media.db (230 Discover, 100 Seen, 20 Track): what a rebuild costs with the
accordion closed, what opening it costs, the memory left behind by 20 rebuilds. (The modes of the old media code, which
measured media.json and the discovery cache, went with them.)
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


def seed(home):
    """A made-up config.conf and an empty state.json under `home`."""
    config = os.path.join(home, '.config', 'flux-tray')
    os.makedirs(config)
    os.makedirs(os.path.join(home, 'videos'))
    with open(os.path.join(config, 'state.json'), 'w') as f:
        json.dump({'unread': []}, f)
    with open(os.path.join(config, 'config.conf'), 'w') as f:
        f.write('[feeds]\nhttps://example.com/news.xml | News\n\n[movies]\npath = ~/videos\nahead = 2\n')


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

def child():
    import collections
    import gc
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
    return 0


def main():
    if os.environ.get('FLUX_BENCH_CHILD'):
        return child()
    if not os.environ.get('DISPLAY'):
        print('needs a display: xvfb-run -a -s "-screen 0 1368x768x24" python3 tools/bench_media.py', file=sys.stderr)
        return 2
    home = tempfile.mkdtemp(prefix='flux-bench-')
    try:
        seed(home)
        sys.stdout.flush()
        run = subprocess.run([sys.executable, os.path.abspath(__file__)], env={**os.environ, 'HOME': home, 'FLUX_BENCH_CHILD': '1'},
                             check=False)
        return run.returncode
    finally:
        shutil.rmtree(home, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
