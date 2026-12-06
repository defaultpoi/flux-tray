"""Builds the real popup from fixed data and prints its widget tree as JSON.

Usage: render_popup.py full|quiet|media_menu|media_removed|podcast_notice|music|library|weather_alerts. `full` shows every
section; `quiet` has only a saved item, so the popup says there is nothing unread;
`media_menu` has a podcast with an episode left, a series and a film that are all
watched, and prints the right-click menu of each of their rows; `podcast_notice`
has a podcast line left in [media], where nothing reads it any more, and shows
the notice the Podcasts accordion puts at its top; `music` has playlists (a folder, a YouTube playlist, a radio, one that
cannot be read) and a saved song, and prints the Music accordion closed, with Saved and a playlist open, and offline;
`library` has `engine=new` and what the library keeps (a catalog, two
tracked titles, a seen one) and prints the Media accordion closed and open, the hover of a film and of a show, and the notice
row; `media_removed`
presses "Remove all 2 fully watched" in the series' menu and prints what is left
(the popup, config.conf, the sources in media.json); `weather_alerts` has a forecast
with alerts for some of its days, and prints the weather bar in both views, with the
background colour the toggle really ends up with.

Run by tests/test_golden_popup.py in a child process, under a display, with its
own HOME: the paths are fixed when flux_tray is imported. Nothing here touches
the network: timers are not scheduled and the checks that start threads are
replaced.

The tree records what a person sees and clicks: each widget's type, text
(markup as written), tooltip, visibility, margins, the style classes the app
added, and the plain attributes the app hangs on a row to know what a click
means. It leaves out what depends on the machine: pixel sizes (fonts), icon
names (theme) and GTK's own default classes.
"""
import json
import os
import pathlib
import sys
import tempfile
import threading
import time

NOW = 1_793_000_000  # a fixed 'now' (late October 2026) so elapsed times read the same every run
HOME = tempfile.mkdtemp(prefix='flux-tray-golden-')
os.environ['HOME'] = HOME
os.environ['TZ'] = 'UTC'  # the days of a forecast are local dates: the same on every machine
os.environ['XDG_DATA_HOME'] = HOME + '/.local/share'  # where the desktop Trash is: never the real one
os.environ.pop('FLUX_TRAY_DEBUG', None)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

CONFIG = """\
[feeds]
https://news.example/rss|Example News|10
https://blog.example/atom|Example Blog|10

[highlight]
harbour

[twitch]
interval=15
quality=720p60,720p,best
examplechan|Example Channel

[youtube]
@examplebeta|Beta Show

[media]
path=~/videos
interval=60
ahead=0
https://media.example/series.xml|Example Series|oldest

[podcasts]
https://media.example/feed.xml|Example Podcast
"""

STATE = {
    'seen': {},
    'unread': [
        {'id': 'n1', 'title': 'Harbour reopens after the storm', 'link': 'https://news.example/1', 'feed_url': 'https://news.example/rss',
         'author': 'A. Writer', 'tags': ['World']},
        {'id': 'n2', 'title': 'A much longer headline that goes on and on to show how the popup shortens a title '
                              'when it does not fit the line any more', 'link': 'https://news.example/2',
         'feed_url': 'https://news.example/rss'},
        {'id': 'b1', 'title': 'New release of the example tool', 'link': 'https://blog.example/1', 'feed_url': 'https://blog.example/atom'},
    ],
    'read_later': [{'id': 's1', 'title': 'Saved for the weekend', 'link': 'https://news.example/saved'}],
    'available_updates': [{'pkgname': 'libexample', 'title': 'libexample 1.0_1 -> 1.1_1'},
                          {'pkgname': 'exampled', 'title': 'exampled 2.3_1 -> 2.4_1'}],
    'orphans': ['libold', 'libolder'],
    'live_channels': [{'channel': 'examplechan', 'title': 'Playing with friends', 'category': 'Just Chatting',
                       'viewers': 1234, 'started': NOW - 3 * 3600 - 21 * 60}],
    'live_youtube_channels': [{'channel': '@examplebeta', 'title': 'Evening stream', 'viewers': 56}],
}


