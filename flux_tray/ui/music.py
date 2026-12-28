"""Music in the popup: the playlists of [music], playing them in a second mpv, saving songs and the offline list. What a
playlist is, and what is kept of it, is in ../music.py and what plays it in ../audio.py (docs/MEDIA-PLAN.md, section 6);
this is the part that draws it and runs the readings and the downloads."""

import os
import threading
import time as time_module

from .. import audio
from .. import playback
from ..gi_env import GLib, Gtk, Pango
from ..config import load_media_settings, load_music_settings, load_music_sources
from ..desktop import move_to_trash
from ..dlqueue import DownloadJob, DownloadQueue
from ..log import _log
from ..mediafiles import partial_files
from ..music import (
    SAVED, SAVED_NAME, downloaded_song, find_playing_track, needs_network, playable, playing_tip, playlist_row_view, read_playlist,
    saved_basepath, music_source_kind, track_can_be_saved, track_label, track_names, track_row_view, write_saved_m3u,
)
from ..network import run_when_online
from ..ytdlp import download_ytdlp_audio
from .rows import MEDIA_MARKER_COLORS, _destroy_rows, describe_media_error, media_accordion_height


MUSIC_REREAD_SECONDS = 24 * 3600  # a playlist that is opened and was read longer ago than this is read again
MUSIC_POLL_SECONDS = 2  # how often mpv is asked what it plays, while something is playing
MAX_TRACK_ROWS = 300  # the rows an open playlist shows; the rest is counted


