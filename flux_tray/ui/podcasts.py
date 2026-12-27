"""Podcasts in the popup: reading the sources of [podcasts], keeping the next episodes downloaded, playing them in mpv
and remembering what was watched. What a podcast is, and what is kept of it, is in ../podcasts.py (docs/MEDIA-PLAN.md,
section 5); this is the part that draws it and runs the checks and the downloads."""

import os
import threading
import time as time_module

from ..gi_env import GLib, Gio, Gtk, Pango
from ..config import leftover_media_sources, load_media_settings, load_podcast_sources, podcast_mode, remove_podcast_sources
from ..constants import CONFIG_FILE, MEDIA_CONFIG_DEBOUNCE_MS
from ..dlqueue import DownloadJob, DownloadQueue
from ..hls import DownloadCancelled
from ..links import is_web_url
from ..log import _log
from ..mediafiles import clean_title, download_episode, episode_basepath, episode_label, episode_paths, partial_files
from ..providers import normalize_files, normalize_saved
from ..network import run_when_online
from ..playback import (
    clear_media_playing, counts_as_watched, is_media_playing, mpv_append_playlist, mpv_append_stream, play_media_file,
    play_stream, resume_point, set_media_playing,
)
from ..podcasts import downloaded_file, podcast_row_view, read_podcast, source_kind
from ..screen import media_target_size
from ..streamwindow import StreamSession
from ..updates import topgrade_env
from ..ytdlp import download_ytdlp, find_ytdlp, mpv_ytdl_options
from ..desktop import is_mpv_fullscreen, play_notification_sound
from .rows import MEDIA_MARKER_COLORS, _destroy_rows, describe_media_error, media_accordion_height


NOTICE_NAMES_SHOWN = 4  # the lines left in [movies] that the notice names; the rest are counted
_PODCAST_NOT_HTTP = 'The feed gave an address that is not an http or https one.'
_PODCAST_MPV_REFUSED = 'mpv would not play it (is it installed?)'
_PODCAST_NOT_LOADED = 'mpv could not get this episode'
_left_out_of_streams = set()  # the options of ytdlp= that the log has said mpv's yt-dlp cannot be given


def _count_text(count, one, many):
    return f'{count} {one if count == 1 else many}'