def episode(number, title, date):
    return {'id': f'ep{number}', 'title': title, 'date': date, 'season': 1, 'episode': number}


PODCAST = 'https://media.example/feed.xml'  # in [podcasts]: its episodes are in media.db, seeded by seed_podcasts()
MEDIA = {'sources': {
    'https://media.example/series.xml': {
        'title': 'Example Series', 'baselined': True,
        'episodes': [episode(1, 'Example Series S01E01 Pilot', '2026-09-01'), episode(2, 'Example Series S01E02 Next', '2026-09-08')],
        'known': ['ep1', 'ep2'], 'new': [], 'watched': [], 'files': {}, 'last_watched': None,
    },
}}

SCENARIO = sys.argv[1] if len(sys.argv) > 1 else 'full'
if SCENARIO == 'quiet':
    STATE = {'seen': {}, 'unread': [], 'read_later': STATE['read_later']}
    MEDIA = {'sources': {}}
elif SCENARIO in ('media_menu', 'media_removed'):
    import copy
    CONFIG = CONFIG.replace('https://media.example/series.xml|Example Series|oldest\n',
                            'https://media.example/series.xml|Example Series|oldest\nhttps://media.example/film.xml|Example Film|movie\n')
    STATE = {'seen': {}, 'unread': [], 'read_later': STATE['read_later']}
    MEDIA = copy.deepcopy(MEDIA)
    MEDIA['sources']['https://media.example/series.xml']['watched'] = ['ep1', 'ep2']
    MEDIA['sources']['https://media.example/series.xml']['last_watched'] = {
        'id': 'ep2', 'title': 'Example Series S01E02 Next', 'at': NOW - 100}
    film_file = pathlib.Path(HOME, 'videos', 'Example Film', 'film.mkv')  # a real file, for the Trash
    film_file.parent.mkdir(parents=True)
    film_file.write_bytes(b'not really a film')
    MEDIA['sources']['https://media.example/film.xml'] = {
        'title': 'Example Film', 'baselined': True, 'episodes': [episode(1, 'Example Film', '2026-08-01')],
        'known': ['ep1'], 'new': [], 'watched': ['ep1'], 'files': {'ep1': {'video': str(film_file), 'subs': []}},
        'last_watched': {'id': 'ep1', 'title': 'Example Film', 'at': NOW - 3600}, 'remove_at': NOW + 5 * 3600}
elif SCENARIO == 'podcast_notice':
    CONFIG = CONFIG.replace('\n[podcasts]\n' + PODCAST + '|Example Podcast\n', '').replace(
        'https://media.example/series.xml|Example Series|oldest\n',
        'https://media.example/series.xml|Example Series|oldest\nhttps://media.example/old-feed.xml|Old Podcast|newest\n')
    STATE = {'seen': {}, 'unread': [], 'read_later': STATE['read_later']}
    MEDIA = {'sources': {}}
elif SCENARIO == 'music':
    CONFIG += '''
[music]
path=~/Music/
https://www.youtube.com/playlist?list=PLexample|Example Mix|shuffle loop
https://radio.example/live.m3u|Example Radio
~/Music/albums|My albums
https://www.youtube.com/playlist?list=PLbroken|Broken Mix
'''
    STATE = {'seen': {}, 'unread': [], 'read_later': STATE['read_later']}
    MEDIA = {'sources': {}}
elif SCENARIO == 'library':
    CONFIG = CONFIG.replace('interval=60\n', 'interval=60\nengine=new\n')
    STATE = {'seen': {}, 'unread': [], 'read_later': STATE['read_later']}
    MEDIA = {'sources': {}}
elif SCENARIO == 'weather_alerts':
    STATE = {'seen': {}, 'unread': [], 'read_later': STATE['read_later']}
    MEDIA = {'sources': {}}
