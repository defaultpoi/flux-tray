"""The library in the popup: the checks that read TMDb, the hover, and the Media accordion with
its Watch, Discover, Track and Seen tabs. What a title is and what is kept of it is in ../library.py, ../tmdb.py and
../omdb.py (docs/MEDIA-PLAN.md, sections 2 to 4); this is the part that draws it and runs the checks in their threads.
Following a tracked title (looking for it on the sites, downloading, playing) is in following.py, whose mixin this one
extends; the words of the rows are in ../watching.py.
"""

import threading
import time

from ..config import leftover_media_settings, load_catalog_sources, load_media_settings, omdb_daily_limit, queue_list_id, tmdb_key
from ..gi_env import Gdk, GLib, Gtk, Pango
from ..library import (
    FIND_KINDS, FIND_SORTS, FIND_STARS, GENRES_MAX_AGE, OMDB_PASS_MAX, SEARCH_CATALOG, SEEN_SORTS, SEEN_VIEWS, TMDB_ATTRIBUTION, FindFilter,
    catalog_due,
    check_start, details_due, details_stale, discover_item, favourite_line, find_genres, hover_meta, is_kind, omdb_limit_notice,
    omdb_reserve, queue_snapshot, search_notice, start_label, today,
)
from ..log import _log
from ..network import run_when_online
from ..omdb import OmdbError, OmdbQuota, OmdbTitleError, read_omdb
from ..tmdb import TmdbError, read_details, read_genres, read_list, read_search, read_trending
from ..watching import track_line
from .following import FollowingMixin
from .keygrab import KeyboardGrab
from .rows import MEDIA_MARKER_COLORS, _destroy_rows, create_metadata_tooltip, kind_tag, media_accordion_height

NO_KEY_NOTICE = 'Find needs tmdb_key in [movies] (the API Read Access Token of themoviedb.org).'
SEARCHING = 'Searching TMDb\u2026'  # what Find says while TMDb is asked
SEARCH_MAX_CHARS = 100


