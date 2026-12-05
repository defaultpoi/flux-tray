"""The library in the popup, for `engine=new` in [media]: the checks that read TMDb, the hover, and the Media accordion with
its Discover, Track and Seen tabs. What a title is and what is kept of it is in ../library.py, ../tmdb.py and ../omdb.py
(docs/MEDIA-PLAN.md, sections 2 to 4); this is the part that draws it and runs the checks in their threads.

Watch is still the old stack's tab until the library takes over the watch list: nothing is looked for or downloaded for a
tracked title yet.
"""

import threading
import time

from ..config import load_catalog_sources, load_media_settings, omdb_daily_limit, queue_list_id, tmdb_key
from ..gi_env import GLib, Gtk, Pango
from ..library import (
    GENRES_MAX_AGE, TMDB_ATTRIBUTION, catalog_due, details_due, discover_item, hover_meta, queue_snapshot, today,
    track_status,
)
from ..log import _log
from ..omdb import OmdbError, OmdbQuota, read_omdb
from ..tmdb import TmdbError, read_details, read_genres, read_list, read_trending
from .media import MediaAccordion, _destroy_rows, create_metadata_tooltip

NO_KEY_NOTICE = 'Discover needs tmdb_key in [media] (the API Read Access Token of themoviedb.org).'


class LibraryMixin:
    """The library's part of FluxTray. The old media code hands over to it where `media_engine() == 'new'` (see the
    methods `library_*` and `start_library_check`)."""

    def init_library(self, store):
        """`store` is a library.LibraryStore. Everything else is in memory only."""
        self.library = store
        self._omdb_quota = OmdbQuota(store.db, omdb_daily_limit)
        self._library_running = threading.Lock()  # held while a check runs
        self._library_details_lock = threading.Lock()  # guards the set below
        self._library_details_busy = set()  # titles whose details are being asked for
        self.library_notice = None  # why Discover may be empty: no key, a key TMDb refuses, a list it cannot read

    def _library_catalog_ids(self):
        return [source[0] for source in load_catalog_sources()]

    # ---- what the old media code asks of the library, with `engine=new` -----------------

    def library_discovery_urls(self):
        """What the popup asks (it only asks whether there is any): no rows are made for that."""
        return ['library'] if self.library.discover_count(self._library_catalog_ids()) else []

    def library_track_count(self):
        return self.library.marked_count('track')

    # ---- the check ---------------------------------------------------------------

    def start_library_check(self):
        """What `start_discovery_fetch` does with `engine=new` (every timer and the refresh button call that): reads the
        catalogs and the queue list. A check that is still running is not started again."""
        if self._library_running.acquire(blocking=False):
            threading.Thread(target=self._library_check_guarded, daemon=True).start()

    def _library_check_guarded(self):
        try:
            self._library_check()
        except Exception as error:  # a check that fails must not end the thread silently, nor take the tray with it
            _log(f'library check error: {type(error).__name__}: {error}')
        finally:
            self._library_running.release()

    def _library_check(self):
        """Reads TMDb: the genre names (monthly), each catalog that is older than six hours, and the queue list. A part
        that cannot be read leaves what was kept of it as it was, and is said in `library_notice`."""
        token = tmdb_key()
        if not token:
            self.library_notice = NO_KEY_NOTICE
            GLib.idle_add(self._discovery_refresh)
            return
        store, now, problems = self.library, time.time(), []
        sources = load_catalog_sources()
        store.keep_catalogs([source[0] for source in sources])
        genres_read = store.genres_read()
        if genres_read is None or now - genres_read >= GENRES_MAX_AGE or genres_read > now:
            try:
                store.set_genres(read_genres(token), now)
            except TmdbError as error:
                problems.append(str(error))
        for catalog, name, order in sources:
            if not catalog_due(store.catalog_read(catalog), now):
                continue
            try:
                if catalog == 'trending':
                    titles = read_trending(token)
                else:
                    titles = read_list(token, int(catalog.partition(':')[2]), order)['items']
                store.replace_catalog(catalog, name, titles, now, trend=catalog == 'trending')
            except TmdbError as error:
                problems.append(f'{name}: {error}')
        queue = queue_list_id()
        if queue:
            try:
                data = read_list(token, queue)
                store.apply_queue(data['items'], queue_snapshot(data['items'], data['comments']), now)
            except TmdbError as error:
                problems.append(f'queue list: {error}')
        for problem in problems:
            _log(f'library: {problem}')
        self.library_notice = '; '.join(problems) or None
        GLib.idle_add(self._discovery_refresh)

    # ---- what the owner does ------------------------------------------------------

    def library_choose(self, key):
        """A left click on a title of Discover or Seen: it is tracked."""
        if self.library.mark(key, 'track', time.time()):
            self._library_load_details(key)

    def library_dismiss(self, key):
        """A right click on a title of Discover: it is seen, and is not offered again."""
        self.library.mark(key, 'seen', time.time())

    def library_stop(self, key):
        """Stop tracking: the title goes to Seen, as a title the old stack stopped tracking did."""
        self.library.mark(key, 'seen', time.time())

    # ---- the hover ----------------------------------------------------------------

    def library_row_entered(self, widget, data):
        """The pointer is on a row of the library's tabs: the hover of its title."""
        row = self.library.title(data['key'])
        if not row:
            return False
        shown = self._show_library_popover(widget.get_parent(), row)
        self._library_load_details(data['key'], widget.get_parent())
        return shown

    def _show_library_popover(self, gtk_row, title_row):
        """The hover of a title as the old stack showed it, and under it where the data comes from."""
        tooltip = create_metadata_tooltip(hover_meta(title_row, self.library.genres()), footer=TMDB_ATTRIBUTION)
        if tooltip is None:
            return False
        self._show_metadata_popover(gtk_row, tooltip)
        return True

    def _library_load_details(self, key, hovered=None):
        """Asks TMDb (and OMDb, if there is a key) for what the hover wants of a title, in a thread, when it was never
        asked or last a week ago. What is kept shows at once; the hover is made again if it is still on `hovered`
        when the answer comes."""
        row = self.library.title(key)
        if not row or not tmdb_key():
            return
        now = time.time()
        wants_omdb = bool(load_media_settings()['omdb_key']) and (row['imdb_id'] is None or details_due(row['omdb_at'], now))
        if not (details_due(row['details_at'], now) or wants_omdb):
            return
        with self._library_details_lock:
            if key in self._library_details_busy:
                return
            self._library_details_busy.add(key)
        threading.Thread(target=self._library_details_bg, args=(key, hovered), daemon=True).start()

    def _library_details_bg(self, key, hovered):
        changed = False
        try:
            token, row = tmdb_key(), self.library.title(key)
            if token and row and details_due(row['details_at'], time.time()):
                details = read_details(token, row['type'], row['tmdb_id'])
                if details is not None:  # TMDb not knowing a title is not kept: it may know it tomorrow
                    self.library.set_details(key, details, time.time())
                    changed = True
            row = self.library.title(key)
            omdb_key = load_media_settings()['omdb_key']
            if omdb_key and row and row['imdb_id'] and details_due(row['omdb_at'], time.time()):
                try:
                    self.library.set_omdb(key, read_omdb(omdb_key, row['imdb_id'], self._omdb_quota), time.time())
                    changed = True
                except OmdbError as error:
                    _log(f'library: {error}')
        except TmdbError as error:
            _log(f'library: {error}')
        except Exception as error:
            _log(f'library details error: {type(error).__name__}: {error}')
        finally:
            with self._library_details_lock:
                self._library_details_busy.discard(key)
        if changed:
            GLib.idle_add(self._library_details_ready, key, hovered)

    def _library_details_ready(self, key, hovered):
        """The details came: the hover is made again if the pointer is still on the row (a row that a click took out of
        its list while the details were coming is not drawn on: it is not in the popup any more)."""
        accordion = getattr(self, '_media_accordion', None)
        if hovered is not None and hovered.get_parent() is not None and accordion is not None \
                and getattr(accordion, '_hovered_row', None) is hovered and self.popup and self.popup.get_visible():
            row = self.library.title(key)
            if row:
                self._hide_metadata_popover()
                self._show_library_popover(hovered, row)
        return False