elif SCENARIO != 'full':
    raise SystemExit(f'unknown scenario {SCENARIO!r}')

config_dir = pathlib.Path(HOME, '.config', 'flux-tray')
config_dir.mkdir(parents=True)
(config_dir / 'config.conf').write_text(CONFIG)
(config_dir / 'state.json').write_text(json.dumps(STATE))
(config_dir / 'media.json').write_text(json.dumps(MEDIA))

time.tzset()
time.time = lambda: NOW

from flux_tray.gi_env import GLib, Gtk  # noqa: E402
import flux_tray.app as app_module  # noqa: E402

GLib.timeout_add = lambda *a, **k: 0
GLib.timeout_add_seconds = lambda *a, **k: 0
for name in ('probe_connectivity', 'check_orphans_if_due', 'watch_media_config', 'watch_podcast_config', '_measure_screen'):
    setattr(app_module.FluxTray, name, lambda self, *a, **k: None)

SIMPLE = (str, int, float, bool)
_fresh_cache = {}


def default_classes(widget):
    kind = type(widget)
    if kind not in _fresh_cache:
        try:
            _fresh_cache[kind] = set(kind().get_style_context().list_classes())
        except Exception:
            _fresh_cache[kind] = set()
    return _fresh_cache[kind]


def describe(widget):
    node = {'type': type(widget).__name__, 'visible': widget.get_visible(), 'sensitive': widget.get_sensitive()}
    classes = sorted(set(widget.get_style_context().list_classes()) - default_classes(widget))
    if classes:
        node['classes'] = classes
    for key, value in (('tooltip', widget.get_tooltip_text()), ('tooltip_markup', widget.get_tooltip_markup())):
        if value and not (key == 'tooltip_markup' and value == node.get('tooltip')):
            node[key] = value
    margins = [widget.get_margin_start(), widget.get_margin_end(), widget.get_margin_top(), widget.get_margin_bottom()]
    if any(margins):
        node['margins'] = margins
    if widget.get_hexpand():
        node['hexpand'] = True
    if isinstance(widget, Gtk.Label):
        node['text'] = widget.get_label()
        node['markup'] = widget.get_use_markup()
        node['xalign'] = round(widget.get_xalign(), 2)
        node['ellipsize'] = widget.get_ellipsize().value_nick
        node['wrap'] = widget.get_line_wrap()
    elif isinstance(widget, (Gtk.Button, Gtk.ToggleButton)) and not isinstance(widget, Gtk.MenuButton):
        node['text'] = widget.get_label()
        if isinstance(widget, Gtk.ToggleButton):
            node['active'] = widget.get_active()
    elif isinstance(widget, Gtk.Entry):
        node['text'] = widget.get_text()
    elif isinstance(widget, Gtk.Range):
        node['range'] = [widget.get_adjustment().get_lower(), widget.get_adjustment().get_upper(), widget.get_value()]
    elif isinstance(widget, Gtk.ListBoxRow):
        node['selectable'], node['activatable'] = widget.get_selectable(), widget.get_activatable()
    attrs = {k: v for k, v in sorted(vars(widget).items()) if not k.startswith('_') and isinstance(v, SIMPLE)}
    if attrs:
        node['attrs'] = attrs
    if isinstance(widget, Gtk.Container):
        children = [describe(child) for child in widget.get_children()]
        if children:
            node['children'] = children
    return node


def pump():
    for _ in range(50):
        while Gtk.events_pending():
            Gtk.main_iteration()