class PodcastsMixin:
    # ---- what a FluxTray keeps of its podcasts ---------------------------------

    def init_podcasts(self, store):
        """`store` is a podcasts.PodcastStore. Everything else is in memory only."""
        self.podcasts = store
        self.podcast_errors = {}  # podcast -> why its last check failed
        self.podcast_play_errors = {}  # podcast -> why its last click could not play it from its address (mode=stream)
        self.podcast_unplayable = set()  # (podcast, episode id) that mpv could not load: said on the row until it is clicked
        self.podcast_queue = DownloadQueue(describe_error=describe_media_error, on_change=self._podcast_queue_changed)
        self._podcast_request_lock = threading.Lock()  # guards the three fields below
        self._podcast_checking = False  # a check is running
        self._podcast_pending_all = False  # a full check was asked for while one was running
        self._podcast_pending = set()  # podcasts to check once it is done
        self._podcast_session = None  # what the last click on a row started (see _follow_podcast_playback)
        self._podcast_known = set()  # the podcasts the last look at config.conf found
        self._podcast_config_monitor = None  # keeps the config.conf watcher alive
        self._podcast_config_timer = None  # the pending reaction to a change of it
        self._podcast_notice_logged = None  # the leftover lines the log has already named

    # ---- checking the sources --------------------------------------------------

    def initial_podcast_check(self):
        run_when_online(self.start_podcast_check)
        return False

    def periodic_podcast_check(self):
        self.start_podcast_check()
        GLib.timeout_add_seconds(load_media_settings()['interval'], self.periodic_podcast_check)  # the interval now in config.conf
        return False

    def start_podcast_check(self, only=None):
        """Checks every podcast, or just those in `only` (new lines of the config). A full check is skipped while another
        is running; a check of particular podcasts is queued behind it, never lost."""
        with self._podcast_request_lock:
            if only is None and self._podcast_checking:
                return
            if only is None:
                self._podcast_pending_all = True
            else:
                self._podcast_pending |= set(only)
            if self._podcast_checking:
                return  # the running check looks for requests when it finishes
            self._podcast_checking = True
        threading.Thread(target=self._check_podcasts_guarded, daemon=True).start()

    def _check_podcasts_guarded(self):
        while True:
            with self._podcast_request_lock:
                everything, wanted = self._podcast_pending_all, set(self._podcast_pending)
                self._podcast_pending_all, self._podcast_pending = False, set()
                if not everything and not wanted:
                    self._podcast_checking = False  # decided under the lock, so no request slips in unseen
                    return
            try:
                self._check_podcasts(None if everything else wanted)
            except BaseException:
                with self._podcast_request_lock:
                    self._podcast_checking = False
                raise

    def _check_podcasts(self, only=None):
        """Reads the podcasts of [podcasts] (or those in `only`), remembers what is new, then queues the downloads. A
        podcast that cannot be read keeps what is known of it. A feed that has not changed since the last read is not
        read again (its ETag and Last-Modified are sent)."""
        ytdlp = load_media_settings()['ytdlp']
        new_total = 0
        for url, _name, _keep in load_podcast_sources():
            if only is not None and url not in only:
                continue
            info = self.podcasts.info(url) or {}
            try:
                read = read_podcast(url, ytdlp, info.get('etag'), info.get('modified'))
            except Exception as error:  # network, a bad feed, yt-dlp: try again at the next check
                self.podcast_errors[url] = describe_media_error(error)
                if not isinstance(error, ValueError):
                    self.note_request_failure()
                continue
            self.podcast_errors.pop(url, None)
            if read is not None:
                new_total += len(self.podcasts.merge(url, read['title'], read['episodes'], read['etag'], read['modified']))
        GLib.idle_add(self._on_podcasts_new if new_total else self._refresh_podcast_rows)
        self._plan_podcast_downloads()

    def _on_podcasts_new(self):
        if not is_mpv_fullscreen():
            play_notification_sound()  # only the sound: a podcast never opens the popup by itself
        if self.popup and self.popup.get_visible():
            self._refresh_podcast_rows()
        return False

    def watch_podcast_config(self):
        """Looks out for changes to config.conf, so that a podcast added by an editor is read at once instead of at the
        next check."""
        self._podcast_known = {u for u, _n, _k in load_podcast_sources()}
        try:
            self._podcast_config_monitor = Gio.File.new_for_path(CONFIG_FILE).monitor_file(Gio.FileMonitorFlags.NONE, None)
        except GLib.Error:
            return  # no file monitoring here: new podcasts wait for the next check
        self._podcast_config_monitor.connect('changed', self._on_podcast_config_event)

    def _on_podcast_config_event(self, _monitor, _file, _other, _event):
        if self._podcast_config_timer is not None:
            GLib.source_remove(self._podcast_config_timer)  # one reaction to a burst of events
        self._podcast_config_timer = GLib.timeout_add(MEDIA_CONFIG_DEBOUNCE_MS, self._podcast_config_changed)

    def _podcast_config_changed(self):
        self._podcast_config_timer = None
        urls = [u for u, _n, _k in load_podcast_sources()]
        new = [u for u in urls if u not in self._podcast_known]
        self._podcast_known = set(urls)
        if new:
            self.start_podcast_check(only=new)
        else:  # a name or a keep= may have changed: show it and keep the right ones downloaded
            threading.Thread(target=self._plan_podcast_downloads, daemon=True).start()
            self._refresh_podcast_rows()
        return False

    # ---- downloads --------------------------------------------------------------

    def _podcast_queue_changed(self):
        GLib.idle_add(self._refresh_podcast_rows)  # whichever thread changed the queue

    @staticmethod
    def _podcast_file_ready(episode):
        return bool(episode['video']) and os.path.exists(episode['video'])

    def _podcast_name(self, url):
        """What the podcast is called: its name in the config, else what its source calls it, else its address."""
        configured = {u: n for u, n, _k in load_podcast_sources()}.get(url)
        return configured or (self.podcasts.info(url) or {}).get('title') or url

    def _podcast_streams(self, url):
        """Whether this podcast is played from the address of its episodes and not from files: mode=stream of [podcasts], for
        a feed and for a YouTube or `yt-dlp:` podcast alike (`url` is only the podcast it is asked of)."""
        return podcast_mode() == 'stream'

    def _podcast_keep(self, url):
        """How many unwatched episodes of a podcast are kept ready: `keep=` of its line, else `ahead=` of [movies]."""
        keep = {u: k for u, _n, k in load_podcast_sources()}.get(url)
        return load_media_settings()['ahead'] if keep is None else keep

    def _plan_podcast_downloads(self):
        """Queues the next `keep` unwatched episodes of every podcast that are not on disk (`keep=` of its line, else
        `ahead=` of [movies]); one that is already there, under the name it would be given, is taken as it is. A podcast
        that is played from its address (mode=stream) gets none, and what waits in the queue for it is dropped; the
        download that runs finishes."""
        ahead = load_media_settings()['ahead']
        jobs, streamed = [], set()
        for url, _name, keep in load_podcast_sources():
            if self._podcast_streams(url):
                streamed.add(url)
                continue
            wanted = ahead if keep is None else keep
            if wanted <= 0 or self.podcasts.info(url) is None:
                continue
            for episode in self.podcasts.next_unwatched(url, wanted):
                if not self._podcast_file_ready(episode) and not self._adopt_podcast_file(url, episode):
                    jobs.append(self._podcast_job(url, episode['id']))
        if streamed:
            self.podcast_queue.drop_waiting(streamed)
        if jobs:
            self.podcast_queue.enqueue(jobs)

    def _podcast_base(self, url, episode):
        """Where an episode's files go, without the extension."""
        info = self.podcasts.info(url) or {}
        return episode_basepath(load_media_settings()['path'], self._podcast_name(url), episode,
                                self.podcasts.taken_paths(url, episode['id']), names=(info.get('title'),))

    def _adopt_podcast_file(self, url, episode):
        """Takes a finished file that the episode would be given as its own: it was downloaded before, by this app or
        by the one before it. True when there was one."""
        found = downloaded_file(self._podcast_base(url, episode))
        if found:
            self.podcasts.set_file(url, episode['id'], found)
        return bool(found)

    def _podcast_job(self, url, episode_id):
        return DownloadJob((url, episode_id), lambda control: self._download_podcast_episode(url, episode_id, control), url)

    def _download_podcast_episode(self, url, episode_id, control):
        """The job of one episode: runs on the download queue's thread, raises when the download fails, and leaves
        no partial file behind when it was cancelled (a failed one keeps them, so the next try carries on)."""
        episode = self.podcasts.episode(url, episode_id)
        if episode is None:
            return
        settings = load_media_settings()
        base = self._podcast_base(url, episode)
        try:
            if source_kind(url) == 'ytdlp':
                saved = download_ytdlp(episode, base, control.progress, control.cancelled, settings['ytdlp'], media_target_size())
            else:
                files = normalize_files({'video': {'url': episode['url'], 'ext': episode['ext'] or '.mp3'}, 'subs': []})
                paths = episode_paths(settings['path'], self._podcast_name(url), episode, files,
                                      self.podcasts.taken_paths(url, episode_id), names=((self.podcasts.info(url) or {}).get('title'),))
                saved = download_episode(paths, files, progress=control.progress, cancelled=control.cancelled, screen=media_target_size())
            saved = normalize_saved(saved)
        except Exception as error:
            if isinstance(error, DownloadCancelled) or control.cancelled():
                for path in partial_files(base):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
            else:
                self.note_request_failure()
            raise
        self.podcasts.set_file(url, episode_id, saved['video'], saved['subs'])
        if is_media_playing(url) and not self._podcast_streams(url):  # mpv is on this podcast: the new episode joins its playlist (not a stream's: the file would be played)
            mpv_append_playlist(saved['video'], self._podcast_play_title(url, episode))

    def _podcast_downloading(self, url):
        return any(key[0] == url and status.get('state') in ('queued', 'downloading')
                   for key, status in self.podcast_queue.states().items())

    # ---- playing and remembering ------------------------------------------------

    def _podcast_play_title(self, url, episode):
        name = self._podcast_name(url)
        shown = clean_title(episode.get('title'), (name, (self.podcasts.info(url) or {}).get('title')))
        return f"{name} \u00b7 {' '.join(p for p in (episode_label(episode), shown) if p)}".strip()

    def on_podcast_row_clicked(self, url):
        """Plays a podcast's next unwatched episode (the newest), with the other downloaded unwatched ones behind it as a
        playlist, or starts downloading it first."""
        waiting = self.podcasts.next_unwatched(url, 1)
        if not waiting:
            if url in self.podcast_errors and not self.podcasts.counts(url)[2]:
                self.start_podcast_check(only={url})  # never read, and failing: this is the retry
            return
        episode = waiting[0]
        if self._podcast_streams(url):
            self._stream_podcast(url, episode)
            return
        if not self._podcast_file_ready(episode):
            state = self.podcast_queue.state((url, episode['id']))
            if not state or state['state'] == 'failed':
                self.podcast_queue.enqueue([self._podcast_job(url, episode['id'])], front=True)
            return
        playlist = [(e['video'], self._podcast_play_title(url, e))
                    for e in self.podcasts.next_unwatched(url, 100) if self._podcast_file_ready(e)]
        if self.popup:
            self.popup.hide()
        episode_id, stopped = episode['id'], {}
        session = self._podcast_session = object()  # whatever is started after this one is not followed by it
        set_media_playing(url, episode_id)
        start = episode['resume']
        play_media_file(episode['video'], self._podcast_play_title(url, episode), start=start, on_stopped=stopped.update,
                        sleep_seconds=load_media_settings()['sleep'],
                        on_finished=lambda percent, remaining: GLib.idle_add(self._on_podcast_played, url, episode_id, percent,
                                                                             remaining, dict(stopped), start),
                        follow=lambda new_path: self._follow_podcast_playback(url, session, new_path))
        for path, title in playlist[1:]:  # the first is playing; mpv goes on to the others by itself
            mpv_append_playlist(path, title)

    def _stream_podcast(self, url, episode):
        """A click on a podcast's row in mode=stream: its next unwatched episode is played from the address the feed gives
        it, from where it stopped, and the next `keep` unwatched ones (else `ahead=`) are appended to mpv's list under their
        own titles, all at once (a feed's address needs no looking up and has no lifetime to speak of). A YouTube or
        `yt-dlp:` podcast is played the same way from the page of each episode, which mpv's own yt-dlp reads when it reaches
        the entry, with the options of `mpv_ytdl_options` (the ones a download asks for, and `ytdlp=` of [movies]) and the
        yt-dlp the app found; the page is the address the session knows, as mpv keeps it as the entry's `path`. mpv goes on to
        the next by itself, as it does through files. Nothing is saved; the watcher marks an episode watched or keeps its place
        (`_on_podcast_played`) and follows mpv on to the others (`_follow_podcast_playback`, by the addresses the session
        knows). When mpv will not play it the row says so, and goes on saying it until the popup is built again."""
        self.podcast_play_errors.pop(url, None)
        self.podcast_unplayable.discard((url, episode['id']))
        first = episode['url']
        if not is_web_url(first):
            self._podcast_play_failed(url, _PODCAST_NOT_HTTP)
            return
        asking = {}  # what mpv is told besides the address: nothing for a feed's, its yt-dlp's options for a page it reads
        if source_kind(url) == 'ytdlp':
            try:
                path = find_ytdlp(topgrade_env())  # the one the downloads use: mpv may not have its directory on its PATH
            except ValueError as error:
                self._podcast_play_failed(url, str(error))
                return
            pairs, left_out = mpv_ytdl_options(load_media_settings()['ytdlp'], media_target_size())
            for option in left_out:
                if option not in _left_out_of_streams:
                    _left_out_of_streams.add(option)
                    _log(f'ytdlp= of [movies]: {option} cannot be given to mpv\'s yt-dlp and is left out when a podcast is streamed')
            asking = {'ytdl': pairs, 'ytdl_path': path}
        rest = [e for e in self.podcasts.next_unwatched(url, 100)  # (as many as a playlist of files holds)
                if e['id'] != episode['id'] and is_web_url(e['url'])][:self._podcast_keep(url)]
        episode_id, stopped, start = episode['id'], {}, episode['resume']
        session = self._podcast_session = StreamSession(url)  # whatever is started after this one is not followed by it
        session.add(first, episode_id)
        set_media_playing(url, episode_id)
        played = play_stream(first, self._podcast_play_title(url, episode), stop_at_end=False, start=start,
                             on_stopped=stopped.update, sleep_seconds=load_media_settings()['sleep'],
                             on_finished=lambda percent, remaining: GLib.idle_add(self._on_podcast_played, url, episode_id, percent,
                                                                                  remaining, dict(stopped), start),
                             follow=lambda new_path: self._follow_podcast_playback(url, session, new_path), **asking)
        if not played:
            clear_media_playing(url, episode_id)
            self._podcast_play_failed(url, _PODCAST_MPV_REFUSED)
            return
        if self.popup:
            self.popup.hide()
        for later in rest:  # the first is playing; mpv goes on to the others by itself
            session.add(later['url'], later['id'])  # (before mpv has it: the watcher is quick)
            if not mpv_append_stream(later['url'], self._podcast_play_title(url, later), stop_at_end=False, **asking):
                session.forget(later['url'])
        GLib.idle_add(self._refresh_podcast_rows)

    def _podcast_play_failed(self, url, sentence):
        self.podcast_play_errors[url] = sentence
        self._refresh_podcast_rows()

    def forget_podcast_play_failures(self):
        """The sentence that says why a podcast could not be played from its address is shown until the popup is built again
        (`PodcastAccordion.refresh` calls this)."""
        self.podcast_play_errors.clear()

    def _on_podcast_played(self, url, episode_id, percent, remaining, info=None, start=None):
        """Playback of an episode ended. `info` says where it stopped and how much of it was played (seeking over parts
        is not playing); `start` is where it carried on from, all of which counts as seen. Watched through: marked.
        Otherwise the place is remembered for the next time."""
        info = info or {}
        played, duration = info.get('played'), info.get('duration')
        fraction = (played + (start or 0.0)) / duration if isinstance(played, (int, float)) and duration else None
        if info.get('failed'):
            self.podcast_unplayable.add((url, episode_id))
        if counts_as_watched(percent, remaining, fraction):
            self.mark_podcast_watched(url, episode_id)
        elif info.get('position') is not None:  # nothing seen means nothing to change
            self.podcasts.set_resume(url, episode_id, resume_point(info['position'], watched=False))
        clear_media_playing(url, episode_id)  # only if mpv has not gone on to another episode, which keeps its own mark
        GLib.idle_add(self._refresh_podcast_rows)
        return False

    def _follow_podcast_playback(self, url, session, new_path):
        """Called by the watcher (a thread) when mpv went on by itself, through its playlist, to `new_path`. If that is a
        downloaded, unwatched episode of this podcast and nothing was started after the click that made `session`, it is
        watched like the first. Returns what the watcher needs for that, or None for a file that is not ours."""
        if session is not self._podcast_session:
            return None
        if isinstance(session, StreamSession):  # played from addresses (mode=stream): the session says which is which
            found = session.episode_of(new_path)
            if found is None or not any(e['id'] == found for e in self.podcasts.next_unwatched(url, 10000)):
                return None
        else:
            found = next((e['id'] for e in self.podcasts.next_unwatched(url, 10000) if e['video'] == new_path), None)
        if found is None:
            return None
        set_media_playing(url, found)  # a download that finishes now is appended to this playlist
        GLib.idle_add(self._refresh_podcast_rows)
        stopped = {}
        return {'on_stopped': stopped.update,
                'on_finished': lambda percent, remaining: GLib.idle_add(self._on_podcast_played, url, found, percent, remaining,
                                                                       dict(stopped), None)}

    def mark_podcast_watched(self, url, episode_id):
        self.podcasts.mark_watched(url, episode_id, time_module.time())
        self._plan_podcast_downloads()  # keeps the next ones ready
        self._refresh_podcast_rows()
        threading.Thread(target=self._prune_watched_podcast_files, args=(url,), daemon=True).start()

    def mark_podcast_unwatched(self, url, episode_id):
        """Puts a watched episode back as not watched (it was counted by mistake, say the person fell asleep). True when
        it was watched."""
        if not self.podcasts.mark_unwatched(url, episode_id):
            return False
        self._plan_podcast_downloads()  # its file may have gone to the Trash with `behind`
        self._refresh_podcast_rows()
        return True

    def skip_podcast_episode(self, url, episode_id):
        """Skips an episode that is not watched: it is not played and does not come back (`PodcastStore.mark_skipped`), and the
        row goes on to the next one. A download of it that waits is dropped and one that runs is told to stop; a file that is
        already on disk stays. Nothing is skipped while mpv is on this podcast (the row says `playing`: what it plays is not
        skipped from under it). True when it was skipped."""
        if is_media_playing(url) or not self.podcasts.mark_skipped(url, episode_id, time_module.time()):
            return False
        self.podcast_queue.cancel_keys([(url, episode_id)])
        self._plan_podcast_downloads()  # the next ones are kept ready instead
        self._refresh_podcast_rows()
        return True

    def _prune_watched_podcast_files(self, url):
        """With `behind` set, only that many of the most recently watched episodes of a podcast keep their files: the
        files of older watched ones go to the Trash. They stay watched, so they are not downloaded again."""
        behind = load_media_settings()['behind']
        if behind is None:
            return
        watched = self.podcasts.files_watched(url)  # the one watched first first
        doomed = watched[:-behind] if behind else watched
        gone = [episode_id for episode_id, files in doomed if self._trash_episode_files(files)]
        if gone:
            self.podcasts.clear_files(url, gone)
            GLib.idle_add(self._refresh_podcast_rows)

    # ---- removing a podcast -----------------------------------------------------

    def _consumed_podcasts(self):
        """[(podcast, display name)] of the podcasts of [podcasts] that have been read and have nothing unwatched left."""
        return [(url, name or self._podcast_name(url)) for url, name, _keep in load_podcast_sources()
                if self.podcasts.counts(url)[2] and self.podcasts.counts(url)[0] == 0]

    def remove_consumed_podcasts(self, urls):
        """Takes podcasts whose episodes are all watched off the list: their lines go out of [podcasts] and what is known
        of them is forgotten. The files stay on disk. One that has something unwatched left, or that is not in the config
        any more, is left alone (decided now, not when a menu was drawn). If the config cannot be written, nothing is
        forgotten. Returns the podcasts taken off."""
        consumed = {url for url, _name in self._consumed_podcasts()}
        wanted = [url for url in urls if url in consumed]
        if not wanted:
            return []
        remove_podcast_sources(wanted)
        still = {u for u, _n, _k in load_podcast_sources()}
        gone = [url for url in wanted if url not in still]
        for url in gone:
            self.podcast_queue.cancel_group(url, wait=5)
            self.podcasts.forget(url)
            self.podcast_errors.pop(url, None)
        self._podcast_known -= set(gone)  # adding the podcast again later reads it as new
        if gone:
            GLib.idle_add(self._media_rows_removed, gone)  # the rows are the main loop's
        return gone

    def _podcast_menu_remove(self, _button, popover, urls):
        popover.popdown()
        threading.Thread(target=self.remove_consumed_podcasts, args=(list(urls),), daemon=True).start()

    def _podcast_menu_unwatch(self, _button, popover, url, episode_id):
        popover.popdown()
        self.mark_podcast_unwatched(url, episode_id)

    def _podcast_menu_skip(self, _button, popover, url, episode_id):
        popover.popdown()
        self.skip_podcast_episode(url, episode_id)

    def _podcast_menu_content(self, url, popover):
        """What the right-click menu of a podcast row holds: skipping the episode the row shows (greyed while the podcast plays),
        removal of this podcast when everything in it is watched (the button says why when it is not), taking the last watched
        episode back as not watched, bringing the last skipped one back, and, when more than one podcast is finished, removal
        of all of those at once."""
        consumed = self._consumed_podcasts()
        unwatched, _news, listed = self.podcasts.counts(url)
        last = self.podcasts.last_watched(url)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for margin in ('start', 'end', 'top', 'bottom'):
            getattr(box, f'set_margin_{margin}')(4)
        heading = Gtk.Label()
        heading.set_markup(f'<b>{GLib.markup_escape_text(self._podcast_name(url))}</b>')
        heading.set_xalign(0)
        heading.set_ellipsize(Pango.EllipsizeMode.END)
        heading.set_max_width_chars(40)
        heading.get_style_context().add_class('menu-text')  # dark text: the menu sits on a white scroller
        box.pack_start(heading, False, False, 0)

        waiting = self.podcasts.next_unwatched(url, 1)
        if waiting:
            skip = Gtk.Button(label='Skip this episode')
            if is_media_playing(url):
                skip.set_sensitive(False)
                skip.set_tooltip_text('Not while this podcast plays.')
            else:
                skip.set_tooltip_text(f'Skips "{waiting[0]["title"] or waiting[0]["id"]}": it is not played and does not come back.')
                skip.connect('clicked', self._podcast_menu_skip, popover, url, waiting[0]['id'])
            box.pack_start(skip, False, False, 0)

        one = Gtk.Button(label='Remove from list')
        if any(u == url for u, _n in consumed):
            one.set_tooltip_text('Takes this podcast out of [podcasts] in config.conf. Downloaded files stay on disk.')
            one.connect('clicked', self._podcast_menu_remove, popover, [url])
        else:
            one.set_sensitive(False)
            one.set_tooltip_text(f'{_count_text(unwatched, "unwatched episode", "unwatched episodes")} left' if listed
                                 else 'This podcast has not been read yet')
        box.pack_start(one, False, False, 0)

        if last:
            undo = Gtk.Button(label='Mark as not watched')
            undo.set_tooltip_text(f'Puts "{last["title"] or last["id"]}" back as not watched.')
            undo.connect('clicked', self._podcast_menu_unwatch, popover, url, last['id'])
            box.pack_start(undo, False, False, 0)

        skipped = self.podcasts.last_skipped(url)
        if skipped:
            back = Gtk.Button(label='Bring back the last skipped')
            back.set_tooltip_text(f'Puts "{skipped["title"] or skipped["id"]}" back on the list.')
            back.connect('clicked', self._podcast_menu_unwatch, popover, url, skipped['id'])
            box.pack_start(back, False, False, 0)

        if len(consumed) > 1:
            names = [name for _u, name in consumed]
            listed_names = ', '.join(names[:8]) + (f' and {len(names) - 8} more' if len(names) > 8 else '')
            every = Gtk.Button(label=f'Remove all {len(consumed)} fully watched')
            every.set_tooltip_text(f'Takes these out of [podcasts]: {listed_names}. Downloaded files stay on disk.')
            every.connect('clicked', self._podcast_menu_remove, popover, [u for u, _n in consumed])
            box.pack_start(every, False, False, 0)
        return box

    def _show_podcast_menu(self, row, event):
        """Popover on a podcast row (right-click)."""
        self._show_row_menu(row, event, lambda popover: self._podcast_menu_content(row.podcast_source, popover))

    # ---- the popup's rows -------------------------------------------------------

    def _shown_podcast_urls(self, errors=True):
        """The podcasts of [podcasts] that have been read at least once with something unwatched or being downloaded, and
        (unless `errors` is False) those that could not be read, in config order. A podcast with nothing left to watch is
        not listed: it comes back when a new episode appears or a download starts."""
        urls = []
        for url, _name, _keep in load_podcast_sources():
            if errors and url in self.podcast_errors:
                urls.append(url)
                continue
            unwatched, _news, listed = self.podcasts.counts(url)
            if listed and (unwatched > 0 or self._podcast_downloading(url)):
                urls.append(url)
        return urls

    def podcast_source_urls(self):
        """The rows of the Podcasts accordion: the podcasts with an episode to watch or one being downloaded and, once
        there is one, those that cannot be read (so a failure can be retried). Empty when nothing is waiting: the
        accordion is then not shown at all."""
        shown = self._shown_podcast_urls()
        return shown if self._shown_podcast_urls(errors=False) else []

    def podcast_notice(self):
        """A line for the top of the accordion while source lines are still in [movies], where they are not read any more
        (podcasts moved to [podcasts]; a series or a film is tracked from Discover); '' when there are none."""
        leftover = leftover_media_sources()
        if not leftover:
            self._podcast_notice_logged = None
            return ''
        names = [name or url for url, name in leftover]
        shown = ', '.join(names[:NOTICE_NAMES_SHOWN]) + (f' and {len(names) - NOTICE_NAMES_SHOWN} more' if len(names) > NOTICE_NAMES_SHOWN else '')
        text = (f'{_count_text(len(names), "line is", "lines are")} still in [movies], where '
                f'{"it is" if len(names) == 1 else "they are"} not read any more: {shown}. '
                'Move a podcast to [podcasts] in config.conf; a series or a film is tracked from the Find tab.')
        if self._podcast_notice_logged != names:
            self._podcast_notice_logged = names
            _log(text)
        return text

    def build_podcast_notice_row(self, text):
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(False)
        row.podcast_notice = True
        label = Gtk.Label(label=text)
        label.set_xalign(0)
        label.set_line_wrap(True)
        label.set_max_width_chars(60)
        label.set_margin_start(3)
        label.set_margin_end(3)
        label.get_style_context().add_class('menu-text')
        row.add(label)
        return row

    def build_podcast_row(self, url):
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(True)
        row.podcast_source = url
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        box.set_margin_start(3)
        box.set_margin_end(3)
        row.podcast_marker = Gtk.Label()
        box.pack_start(row.podcast_marker, False, False, 0)
        row.podcast_label = Gtk.Label()
        row.podcast_label.set_xalign(0)
        row.podcast_label.set_ellipsize(Pango.EllipsizeMode.END)  # a long title shrinks, the stats stay visible
        box.pack_start(row.podcast_label, False, False, 0)
        row.podcast_stats = Gtk.Label()
        box.pack_start(row.podcast_stats, False, False, 0)
        filler = Gtk.Box()
        filler.set_hexpand(True)
        box.pack_start(filler, True, True, 0)
        row.add(box)
        self._update_podcast_row(row)
        return row

    def _update_podcast_row(self, row):
        url = row.podcast_source
        error = self.podcast_errors.get(url)
        info = self.podcasts.info(url)
        if info is None and not error:
            return
        unwatched, news, listed = self.podcasts.counts(url)
        waiting = self.podcasts.next_unwatched(url, 1)
        episode = waiting[0] if waiting else None
        ready = bool(episode) and self._podcast_file_ready(episode)
        status = self.podcast_queue.state((url, episode['id'])) if episode else None
        name, text, stats, tooltip, color = podcast_row_view(
            self._podcast_name(url), (info or {}).get('title'), episode, unwatched, news, last=self.podcasts.last_watched(url),
            downloaded=ready, status=status, error=error, listed=bool(listed), is_playing=is_media_playing(url),
            streaming=self._podcast_streams(url) and bool(episode and episode['url']), play_error=self.podcast_play_errors.get(url) or (
                _PODCAST_NOT_LOADED if episode and (url, episode['id']) in self.podcast_unplayable else None))
        escape = GLib.markup_escape_text
        row.podcast_marker.set_markup(f'<span foreground="{MEDIA_MARKER_COLORS[color]}">\u25cf</span>')
        row.podcast_label.set_markup(f'<span foreground="#000000"><b>{escape(name)}</b> - {escape(text)}</span>')
        row.podcast_stats.set_markup(f'<span foreground="#000000">- {escape(stats)}</span>' if stats else '')
        row.set_tooltip_markup(tooltip or None)

    def _refresh_podcast_rows(self):
        """Updates the rows in place: rebuilding the list would collapse a popup that has only podcasts to show."""
        accordion = getattr(self, '_podcast_accordion', None)
        if self.popup and accordion is not None and getattr(accordion, 'listbox', None) is not None:
            for row in accordion.listbox.get_children():
                if hasattr(row, 'podcast_source'):
                    self._update_podcast_row(row)
        return False