class LibraryMixin(FollowingMixin):
    """The library's part of FluxTray: the checks that read TMDb and the lists, the hover of a title, and what the popup asks
    of the library (see the methods `library_*` and `start_library_check`)."""

    def init_library(self, store):
        """`store` is a library.LibraryStore. Everything else is in memory only."""
        self.library = store
        self._omdb_quota = OmdbQuota(store.db, omdb_daily_limit)
        self._omdb_waiting = 0  # titles the last pass did not ask OMDb about because the day's requests were used
        self._library_running = threading.Lock()  # held while a check runs
        self._library_details_lock = threading.Lock()  # guards the set below
        self._library_details_busy = set()  # titles whose details are being asked for
        self.library_notice = None  # why Discover may be empty: no key, a key TMDb refuses, a list it cannot read
        self.find_filter = FindFilter()  # what Find is narrowed to; here, so that a popup built again keeps it
        self.find_search_note = None  # what Find says of the search being asked for: SEARCHING, or why TMDb did not answer
        self._find_search_serial = 0  # the search that counts: the answer of an older one is dropped
        self._find_search_lock = threading.Lock()  # guards the serial, and keeps an old answer from being written after a newer one
        self.track_kind = 'all'  # the switch of Track: all, movie or series
        self._library_leftovers_logged = None  # the settings of the old media code the log has already named
        self.init_following()

    def _library_catalog_ids(self):
        return [source[0] for source in load_catalog_sources()]

    # ---- what the popup asks of the library ----------------------------------------------

    def library_discovery_urls(self):
        """What the popup asks (it only asks whether there is any): no rows are made for that."""
        return ['library'] if self.library.discover_count(self._library_catalog_ids()) else []

    def library_track_count(self):
        return self.library.track_count()

    def library_leftover_notice(self):
        """A line for the top of Discover while settings of the old media code (`engine=`, `discovery=`) are still in [movies],
        where nothing reads them any more; '' when there are none. The log names them once."""
        names = leftover_media_settings()
        if not names:
            self._library_leftovers_logged = None
            return ''
        shown = ', '.join(f'{name}=' for name in names)
        text = (f'{shown} in [movies] {"is" if len(names) == 1 else "are"} not read any more: '
                f'delete {"the line" if len(names) == 1 else "the lines"} from config.conf.')
        if self._library_leftovers_logged != names:
            self._library_leftovers_logged = names
            _log(text)
        return text

    def _library_refresh_popup(self):
        if self.popup and self.popup.get_visible():
            self.refresh_list(keep_open=True)  # nobody asked for it: the popup stays
        return False

    # ---- the check ---------------------------------------------------------------

    def initial_library_check(self):
        """The first check, a few seconds after the start (the other checks run first), once there is a network."""
        run_when_online(self.start_library_check)
        return False

    def periodic_library_check(self):
        self.start_library_check()
        GLib.timeout_add_seconds(load_media_settings()['interval'], self.periodic_library_check)  # re-armed with the interval now in config.conf
        return False

    def start_library_check(self):
        """Reads the catalogs and the queue list, then follows the tracked titles (the timers and the refresh button call
        this). A check that is still running is not started again."""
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
            GLib.idle_add(self._library_refresh_popup)
            self.start_library_follow()  # titles can be followed without TMDb's key, but for what it says of them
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
        if problems:
            self.note_request_failure()
        self.library_notice = '; '.join(problems) or None
        GLib.idle_add(self._library_refresh_popup)
        self.start_library_follow()
        if self._library_rate_titles(token):  # the stars of the rows, and what IMDb says may take titles out of Discover
            GLib.idle_add(self._library_refresh_popup)

    def omdb_notice(self):
        """What Find says of the day's requests to OMDb (`library.omdb_limit_notice`): None without an `omdb_key`."""
        if not load_media_settings()['omdb_key']:
            return None
        quota = self._omdb_quota
        return omdb_limit_notice(quota.left(), quota.limit(), self._omdb_waiting)

    def _library_rate_titles(self, token):
        """Asks for the IMDb rating of the titles Find lists that have none kept or one a day old (`library.to_rate`: the ones
        Discover hides until they are rated first, then the oldest answer first), so that the stars of a row, a minimum of
        stars and the sort are IMDb's. At most OMDB_PASS_MAX titles a pass, and none once what is left of the day's requests is
        the hover's reserve: the titles left are counted for the notice of Find. Needs `omdb_key`; without it nothing is asked
        and the foreign titles of trending stay hidden. The first request that fails (no network, the daily limit) ends the
        pass. A title the hover is asking about is left to the hover. True when something was kept or the notice changed."""
        omdb_key = load_media_settings()['omdb_key']
        if not omdb_key:
            self._omdb_waiting = 0
            return False
        store, changed, quota = self.library, False, self._omdb_quota
        notice, reserve, waiting = self.omdb_notice(), omdb_reserve(quota.limit()), 0
        due = store.to_rate(time.time())
        for n, row in enumerate(due):
            if n >= OMDB_PASS_MAX:
                break  # the rest are for the next pass
            if quota.left() <= reserve:
                waiting = len(due) - n
                break
            key = row['key']
            with self._library_details_lock:
                if key in self._library_details_busy:
                    continue
                self._library_details_busy.add(key)
            try:
                imdb_id = row['imdb_id']
                if imdb_id is None:  # trending does not say it: TMDb's details do
                    details = read_details(token, row['type'], row['tmdb_id'])
                    if details is None:
                        continue  # TMDb not knowing a title is not an answer: it may know it tomorrow
                    store.set_details(key, details, time.time())
                    imdb_id = details.get('imdb_id')
                # a title TMDb has no IMDb id for has no IMDb rating: that is an answer too, asked again in a week (`to_rate`)
                store.set_omdb(key, read_omdb(omdb_key, imdb_id, self._omdb_quota) if imdb_id else {}, time.time())
                changed = True
            except OmdbTitleError as error:  # this title only: it is asked again at the next check, the others go on
                _log(f'library: {row["title"]}{f" ({imdb_id})" if imdb_id else ""}: {error}')
            except (TmdbError, OmdbError) as error:
                _log(f'library: {row["title"]}{f" ({imdb_id})" if imdb_id else ""}: {error}')
                self.note_request_failure()
                break
            finally:
                with self._library_details_lock:
                    self._library_details_busy.discard(key)
        self._omdb_waiting = waiting
        return changed or self.omdb_notice() != notice

    # ---- the search box of Find ------------------------------------------------------

    def library_search(self, text, kind):
        """Asks TMDb for `text` (Find's search box; `kind` is its switch) in a thread. The answer is kept as the catalog `search`
        and Find's list is made again; one that comes after another search was asked for, or after the box was emptied, is dropped."""
        with self._find_search_lock:
            self._find_search_serial += 1
            serial = self._find_search_serial
        self.find_search_note = SEARCHING
        threading.Thread(target=self._library_search_guarded, args=(text, kind, serial), daemon=True).start()

    def library_search_stop(self):
        """The box was emptied: a search still being asked for is not wanted any more."""
        with self._find_search_lock:
            self._find_search_serial += 1
        self.find_search_note = None

    def _library_search_guarded(self, text, kind, serial):
        problem = None
        try:
            token = tmdb_key()
            if not token:
                raise TmdbError(NO_KEY_NOTICE)
            titles = read_search(token, text, kind)
            with self._find_search_lock:
                if serial == self._find_search_serial:
                    self.library.replace_catalog(SEARCH_CATALOG, text, titles, time.time(), trend=False)
        except TmdbError as error:
            problem = str(error)
            _log(f'library: search: {error}')
            if token:  # (without a key nothing was asked for)
                self.note_request_failure()
        except Exception as error:  # a search that fails must not leave `Searching` up, nor take the tray with it
            problem = 'The search failed.'
            _log(f'library search error: {type(error).__name__}: {error}')
        GLib.idle_add(self._library_search_done, serial, problem)

    def _library_search_done(self, serial, problem):
        with self._find_search_lock:
            if serial != self._find_search_serial:
                return False
        self.find_search_note = problem
        accordion = getattr(self, '_media_accordion', None)
        if self.popup and accordion is not None:
            accordion.refresh_find()  # Find alone: the whole popup made again would take the box away from the person typing
        return False

    # ---- what the owner does ------------------------------------------------------

    def library_choose(self, key):
        """A left click on a title of Discover or Seen: it is tracked."""
        if self.library.mark(key, 'track', time.time()):
            self._library_load_details(key)
            self.start_library_follow()  # looked for at once, not at the next check

    def library_dismiss(self, key):
        """A right click on a title of Discover: it is seen, and is not offered again."""
        self.library.mark(key, 'seen', time.time())

    def library_stop(self, key):
        """Stop tracking: the title goes to Seen, as a title the old stack stopped tracking did. What it was downloading
        is stopped, unless it is a favourite film (saved in Seen too); the files and the episodes it has stay, for when it
        is tracked again. A favourite show loses its heart instead, and so its files (`_drop_untracked_show_favourites`)."""
        self.library.mark(key, 'seen', time.time())
        self._drop_untracked_show_favourites()
        if not self.library.is_favourite(key):
            self.library_queue.cancel_group(key)
            self._library_forget_by_hand(key)

    def library_set_favourite(self, key, on):
        """The heart of a film (Watch and Seen) or of a show (Watch and Track). On: the film, or the show's next episode to
        watch, is downloaded from now on (a title nothing is kept of is looked for on the sites first). Off: the download stops and its files go to the Trash; a watched film in Seen then leaves
        nothing but the mark, so what was kept for replaying it goes too (left, the film tracked again would be in neither
        Watch nor Track, its one episode being watched)."""
        store = self.library
        if on:
            if not store.set_favourite(key, time.time()):
                return False
            self._plan_library_downloads()
            if not store.episodes(key):
                self.start_library_follow()
        else:
            store.clear_favourite(key)
            self._drop_library_downloads(key)
            marked = store.mark_of(key)
            if marked and marked['state'] == 'seen' and not store.files_of(key):
                unwatched, _new, listed = store.counts(key)
                if listed and not unwatched:
                    store.forget(key)
        GLib.idle_add(self._refresh_library_rows)
        return True

    # ---- keeping the rows in line ---------------------------------------------------

    def _refresh_library_rows(self, rebuild=False):
        """Brings the Watch rows in line with the downloads and what was watched: in place, which is all a download tick
        asks; with `rebuild` (a title came or went, something was found) the Watch and Track tabs are made again."""
        accordion = getattr(self, '_media_accordion', None)
        if self.popup and accordion is not None and getattr(accordion, 'watch_listbox', None) is not None:
            if rebuild:
                accordion.refresh_following()
            else:
                accordion.refresh_watch_rows()
        return False

    # ---- the hover's window ------------------------------------------------------------

    def _show_metadata_popover(self, row, content_widget):
        """Shows the hover of a row to the left of the popup (towards the centre of the screen), in a window of its own:
        a Gtk.Popover cannot leave its parent window."""
        if not self.popup or not self.popup.get_visible():
            return
        if getattr(self, '_metadata_popover_row', None) == row:
            return  # already showing for this row
        self._hide_metadata_popover()

        meta_window = Gtk.Window(type=Gtk.WindowType.POPUP)
        meta_window.set_decorated(False)
        meta_window.set_skip_taskbar_hint(True)
        meta_window.set_skip_pager_hint(True)
        meta_window.set_type_hint(Gdk.WindowTypeHint.TOOLTIP)
        meta_window.set_keep_above(True)
        meta_window.add(content_widget)
        content_widget.show_all()

        main_x, main_y = self.popup.get_position()
        main_w, _main_h = self.popup.get_size()
        meta_window_width = main_w  # as wide as the popup
        meta_window_height = 400
        meta_x = main_x - meta_window_width - 12  # 12 px from the popup
        meta_y = main_y  # its top level with the popup's

        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        geo = monitor.get_geometry()
        meta_x = max(meta_x, geo.x)
        meta_y = max(meta_y, geo.y)
        if meta_y + meta_window_height > geo.y + geo.height:
            meta_y = geo.y + geo.height - meta_window_height

        meta_window.move(meta_x, meta_y)
        meta_window.resize(meta_window_width, meta_window_height)
        meta_window.show_all()
        self._metadata_popover = meta_window
        self._metadata_popover_row = row

    def _hide_metadata_popover(self):
        """Hides the hover if it is showing."""
        if getattr(self, '_metadata_popover', None):
            self._metadata_popover.destroy()
            self._metadata_popover = None
            self._metadata_popover_row = None

    def _on_media_row_enter(self, widget, event):
        """The pointer is on a row of the Media accordion: the hover of its title (a row has its data in `popover_data`)."""
        data = getattr(widget, 'popover_data', None)
        if data and data.get('type') == 'library':
            return self.library_row_entered(widget, data)
        return False

    def _on_media_row_leave(self, widget, event):
        GLib.timeout_add(100, self._hide_metadata_popover)  # the pointer left the row
        return False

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
        if not (details_stale(row, now) or wants_omdb):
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
            if token and row and details_stale(row, time.time()):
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
                    _log(f'library: {row["title"]} ({row["imdb_id"]}): {error}')
                    # (not for OMDb's answer about one title, nor with the day's requests used up: nothing was asked then)
                    if not isinstance(error, OmdbTitleError) and self._omdb_quota.left():
                        self.note_request_failure()
        except TmdbError as error:
            _log(f'library: {error}')
            self.note_request_failure()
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