def walk(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from walk(child)


def seed_podcasts():
    """What media.db holds of the podcast: read once (its first episode waited), then a second episode came, and the first
    counted as watched."""
    from flux_tray.constants import MEDIA_DB_FILE
    from flux_tray.db import MIGRATIONS, open_db
    from flux_tray.podcasts import PODCAST_MIGRATIONS, PodcastStore
    db = open_db(MEDIA_DB_FILE, MIGRATIONS + PODCAST_MIGRATIONS)
    store = PodcastStore(db)
    first = {'id': 'ep1', 'title': 'Example Podcast S01E01 First', 'date': '2026-10-01', 'url': 'https://media.example/ep1.mp3', 'ext': '.mp3'}
    second = {'id': 'ep2', 'title': 'Example Podcast S01E02 Second', 'date': '2026-10-08', 'url': 'https://media.example/ep2.mp3', 'ext': '.mp3'}
    store.merge(PODCAST, 'Example Podcast', [first])
    store.merge(PODCAST, 'Example Podcast', [second, first])
    store.mark_watched(PODCAST, 'ep1', 0.0)  # watched, but not by playing it: nothing to take back
    db.close()


MIX = 'https://www.youtube.com/playlist?list=PLexample'


def seed_music():
    """What media.db holds of the music: three playlists that were read (so nothing is read when the popup opens), one song
    saved with its file and one saved and still waiting to be downloaded."""
    from flux_tray.constants import MEDIA_DB_FILE
    from flux_tray.db import MIGRATIONS, open_db
    from flux_tray.music import MUSIC_MIGRATIONS, MusicStore
    from flux_tray.podcasts import PODCAST_MIGRATIONS
    db = open_db(MEDIA_DB_FILE, MIGRATIONS + PODCAST_MIGRATIONS + MUSIC_MIGRATIONS)
    store = MusicStore(db)

    def track(site, ident, title, artist, seconds):
        return {'id': ident, 'site': site, 'title': title, 'artist': artist, 'duration': seconds, 'url': f'https://media.example/{ident}'}

    mix = [track('youtube', 'a1', 'First Song', 'Some Band', 215), track('youtube', 'a2', 'Some Band - Second Song', '', 3725),
           track('youtube', 'a3', 'Third Song', 'Other Band', None)]
    store.merge(MIX, 'Example Mix (the site\'s name)', mix, NOW)
    store.merge('https://radio.example/live.m3u', 'https://radio.example/live.m3u',
                [{'id': 'https://radio.example/live.m3u', 'site': 'stream', 'title': 'live', 'artist': '', 'duration': None,
                  'url': 'https://radio.example/live.m3u'}], NOW)
    album = str(pathlib.Path(HOME, 'Music', 'albums'))
    store.merge('~/Music/albums', 'albums', [{'id': f'{album}/01 Intro.mp3', 'site': 'local', 'title': 'Intro', 'artist': '',
                                              'duration': None, 'url': f'{album}/01 Intro.mp3'}], NOW)
    saved_file = pathlib.Path(HOME, 'Music', 'Example Mix', 'Some Band - First Song.opus')
    saved_file.parent.mkdir(parents=True)
    saved_file.write_bytes(b'not really music')
    store.save(mix[0], 'Example Mix', NOW)
    store.set_saved_file('youtube', 'a1', str(saved_file))
    store.save(mix[1], 'Example Mix', NOW + 1)
    db.close()


def music_scenario(tray):
    tray.music_errors['https://www.youtube.com/playlist?list=PLbroken'] = 'Video unavailable'
    tray._music_accordion.refresh()
    pump()

    def snapshot():
        pump()
        return {'header': describe(tray.music_accordion_header), 'rows': describe(tray.music_accordion_revealer)}

    out = {'closed': snapshot()}
    from flux_tray.music import SAVED
    tray.on_music_row_clicked(SAVED)
    tray.on_music_row_clicked(MIX)
    out['opened'] = snapshot()
    tray.online = False
    tray._rebuild_music()
    out['offline'] = snapshot()
    return out


def seed_library():
    """What media.db holds of the library: a catalog read twice (so some titles moved), two tracked titles (one with where to
    start) and a seen one. No poster anywhere: the hover would ask the network for it."""
    from flux_tray.constants import MEDIA_DB_FILE
    from flux_tray.db import MIGRATIONS, open_db
    from flux_tray.library import LIBRARY_MIGRATIONS, LibraryStore
    from flux_tray.music import MUSIC_MIGRATIONS
    from flux_tray.omdb import omdb_record
    from flux_tray.podcasts import PODCAST_MIGRATIONS
    from flux_tray.tmdb import parse_details
    db = open_db(MEDIA_DB_FILE, MIGRATIONS + PODCAST_MIGRATIONS + MUSIC_MIGRATIONS + LIBRARY_MIGRATIONS)
    store = LibraryStore(db)

    def title(kind, ident, name, date, vote, votes, genres, overview):
        return {'key': f'{kind}:{ident}', 'type': kind, 'tmdb_id': ident, 'title': name, 'year': date[:4], 'date': date, 'poster': None,
                'overview': overview, 'genre_ids': genres, 'vote': vote, 'votes': votes}

    club = title('movie', 550, 'Fight Club', '1999-10-15', 8.437, 33478, [18, 53], 'A man and a soap maker start a club.')
    thrones = title('tv', 1399, 'Game of Thrones', '2011-04-17', 8.4, 26000, [10765, 18], 'Nine noble families fight for the throne.')
    soon = title('movie', 1003596, 'Avengers: Doomsday', '2999-12-16', 0.0, 0, [878, 28], 'Not out yet.')
    quiet = title('tv', 42009, 'Black Mirror', '2011-12-04', 8.3, 5000, [18], 'Anthology.')
    old_one = title('movie', 77, 'An Old Film', '1960-01-01', 7.0, 100, [18], 'Old.')
    store.set_genres({18: 'Drama', 53: 'Thriller', 878: 'Science Fiction', 28: 'Action', 10765: 'Sci-Fi & Fantasy'}, NOW)
    store.replace_catalog('trending', 'Trending', [club, thrones, soon, quiet], NOW - 100)
    store.replace_catalog('trending', 'Trending', [soon, club, quiet, thrones], NOW - 50)
    store.upsert_titles([old_one], NOW)
    store.set_details('movie:550', parse_details({'imdb_id': 'tt0137523', 'runtime': 139, 'tagline': 'Mischief. Mayhem. Soap.',
                                                  'original_language': 'en', 'genres': [{'name': 'Drama'}, {'name': 'Thriller'}],
                                                  'credits': {'crew': [{'job': 'Director', 'name': 'David Fincher'}],
                                                              'cast': [{'name': 'Brad Pitt'}, {'name': 'Edward Norton'}]}}, 'movie'), NOW)
    store.set_omdb('movie:550', omdb_record({'imdbRating': '8.8', 'imdbVotes': '2,500,000', 'Metascore': '67', 'Rated': 'R',
                                             'Awards': 'Nominated for 1 Oscar', 'Writer': 'Chuck Palahniuk, Jim Uhls',
                                             'Ratings': [{'Source': 'Rotten Tomatoes', 'Value': '81%'}]}), NOW)
    store.set_details('tv:1399', parse_details({'external_ids': {'imdb_id': 'tt0944947'}, 'tagline': 'Winter is coming.',
                                                'number_of_seasons': 8, 'number_of_episodes': 73, 'original_language': 'en',
                                                'genres': [{'name': 'Sci-Fi & Fantasy'}, {'name': 'Drama'}],
                                                'content_ratings': {'results': [{'iso_3166_1': 'US', 'rating': 'TV-MA'}]}}, 'tv'), NOW)
    store.mark('tv:42009', 'track', NOW - 20, (2, 3))
    # Black Mirror is followed: a site has it, TMDb says another episode is coming, three episodes are read (one is before the
    # start) and one of those was watched, so Watch lists it and Track says where it is followed
    store.set_follow('tv:42009', {'imdb_id': None, 'status': 'Returning Series', 'next_air': '2999-01-01', 'seasons': [[1, 3], [2, 4]]}, NOW)
    store.set_page('tv:42009', 'fsonline_one', 'https://site.example/black-mirror/', 'Black Mirror', NOW)
    store.merge_episodes('tv:42009', [{'id': f'https://site.example/bm-{n}', 'name': f'Black Mirror S02E0{n} Episode {n}', 'season': 2,
                                       'episode': n, 'date': '', 'data': {'id': f'https://site.example/bm-{n}', 'driver': 'fsonline_one'}}
                                      for n in (2, 3, 4)], (2, 3))
    store.mark_watched('tv:42009', 'https://site.example/bm-3', NOW - 5)
    store.mark('movie:77', 'track', NOW - 10)
    store.mark('movie:1003596', 'seen', NOW - 5)
    db.close()


def library_scenario(tray):
    def snapshot():
        pump()
        return {'header': describe(tray.media_accordion_header), 'rows': describe(tray.media_accordion_revealer)}

    from flux_tray.library import TMDB_ATTRIBUTION, hover_meta
    from flux_tray.ui.media import create_metadata_tooltip

    def hover(key):
        return describe(create_metadata_tooltip(hover_meta(tray.library.title(key), tray.library.genres()), footer=TMDB_ATTRIBUTION))

    out = {'closed': snapshot()}
    tray._media_accordion.expand()
    out['opened'] = snapshot()
    out['hover_film'] = hover('movie:550')
    out['hover_show'] = hover('tv:1399')
    tray.library_notice = 'TMDb refused the key (HTTP 401)'
    tray._media_accordion.refresh()
    out['with_a_notice'] = snapshot()
    out['watch_menu'] = describe(tray._library_menu_content('tv:42009', Gtk.Popover()))
    return out


def media_scenario(tray):
    series = 'https://media.example/series.xml'
    if SCENARIO == 'media_menu':
        menus = {url: describe(tray._media_menu_content(url, Gtk.Popover())) for url in MEDIA['sources']}
        menus[PODCAST] = describe(tray._podcast_menu_content(PODCAST, Gtk.Popover()))
        return {'menus': menus}
    menu = tray._media_menu_content(series, Gtk.Popover())
    button = next(w for w in walk(menu) if isinstance(w, Gtk.Button) and (w.get_label() or '').startswith('Remove all'))
    before = set(threading.enumerate())
    button.clicked()
    # The removal runs in a thread (it can wait for a download). It queues the redrawing for the main loop as
    # its last act, so once it has ended the redrawing can be run: waiting for the file to change is not
    # enough, the redrawing may not have been queued yet.
    for _ in range(200):
        time.sleep(0.05)
        pump()
        if not [t for t in threading.enumerate() if t not in before and t.is_alive()]:
            break
    pump()
    trash = pathlib.Path(HOME, '.local', 'share', 'Trash', 'files')
    return {'config': (config_dir / 'config.conf').read_text(),
            'media_json_sources': sorted(json.loads((config_dir / 'media.json').read_text())['sources']),
            'in_the_trash': sorted(p.name for p in trash.iterdir()) if trash.exists() else [],
            'left_in_the_media_folder': sorted(str(p.relative_to(HOME)) for p in pathlib.Path(HOME, 'videos').rglob('*')),
            'popup': describe(tray.popup)}


def weather_scenario(tray):
    from datetime import datetime, timedelta, timezone

    def stamp(days, hour):
        base = datetime.fromtimestamp(NOW, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        return (base + timedelta(days=days, hours=hour)).isoformat()

    def alert(hazard, color, segment, onset, expires, upcoming):
        return {'hazard': hazard, 'segment': segment, 'title': f'{hazard} warning', 'onset': onset, 'expires': expires,
                'severity_color': color, 'upcoming': upcoming}

    days = [{'max_temp': 12.0, 'min_temp': 4.0, 'rain_prob': 60}, {'max_temp': 14.0, 'min_temp': 6.0, 'rain_prob': 0},
            {'max_temp': 15.0, 'min_temp': 7.0, 'rain_prob': 30}, {'max_temp': 16.0, 'min_temp': 8.0, 'rain_prob': 0},
            {'max_temp': 13.0, 'min_temp': 5.0, 'rain_prob': 0}]
    tray.weather_data = {'temp': 9.0, 'weather_code': 3, 'today_max_temp': 11.0, 'today_min_temp': 3.0, 'wind': 12.0,
                         'today_max_wind': 30.0, 'today_rain_prob': 20.0, 'today_precip_sum': 0.4, 'forecast_days': days}
    out = {}

    def snapshot(label):
        tray.weather_view = 'today'
        tray.rebuild_weather_bar()
        pump()
        toggle = next(w for w in walk(tray.weather_box) if isinstance(w, Gtk.Button))
        context = toggle.get_style_context()
        colour = context.get_property('background-color', Gtk.StateFlags.NORMAL)
        image = context.get_property('background-image', Gtk.StateFlags.NORMAL)
        text = next(w for w in walk(toggle) if isinstance(w, Gtk.Label)).get_style_context().get_color(Gtk.StateFlags.NORMAL)
        today_view = describe(tray.weather_box)
        toggle.clicked()
        pump()
        rgba = lambda c: [round(c.red, 3), round(c.green, 3), round(c.blue, 3), round(c.alpha, 3)]
        out[label] = {'toggle_background': rgba(colour), 'toggle_text': rgba(text),
                      'toggle_has_gradient': image is not None, 'today': today_view, 'forecast': describe(tray.weather_box)}

    tray.active_alerts, tray.upcoming_alerts = [], []
    snapshot('no_alerts')
    # a yellow rain alert on day 1 and an orange wind one on day 3 (both days have a rain glyph), a red
    # wind one on day 4 (which has none, so it gets a warning glyph); nothing for day 2 or 5
    tray.active_alerts = []
    tray.upcoming_alerts = [alert('Rain', 'yellow', 'rain', stamp(1, 6), stamp(1, 18), True),
                            alert('Wind', 'orange', 'wind', stamp(3, 0), stamp(3, 12), True),
                            alert('Wind', 'red', 'wind', stamp(4, 6), stamp(4, 18), True)]
    snapshot('alerts_ahead')
    tray.active_alerts = [alert('Wind', 'orange', 'wind', stamp(0, 0), stamp(1, 5), False)]
    tray.upcoming_alerts = []
    snapshot('in_force_into_tomorrow')
    tray.active_alerts = [alert('Wind', 'red', 'wind', stamp(0, 0), stamp(0, 20), False)]
    tray.upcoming_alerts = []
    snapshot('only_today')
    tray.active_alerts, tray.upcoming_alerts = [], [alert('Rain', 'yellow', 'rain', stamp(2, 0), stamp(2, 12), True)]
    snapshot('yellow_only')
    return {'scenarios': out}


def main():
    from flux_tray.ui.popup import POPUP_CSS
    if SCENARIO in ('full', 'media_menu', 'media_removed'):
        seed_podcasts()
    if SCENARIO == 'music':
        seed_music()
    if SCENARIO == 'library':
        seed_library()
    tray = app_module.FluxTray()
    tray.show_popup()
    pump()
    if SCENARIO in ('media_menu', 'media_removed', 'weather_alerts', 'music', 'library'):
        json.dump(weather_scenario(tray) if SCENARIO == 'weather_alerts' else music_scenario(tray) if SCENARIO == 'music'
                  else library_scenario(tray) if SCENARIO == 'library' else media_scenario(tray), sys.stdout, indent=1, sort_keys=True, ensure_ascii=False)
        sys.stdout.write('\n')
        return
    window = tray.popup
    result = {
        'window': {'decorated': window.get_decorated(), 'resizable': window.get_resizable(),
                   'skip_taskbar': window.get_skip_taskbar_hint(),
                   'type_hint': window.get_type_hint().value_nick},
        'css': POPUP_CSS.strip().splitlines(),
        'tree': describe(window),
    }
    json.dump(result, sys.stdout, indent=1, sort_keys=True, ensure_ascii=False)
    sys.stdout.write('\n')


main()