# ===== PodcastAccordion: the podcasts with something to watch ================

class PodcastAccordion:
    """A slide-up accordion like LibraryAccordion, with one list: the podcasts that have episodes to watch, under a notice
    while podcast lines are still in [movies]. It is not shown at all while there is nothing to show, so it appears only
    when something is new."""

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
        self.header_label = Gtk.Label(label='Podcasts')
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
        self.listbox.connect('button-press-event', self._on_button_press)
        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroller.set_size_request(-1, media_accordion_height())  # as tall as the open Movies and Music, however few rows
        self.scroller.add(self.listbox)
        self.revealer.add(self.scroller)

        # show_all() on the popup must not reveal them: they show only while there is something to show. The children
        # are shown one by one first, because no_show_all also stops show_all() on the widget that has it.
        header_box.show_all()
        self.scroller.show_all()
        for widget in (self.header_button, self.revealer):
            widget.set_no_show_all(True)
            widget.hide()
        return self.header_button, self.revealer

    def _on_header_clicked(self, _btn):
        """Toggle the revealer."""
        self.revealer.set_reveal_child(not self.revealer.get_reveal_child())

    def collapse(self):
        if self.revealer.get_reveal_child():
            self.revealer.set_reveal_child(False)

    def dispose(self):
        """Called before the popup that holds this accordion is destroyed: destroying the popup alone leaves the rows alive
        (see LibraryAccordion.dispose)."""
        _destroy_rows(self.listbox)

    def refresh(self):
        """Rebuilds the rows. With nothing to show the header and the list are hidden."""
        self.parent.forget_podcast_play_failures()
        for child in self.listbox.get_children():
            self.listbox.remove(child)
        notice = self.parent.podcast_notice()
        if notice:
            self.listbox.add(self.parent.build_podcast_notice_row(notice))
        for url in self.parent.podcast_source_urls():
            row = self.parent.build_podcast_row(url)
            if row:
                self.listbox.add(row)
        count = len([r for r in self.listbox.get_children() if hasattr(r, 'podcast_source')])
        if self.listbox.get_children():
            self.header_label.set_markup(f'<b>Podcasts ({count})</b>' if count else '<b>Podcasts</b>')
            self.listbox.show_all()
            self.header_button.show()
            self.revealer.show()
        else:
            self.revealer.set_reveal_child(False)
            self.header_button.hide()
            self.revealer.hide()

    def _on_row_activated(self, _listbox, row):
        if hasattr(row, 'podcast_source'):
            self.parent.on_podcast_row_clicked(row.podcast_source)

    def _on_button_press(self, _listbox, event):
        if event.button == 3:  # right-click
            row = self.listbox.get_row_at_y(int(event.y))
            if row and hasattr(row, 'podcast_source'):
                self.parent._show_podcast_menu(row, event)
                return True
        return False