class LibraryAccordion:
    """The Movies accordion (it was called Media): a slide-up accordion (Gtk.Revealer) with a Gtk.Notebook of four tabs, Watch (what can be watched
    or is downloading), Discover (the catalogs; its tab says `Find`, which is shorter), Track (what is looked for and followed) and Seen (what was seen; a click
    tracks it again). It is collapsed by default and its header, `Movies (6 - 20)`, shows the rows of Watch and then those
    of Discover. The rows of Discover, Track and Seen are made when the accordion is opened, not each time the popup is
    built: a popup that is built with it closed asks the store for counts only. Above Find's list is a bar: a switch of
    the kind (All, Movies, Series) and a Filter button (a genre, a minimum of stars); what they say is the app's
    `find_filter`, and the counts of the tab and the header stay the whole list's. Above Seen's list is a switch, All or the
    favourite films (`\u2665`), kept by the app as `seen_view`; beside it, while All is listed, its order, A\u2013Z or
    Last watched, kept as `seen_sort`; the films of Watch and of Seen
    and the shows of Watch and of Track have a heart that makes them favourites."""

    def __init__(self, parent):
        self.parent = parent  # The PopupMixin instance
        getattr(parent, 'forget_watch_now_failures', lambda: None)()  # what a failed watch now said was for the popup it was said in
        getattr(parent, 'forget_stream_failures', lambda: None)()  # so was what a failed stream of Watch said
        if not hasattr(parent, 'find_filter'):
            parent.find_filter = FindFilter()
        if not hasattr(parent, 'track_kind'):
            parent.track_kind = 'all'
        if not hasattr(parent, 'seen_view'):
            parent.seen_view = 'all'
        if not hasattr(parent, 'seen_sort'):
            parent.seen_sort = 'az'
        self.revealer = None
        self.notebook = None
        self.header_button = None
        self.header_label = None
        self.watch_scroller = None
        self.discover_scroller = None
        self.discover_page = None  # the bar and the scroller of Find
        self.track_page = None  # the bar and the scroller of Track
        self._track_kind_buttons = {}
        self.track_count = None
        self.seen_page = None  # the bar and the scroller of Seen
        self._seen_view_buttons = {}
        self._seen_sort_buttons = {}
        self._seen_sort_switch = None
        self.seen_count = None
        self.dismissed_scroller = None
        self.track_scroller = None
        self.watch_listbox = None
        self.discover_listbox = None
        self.dismissed_listbox = None
        self.track_listbox = None
        self._tab_labels = {}  # tab index -> label widget for updating counts
        self._find_items = []  # the titles Find lists before the filter (discover_item), while its rows are there
        self._kind_buttons = {}
        self.filter_label = None
        self.find_count = None
        self.search_entry = None  # the box of Find's bar
        self._keys = None  # its hold on the keyboard (keygrab.KeyboardGrab)
        self._hovered_row = None
        self._built = set()  # the pages (1 Find, 2 Track, 3 Seen) whose rows are there: each is made when first shown

    def _on_header_clicked(self, _btn):
        """Toggle the revealer."""
        expanded = not self.revealer.get_reveal_child()
        self.revealer.set_reveal_child(expanded)
        if expanded:
            self._ensure_built()

    def expand(self):
        """Opens it with the rows of every tab (for the tests and the golden files: a click on the header makes only those of
        the tab in front, see `_ensure_built`)."""
        if not self.revealer.get_reveal_child():
            self.revealer.set_reveal_child(True)
        self._ensure_built(every_tab=True)

    def build(self):
        """Build the accordion widget: a header button + revealer with notebook."""
        # Header button that toggles the revealer (no icon, no chevron, centered text)
        self.header_button = Gtk.Button()
        self.header_button.set_relief(Gtk.ReliefStyle.NONE)
        self.header_button.get_style_context().add_class('media-accordion-header')
        self.header_button.connect('clicked', self._on_header_clicked)

        header_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        header_box.set_margin_start(6)
        header_box.set_margin_end(6)
        header_box.set_margin_top(4)
        header_box.set_margin_bottom(4)
        header_box.set_halign(Gtk.Align.CENTER)
        header_box.set_hexpand(True)

        self.header_label = Gtk.Label(label='Movies')
        self.header_label.set_xalign(0.5)  # centered
        # a long count shortens its name with an ellipsis: three headers share the line, and the popup is not made wider
        self.header_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.header_label.set_hexpand(True)
        header_box.pack_start(self.header_label, True, True, 0)

        self.header_button.add(header_box)

        # Revealer with slide-up animation
        self.revealer = Gtk.Revealer()
        self.revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        self.revealer.set_transition_duration(200)
        self.revealer.set_reveal_child(False)  # collapsed by default

        # Notebook with four tabs
        self.notebook = Gtk.Notebook()
        self.notebook.set_show_tabs(True)
        self.notebook.set_show_border(False)
        self.notebook.set_scrollable(False)  # no arrows: the four tabs share the width of the popup (see _add_tab)
        self.notebook.get_style_context().add_class('media-tabs')  # narrow tabs: POPUP_CSS
        self.revealer.add(self.notebook)

        # Tab 0: Watch - downloadable episodes
        self.watch_listbox = Gtk.ListBox()
        self.watch_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.watch_listbox.connect('row-activated', self._on_watch_row_activated)
        self.watch_listbox.connect('button-press-event', self._on_watch_button_press)
        self.watch_scroller = Gtk.ScrolledWindow()
        self.watch_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        # Do NOT set_propagate_natural_height - it breaks scrolling inside Revealer/Notebook
        self.watch_scroller.add(self.watch_listbox)
        self._add_tab(self.watch_scroller, 'Watch', 0)

        # Tab 1: Discover - IMDb charts
        self.discover_listbox = Gtk.ListBox()
        self.discover_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.discover_listbox.connect('row-activated', self._on_discover_row_activated)
        self.discover_listbox.connect('button-press-event', self._on_discover_button_press)
        self.discover_scroller = Gtk.ScrolledWindow()
        self.discover_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.discover_scroller.add(self.discover_listbox)
        self.discover_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.discover_page.pack_start(self._build_find_bar(), False, False, 0)
        self.discover_page.pack_start(self.discover_scroller, True, True, 0)
        self._add_tab(self.discover_page, 'Find', 1)  # (the Discover tab: Find is shorter, the four tabs share a narrow popup)

        # Tab 2: Track - titles being looked for and series being followed
        self.track_listbox = Gtk.ListBox()
        self.track_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.track_listbox.connect('row-activated', self._on_track_row_activated)
        self.track_listbox.connect('button-press-event', self._on_track_button_press)
        self.track_scroller = Gtk.ScrolledWindow()
        self.track_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.track_scroller.add(self.track_listbox)
        self.track_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.track_page.pack_start(self._build_track_bar(), False, False, 0)
        self.track_page.pack_start(self.track_scroller, True, True, 0)
        self._add_tab(self.track_page, 'Track', 2)

        # Tab 3: Seen - titles that were dismissed; a click puts one back on the watch list (Track)
        self.dismissed_listbox = Gtk.ListBox()
        self.dismissed_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.dismissed_listbox.connect('row-activated', self._on_dismissed_row_activated)
        self.dismissed_scroller = Gtk.ScrolledWindow()
        self.dismissed_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.dismissed_scroller.add(self.dismissed_listbox)
        self.seen_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.seen_page.pack_start(self._build_seen_bar(), False, False, 0)
        self.seen_page.pack_start(self.dismissed_scroller, True, True, 0)
        self._add_tab(self.seen_page, 'Seen', 3)

        # Constrain the notebook height so scrolled windows can scroll: the accordion gets half the screen (the same
        # height as the Music accordion, see media_accordion_height)
        self.notebook.set_size_request(-1, media_accordion_height())

        # Set up hover events for metadata popovers
        self._setup_listbox_hover_events()
        self.notebook.connect('switch-page', lambda _notebook, _page, index: self._build_tab(index))

        return self.header_button, self.revealer

    def _add_tab(self, child, title, index):
        """Add a tab to the notebook with a label that can be updated for counts."""
        label = Gtk.Label(label=title)
        label.set_xalign(0.5)
        label.set_margin_start(2)
        label.set_margin_end(2)
        # A label that can be cut short lets a notebook that cannot scroll be narrower than its tabs: a long
        # count shortens its title with an ellipsis, and the popup is not made wider (nor arrows shown).
        label.set_ellipsize(Pango.EllipsizeMode.END)
        self._tab_labels[index] = label
        self.notebook.append_page(child, label)
        self.notebook.child_set_property(child, 'tab-expand', True)

    def _setup_listbox_hover_events(self):
        """Connect motion and leave events to accordion listboxes for metadata popover tracking."""
        for listbox in (self.watch_listbox, self.discover_listbox, self.track_listbox, self.dismissed_listbox):
            listbox.connect('motion-notify-event', self._on_listbox_motion)
            listbox.connect('leave-notify-event', self._on_listbox_leave)
            # Enable motion and leave events
            listbox.set_events(listbox.get_events() | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self._hovered_row = None

    def _on_listbox_motion(self, listbox, event):
        """Track mouse motion over a list to show the hover of the row the pointer is on."""
        row = listbox.get_row_at_y(int(event.y))
        if row and (hasattr(row, 'discovery_item') or hasattr(row, 'track_key') or hasattr(row, 'library_key')):
            box = row.get_child()
            if box and getattr(box, 'popover_data', None) and self._hovered_row != row:
                self._hovered_row = row
                self.parent._on_media_row_enter(box, None)
        elif self._hovered_row:
            self._hovered_row = None  # the pointer left every row that has a hover
            GLib.timeout_add(100, self.parent._hide_metadata_popover)
        return False

    def _on_listbox_leave(self, listbox, event):
        """Mouse left the listbox entirely."""
        self._hovered_row = None
        GLib.timeout_add(100, self.parent._hide_metadata_popover)
        return False

    def dispose(self):
        """Called before the popup that holds this accordion is destroyed. Destroying the popup does not
        destroy the rows of these lists (the lists hold them and this object holds the lists, and the
        buttons' handlers hold this object), so every rebuild of the popup left its rows, the accordion and
        their widgets behind: about 30 kB for each title of the Discover tab, per rebuild."""
        if self._keys is not None:
            self._keys.release()
        for listbox in (self.watch_listbox, self.discover_listbox, self.track_listbox, self.dismissed_listbox):
            _destroy_rows(listbox)
        self._hovered_row = None

    def _clear_listbox(self, listbox):
        for child in listbox.get_children():
            listbox.remove(child)

    def _discover_row(self, item, meta):
        """The row of a title (Discover and Seen tabs): its name, then its kind as a tag (MOVIE or SERIES), the rating and the
        genres. Not where it was found."""
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(True)
        row.discovery_item = item  # for click/dismiss handlers

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.set_margin_start(6)
        box.set_margin_end(6)
        box.set_margin_top(3)
        box.set_margin_bottom(3)

        box.pack_start(self._move_badge(item), False, False, 0)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text_box.set_hexpand(True)
        title_label = Gtk.Label()
        title_label.set_markup(f'<b>{GLib.markup_escape_text(item["title"])}</b>')
        title_label.set_xalign(0)
        title_label.set_ellipsize(Pango.EllipsizeMode.END)
        title_label.set_hexpand(True)
        text_box.pack_start(title_label, False, False, 0)

        # Show genre and rating
        api_genre = meta.get('genre') if meta else None
        site_genre = ', '.join(item['genre']) if item.get('genre') else None
        rating = item.get('rating') or (meta.get('imdb_rating') if meta else None)  # the chart's own word first
        genre = item['line'] if 'line' in item else ' '.join(part for part in (f'⭐ {rating}' if rating else '', f'🎭 {api_genre or site_genre}' if (api_genre or site_genre) else '') if part)

        genre_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        genre_box.set_hexpand(True)
        genre_box.set_halign(Gtk.Align.FILL)
        tag_label = Gtk.Label()
        tag_label.set_markup(kind_tag(item.get('type')))
        genre_box.pack_start(tag_label, False, False, 0)
        if genre:
            genre_label = Gtk.Label(label=genre)
            genre_label.set_xalign(0)
            genre_label.get_style_context().add_class('menu-text')
            genre_label.set_ellipsize(Pango.EllipsizeMode.END)
            genre_label.set_max_width_chars(60)
            genre_box.pack_start(genre_label, False, False, 0)
        text_box.pack_start(genre_box, True, True, 0)
        row.line_label = genre_label if genre else None

        box.pack_start(text_box, True, True, 0)

        row.add(box)
        return row

    @staticmethod
    def _move_badge(item):
        """The left cell of a Discover row: a green ▲ or a red ▼ and the number of places the title last
        moved in its chart (kept until it moves again). Empty, but as wide, for one that has not moved,
        so that the titles stay in line."""
        moved = item.get('moved')
        badge = Gtk.Label()
        badge.set_width_chars(4)
        badge.set_margin_end(6)
        if isinstance(moved, int) and not isinstance(moved, bool) and moved:
            color = MEDIA_MARKER_COLORS['ready'] if moved > 0 else MEDIA_MARKER_COLORS['failed']
            badge.set_markup(f'<span foreground="{color}">{"▲" if moved > 0 else "▼"}{abs(moved)}</span>')
        return badge

    def _on_discover_row_activated(self, _listbox, row):
        if hasattr(row, 'discovery_item'):
            self._chosen(row.discovery_item)

    def _drop_discover_row(self, item):
        for row in self.discover_listbox.get_children():
            if getattr(row, 'discovery_item', {}).get('_cache_key') == item.get('_cache_key'):
                self.discover_listbox.remove(row)
        self._find_items = [i for i in self._find_items if i['_cache_key'] != item.get('_cache_key')]
        self._update_find_bar()
        self._update_tab_counts()

    def _on_dismissed_row_activated(self, _listbox, row):
        """A click on a row of Seen: a favourite film is played again from its site (F2 of FAVOURITES-PLAN.md), any other title
        is tracked again."""
        if not hasattr(row, 'discovery_item'):
            return
        if self.parent.library.is_favourite(row.discovery_item['_cache_key']):
            self.parent.replay_favourite(row.discovery_item['_cache_key'])
        else:
            self._brought_back(row.discovery_item)

    def _on_track_row_activated(self, _listbox, row):
        # Left-click on track row - could trigger a manual search
        pass

    def _on_track_button_press(self, _listbox, event):
        if event.button == 3:  # right-click
            row = self.track_listbox.get_row_at_y(int(event.y))
            if row and hasattr(row, 'track_key'):
                self._on_stop_tracking_clicked(None, row.track_key, None)
                return True
        return False

    def collapse(self):
        if self._keys is not None:
            self._keys.release()
        if self.revealer.get_reveal_child():
            self.revealer.set_reveal_child(False)

    def _counts(self):
        store = self.parent.library
        return {0: len(self.watch_listbox.get_children()), 1: store.discover_count(self.parent._library_catalog_ids()),
                2: store.track_count(), 3: store.marked_count('seen')}

    def refresh(self):
        self._refresh_watch_tab()
        if self.revealer.get_reveal_child():
            for index in sorted(self._built):  # (a tab never shown has no rows to make again)
                self._refresh_tab(index)
            self._ensure_built()
        else:
            for listbox in (self.discover_listbox, self.track_listbox, self.dismissed_listbox):
                _destroy_rows(listbox)
            self._find_items = []
            self._update_find_bar()
            self._update_track_bar(0, 0)
            self._update_seen_bar(0, 0)
            self._built.clear()
        self._update_tab_counts()
        self._update_header_label()

    def _refresh_tab(self, index):
        (self._refresh_discover_tab, self._refresh_track_tab, self._refresh_dismissed_tab)[index - 1]()

    def _build_tab(self, index):
        """Makes the rows of Find (1), Track (2) or Seen (3) if they are not there: a tab does it when it is first shown, so
        that opening Movies does not make those of tabs nobody looks at."""
        if index in (1, 2, 3) and index not in self._built:  # (-1: the notebook is not on screen yet; 0 is Watch)
            self._refresh_tab(index)
            self._built.add(index)

    def _ensure_built(self, every_tab=False):
        for index in (1, 2, 3) if every_tab else (self.notebook.get_current_page(),):
            self._build_tab(index)
        self._update_header_label()

    def _update_header_label(self):
        counts = self._counts()
        if counts[0] + counts[1] > 0:  # Watch's rows, then Discover's: `Movies (6 - 20)`
            self.header_label.set_markup(f'<b>Movies ({counts[0]} - {counts[1]})</b>')  # the numbers as big and bold as the name
        else:
            self.header_label.set_markup('<b>Movies</b>')

    def _update_tab_counts(self):
        counts = self._counts()
        for index, label in self._tab_labels.items():
            title = ['Watch', 'Find', 'Track', 'Seen'][index]
            if counts[index] > 0:
                label.set_markup(f'<b>{title} ({counts[index]})</b>')  # the numbers as big and bold as the name
            else:
                label.set_markup(f'<b>{title}</b>')

    def _library_row(self, data, item=None):
        """The row of a title for Discover and Seen: the old row, asked for its hover by the title's key. `item` is
        `discover_item(data, ...)` when the caller has made it."""
        item = item or discover_item(data, self.parent.library.genres(), today())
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

    def _find_row(self, data, item):
        """A row of Find: the title's row, and while its watch now goes on, or after it failed, the second line is what that
        says (`library_watch_now`)."""
        said = self.parent.library_watch_now.get(data['key'])
        row = self._library_row(data, {**item, 'line': said} if said else item)
        row.find_item = item  # as it was without the words of the watch now, to make the row again
        return row

    def refresh_find_row(self, key):
        """The row of one title of Find made again where it stands: what its watch now says changed. A title the filter
        hides has no row, and none is made."""
        row = next((r for r in self.discover_listbox.get_children() if getattr(r, 'discovery_item', {}).get('_cache_key') == key), None)
        data = self.parent.library.title(key)
        if row is not None and data is not None:
            fresh = self._find_row(data, row.find_item)
            self.discover_listbox.insert(fresh, row.get_index())
            self.discover_listbox.remove(row)
            fresh.show_all()
        return False

    def _refresh_discover_tab(self):
        self._clear_listbox(self.discover_listbox)
        leftover = self.parent.library_leftover_notice()
        if leftover:
            self.discover_listbox.add(self._notice_row(leftover))
        if self.parent.library_notice:
            self.discover_listbox.add(self._notice_row(self.parent.library_notice))
        omdb_note = self.parent.omdb_notice()
        if omdb_note:
            self.discover_listbox.add(self._notice_row(omdb_note))
        store, query = self.parent.library, self.filter.query
        searched = self.parent.find_search_note if query else None  # SEARCHING, or why TMDb did not answer
        if searched:
            self.discover_listbox.add(self._notice_row(searched))
        if query:  # what TMDb found, not the catalogs; nothing of an earlier search while this one is asked for
            rows = [] if searched == SEARCHING else store.discover([SEARCH_CATALOG])
        else:
            rows = store.discover(self.parent._library_catalog_ids())
        genres, day = store.genres(), today()
        self._find_items = [discover_item(data, genres, day) for data in rows]
        by_key = {item['_cache_key']: data for data, item in zip(rows, self._find_items)}
        listed = 0
        for item in self.filter.ordered(i for i in self._find_items if self.filter.matches(i)):
            self.discover_listbox.add(self._find_row(by_key[item['_cache_key']], item))
            listed += 1
        if self._find_items and not listed:
            self.discover_listbox.add(self._notice_row('Nothing matches the filter.'))
        if query and not searched:
            line = search_notice(query, len(self._find_items), store.search_left_out())
            if line:
                self.discover_listbox.add(self._notice_row(line))
        self.discover_listbox.show_all()
        self._update_find_bar()
        self._update_tab_counts()

    def _refresh_dismissed_tab(self):
        """Seen: every title in alphabetical order or the one watched last first (`seen_sort`), or, with the heart of the switch, the favourite films, the one replayed
        least recently first, each saying how often and when it was played. A film has a heart."""
        self._clear_listbox(self.dismissed_listbox)
        store = self.parent.library
        total = store.marked_count('seen')
        if self.parent.seen_view == 'favourites':
            now, genres, day = time.time(), store.genres(), today()
            rows = store.favourites('seen')
            for data in rows:
                item = discover_item(data, genres, day)
                said = favourite_line(data['plays'], data['last_played'], data['added'], now)
                item['line'] = f'{said} \u00b7 {item["line"]}' if item['line'] else said
                self.dismissed_listbox.add(self._seen_row(data, item))
            shown = len(rows)
            if total and not shown:
                self.dismissed_listbox.add(self._notice_row('No favourite film is in Seen yet: click the \u2661 of a film.'))
        else:
            shown = total
            for data in store.marked('seen', last_watched=self.parent.seen_sort == 'watched'):
                self.dismissed_listbox.add(self._seen_row(data))
        self.dismissed_listbox.show_all()
        self._update_seen_bar(shown, total)
        self._update_tab_counts()

    def refresh_seen(self):
        """Seen made again (its rows are there only once its tab has been shown)."""
        if 3 in self._built:
            self._refresh_dismissed_tab()
        return False

    def refresh_seen_row(self, key):
        """The row of one title of Seen made again where it stands: what its replay says changed (`library_replays`)."""
        if 3 not in self._built:
            return False
        row = next((r for r in self.dismissed_listbox.get_children() if getattr(r, 'discovery_item', {}).get('_cache_key') == key), None)
        data = self.parent.library.title(key)
        if row is not None and data is not None:
            fresh = self._seen_row(data, row.seen_item)
            self.dismissed_listbox.insert(fresh, row.get_index())
            self.dismissed_listbox.remove(row)
            fresh.show_all()
        return False

    def _seen_row(self, data, item=None):
        """A row of Seen: the title's row, and for a film a heart at its end. While a favourite's replay is going on, or
        after it failed, the second line is what that says (`library_replays`)."""
        item = item or discover_item(data, self.parent.library.genres(), today())
        said = self.parent.library_replays.get(data['key'])
        download = None
        if data['type'] == 'movie' and not said:
            download = self.parent.library_download_words(data['key'])
        line = said or ' \u00b7 '.join(part for part in (download and download[0], item['line']) if part)
        row = self._library_row(data, {**item, 'line': line})
        row.seen_item = item  # as it was without the replay's and the download's words, to make the row again
        row.download = download
        if download:
            row.set_tooltip_text(download[1])
        if data['type'] == 'movie':
            row.library_heart = self._heart_button(data['key'])
            row.get_child().pack_start(row.library_heart, False, False, 0)
        return row

    def refresh_seen_downloads(self):
        """The rows of Seen brought in line with the downloads (a download ticks often): the words are changed in place, so
        that the hover stays on its row."""
        if 3 not in self._built:
            return
        for row in self.dismissed_listbox.get_children():
            if not hasattr(row, 'library_heart') or self.parent.library_replays.get(row.discovery_item['_cache_key']):
                continue
            download = self.parent.library_download_words(row.discovery_item['_cache_key'])
            if download == row.download:
                continue
            line = ' \u00b7 '.join(part for part in (download and download[0], row.seen_item['line']) if part)
            if row.line_label is None or not line:  # a row with no second line has no label to change
                self.refresh_seen_row(row.discovery_item['_cache_key'])
                continue
            row.download = download
            row.line_label.set_text(line)
            row.set_tooltip_text(download[1] if download else None)

    def _build_seen_bar(self):
        """The bar above Seen's list: the switch All | \u2665, the order of All, and while the first narrows the list
        `1 of 3`. The list of favourites has its own order, so it shows no order switch."""
        bar = self._new_list_bar()
        switch, self._seen_view_buttons = self._build_kind_switch(self.parent.seen_view, self._on_seen_view_toggled, SEEN_VIEWS)
        bar.pack_start(switch, False, False, 0)
        order, self._seen_sort_buttons = self._build_kind_switch(self.parent.seen_sort, self._on_seen_sort_toggled, SEEN_SORTS)
        order.show_all()  # then left alone by the popup's show_all: it is hidden while the favourites are listed
        order.set_no_show_all(True)
        order.set_visible(self.parent.seen_view == 'all')
        self._seen_sort_switch = order
        bar.pack_start(order, False, False, 0)
        self.seen_count = Gtk.Label()
        self.seen_count.set_xalign(1)
        self.seen_count.set_hexpand(True)
        self.seen_count.get_style_context().add_class('menu-text')
        bar.pack_start(self.seen_count, True, True, 0)
        return bar

    def _on_seen_view_toggled(self, button, view):
        if button.get_active() and self.parent.seen_view != view:
            self.parent.seen_view = view
            self._seen_sort_switch.set_visible(view == 'all')
            self._refresh_dismissed_tab()

    def _on_seen_sort_toggled(self, button, sort):
        if button.get_active() and self.parent.seen_sort != sort:
            self.parent.seen_sort = sort
            self._refresh_dismissed_tab()

    def _update_seen_bar(self, shown, total):
        """`1 of 3` on the right of Seen's bar while the switch narrows its list."""
        narrowed = self.parent.seen_view != 'all' and total
        self.seen_count.set_text(f'{shown} of {total}' if narrowed else '')

    # ---- the heart of a title --------------------------------------------------------

    def _heart_button(self, key):
        """The \u2661 or \u2665 at the end of a row: a film's in Watch and Seen, a show's in Watch and Track."""
        button = Gtk.Button()
        button.set_relief(Gtk.ReliefStyle.NONE)
        button.set_focus_on_click(False)
        button.connect('clicked', self._on_heart_clicked, key)
        self._show_heart(button, key)
        return button

    def _show_heart(self, button, key):
        store = self.parent.library
        favourite, show = store.is_favourite(key), store.title(key)['type'] == 'tv'
        button.set_label('\u2665' if favourite else '\u2661')
        if favourite:
            tip = f'A favourite: click to take the heart off and move its {"files" if show else "file"} to the Trash'
        elif show:
            tip = 'Click to make this show a favourite and keep its next episode downloaded'
        else:
            tip = 'Click to make this film a favourite and download it'
        button.set_tooltip_text(tip)

    def _on_heart_clicked(self, button, key):
        """Turns the heart (see `library_set_favourite`). Seen's list of favourites is made again at once, because a film
        leaves it. A show has a heart in Watch and in Track: both are brought in line."""
        self.parent.library_set_favourite(key, not self.parent.library.is_favourite(key))
        self._show_heart(button, key)
        for listbox in (self.watch_listbox, self.track_listbox):
            for row in listbox.get_children() if listbox is not None else ():
                if key in (getattr(row, 'library_key', None), getattr(row, 'track_key', None)) and hasattr(row, 'library_heart'):
                    self._show_heart(row.library_heart, key)
        if 3 in self._built and self.parent.seen_view == 'favourites':
            self._refresh_dismissed_tab()

    def _refresh_track_tab(self):
        self._clear_listbox(self.track_listbox)
        store = self.parent.library
        counts = store.watch_counts()
        total = shown = 0
        for item in store.following():
            listed = counts.get(item['key'], (0, 0, 0))[2]
            if item['type'] == 'movie' and listed:
                continue  # a film that a site has is in Watch, not here
            total += 1
            if is_kind(self.parent.track_kind, item['type']):
                self.track_listbox.add(self._library_track_row(item, listed))
                shown += 1
        if total and not shown:
            self.track_listbox.add(self._notice_row('Nothing matches the switch.'))
        self.track_listbox.show_all()
        self._update_track_bar(shown, total)
        self._update_tab_counts()

    def _update_track_bar(self, shown, total):
        """`1 of 2` on the right of Track's bar while the switch narrows its list."""
        narrowed = self.parent.track_kind != 'all' and total
        self.track_count.set_text(f'{shown} of {total}' if narrowed else '')

    def _library_track_row(self, data, listed):
        """A tracked title: what it is, where it is followed or why not yet, and a button for where a show is started from. A
        right click on the row stops tracking it (`_on_track_button_press`)."""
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

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text_box.set_hexpand(True)
        title_label = Gtk.Label()
        title_label.set_markup(f'<b>{GLib.markup_escape_text(data["title"])}</b>')
        title_label.set_xalign(0)
        title_label.set_ellipsize(Pango.EllipsizeMode.END)
        title_label.set_hexpand(True)
        text_box.pack_start(title_label, False, False, 0)
        status = track_line(data, listed, today(), self.parent.library_errors.get(key))
        status_label = Gtk.Label()
        status_label.set_markup(f'<span size="small"><i>{GLib.markup_escape_text(status)}</i></span>')
        status_label.set_xalign(0)
        status_label.set_ellipsize(Pango.EllipsizeMode.END)
        status_label.get_style_context().add_class('menu-text')
        status_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)  # the kind tag, then the status
        tag_label = Gtk.Label()
        tag_label.set_markup(kind_tag(data['type']))
        status_box.pack_start(tag_label, False, False, 0)
        status_box.pack_start(status_label, True, True, 0)
        text_box.pack_start(status_box, False, False, 0)
        box.pack_start(text_box, True, True, 0)

        if data['type'] == 'tv':
            start = start_label(data['start'])
            start_btn = Gtk.Button(label=f'From {start}' if start else 'Start from…')
            start_btn.set_relief(Gtk.ReliefStyle.NONE)
            start_btn.get_style_context().add_class('menu-text')
            start_btn.set_tooltip_text('Skips the episodes before the one you choose: they are not downloaded '
                                       'and not counted as new.')
            start_btn.connect('clicked', self._on_start_from_clicked, data)
            box.pack_start(start_btn, False, False, 0)
            row.library_heart = self._heart_button(key)
            box.pack_start(row.library_heart, False, False, 0)

        box.popover_data = {'type': 'library', 'key': key}
        row.add(box)
        return row

    @property
    def filter(self):
        return self.parent.find_filter

    def _build_find_bar(self):
        """The bar above Find's list: the switch of the kind, the Filter button (genre and stars, in a popover) and, while a
        filter is set, how many titles are listed of how many."""
        bar = self._new_list_bar()
        switch, self._kind_buttons = self._build_kind_switch(self.filter.kind, self._on_kind_toggled)
        bar.pack_start(switch, False, False, 0)

        button = Gtk.Button()
        inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.filter_label = Gtk.Label(label='Filter')
        self.filter_label.set_ellipsize(Pango.EllipsizeMode.END)  # a long genre never widens the popup
        self.filter_label.set_max_width_chars(16)
        inner.pack_start(self.filter_label, True, True, 0)
        inner.pack_start(Gtk.Label(label='▾'), False, False, 0)
        button.add(inner)
        button.connect('clicked', self._on_filter_clicked)
        bar.pack_start(button, False, False, 0)

        entry = self.search_entry = Gtk.SearchEntry()  # a search of TMDb, asked with Enter
        entry.set_placeholder_text('Search TMDb')
        entry.set_max_length(SEARCH_MAX_CHARS)
        entry.set_width_chars(1)  # it takes what the bar has left, and does not widen the popup
        entry.set_text(self.filter.typed)
        if not tmdb_key():
            entry.set_sensitive(False)
            entry.set_tooltip_text(NO_KEY_NOTICE)
        self._keys = KeyboardGrab(entry)
        entry.connect('button-press-event', self._on_search_pressed)
        entry.connect('changed', self._on_search_changed)
        entry.connect('activate', self._on_search_activated)
        bar.pack_start(entry, True, True, 0)

        self.find_count = Gtk.Label()
        self.find_count.set_xalign(1)
        self.find_count.set_ellipsize(Pango.EllipsizeMode.END)  # the box and the count never widen the popup: the count gives way first
        self.find_count.get_style_context().add_class('menu-text')
        bar.pack_start(self.find_count, False, False, 0)
        self._update_find_bar()
        return bar

    def _new_list_bar(self):
        """The bar above the list of Find or of Track."""
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bar.get_style_context().add_class('list-bar')  # roomier buttons than the popup's 1px: POPUP_CSS
        bar.set_margin_start(6)
        bar.set_margin_end(6)
        bar.set_margin_top(3)
        bar.set_margin_bottom(3)
        return bar

    @staticmethod
    def _build_kind_switch(current, on_toggled, options=FIND_KINDS):
        """A switch as a box of toggle buttons and the buttons by name: All | Movies | Series (`options`: pairs of a name and
        its text, as FIND_KINDS and SEEN_VIEWS); `on_toggled(button, kind)` is connected once `current` is set, because
        building is not a choice."""
        switch = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        switch.get_style_context().add_class('linked')
        buttons, group = {}, None
        for kind, text in options:
            button = Gtk.RadioButton.new_with_label_from_widget(group, text)
            button.set_mode(False)  # a toggle button, not a radio dot
            group = group or button
            if kind == current:
                button.set_active(True)
            button.connect('toggled', on_toggled, kind)
            buttons[kind] = button
            switch.pack_start(button, False, False, 0)
        return switch, buttons

    def _build_track_bar(self):
        """The bar above Track's list: the switch of the kind and, while it narrows the list, `1 of 2`."""
        bar = self._new_list_bar()
        switch, self._track_kind_buttons = self._build_kind_switch(self.parent.track_kind, self._on_track_kind_toggled)
        bar.pack_start(switch, False, False, 0)
        self.track_count = Gtk.Label()
        self.track_count.set_xalign(1)
        self.track_count.set_hexpand(True)
        self.track_count.get_style_context().add_class('menu-text')
        bar.pack_start(self.track_count, True, True, 0)
        return bar

    def _on_track_kind_toggled(self, button, kind):
        if button.get_active() and self.parent.track_kind != kind:
            self.parent.track_kind = kind
            self._refresh_track_tab()

    def _update_find_bar(self):
        """What the Filter button says, and on the right `12 of 20` while a filter is set and Find has rows, then `by stars` when
        the list is sorted."""
        flt = self.filter
        self.filter_label.set_text(flt.label())
        listed = sum(1 for row in self.discover_listbox.get_children() if hasattr(row, 'discovery_item'))
        total = len(self._find_items)
        parts = [f'{listed} of {total}' if flt.active and total else '', 'by stars' if flt.sort == 'stars' else '']
        self.find_count.set_text(' · '.join(part for part in parts if part))

    def _on_kind_toggled(self, button, kind):
        if button.get_active() and self.filter.kind != kind:
            self.filter.kind = kind
            if self.filter.query:  # TMDb is asked for that kind: Movies gives films, not the films among mixed hits
                self._ask_search()
            else:
                self._refresh_discover_tab()

    def _on_search_pressed(self, _entry, event):
        if event.button == 1:
            self._keys.take()  # the popup has no keyboard of its own (keygrab.py)
        return False

    def _on_search_changed(self, entry):
        text = entry.get_text()
        self.filter.typed = text
        if not text.strip() and self.filter.query:  # emptied: the catalogs come back
            self._stop_search()

    def _on_search_activated(self, entry):
        self._keys.release()
        text = entry.get_text().strip()
        if text:
            self.filter.query = text
            self._ask_search()
        elif self.filter.query:
            self._stop_search()

    def _ask_search(self):
        self.parent.library_search(self.filter.query, self.filter.kind)
        self._refresh_discover_tab()

    def _stop_search(self):
        self.filter.query = ''
        self.parent.library_search_stop()
        self._refresh_discover_tab()

    def refresh_find(self):
        """Find's list made again (a search was answered): nothing while the accordion is shut or before Find was shown."""
        if 1 in self._built and self.revealer.get_reveal_child():
            self._refresh_discover_tab()

    def take_escape(self):
        """Escape in the popup: a search box that is being typed in clears its text (and, empty, lets go of the keyboard and leaves the
        key to close the popup). True when the key was used."""
        if self._keys is None or not self._keys.held:
            return False
        if self.search_entry.get_text():
            self.search_entry.set_text('')
            return True
        self._keys.release()
        return False

    def _on_sort_toggled(self, button, sort):
        if button.get_active() and self.filter.sort != sort:
            self.filter.sort = sort
            self._refresh_discover_tab()

    def _on_stars_toggled(self, button, stars):
        if button.get_active() and self.filter.stars != stars:
            self.filter.stars = stars
            self._refresh_discover_tab()

    def _on_genre_toggled(self, button, genre):
        if button.get_active() and self.filter.genre != genre:
            self.filter.genre = genre
            self._refresh_discover_tab()

    def _on_filter_clicked(self, button):
        """A popover on the Filter button; what is chosen in it applies at once."""
        popover = Gtk.Popover.new(button)
        popover.add(self._filter_content(popover))
        popover.connect('closed', self.parent.on_launcher_closed)
        popover.show_all()
        popover.popup()

    def _filter_content(self, popover):
        """The order of the list (the chart's or the most stars first), the minimum of stars (as the row shows it: IMDb's where it
        is known, TMDb's otherwise) and one genre of the titles of the kind the switch has, and a button to clear the last two."""
        flt = self.filter
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.get_style_context().add_class('find-filter')
        for side in ('start', 'end', 'top', 'bottom'):
            getattr(box, f'set_margin_{side}')(8)

        sort_title = Gtk.Label()
        sort_title.set_markup('<b>Sort</b>')
        sort_title.set_xalign(0)
        box.pack_start(sort_title, False, False, 0)
        sort_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        sort_box.get_style_context().add_class('linked')
        group = None
        for value, text in FIND_SORTS:
            radio = Gtk.RadioButton.new_with_label_from_widget(group, text)
            radio.set_mode(False)
            group = group or radio
            if value == flt.sort:
                radio.set_active(True)
            radio.connect('toggled', self._on_sort_toggled, value)
            sort_box.pack_start(radio, False, False, 0)
        box.pack_start(sort_box, False, False, 0)

        stars_title = Gtk.Label()
        stars_title.set_markup('<b>Stars</b>')
        stars_title.set_xalign(0)
        box.pack_start(stars_title, False, False, 0)
        stars_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        stars_box.get_style_context().add_class('linked')
        group = None
        for value, text in ((None, 'Any'), *((minimum, f'{minimum:g}+') for minimum in FIND_STARS)):
            radio = Gtk.RadioButton.new_with_label_from_widget(group, text)
            radio.set_mode(False)
            group = group or radio
            if value == flt.stars:
                radio.set_active(True)
            radio.connect('toggled', self._on_stars_toggled, value)
            stars_box.pack_start(radio, False, False, 0)
        box.pack_start(stars_box, False, False, 0)

        genre_title = Gtk.Label()
        genre_title.set_markup('<b>Genre</b>')
        genre_title.set_xalign(0)
        box.pack_start(genre_title, False, False, 0)
        names = find_genres(self._find_items, flt.kind)
        if flt.genre and flt.genre not in names:
            names.insert(0, flt.genre)  # one the switch has since left: still shown, so that it can be taken off
        genre_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        group = None
        for value, text in ((None, 'Any genre'), *((name, name) for name in names)):
            radio = Gtk.RadioButton.new_with_label_from_widget(group, text)
            group = group or radio
            if value == flt.genre:
                radio.set_active(True)
            radio.connect('toggled', self._on_genre_toggled, value)
            genre_box.pack_start(radio, False, False, 0)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(200)
        scroller.add(genre_box)
        box.pack_start(scroller, False, False, 0)

        clear = Gtk.Button(label='Clear')
        clear.set_sensitive(bool(flt.genre) or flt.stars is not None)
        clear.connect('clicked', self._on_filter_clear, popover)
        box.pack_start(clear, False, False, 0)
        return box

    def _on_filter_clear(self, _button, popover):
        self.filter.clear_extras()
        popover.popdown()
        self._refresh_discover_tab()

    def _on_start_from_clicked(self, button, data):
        """A popover on the button to choose the season and episode a show is to be watched from."""
        popover = Gtk.Popover.new(button)
        popover.add(self._start_from_content(data, popover))
        popover.connect('closed', self.parent.on_launcher_closed)
        popover.show_all()
        popover.popup()

    def _start_from_content(self, data, popover):
        current = data['start']
        start = current or (1, 1)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for margin in ('start', 'end', 'top', 'bottom'):
            getattr(box, f'set_margin_{margin}')(8)
        heading = Gtk.Label()
        heading.set_markup(f'<b>{GLib.markup_escape_text(data["title"])}</b>')
        heading.set_xalign(0)
        heading.set_ellipsize(Pango.EllipsizeMode.END)
        heading.set_max_width_chars(36)
        heading.get_style_context().add_class('menu-text')
        box.pack_start(heading, False, False, 0)

        fields = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        spins = {}
        for index, (name, top) in enumerate((('season', 99), ('episode', 999))):
            spin = Gtk.SpinButton.new_with_range(0, top, 1)
            spin.set_numeric(True)
            spin.set_width_chars(3)
            spin.set_value(start[index])
            spins[name] = spin
            label = Gtk.Label(label=name.title())
            label.get_style_context().add_class('menu-text')
            fields.pack_start(label, False, False, 0)
            fields.pack_start(spin, False, False, 0)
        box.pack_start(fields, False, False, 0)

        problem = Gtk.Label()  # what TMDb's seasons say against the numbers chosen
        problem.set_xalign(0)
        problem.set_line_wrap(True)
        problem.set_max_width_chars(36)
        problem.get_style_context().add_class('menu-text')
        box.pack_start(problem, False, False, 0)

        here = Gtk.Button(label='Start here')
        here.set_tooltip_text('The episodes before this one are not downloaded and not counted as new.')
        here.connect('clicked', self._on_start_chosen, data, popover, spins, problem)
        box.pack_start(here, False, False, 0)
        beginning = Gtk.Button(label='From the beginning')
        beginning.set_sensitive(current is not None)
        beginning.connect('clicked', self._on_start_cleared, data['key'], popover)
        box.pack_start(beginning, False, False, 0)
        return box

    def _on_start_chosen(self, _btn, data, popover, spins, problem):
        spins['season'].update()  # a number that was typed and not yet taken
        spins['episode'].update()
        start = (spins['season'].get_value_as_int(), spins['episode'].get_value_as_int())
        message = check_start(start, data['seasons'])
        if message:  # the popover stays, with the reason
            problem.set_text(message)
            return
        popover.popdown()
        self._start_changed(data['key'], start)

    def _on_start_cleared(self, _btn, key, popover):
        popover.popdown()
        self._start_changed(key, None)

    def _start_changed(self, key, start):
        self.parent.library_set_start(key, start)
        GLib.idle_add(self.refresh_following)

    def _refresh_watch_tab(self):
        """The tracked titles that have something to watch or are being downloaded."""
        self._clear_listbox(self.watch_listbox)
        parent = self.parent
        counts = parent.library.watch_counts()
        for key in parent.library_watch_keys(counts):
            self.watch_listbox.add(self._library_watch_row(key, counts.get(key, (0, 0, 0))))
        self.watch_listbox.show_all()
        self._update_tab_counts()

    def refresh_following(self):
        """The Watch, Track and Seen tabs made again, with the counts: a title came, went or was found."""
        self._refresh_watch_tab()
        for index in (2, 3):
            if index in self._built:
                self._refresh_tab(index)
        self._update_tab_counts()
        self._update_header_label()
        return False

    def refresh_watch_rows(self):
        """The Watch rows brought in line in place (a download ticks often); made again when the titles listed changed."""
        parent = self.parent
        self.refresh_seen_downloads()
        counts = parent.library.watch_counts()
        rows = [row for row in self.watch_listbox.get_children() if hasattr(row, 'library_key')]
        if [row.library_key for row in rows] != parent.library_watch_keys(counts):
            return self.refresh_following()
        for row in rows:
            self._update_library_row(row, counts.get(row.library_key, (0, 0, 0)))
        return False

    def _library_watch_row(self, key, counts):
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(True)
        row.library_key = key
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        box.set_margin_start(3)
        box.set_margin_end(3)
        row.media_marker = Gtk.Label()
        box.pack_start(row.media_marker, False, False, 0)
        row.media_label = Gtk.Label()
        row.media_label.set_xalign(0)
        row.media_label.set_ellipsize(Pango.EllipsizeMode.END)  # a long title shrinks, the stats stay visible
        box.pack_start(row.media_label, False, False, 0)
        row.media_stats = Gtk.Label()
        box.pack_start(row.media_stats, False, False, 0)
        filler = Gtk.Box()
        filler.set_hexpand(True)
        box.pack_start(filler, True, True, 0)
        row.library_heart = self._heart_button(key)
        box.pack_start(row.library_heart, False, False, 0)
        row.add(box)
        # the hover is asked for by the list's pointer motion, as for Discover and Track (`_on_listbox_motion`)
        box.popover_data = {'type': 'library', 'key': key}
        self._update_library_row(row, counts)
        return row

    def _update_library_row(self, row, counts):
        name, text, stats, tooltip, color = self.parent.library_row_view(row.library_key, counts)
        escape = GLib.markup_escape_text
        row.media_marker.set_markup(f'<span foreground="{MEDIA_MARKER_COLORS[color]}">\u25cf</span>')
        row.media_label.set_markup(f'<span foreground="#000000"><b>{escape(name)}</b>{f" - {escape(text)}" if text else ""}</span>')
        row.media_stats.set_markup(f'<span foreground="#000000">- {escape(stats)}</span>' if stats else '')
        row.set_tooltip_markup(tooltip or None)

    def _on_watch_row_activated(self, _listbox, row):
        if hasattr(row, 'library_key'):
            self.parent.on_library_row_clicked(row.library_key)

    def _on_watch_button_press(self, _listbox, event):
        if event.button == 3:  # right-click
            row = self.watch_listbox.get_row_at_y(int(event.y))
            if row and hasattr(row, 'library_key'):
                self.parent.show_library_menu(row, event)
                return True
        return False

    def _chosen(self, item):
        """A title of Discover was clicked: it is tracked, and the row goes."""
        self.parent.library_choose(item['_cache_key'])
        self._drop_discover_row(item)
        self._refresh_track_tab()
        self._update_header_label()

    def _on_discover_button_press(self, _listbox, event):
        if event.button == 2:  # middle click: watch now, from the site, nothing kept (F3 of FAVOURITES-PLAN.md)
            row = self.discover_listbox.get_row_at_y(int(event.y))
            if row and hasattr(row, 'discovery_item'):
                self.parent.watch_now(row.discovery_item['_cache_key'])
                return True
            return False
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