class MusicMixin:
    # ---- what a FluxTray keeps of its music ------------------------------------

    def init_music(self, store):
        """`store` is a music.MusicStore. Everything else is in memory only."""
        self.music = store
        self.music_errors = {}  # source -> why its last reading failed
        self.music_queue = DownloadQueue(describe_error=describe_media_error, on_change=self._music_queue_changed)
        self._music_lock = threading.Lock()  # guards the set below
        self._music_reading = set()  # the sources being read now
        self._music_expanded = set()  # the playlists whose tracks are shown
        self._music_started = None  # the source of the playlist that was started last
        self._music_now = None  # what mpv said it plays at the last look: audio.player_status(), or None
        self._music_track_cache = None  # ((source, path), track, name) of the song that plays: found once per song
        self._music_poll = None  # the GLib source that asks mpv what it plays, while something is playing
        self._music_idle_since = None  # since when the player has been idle
        self._music_asking = False  # a thread is asking mpv right now
        if audio.pause not in playback.VIDEO_START_HOOKS:
            playback.VIDEO_START_HOOKS.append(audio.pause)  # a film or a live stream that starts pauses the music

    # ---- reading the playlists -------------------------------------------------

    def initial_music_check(self):
        """At the start: reads the playlists never read (those on this computer at once, the others when there is a
        connection) and queues the saved songs whose files are not there."""
        self.music_sync()
        run_when_online(self.plan_music_downloads)
        return False

    def music_sync(self, force=()):
        """Starts reading what has to be read: a playlist that was never read and has not failed since, and those in
        `force` (opened and older than a day, or to be tried again). Playlists that need the network wait for it. Called
        whenever the accordion is built, so a line added to config.conf is read when the popup is next opened."""
        sources = load_music_sources()
        self.music.keep_only([s for s, _n, _sh, _lo in sources])
        wanted = []
        with self._music_lock:
            for source, _name, _shuffle, _loop in sources:
                if source in self._music_reading or (needs_network(source) and not getattr(self, 'online', True)):
                    continue
                if source in force or (self.music.info(source) is None and source not in self.music_errors):
                    self._music_reading.add(source)
                    wanted.append(source)
        if wanted:
            threading.Thread(target=self._read_music, args=(wanted,), daemon=True).start()

    def _read_music(self, sources):
        ytdlp = load_media_settings()['ytdlp']
        for source in sources:
            try:
                read = read_playlist(source, ytdlp)
                self.music.merge(source, read['title'], read['tracks'], time_module.time())
                self.music_errors.pop(source, None)
            except Exception as error:  # a network that is gone, a source yt-dlp cannot read, a folder that moved
                self.music_errors[source] = describe_media_error(error)
                if needs_network(source):
                    self.note_request_failure()
            finally:
                with self._music_lock:
                    self._music_reading.discard(source)
        GLib.idle_add(self._rebuild_music)

    def _rebuild_music(self):
        accordion = getattr(self, '_music_accordion', None)
        if self.popup and accordion is not None and getattr(accordion, 'listbox', None) is not None:
            accordion.refresh()
        return False

    # ---- downloads (saving a song) ----------------------------------------------

    def _music_queue_changed(self):
        GLib.idle_add(self._refresh_music_rows)  # whichever thread changed the queue

    def plan_music_downloads(self):
        """Queues the saved songs whose files are not there (a download that failed, or was cut short by quitting)."""
        jobs = [self._music_job(song['site'], song['id']) for song in self.music.waiting()]
        if jobs:
            self.music_queue.enqueue(jobs)

    def _music_job(self, site, track_id):
        return DownloadJob(('music', site, track_id), lambda control: self._download_song(site, track_id, control), 'music')

    def _download_song(self, site, track_id, control):
        """The job of one song: runs on the download queue's thread, raises when the download fails, and leaves no
        partial file behind when it was cancelled."""
        song = self.music.saved_song(site, track_id)
        if song is None or song['path']:
            return
        root = load_music_settings()['path']
        base = saved_basepath(root, song['playlist'], song, self.music.taken_paths())
        path = downloaded_song(base)
        if path is None:
            try:
                path = download_ytdlp_audio(song['url'], base, control.progress, control.cancelled, load_media_settings()['ytdlp'],
                                           tags=track_names(song))
            except Exception:
                if control.cancelled():
                    for partial in partial_files(base):
                        try:
                            os.remove(partial)
                        except OSError:
                            pass
                else:
                    self.note_request_failure()
                raise
        if self.music.saved_song(site, track_id) is None:  # taken off the list while it downloaded
            move_to_trash(path, root)
            return
        self.music.set_saved_file(site, track_id, path)
        write_saved_m3u(root, self.music.saved())
        GLib.idle_add(self._rebuild_music)

    def on_music_heart_clicked(self, source, track_id):
        """The heart of a track: saves the song, or tries again when saving it failed, or takes a saved song off the list
        (its file goes to the Trash)."""
        track = self.music.track(source, track_id)
        if track is None:
            return
        song = self.music.saved_song(track['site'], track['id'])
        if song and song['path']:
            self.music.unsave(track['site'], track['id'])
            threading.Thread(target=self._remove_saved_file, args=(song['path'],), daemon=True).start()
        else:
            self._keep_song(source, track, song)
        self._rebuild_music()

    def _keep_song(self, source, track, song):
        """Queues the download of a song: puts it on the list first when `song` (its entry there) is None."""
        if song is None:
            self.music.save(track, self._music_name(source) if source != SAVED else '', time_module.time())
        self.music_queue.enqueue([self._music_job(track['site'], track['id'])], front=True)

    def on_tray_right_click(self, *_args):
        """A right click on the tray icon: saves the song that plays; with nothing to save it does what a click does."""
        if self.save_playing_song():
            return
        self.toggle_popup()

    def save_playing_song(self):
        """Saves the song that plays or is paused, or tries again when saving it failed; never takes a song off the list.
        False when there is nothing to do: no song, a radio or a file on this computer, a song that is saved or on its way."""
        source, track, _name = self._music_current()
        if track is None or not track_can_be_saved(track):
            return False
        song = self.music.saved_song(track['site'], track['id'])
        failed = (self.music_queue.state(('music', track['site'], track['id'])) or {}).get('state') == 'failed'
        if song is not None and (song['path'] or not failed):
            return False
        self._keep_song(source, track, song)
        self._rebuild_music()
        self._refresh_music_rows()
        return True

    def _music_current(self):
        """(source, track, name of the source) of the song the player has now, track None when it is not one of the
        playlist's; (None, None, '') when nothing plays. Found once per song: asking for it is a query and a config read."""
        source = self._music_playing_source()
        if source is None:
            return None, None, ''
        key = (source, self._music_now['path'])
        if self._music_track_cache is None or self._music_track_cache[0] != key:
            track = find_playing_track(self.music.tracks(source), self.music.saved_paths(), key[1])
            self._music_track_cache = (key, track, self._music_name(source))
        return source, self._music_track_cache[1], self._music_track_cache[2]

    def music_tray_tip(self):
        """The lines the tray tooltip begins with while a song plays or is paused; '' when none does."""
        source, track, name = self._music_current()
        if source is None:
            return ''
        if track is not None and track['site'] == 'stream':
            track = None  # a radio: the player's title is what plays
        saved = status = None
        if track is not None:
            saved = self._saved_state(track)
            status = self.music_queue.state(('music', track['site'], track['id']))
        return playing_tip(track, name, self._music_now, saved, status, track is not None and track_can_be_saved(track))

    def _remove_saved_file(self, path):
        root = load_music_settings()['path']
        move_to_trash(path, root)
        try:
            write_saved_m3u(root, self.music.saved())
        except OSError as error:
            _log(f'could not rewrite {root}/Saved.m3u: {error!r}')
        GLib.idle_add(self._rebuild_music)

    def _saved_state(self, track):
        """None when the song is not on the list, 'waiting' when its file is not there, 'ready' when it is."""
        song = self.music.saved_song(track.get('site'), track.get('id'))
        if song is None:
            return None
        return 'ready' if song['path'] and os.path.isfile(song['path']) else 'waiting'

    # ---- playing and stopping ---------------------------------------------------

    def _music_name(self, source):
        if source == SAVED:
            return SAVED_NAME
        configured = {s: n for s, n, _sh, _lo in load_music_sources()}.get(source)
        return configured or (self.music.info(source) or {}).get('title') or source

    def _music_options(self, source):
        """(shuffle, loop) of a playlist: its line's options; Saved is shuffled when there is no connection."""
        if source == SAVED:
            return not getattr(self, 'online', True), False
        for line_source, _name, shuffle, loop in load_music_sources():
            if line_source == source:
                return shuffle, loop
        return False, False

    def _music_playing_source(self):
        """The source of the playlist that is playing now, or None."""
        now = self._music_now
        return self._music_started if now and not now['idle'] else None

    def _music_track_playing(self, track, saved_paths):
        now = self._music_now
        return bool(now and not now['idle'] and now['path'] in (track['url'], playable(track, saved_paths)))

    def on_music_row_clicked(self, source):
        """A click on a playlist row: opens its tracks (reading it again when it is older than a day), or closes them. A
        radio has no tracks to show: the click plays it. A playlist that could not be read is read again."""
        if source != SAVED and music_source_kind(source) == 'stream':
            self.on_music_play_clicked(source)
            return
        if source in self.music_errors and self.music.info(source) is None:
            self.music_errors.pop(source, None)
            self.music_sync(force=(source,))
            self._rebuild_music()
            return
        if source in self._music_expanded:
            self._music_expanded.discard(source)
        else:
            self._music_expanded.add(source)
            info = self.music.info(source)
            if source != SAVED and info and time_module.time() - info['read'] >= MUSIC_REREAD_SECONDS:
                self.music_sync(force=(source,))
        self._rebuild_music()

    def on_music_play_clicked(self, source):
        """The play button of a playlist: plays it, or stops it while it plays."""
        if self._music_playing_source() == source:
            threading.Thread(target=self._stop_music, daemon=True).start()
            return
        self.play_music(source)

    def on_music_track_clicked(self, source, track_id):
        """A click on a track: plays the playlist from it; on the track that plays, pauses or goes on."""
        track = self.music.track(source, track_id)
        if track and self._music_playing_source() == source and self._music_track_playing(track, self.music.saved_paths()):
            threading.Thread(target=audio.toggle_pause, daemon=True).start()
            return
        self.play_music(source, track_id)

    def play_music(self, source, start_id=None):
        """Plays a playlist, from the track `start_id` when it is given: the files of the saved songs where there are
        any, shuffled and looped as its line says. A playlist that needs the network is not played without it."""
        if needs_network(source) and source != SAVED and not getattr(self, 'online', True):
            return
        tracks = self.music.tracks(source)
        if not tracks:
            return
        saved_paths = self.music.saved_paths()
        title = self._music_name(source) if music_source_kind(source) == 'stream' else None
        entries = [(playable(t, saved_paths), title or track_label(t)) for t in tracks]
        start = next((i for i, t in enumerate(tracks) if t['id'] == start_id), None)
        shuffle, loop = self._music_options(source)
        if self.popup:
            self.popup.hide()
        playback.PlayRequest()  # a film still being looked for must not start over the music
        threading.Thread(target=self._start_music, args=(source, entries, start, shuffle, loop), daemon=True).start()

    def _start_music(self, source, entries, start, shuffle, loop):
        started = audio.play(entries, start, shuffle, loop)
        GLib.idle_add(self._on_music_started, source, started)

    def _on_music_started(self, source, started):
        if not started:
            _log('the music could not be started (is mpv installed?)')
            return False
        self._music_started = source
        self._music_idle_since = None
        if self._music_poll is None:
            self._music_poll = GLib.timeout_add_seconds(MUSIC_POLL_SECONDS, self._music_poll_tick)
        self._music_poll_tick()
        return False

    def _stop_music(self):
        audio.quit_player()
        GLib.idle_add(self._on_music_status, None)

    # ---- asking mpv what it plays, while it plays --------------------------------

    def _music_poll_tick(self):
        """Every two seconds while something plays: asks mpv, in a thread. Returns whether to be called again."""
        if self._music_poll is None:
            return False
        if not self._music_asking:
            self._music_asking = True
            threading.Thread(target=self._ask_music, daemon=True).start()
        return True

    def _ask_music(self):
        try:
            status = audio.player_status()
        finally:
            self._music_asking = False
        GLib.idle_add(self._on_music_status, status)

    def _on_music_status(self, status):
        """What mpv answered (None: it is not running). Quits the player once it has been idle for a while, and stops asking
        when there is nothing left to ask."""
        self._music_now = status
        if status is None:
            self._stop_music_poll()
        elif status['idle']:
            self._music_idle_since = self._music_idle_since if self._music_idle_since is not None else time_module.monotonic()
            if audio.idle_expired(self._music_idle_since, time_module.monotonic()):
                threading.Thread(target=audio.quit_player, daemon=True).start()
        else:
            self._music_idle_since = None
        self._refresh_music_rows()
        return False

    def _stop_music_poll(self):
        if self._music_poll is not None:
            GLib.source_remove(self._music_poll)
        self._music_poll = None
        self._music_idle_since = None

    # ---- the popup's rows -------------------------------------------------------

    def music_sources(self):
        """The rows of the Music accordion, in order: Saved first when a song is saved, then the playlists of [music]."""
        sources = [s for s, _n, _sh, _lo in load_music_sources()]
        return ([SAVED] if self.music.track_count(SAVED) else []) + sources

    def _music_online_for(self, source):
        return not needs_network(source) or source == SAVED or getattr(self, 'online', True)

    def build_music_playlist_row(self, source):
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(True)
        row.music_source = source
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        box.set_margin_start(3)
        box.set_margin_end(3)
        row.music_marker = Gtk.Label()
        box.pack_start(row.music_marker, False, False, 0)
        row.music_label = Gtk.Label()
        row.music_label.set_xalign(0)
        row.music_label.set_ellipsize(Pango.EllipsizeMode.END)
        box.pack_start(row.music_label, False, False, 0)
        row.music_stats = Gtk.Label()
        box.pack_start(row.music_stats, False, False, 0)
        filler = Gtk.Box()
        filler.set_hexpand(True)
        box.pack_start(filler, True, True, 0)
        row.music_play = Gtk.Button()
        row.music_play.set_relief(Gtk.ReliefStyle.NONE)
        row.music_play.set_focus_on_click(False)
        row.music_play.connect('clicked', lambda _button: self.on_music_play_clicked(source))
        box.pack_start(row.music_play, False, False, 0)
        row.add(box)
        self._update_music_row(row)
        return row

    def build_music_track_row(self, source, track):
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(True)
        row.music_source = source
        row.music_track = track['id']
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        box.set_margin_start(21)
        box.set_margin_end(3)
        row.music_marker = Gtk.Label()
        box.pack_start(row.music_marker, False, False, 0)
        row.music_label = Gtk.Label()
        row.music_label.set_xalign(0)
        row.music_label.set_ellipsize(Pango.EllipsizeMode.END)
        box.pack_start(row.music_label, False, False, 0)
        row.music_stats = Gtk.Label()
        box.pack_start(row.music_stats, False, False, 0)
        filler = Gtk.Box()
        filler.set_hexpand(True)
        box.pack_start(filler, True, True, 0)
        row.music_heart = Gtk.Button()
        row.music_heart.set_relief(Gtk.ReliefStyle.NONE)
        row.music_heart.set_focus_on_click(False)
        row.music_heart.connect('clicked', lambda _button: self.on_music_heart_clicked(source, track['id']))
        box.pack_start(row.music_heart, False, False, 0)
        row.add(box)
        self._update_music_row(row)
        return row

    def build_music_note_row(self, text):
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(False)
        label = Gtk.Label(label=text)
        label.set_xalign(0)
        label.set_margin_start(21)
        label.get_style_context().add_class('menu-text')
        row.add(label)
        return row

    def _update_music_row(self, row):
        escape = GLib.markup_escape_text
        source = row.music_source
        if hasattr(row, 'music_track'):
            self._update_music_track_row(row, escape)
            return
        info = self.music.info(source) if source != SAVED else {'title': SAVED_NAME}
        error = self.music_errors.get(source)
        playing = self._music_playing_source() == source
        count = self.music.track_count(source)
        name, stats, tooltip, color = playlist_row_view(
            self._music_name(source), (info or {}).get('title'), count, SAVED if source == SAVED else music_source_kind(source),
            saved=source == SAVED, playing=playing, error=error, read=info is not None, online=getattr(self, 'online', True))
        arrow = '\u25be' if source in self._music_expanded and self._music_online_for(source) else '\u25b8'
        row.music_marker.set_markup(f'<span foreground="{MEDIA_MARKER_COLORS[color]}">\u25cf</span>')
        row.music_label.set_markup(f'<span foreground="#000000">{arrow} <b>{escape(name)}</b></span>')
        row.music_stats.set_markup(f'<span foreground="#000000">- {escape(stats)}</span>' if stats else '')
        row.music_play.set_label('\u25a0' if playing else '\u25b6')
        row.music_play.set_tooltip_text('Stop' if playing else ('Play shuffled' if source == SAVED and not getattr(self, 'online', True) else 'Play'))
        row.music_play.set_sensitive(info is not None and count > 0)
        row.set_sensitive(self._music_online_for(source))  # greyed while there is no connection and it needs one
        row.set_tooltip_text(tooltip or None)

    def _update_music_track_row(self, row, escape):
        source = row.music_source
        track = self.music.track(source, row.music_track)
        if track is None:
            return
        saved_paths = self.music.saved_paths()
        can_save = track_can_be_saved(track)
        label, length, heart, hint, color = track_row_view(
            track, saved=self._saved_state(track), status=self.music_queue.state(('music', track['site'], track['id'])),
            playing=self._music_playing_source() == source and self._music_track_playing(track, saved_paths), can_save=can_save)
        row.music_marker.set_markup(f'<span foreground="{MEDIA_MARKER_COLORS[color]}">\u25cf</span>')
        row.music_label.set_markup(f'<span foreground="#000000">{escape(label)}</span>')
        row.music_stats.set_markup(f'<span foreground="#000000">- {escape(length)}</span>' if length else '')
        row.music_heart.set_label(heart)
        row.music_heart.set_visible(bool(heart))
        row.music_heart.set_no_show_all(not heart)
        row.music_heart.set_tooltip_text(hint or None)

    def _refresh_music_rows(self):
        """Updates the rows in place (a playing track, a percent): rebuilding the list would close what the person has open."""
        self.update_tray_tooltip()  # the song that plays is in the tray's tooltip
        accordion = getattr(self, '_music_accordion', None)
        if self.popup and accordion is not None and getattr(accordion, 'listbox', None) is not None:
            for row in accordion.listbox.get_children():
                if hasattr(row, 'music_source'):
                    self._update_music_row(row)
        return False