class LibraryAccordion(MediaAccordion):
    """The Media accordion on the library: Discover, Track and Seen read the store, Watch is the old one. The rows of the
    three are made when the accordion is opened, not each time the popup is built: a popup that is built with it closed
    asks the store for counts only."""

    def __init__(self, parent):
        super().__init__(parent)
        self._built = False  # the rows of Discover, Track and Seen are there

    # ---- what is counted, what is built, and when ----------------------------------

    def _counts(self):
        store = self.parent.library
        return {0: len(self.watch_listbox.get_children()), 1: store.discover_count(self.parent._library_catalog_ids()),
                2: store.marked_count('track'), 3: store.marked_count('seen')}

    def refresh(self):
        self._refresh_watch_tab()
        if self.revealer.get_reveal_child():
            self._build_library_tabs()
        else:
            for listbox in (self.discover_listbox, self.track_listbox, self.dismissed_listbox):
                _destroy_rows(listbox)
            self._built = False
        self._update_tab_counts()
        self._update_header_label()

    def _build_library_tabs(self):
        self._refresh_discover_tab()
        self._refresh_track_tab()
        self._refresh_dismissed_tab()
        self._built = True

    def _ensure_built(self):
        if not self._built:
            self._build_library_tabs()
            self._update_header_label()

    def _on_header_clicked(self, _btn):
        super()._on_header_clicked(_btn)
        if self.revealer.get_reveal_child():
            self._ensure_built()

    def expand(self):
        super().expand()
        self._ensure_built()

    def _update_header_label(self):
        counts = self._counts()
        total = counts[0] + counts[1]
        if total > 0:
            self.header_label.set_markup(f'<b>Media</b> <span size="small">({total})</span>')
        else:
            self.header_label.set_markup('<b>Media</b>')

    def _update_tab_counts(self):
        counts = self._counts()
        for index, label in self._tab_labels.items():
            title = ['Watch', 'Discover', 'Track', 'Seen'][index]
            if counts[index] > 0:
                label.set_markup(f'<b>{title}</b> <span size="small">({counts[index]})</span>')
            else:
                label.set_markup(f'<b>{title}</b>')

    # ---- the rows -------------------------------------------------------------------

    def _library_row(self, data):
        """The row of a title for Discover and Seen: the old row, asked for its hover by the title's key."""
        item = discover_item(data, self.parent.library.genres(), today())
        row = self._discover_row(item, None)
        row.get_child().popover_data = {'type': 'library', 'key': item['_cache_key']}
        return row

    @staticmethod
    def _notice_row(text):
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(False)
        label = Gtk.Label(label=text)
        label.set_xalign(0)
        label.set_line_wrap(True)
        label.set_margin_start(6)
        label.set_margin_end(6)
        label.set_margin_top(4)
        label.set_margin_bottom(4)
        label.get_style_context().add_class('menu-text')
        row.add(label)
        return row

    def _refresh_discover_tab(self):
        self._clear_listbox(self.discover_listbox)
        if self.parent.library_notice:
            self.discover_listbox.add(self._notice_row(self.parent.library_notice))
        for data in self.parent.library.discover(self.parent._library_catalog_ids()):
            self.discover_listbox.add(self._library_row(data))
        self.discover_listbox.show_all()
        self._update_tab_counts()

    def _refresh_dismissed_tab(self):
        self._clear_listbox(self.dismissed_listbox)
        for data in self.parent.library.marked('seen'):
            self.dismissed_listbox.add(self._library_row(data))
        self.dismissed_listbox.show_all()
        self._update_tab_counts()

    def _refresh_track_tab(self):
        self._clear_listbox(self.track_listbox)
        for data in self.parent.library.marked('track'):
            self.track_listbox.add(self._library_track_row(data))
        self.track_listbox.show_all()
        self._update_tab_counts()

    def _library_track_row(self, data):
        """A tracked title: what it is, what is known of it, and a button to stop. (Nothing is looked for yet.)"""
        key = data['key']
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(True)
        row.track_key = key
        row.track_type = 'tracked'

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.set_margin_start(6)
        box.set_margin_end(6)
        box.set_margin_top(3)
        box.set_margin_bottom(3)

        badge = Gtk.Label(label='🎬' if data['type'] == 'movie' else '📺')
        badge.set_margin_end(4)
        box.pack_start(badge, False, False, 0)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text_box.set_hexpand(True)
        title_label = Gtk.Label()
        title_label.set_markup(f'<b>{GLib.markup_escape_text(data["title"])}</b>')
        title_label.set_xalign(0)
        title_label.set_ellipsize(Pango.EllipsizeMode.END)
        title_label.set_hexpand(True)
        text_box.pack_start(title_label, False, False, 0)
        status_label = Gtk.Label()
        status_label.set_markup(f'<span size="small"><i>{GLib.markup_escape_text(track_status(data, today()))}</i></span>')
        status_label.set_xalign(0)
        status_label.get_style_context().add_class('menu-text')
        text_box.pack_start(status_label, False, False, 0)
        box.pack_start(text_box, True, True, 0)

        stop_btn = Gtk.Button(label='Stop tracking')
        stop_btn.set_relief(Gtk.ReliefStyle.NONE)
        stop_btn.get_style_context().add_class('menu-text')
        stop_btn.connect('clicked', self._on_stop_tracking_clicked, key, None)
        box.pack_start(stop_btn, False, False, 0)

        box.popover_data = {'type': 'library', 'key': key}
        row.add(box)
        return row

    # ---- the clicks ------------------------------------------------------------------

    def _chosen(self, item):
        """A title of Discover was clicked: it is tracked, and the row goes."""
        self.parent.library_choose(item['_cache_key'])
        self._drop_discover_row(item)
        self._refresh_track_tab()
        self._update_header_label()

    def _on_discover_button_press(self, _listbox, event):
        if event.button == 3:  # right-click: seen
            row = self.discover_listbox.get_row_at_y(int(event.y))
            if row and hasattr(row, 'discovery_item'):
                item = row.discovery_item
                self.parent.library_dismiss(item['_cache_key'])
                self._drop_discover_row(item)
                self._refresh_dismissed_tab()
                self._update_header_label()
                return True
        return False

    def _brought_back(self, item):
        """A title of Seen was clicked: it is tracked again."""
        self.parent.library_choose(item['_cache_key'])
        for row in self.dismissed_listbox.get_children():
            if getattr(row, 'discovery_item', {}).get('_cache_key') == item.get('_cache_key'):
                self.dismissed_listbox.remove(row)
        self._refresh_track_tab()
        self._update_header_label()

    def _on_stop_tracking_clicked(self, _btn, key, entry):
        self.parent.library_stop(key)
        GLib.idle_add(self.refresh)