# ===== MusicAccordion: the playlists and their songs =========================

class MusicAccordion:
    """A slide-up accordion like PodcastAccordion, with one list: the playlists of [music] (Saved first), each followed by
    its tracks while it is open. Not shown at all while there is no playlist and no saved song."""

    def __init__(self, parent):
        self.parent = parent  # The PopupMixin instance
        self.revealer = None
        self.header_button = None
        self.header_label = None
        self.scroller = None
        self.listbox = None

    def build(self):
        """The header button and the revealer under it; both hidden until `refresh` finds something to show."""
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
        self.header_label = Gtk.Label(label='Music')
        self.header_label.set_xalign(0.5)
        # a long count shortens its name with an ellipsis: three headers share the line, and the popup is not made wider
        self.header_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.header_label.set_hexpand(True)
        header_box.pack_start(self.header_label, True, True, 0)
        self.header_button.add(header_box)

        self.revealer = Gtk.Revealer()
        self.revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        self.revealer.set_transition_duration(200)
        self.revealer.set_reveal_child(False)  # collapsed by default

        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.listbox.connect('row-activated', self._on_row_activated)
        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroller.set_size_request(-1, media_accordion_height())  # as tall as the open Media accordion, however few rows
        self.scroller.add(self.listbox)
        self.revealer.add(self.scroller)

        # show_all() on the popup must not reveal them: they show only while there is something to show (see PodcastAccordion)
        header_box.show_all()
        self.scroller.show_all()
        for widget in (self.header_button, self.revealer):
            widget.set_no_show_all(True)
            widget.hide()
        return self.header_button, self.revealer

    def _on_header_clicked(self, _btn):
        self.revealer.set_reveal_child(not self.revealer.get_reveal_child())

    def collapse(self):
        if self.revealer.get_reveal_child():
            self.revealer.set_reveal_child(False)

    def dispose(self):
        """Called before the popup that holds this accordion is destroyed (see LibraryAccordion.dispose)."""
        _destroy_rows(self.listbox)

    def refresh(self):
        """Rebuilds the rows. With nothing to show the header and the list are hidden."""
        self.parent.music_sync()
        for child in self.listbox.get_children():
            self.listbox.remove(child)
        for source in self.parent.music_sources():
            self.listbox.add(self.parent.build_music_playlist_row(source))
            if source in self.parent._music_expanded and self.parent._music_online_for(source):
                tracks = self.parent.music.tracks(source)
                for track in tracks[:MAX_TRACK_ROWS]:
                    self.listbox.add(self.parent.build_music_track_row(source, track))
                if len(tracks) > MAX_TRACK_ROWS:
                    self.listbox.add(self.parent.build_music_note_row(f'... and {len(tracks) - MAX_TRACK_ROWS} more'))
        if self.listbox.get_children():
            self.header_label.set_markup('<b>Music</b>')
            self.listbox.show_all()
            self.header_button.show()
            self.revealer.show()
        else:
            self.revealer.set_reveal_child(False)
            self.header_button.hide()
            self.revealer.hide()

    def _on_row_activated(self, _listbox, row):
        if not hasattr(row, 'music_source'):
            return
        if hasattr(row, 'music_track'):
            self.parent.on_music_track_clicked(row.music_source, row.music_track)
        else:
            self.parent.on_music_row_clicked(row.music_source)
