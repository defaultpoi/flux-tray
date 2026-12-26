"""Following the titles that are tracked, in the popup: asking TMDb and the sites for them, keeping the
next episodes downloaded, playing them in mpv and remembering what was watched. What is kept is in ../library.py, the rules
in ../library.py and ../providers.py, the words of the rows in ../watching.py (docs/MEDIA-PLAN.md, sections 3 and 10, R5);
this is the part that runs the checks and the downloads in their threads and answers the clicks.
"""

import os
import re
import threading
import time

from ..browsercatch import catch_stream
from ..config import load_media_settings, tmdb_key
from ..tmdb import read_season_names
from ..constants import FAILED_SERVER_FILE
from ..desktop import move_to_trash, primary_monitor_size
from ..dlqueue import DownloadJob, DownloadQueue
from ..fileutil import remove_empty_dirs, write_atomic
from ..gi_env import Gdk, GLib, Gtk, Pango
from ..hls import DownloadCancelled, local_copy, variant_to_play, PLACEHOLDER_SECONDS, stream_seconds
from ..library import follow_due, is_released, look_due, preview_episode, today
from ..links import is_web_url, open_link
from ..log import _log
from ..mediafiles import clean_title, download_episode, episode_basepath, episode_label, episode_paths, partial_files, resolve_files
from ..playback import (
    clear_media_playing, counts_as_watched, is_media_playing, mpv_append_playlist, mpv_append_stream, mpv_add_entries, mpv_entry_data, mpv_give_entry, mpv_load_script, mpv_move_entry, mpv_playlist, mpv_remove_entry,
    play_media_file, play_stream, playing_media_episode, resume_point, set_media_playing,
)
from ..providers import NoProvider, episode_rows, find_page, normalize_files, normalize_resolution, normalize_saved
from ..screen import media_target_size, remember_screen_size
from ..streamwindow import LISTED, StreamSession, current_entry, entry_to_stand_before, plan_season
from ..tmdb import TmdbError, read_follow
from ..watching import download_words, is_listed_in_watch, watch_row_view
from .rows import describe_media_error


REPLAY_LOOKING = 'Looking\u2026'  # what the row of a favourite says while its film is being found
REPLAY_BROWSER = {'starting': 'Opening the browser window\u2026', 'waiting': 'Waiting for you: press play in the browser window'}
STREAM_STAGE_OF = {REPLAY_LOOKING: 'looking', REPLAY_BROWSER['starting']: 'starting', REPLAY_BROWSER['waiting']: 'waiting'}  # the words `_stream_files` says, as the stages of a Watch row


_NOT_HTTP = 'The source gave an address that is not an http or https one.'
_MPV_REFUSED = 'mpv would not play it (is it installed?)'


def _site_says_gone(error):
    """True for the error of a request the site answered with 404 or 410 (`requests`' and `urllib`'s, which is what a provider
    raises): it no longer has the page, which is not the same as being down."""
    status = getattr(getattr(error, 'response', None), 'status_code', None) or getattr(error, 'code', None)
    return status in (404, 410)


class FollowingMixin:
    """The part of FluxTray that follows tracked titles (a base of `ui.library.LibraryMixin`)."""

    def init_following(self):
        """Everything is in memory only: what is kept is in the library's store."""
        self.library_errors = {}  # title key -> why the last look at its site failed
        self.library_queue = DownloadQueue(describe_error=describe_media_error, on_change=self._library_queue_changed)
        self._library_follow_lock = threading.Lock()  # guards the two flags below
        self._library_follow_running = False
        self._library_follow_again = False  # a pass was asked for while one was running
        self._library_session = None  # what the last click on a row started (see _follow_library_playback)
        self.library_asked = {}  # title key -> the episode mpv is on but could not be given: its row plays that one
        self._library_by_hand = set()  # (title key, episode id) whose browser window was not used: only a click tries it again
        self.library_replays = {}  # title key -> what the row of a favourite in Seen says of its replay (see `replay_favourite`)
        self._library_replaying = set()  # the favourites whose replay is going on: a click on one of them is ignored
        self.library_streams = {}  # title key -> (stage, sentence) what the row of a title in Watch says of the click that plays it from its site (see `_stream_title`)
        self._library_streaming = set()  # the titles of Watch whose episode is being got from the site: a click on one of them is ignored
        self.library_watch_now = {}  # title key -> what the row of a title in Find says of its watch now (see `watch_now`)
        self._library_watching_now = set()  # the titles of Find being looked for: a middle click on one of them is ignored

    def _measure_screen(self):
        """Remembers the monitor's size for the download threads, which choose how large a video to fetch by it, now and
        whenever the monitors change."""
        remember_screen_size(primary_monitor_size())
        screen = Gdk.Screen.get_default()
        if screen is not None:
            screen.connect('monitors-changed', lambda *_: remember_screen_size(primary_monitor_size()))

    def _trash_episode_files(self, files):
        """Moves the video and subtitles of one episode to the Trash, and the folders that leaves empty. True when none of
        them is left where it was."""
        root = load_media_settings()['path']
        paths = [p for p in [files.get('video')] + list(files.get('subs') or []) if isinstance(p, str)]
        moved = [move_to_trash(path, root) for path in paths]
        for path in paths:
            remove_empty_dirs(os.path.dirname(path), root)
        return all(moved)

    # ---- looking for the titles and their episodes --------------------------------

    def start_library_follow(self):
        """Asks TMDb and the sites about every tracked title, in a thread, when it is due. A pass that is running is not
        joined: another one follows it, so that a title tracked meanwhile is not left for the next check."""
        with self._library_follow_lock:
            if self._library_follow_running:
                self._library_follow_again = True
                return
            self._library_follow_running = True
        threading.Thread(target=self._library_follow_loop, daemon=True).start()

    def _library_follow_loop(self):
        while True:
            with self._library_follow_lock:
                self._library_follow_again = False
            try:
                self._library_follow()
            except Exception as error:  # a pass that fails must not end the thread silently, nor take the tray with it
                _log(f'library follow error: {type(error).__name__}: {error}')
            with self._library_follow_lock:
                if not self._library_follow_again:
                    self._library_follow_running = False  # decided under the lock, so no request slips in unseen
                    return

    def _library_follow(self):
        """One pass: for each tracked title what TMDb says of it (when due), then, for one that is out, the site that has it
        and its episodes (when due). A title that cannot be read keeps what is known of it and says why in its row."""
        self.media_registry.refresh()  # picks up plugins that were added or edited
        token, interval = tmdb_key(), load_media_settings()['interval']
        self._drop_untracked_show_favourites()  # (the queue list can stop a show)
        items = self.library.following()
        wanted = {item['key'] for item in items} | self.library.favourite_keys()  # (a favourite watched before its file came still gets it)
        for key in {k[0] for k in self.library_queue.states()} - wanted:
            self.library_queue.cancel_group(key)  # no longer tracked (it left the queue list, say): nothing more of it is fetched
        for item in items:
            key = item['key']
            try:
                self._follow_title(item, token, interval)
            except Exception as error:  # network, a site that changed, a plugin's bug: try again at the next check
                self.library_errors[key] = describe_media_error(error)
                if not isinstance(error, (NoProvider, ValueError)):
                    self.note_request_failure()
            else:
                self.library_errors.pop(key, None)
        self._find_favourite_films(wanted - {item['key'] for item in items})
        GLib.idle_add(self._refresh_library_rows, True)
        self._plan_library_downloads()

    def _find_favourite_films(self, keys):
        """Looks up on the sites each of these favourite films (not tracked: they are in Seen) that nothing is kept of, so
        that it can be downloaded."""
        store = self.library
        for key in sorted(keys):
            title = store.title(key)
            if not title or title['type'] != 'movie' or store.episodes(key):
                continue
            try:
                self._replay_find(key, title)
            except Exception as error:  # asked again at the next check
                _log(f'library: {title["title"]}: {describe_media_error(error)}')
                if not isinstance(error, (NoProvider, ValueError)):
                    self.note_request_failure()
            if not store.is_favourite(key):  # the heart came off meanwhile
                store.forget(key)

    def _follow_title(self, item, token, interval):
        """What one pass does for one tracked title. Returns how many episodes are new."""
        store, key, now = self.library, item['key'], time.time()
        if token and follow_due(item['asked'], item['status'], item['type'], now):
            try:
                info = read_follow(token, item['type'], item['tmdb_id'])
            except TmdbError as error:
                _log(f'library: {item["title"]}: {error}')
                info = None
            if info is not None:  # TMDb not knowing a title is not kept: it may know it tomorrow
                store.set_follow(key, info, now)
                item.update(status=info['status'], next_air=info['next_air'], seasons=info['seasons'], asked=now,
                            imdb_id=info['imdb_id'] or item['imdb_id'])
        listed = store.counts(key)[2] if item['type'] == 'movie' else None  # (a film with none has no HD copy yet)
        if not is_released(item['date'], today()) or not look_due(item, today(), now, interval, listed):
            return 0
        provider, page = item['provider'], item['page']
        if page:
            driver = self.media_registry.by_name(provider)
            if driver is None:
                raise NoProvider(f'the {provider} source plugin is not loaded' + self.media_registry.problems())
        else:
            found = find_page(self.media_registry.finders(), item)
            if not found:
                store.set_looked(key, now)  # not there yet: asked again at the next check
                return 0
            provider, page = found
            driver = self.media_registry.by_name(provider)
            store.set_page(key, provider, page, '', now)
        try:
            site_title, episodes = driver.list_episodes(page)
        except Exception:
            store.set_looked(key, None)  # the site has the title and could not be read: asked again at the next check
            raise
        rows, waiting = store.with_subtitles(key, episode_rows(episodes))
        if not rows and item['type'] == 'movie':  # the site has the film but no copy to watch: another may have one
            elsewhere = self._film_copy_elsewhere(item, provider)
            if elsewhere:
                provider, page, site_title, rows = elsewhere
                waiting = False
        store.set_page(key, provider, page, site_title, now)
        store.set_no_subs(key, waiting)
        return len(store.merge_episodes(key, rows, item['start']))

    def _film_copy_elsewhere(self, item, current):
        """(provider name, page, the site's title for it, its episodes as rows) of the first provider other than `current`
        that has a page for the film and lists a copy with subtitles on it, or None. One that fails or lists none does not stop the next."""
        remaining = [finder for finder in self.media_registry.finders() if finder.name != current]
        while remaining:
            found = find_page(remaining, item)
            if not found:
                return None
            name, page = found
            remaining = [finder for finder in remaining if finder.name != name]
            driver = self.media_registry.by_name(name)
            try:
                site_title, episodes = driver.list_episodes(page)
            except Exception as error:
                _log(f'library: {item["title"]}: {name}: {error!r}')
                continue
            rows, _waiting = self.library.with_subtitles(item['key'], episode_rows(episodes))
            if rows:
                return name, page, site_title, rows
        return None

    # ---- downloads --------------------------------------------------------------

    def _library_queue_changed(self):
        GLib.idle_add(self._refresh_library_rows)  # whichever thread changed the queue

    @staticmethod
    def _library_file_ready(episode):
        return bool(episode['video']) and os.path.exists(episode['video'])

    def _plan_library_downloads(self):
        """Queues what of the favourites is not on disk: a film's file, watched or not, in Watch or in Seen; a tracked
        show's next episode to watch, counted from the one that is playing when there is one. The tracked ones come first.
        Nothing else is downloaded: the rest is streamed. A download of another episode of such a show, queued or running,
        stops: one episode is kept ready, not those that were passed."""
        store, jobs = self.library, []
        favourites = store.favourite_keys()
        tracked = [key for key in store.watch_keys() if key in favourites]
        for key in tracked + sorted(favourites.difference(tracked)):
            if (store.title(key) or {}).get('type') == 'movie':
                wanted = store.episodes(key)[:1]
            else:
                wanted = store.next_unwatched(key, 1, playing_media_episode(key)) if key in tracked else []
                keep = {(key, episode['id']) for episode in wanted}
                self.library_queue.cancel_keys([job for job, status in self.library_queue.states().items()
                                                if job[0] == key and job not in keep and status['state'] != 'failed'])
            jobs += [self._library_job(key, episode['id']) for episode in wanted
                     if not self._library_file_ready(episode) and (key, episode['id']) not in self._library_by_hand]
        if jobs:
            self.library_queue.enqueue(jobs)

    def _drop_library_downloads(self, key):
        """The heart came off: what is queued or running for the title stops, what an unfinished download left is removed
        and the saved files go to the Trash."""
        store = self.library
        self.library_queue.cancel_group(key)
        self._library_forget_by_hand(key)
        name, names = self._library_names(key)
        root = load_media_settings()['path']
        for episode in store.episodes(key):
            self._remove_partial_files(episode_basepath(root, name, episode, store.taken_paths(key, episode['id']), names=names))
        gone = [episode_id for episode_id, files in store.files_of(key) if self._trash_episode_files(files)]
        if gone:
            store.clear_files(key, gone)

    def _drop_untracked_show_favourites(self):
        """A show that is not tracked has no row with a heart: the heart comes off, so its files go to the Trash."""
        for key in self.library.untracked_show_favourites():
            self.library.clear_favourite(key)
            self._drop_library_downloads(key)

    @staticmethod
    def _remove_partial_files(base):
        for path in partial_files(base):
            try:
                os.remove(path)
            except OSError:
                pass

    def _library_job(self, key, episode_id):
        return DownloadJob((key, episode_id), lambda control: self._download_library_episode(key, episode_id, control), key)

    def _library_names(self, key):
        """(what the files are filed under, the other names the site gives the title, to cut from an episode's title)."""
        title = self.library.title(key)
        return (title['title'] if title else key), (self.library.page_title(key) or None,)

    def _download_library_episode(self, key, episode_id, control):
        """The job of one episode: runs on the download queue's thread, raises when the download fails, and leaves no partial
        file behind when it was cancelled (a failed one keeps them, so the next try carries on)."""
        store = self.library
        episode = store.episode(key, episode_id)
        if episode is None or self._library_file_ready(episode):  # (queued again while a stopped run of it still finished)
            return
        name, names = self._library_names(key)
        root, taken = load_media_settings()['path'], store.taken_paths(key, episode_id)
        base = episode_basepath(root, name, episode, taken, names=names)
        try:
            driver = self.media_registry.provider_of(episode)
            if driver.download:  # the provider fetches the files itself
                saved = normalize_saved(driver.download(episode, base, control.progress, control.cancelled))
            else:
                kind, found = normalize_resolution(driver.resolve(episode) if driver.resolve else resolve_files(episode))
                files = self._library_files_from_browser(key, episode_id, found, control) if kind == 'browser' else found
                paths = episode_paths(root, name, episode, files, taken, names=names)
                saved = normalize_saved(download_episode(paths, files, progress=control.progress, cancelled=control.cancelled,
                                                         screen=media_target_size()))
        except Exception as error:
            if isinstance(error, DownloadCancelled) or control.cancelled():
                self._remove_partial_files(base)
            raise
        self._library_by_hand.discard((key, episode_id))
        store.set_file(key, episode_id, saved['video'], saved['subs'])
        if not store.is_favourite(key) and self._trash_episode_files(saved):  # the heart came off as the last of it arrived
            store.clear_files(key, [episode_id])

    def _library_files_from_browser(self, key, episode_id, request, control):
        """What a provider's browser request comes to: a window opens on its player and the owner presses play (docs/
        BROWSER-STREAM-PLAN.md). Runs on the download queue's thread, which waits here, and nothing else waits for it: GTK
        does not. The row says what is going on (`browser` in the job's state: 'starting', then 'waiting'). Returns what
        `normalize_files` makes of the stream the window asked for, with the headers it sent and the provider's `ext`. When the window was not used
        (closed, nothing played in time, the page would not open, no Playwright) the download fails with one sentence and
        is not tried again by the next plan, which would open a window at every check: the owner's click tries it again.
        A cancel closes the window and is no failure."""
        try:
            caught = catch_stream(request, cancelled=control.cancelled, state=lambda stage: control.set(browser=stage))
            files = self._files_of_caught_stream(caught, request)
        except ValueError:
            if not control.cancelled():
                self._library_by_hand.add((key, episode_id))
            raise
        finally:
            control.set(browser=None)
        return files

    @staticmethod
    def _files_of_caught_stream(caught, request):
        """What `normalize_files` makes of the stream a window caught: its headers, the provider's `ext` and its subtitles."""
        video = {'url': caught['url'], 'headers': caught['headers']}
        seconds = stream_seconds(video['url'], video['headers'], media_target_size())
        if 0 < seconds < PLACEHOLDER_SECONDS:  # its "open this in a regular browser" still: not to be saved or counted
            raise ValueError(f'The player refused: it sent a {seconds:.0f} second clip instead of the video. '
                             'Right-click the row to open it in your browser')
        if 'ext' in request:  # what the provider says its streams are saved as, as for a stream it gives itself
            video['ext'] = request['ext']
        return normalize_files({'video': video, 'subs': request['subs']})

    def _library_forget_by_hand(self, key):
        """A title that is not tracked any more has no episode that waits for a click."""
        self._library_by_hand.difference_update([entry for entry in tuple(self._library_by_hand) if entry[0] == key])  # (in place: a download thread may add)

    # ---- playing and remembering --------------------------------------------------

    def _library_play_title(self, key, episode):
        name, names = self._library_names(key)
        total = self.library.total_episodes(key) if self.library.title(key)['type'] == 'tv' else None
        shown = clean_title(episode.get('title'), (name, *names))
        parts = ' '.join(p for p in (episode_label(episode, total), '' if shown.lower() == name.lower() else shown) if p)
        return f'{name} \u00b7 {parts}'.strip(' \u00b7') if parts else name  # a film is its name only

    def _library_to_play(self, key):
        """The episode a click on a title's row plays: the one mpv's list sent to the app (`library_asked`: it needs a
        browser window, or could not be had), else the next one not watched. None when there is neither."""
        asked = self.library.episode(key, self.library_asked[key]) if key in self.library_asked else None
        if asked and not asked.get('watched'):
            return asked
        return next(iter(self.library.next_unwatched(key, 1)), None)

    def on_library_row_clicked(self, key):
        """Plays a title's next episode to watch, from where it stopped: its file when it is on disk, else from its site
        (`_stream_title`). Either way mpv's playlist gets the window of the episodes after it (`_stream_window_pass`)."""
        store = self.library
        episode = self._library_to_play(key)
        if not episode:
            if key in self.library_errors and not store.counts(key)[2]:
                self.start_library_follow()  # never read, and failing: this is the retry
            return
        if self._library_file_ready(episode):
            if self.popup:
                self.popup.hide()
            self._play_library_file(key, episode)
            return
        state = self.library_queue.state((key, episode['id']))
        if not (state and state.get('browser')):  # its download has a browser window up: a click must not open a second one
            self._stream_title(key, episode)

    def _play_library_file(self, key, episode):
        """Plays an episode's file, followed as a stream is: `session` knows it by its path."""
        session = self._library_session = StreamSession(key)  # whatever is started after this one is not followed by it
        episode_id, stopped, start = episode['id'], {}, episode['resume']
        session.add(episode['video'], episode_id)
        self.library_streams.pop(key, None)
        set_media_playing(key, episode_id)
        if not play_media_file(episode['video'], self._library_play_title(key, episode), start=start, on_stopped=stopped.update,
                               sleep_seconds=load_media_settings()['sleep'],
                               on_finished=lambda percent, remaining: GLib.idle_add(
                                   self._on_library_played, key, episode_id, percent, remaining, dict(stopped), start, session),
                               follow=lambda new_path: self._follow_library_playback(key, session, new_path),
                               stop_at_end=True):  # an episode that ends is not followed by the next one: that is for next to do
            clear_media_playing(key, episode_id)
            return
        self._stream_window_start(session)

    def _on_library_played(self, key, episode_id, percent, remaining, info=None, start=None, session=None):
        """Playback of an episode ended. `info` says where it stopped and how much of it was played (seeking over parts is
        not playing); `start` is where it carried on from, all of which counts as seen. Watched through: marked, and a film
        goes to Seen. Otherwise the place is remembered for the next time. `session` is the one of the click that played it,
        which knows which episode each address or file that mpv went on to was."""
        info = info or {}
        if session is not None and episode_id in session.skipped:  # the still screen that says why: no mark, no place
            clear_media_playing(key, episode_id)
            GLib.idle_add(self._refresh_library_rows)
            return False
        played, duration = info.get('played'), info.get('duration')
        fraction = (played + (start or 0.0)) / duration if isinstance(played, (int, float)) and duration else None
        # An episode mpv could not load has no position: mpv goes on to the next entry by itself, which is not a *next*.
        later = info.get('position') is not None and self._library_left_for_a_later(key, episode_id, info.get('went_on_to'), session)
        if not later and info.get('position') is None and info.get('went_on_to'):
            _log('library: an episode did not play in mpv and was not counted as watched')
        if counts_as_watched(percent, remaining, fraction) or later:
            self.mark_library_watched(key, episode_id)
            title = self.library.title(key)
            if title and title['type'] == 'movie':
                self._library_film_watched(key)
        elif info.get('position') is not None:  # nothing seen means nothing to change
            if counts_as_watched(percent, remaining):  # got to the end, and too little of it was played: the numbers say why
                _log(f'library: an episode reached {percent:.0f}% and was not counted as watched: {played:.0f} s played of '
                     f'{duration:.0f} s, started at {start or 0:.0f} s, stopped at {info["position"]:.0f} s')
            self.library.set_resume(key, episode_id, resume_point(info['position'], watched=False))
        clear_media_playing(key, episode_id)  # only if mpv has not gone on to another episode, which keeps its own mark
        GLib.idle_add(self._refresh_library_rows)
        return False

    def _library_left_for_a_later(self, key, episode_id, went_on_to, session):
        """True when mpv was taken from this episode to a later one of the same title (next was pressed, whatever of it was
        seen): that counts as watching it. Going back to an earlier one, or to a file of another title, does not. The entry
        mpv went on to is an address or a file of the `session`."""
        if not went_on_to or session is None:
            return False
        if episode_id in session.skipped:  # it showed why it cannot be played: nothing of it was seen
            return False
        ids = [e['id'] for e in self.library.episodes(key)]
        later = session.episode_of(went_on_to)
        return later is not None and episode_id in ids and ids.index(later) > ids.index(episode_id)

    def _follow_library_playback(self, key, session, new_path):
        """Called by the watcher (a thread) when mpv went on by itself, through its playlist, to `new_path`. Nothing that was
        started after the click that made `session` is followed by it; the rest is `_follow_stream_playback`."""
        if session is not self._library_session:
            return None
        return self._follow_stream_playback(session, new_path)

    def _library_moved_on(self, session=None):
        """mpv went on to another episode of a title by itself: the row says that one, the downloads are counted from it, and
        the window of the session's playlist is made again."""
        self._plan_library_downloads()
        self._refresh_library_rows()
        if session is not None:
            self._stream_window_start(session)
        return False

    def mark_library_watched(self, key, episode_id):
        self.library.mark_watched(key, episode_id, time.time())
        self._plan_library_downloads()  # keeps the next ones ready
        self._refresh_library_rows()
        threading.Thread(target=self._prune_library_files, args=(key,), daemon=True).start()

    def mark_library_unwatched(self, key, episode_id):
        """Puts a watched episode back as not watched (it was counted by mistake, say the person fell asleep). True when it
        was watched."""
        if not self.library.mark_unwatched(key, episode_id):
            return False
        self._plan_library_downloads()  # its file may have gone to the Trash with `behind`
        self._refresh_library_rows()
        return True

    def _prune_library_files(self, key):
        """With `behind` set, only that many of the most recently watched episodes of a show keep their files: the files of
        older watched ones go to the Trash. They stay watched, so they are not downloaded again. A film keeps its file."""
        behind, title = load_media_settings()['behind'], self.library.title(key)
        if behind is None or not title or title['type'] == 'movie':
            return
        watched = self.library.files_watched(key)  # the one watched first first
        doomed = watched[:-behind] if behind else watched
        gone = [episode_id for episode_id, files in doomed if self._trash_episode_files(files)]
        if gone:
            self.library.clear_files(key, gone)
            GLib.idle_add(self._refresh_library_rows)

    # ---- a title of Watch with no file is played from its site -------------------------------

    def _stream_title(self, key, episode):
        """A click on a row of Watch whose episode has no file (docs/STREAM-PLAN.md, M2): it is looked up on its
        provider and played from its site, from where it stopped. The work is in a thread (`_stream_thread`); the row says
        `Looking\u2026` while it goes on (or what the browser window is at) and `failed`, with one sentence in its hover, if it
        fails. False, and nothing done, when this title's episode is being got already."""
        if key in self._library_streaming:
            return False
        self._library_streaming.add(key)
        session = self._library_session = StreamSession(key)  # nothing that an earlier click started goes on to follow what this one plays
        self._stream_say(key, 'looking')
        threading.Thread(target=self._stream_thread, args=(key, episode['id'], session), daemon=True).start()
        return True

    def _stream_say(self, key, stage, sentence=None):
        """What the row of the title in Watch says now (from any thread): a stage of `watching.STREAM_STAGES`, or `failed`
        with the sentence that says why."""
        self.library_streams[key] = (stage, sentence)
        GLib.idle_add(self._refresh_library_rows)

    def _stream_thread(self, key, episode_id, session=None):
        failure = None
        try:
            said = self._stream_episode(key, episode_id, session)
        except Exception as error:  # the network, a plugin's bug: one sentence on the row
            failure, said = error, describe_media_error(error)
        GLib.idle_add(self._stream_ended, key, said)
        if failure is not None:  # (after the row's end is asked for: the log line reads the database)
            self._log_stream_failure(key, episode_id, failure)
        if not said and session is not None:
            self._stream_window_start(session)  # the click is answered: the next episodes are got meanwhile

    def _log_stream_failure(self, key, episode_id, error):
        """Which episode, and why: a ValueError is a provider's own sentence (what each server said), so it is logged, with
        any address in it cut to its host. Of another error only the kind is."""
        name = self._library_names(key)[0]
        label = episode_label(self.library.episode(key, episode_id) or {})
        why = type(error).__name__
        if isinstance(error, ValueError):
            why += ': ' + re.sub(r'https?://(?:[^/\s\'"@]*@)?([^/\s\'"?#():;,]+)(?:[^\s\'"();]*[^\s\'"();:,.])?', r'\1', describe_media_error(error))
        _log(f'library: {" ".join(p for p in (name, label) if p)} could not be played from its site: {why}')
        report = getattr(error, 'report', None)  # a provider's error that can say more: it asks the servers again
        if callable(report):
            try:
                text = report()
                write_atomic(FAILED_SERVER_FILE, lambda f: f.write(text))
                _log(f'library: what the servers answered is in {FAILED_SERVER_FILE}')
            except Exception as failed:
                _log(f'library: what the servers answered could not be saved: {type(failed).__name__}')

    def _stream_ended(self, key, said):
        self._library_streaming.discard(key)
        if said:
            self.library_streams[key] = ('failed', said)
        else:
            self.library_streams.pop(key, None)
            if self.popup:
                self.popup.hide()  # as a click on a row of Watch does for a file: the episode is in mpv's window
        self._refresh_library_rows()
        return False

    def forget_stream_failures(self):
        """A sentence that says why an episode could not be played from its site is shown until the popup is built again (it
        is called then, by `LibraryAccordion`); a title that is still being looked for keeps its words."""
        for key in [k for k in self.library_streams if k not in self._library_streaming]:
            self.library_streams.pop(key, None)

    def _stream_episode(self, key, episode_id, session=None):
        """Plays an episode of a tracked title from its site: None when it was handed to mpv, else the sentence that says why
        not. The way is the one of a favourite's replay (`_replay_resolve`, `_stream_files`, `_play_files`), but from where the
        episode stopped, and followed as a file is: the watcher marks it watched, or keeps the place it stopped at
        (`_on_library_played`), and follows mpv on to the entries of the window that is made after it (`_stream_window_pass`):
        `session` keeps which address is which episode, and is told the address before mpv has it."""
        store = self.library
        episode = store.episode(key, episode_id)
        if episode is None:
            return 'This episode is not on the list any more.'
        session = session if session is not None else StreamSession(key)
        kind, found = self._replay_resolve(episode)
        files = self._stream_files(kind, found, lambda text: self._stream_say(key, STREAM_STAGE_OF.get(text, 'looking')))
        start, stopped = episode['resume'], {}
        set_media_playing(key, episode_id)
        listed = session.listed(episode_id)
        session.add(listed, episode_id)
        session.given.add(listed)
        said = self._play_files(files, self._stream_list_title(session, episode), known=lambda address: session.add(address, episode_id),
                                listed_as=listed, start=start, on_stopped=stopped.update, sleep_seconds=load_media_settings()['sleep'],
                                on_finished=lambda percent, remaining: GLib.idle_add(
                                    self._on_library_played, key, episode_id, percent, remaining, dict(stopped), start, session),
                                follow=lambda new_path: self._follow_library_playback(key, session, new_path))
        if said:
            clear_media_playing(key, episode_id)
        return said

    # ---- the playlist: the season of the playing episode --------------------------------------------------

    def _follow_stream_playback(self, session, new_path):
        """Called by the watcher (a thread) when mpv went on, or back, to the entry at `new_path`. An entry of the session that
        is still to watch is watched like the first (the place it stopped at is kept, it counts as watched when it is played
        through); one that was watched is followed without marking or remembering anything, so that what comes after it is still
        followed. The window is made again (`_library_moved_on`). None for an address that is not the session's: mpv plays
        something else, and the watch ends."""
        found = session.episode_of(new_path)
        if found is None:
            return None
        GLib.idle_add(self._library_moved_on, session)
        episode = self.library.episode(session.key, found)
        if episode is None or episode['played'] is not None:
            return {'on_stopped': None, 'on_finished': lambda percent, remaining: None}
        set_media_playing(session.key, found)
        stopped = {}
        return {'on_stopped': stopped.update,
                'on_finished': lambda percent, remaining: GLib.idle_add(self._on_library_played, session.key, found, percent, remaining,
                                                                       dict(stopped), None, session)}

    def _stream_window_start(self, session):
        """Makes the window of the session's playlist in a thread, one at a time: a request made while it is being made is
        not lost, the pass is run once more (as `start_library_follow` does for the passes over the titles)."""
        with session.lock:
            if session.running:
                session.again = True
                return
            session.running = True
        threading.Thread(target=self._stream_window_loop, args=(session,), daemon=True).start()

    def _stream_window_loop(self, session):
        while True:
            with session.lock:
                session.again = False
            try:
                self._stream_window_pass(session)
            except Exception as error:  # a pass that fails must not end the thread silently; no address in the log
                _log(f'library: the stream playlist could not be kept: {type(error).__name__}')
            with session.lock:
                if not session.again:
                    session.running = False  # decided under the lock, so no request slips in unseen
                    return

    def _stream_window_pass(self, session):
        """Fills mpv's playlist with the season of the episode that plays and one episode on each side of it (`plan_season`),
        one at a time (the file of one that is on disk, else what its provider gives), those ahead first; what belongs to
        another season is taken out. The list is read again before every step, so a *next* into another season meanwhile
        changes what is fetched. Does nothing when the click that made `session` is not the latest or when mpv plays
        something that is not the session's. (`ahead` and `behind` say what is downloaded and kept, not what is listed.)"""
        if mpv_load_script():
            self._stream_list_pass(session)
            return
        tried = set()  # an mpv without Lua: every episode is looked up before it is listed
        while session is self._library_session:
            entries = mpv_playlist()
            episodes = self.library.episodes(session.key)
            plan = plan_season(entries, session.addresses, episodes, session.skipped) if entries is not None else None
            if plan is None:
                return
            for address in plan['remove']:
                if mpv_remove_entry(address):
                    session.forget(address)  # (so it is asked for again when its season is come back to)
            wanted = next((i for i in plan['missing'] if i not in tried), None)
            if wanted is None:
                return
            tried.add(wanted)
            if self._stream_append(session, next(e for e in episodes if e['id'] == wanted)) is None:
                return  # mpv would not take it (it is gone), or another click took over: nothing more is asked of the site

    def _stream_list_pass(self, session):
        """The season is listed by name at once; a stream is looked up only for the entry mpv is on, the one after it and
        the one before it, and told to mpv (`entries.lua`, which waits on an entry that has none yet)."""
        while session is self._library_session:
            entries = mpv_playlist()
            episodes = self.library.episodes(session.key)
            plan = plan_season(entries, session.addresses, episodes, set()) if entries is not None else None
            if plan is None:
                return
            for address in plan['remove']:
                mpv_remove_entry(address)
            by_id = {e['id']: e for e in episodes}
            self._library_note_asked(session, entries)
            if plan['missing']:
                if not self._stream_list(session, [by_id[i] for i in plan['missing']], [e['id'] for e in episodes]):
                    return
                continue  # the list is read again
            at = next(n for n, entry in enumerate(entries) if entry['current'])
            near = [entries[n]['filename'] for n in (at, at + 1, at - 1) if 0 <= n < len(entries)]
            wanted = next((a for a in near if a.startswith(LISTED) and a not in session.given and a in session.addresses), None)
            if wanted is None:
                return
            data = self._stream_look_up(session, by_id[session.episode_of(wanted)])
            if session is not self._library_session:
                return
            session.given.add(wanted)
            if not mpv_give_entry(wanted, data):
                return

    def _library_note_asked(self, session, entries):
        """Keeps `library_asked` in line with the entry mpv is on: one it was told why it cannot play is what the row
        plays from now; one that plays takes that back; one still being looked up changes nothing."""
        address = current_entry(entries, session.addresses)
        episode_id = session.episode_of(address)
        if address.startswith(LISTED) and address not in session.given:
            return
        before = self.library_asked.get(session.key)
        if episode_id in session.skipped:
            self.library_asked[session.key] = episode_id
        else:
            self.library_asked.pop(session.key, None)
        if before != self.library_asked.get(session.key):
            GLib.idle_add(self._refresh_library_rows)

    def _stream_list(self, session, episodes, order):
        """Puts these episodes in mpv's list, each at its place in `order`: the file of one that is on disk, else the
        address it is listed under. False when mpv would not take them."""
        entries = []
        for episode in episodes:
            address = episode['video'] if self._library_file_ready(episode) else session.listed(episode['id'])
            session.add(address, episode['id'])
            title = self._stream_list_title(session, episode)
            entries.append((address, title))
            if not address.startswith(LISTED):  # a saved file: mpv would else keep the title of what was clicked
                mpv_give_entry(address, {'url': address, 'options': {'force-media-title': title}})
        if not mpv_add_entries(entries):
            return False
        for address, _title in entries:
            later = entry_to_stand_before(mpv_playlist() or [], session.addresses, order, session.episode_of(address))
            if later is not None:
                mpv_move_entry(address, later)
        return True

    def _stream_list_title(self, session, episode):
        """The title of an episode in mpv's list, with TMDb's name for it where there is one, else the site's."""
        season, token = episode.get('season'), tmdb_key()
        kind, _, number = session.key.partition(':')
        if season is not None and season not in session.names:
            session.names[season] = {}
            if token and kind == 'tv' and number.isdigit():
                try:
                    session.names[season] = read_season_names(token, number, season)
                except Exception as error:  # the site's names do
                    _log(f'library: TMDb did not give the episode names: {type(error).__name__}')
        name = session.names.get(season, {}).get(episode.get('episode'))
        return self._library_play_title(session.key, {**episode, 'title': name} if name else episode)

    def _stream_look_up(self, session, episode):
        """What mpv is told for a listed episode: its stream, or why there is none ({'why'}; the id is then skipped, so
        that the screen that says so is never counted as watching it)."""
        session.skipped.discard(episode['id'])
        try:
            kind, found = self._replay_resolve(episode)
            if kind != 'browser' and is_web_url(found['video']['url']):
                headers = found['video'].get('headers')
                address = local_copy(variant_to_play(found['video']['url'], headers, media_target_size()), headers)
                return mpv_entry_data(address, self._stream_list_title(session, episode), headers, found['subs'])
            why = 'This episode needs a browser window: click the show in the app'
        except Exception as error:
            _log(f'library: an episode could not be put in the stream playlist: {type(error).__name__}')
            why = 'This episode could not be had from the site: click the show in the app'
        session.skipped.add(episode['id'])
        return {'why': why, 'options': {'force-media-title': self._stream_list_title(session, episode)}}

    def _stream_append(self, session, episode):
        """Puts one episode into mpv's playlist, at its place in watching order, under its title: its file when it is on disk, else what its provider gives,
        with its headers and subtitles. True when it was put in; False when it was left out (the provider failed or asks for
        a browser window, which must not open while another episode plays; the log
        has the kind of error and no address), None when mpv would not take it, is not on an entry of the session any more, or
        another click has taken over meanwhile."""
        saved = episode['video'] if self._library_file_ready(episode) else None
        address, headers, found = saved, None, None
        if not saved:
            try:
                kind, found = self._replay_resolve(episode)
                if kind == 'browser' or not is_web_url(found['video']['url']):
                    session.skipped.add(episode['id'])
                    _log('library: an episode that needs a browser window or has no web address is left out of the stream playlist')
                    return False
                headers = found['video'].get('headers')
                address = local_copy(variant_to_play(found['video']['url'], headers, media_target_size()), headers)
            except Exception as error:
                session.skipped.add(episode['id'])
                _log(f'library: an episode could not be put in the stream playlist: {type(error).__name__}')
                return False
        entries = mpv_playlist()  # looked up and asked for again: the site took seconds, and mpv may have changed in them
        if session is not self._library_session or entries is None or current_entry(entries, session.addresses) is None:
            return None  # an mpv that is gone, or on something else, or on nothing (its stream failed): appending to one that is idle would start the entry
        if (saved or address) in session.addresses:  # two episodes at one address (a double one): an address says one episode
            session.skipped.add(episode['id'])
            return False
        session.add(address, episode['id'])  # before mpv has it, as for the first one: the watcher is quick
        title = self._library_play_title(session.key, episode)
        if saved:
            taken = mpv_append_playlist(saved, title, stop_at_end=True)
        else:
            taken = mpv_append_stream(address, title, headers=headers, subs=found['subs'])
        if not taken:
            session.forget(address)
            return None
        entries = mpv_playlist() or []
        later = entry_to_stand_before(entries, session.addresses, [e['id'] for e in self.library.episodes(session.key)], episode['id'])
        if later is not None:
            mpv_move_entry(saved or address, later)
        return True

    # ---- a favourite film is played again, from its site ----------------------------

    def replay_favourite(self, key):
        """A click on a favourite film's row in Seen (docs/FAVOURITES-PLAN.md, F2): the film is played from where it comes
        from, as a stream, not from a file. The work is in a thread (`_replay`); the row says `Looking…` while it goes on
        and one sentence if it fails. False, and nothing done, when the film is being looked for already."""
        if key in self._library_replaying or any(k[0] == key and status.get('browser')
                                                 for k, status in self.library_queue.states().items()):
            return False  # (its download has a browser window up: a click must not open a second one)
        self._library_replaying.add(key)
        self._replay_say(key, REPLAY_LOOKING)
        threading.Thread(target=self._replay_thread, args=(key,), daemon=True).start()
        return True

    def _replay_say(self, key, text):
        """What the row of a favourite says now (from any thread)."""
        self.library_replays[key] = text
        GLib.idle_add(self._show_replay, key)

    def _show_replay(self, key, whole=False):
        """The row of the film in Seen says what its replay says; after a replay that played, the whole list is made again (the
        film went to the end of the favourites and its words changed)."""
        accordion = getattr(self, '_media_accordion', None)
        if self.popup and accordion is not None and getattr(accordion, 'dismissed_listbox', None) is not None:
            accordion.refresh_seen() if whole else accordion.refresh_seen_row(key)
        return False

    def _replay_thread(self, key):
        try:
            said = self._replay(key)
        except Exception as error:  # the network, a plugin's bug: one sentence on the row, and no address in the log
            _log(f'library: a favourite could not be played again: {type(error).__name__}')
            said = describe_media_error(error)
        GLib.idle_add(self._replay_ended, key, said)

    def _replay_ended(self, key, said):
        self._library_replaying.discard(key)
        if said:
            self.library_replays[key] = said
        else:
            self.library_replays.pop(key, None)
            if self.popup:
                self.popup.hide()  # as a click on a row of Watch does: the film is in mpv's window
        self._show_replay(key, whole=not said)
        return False

    def _replay(self, key):
        """Plays a favourite film again: None when it was handed to mpv (and the play is noted: when and how often), else
        the sentence that says why not. A film that is still on disk (it was stopped while it was downloaded) is played from
        the file; any other from the site, see `_replay_files`: the version that suits the screen of a master playlist, the
        headers the provider asked for, its subtitles, from the start, under the film's name, and mpv stays on its last frame."""
        store = self.library
        if not store.is_favourite(key):  # (this is for films: only they are in Seen's favourites)
            return 'This film is not a favourite any more.'
        title = store.title(key)
        name, episode = title['title'], next(iter(store.episodes(key)), None)
        if episode is not None and self._library_file_ready(episode):
            if not play_media_file(episode['video'], name, stop_at_end=True):
                return _MPV_REFUSED
        else:
            said = self._play_files(self._replay_files(key, title), name)
            if said:
                return said
        store.note_play(key, time.time())
        return None

    def _replay_files(self, key, title):
        """{'video': {'url', 'ext', 'headers'?}, 'subs': [...]} of the film as its site gives it now. The episode kept for
        the film is asked of its provider (`resolve`); a film with none kept (it was favourited after it was removed) is found
        on the providers first, as tracking does, and what was found is kept. When the site says it does not have the page
        any more (404 or 410) the page is dropped and the film found again, once. A provider that answers with a browser
        window gets one (the owner presses play), and the stream the window asked for is what is played."""
        store = self.library
        episode = next(iter(store.episodes(key)), None) or self._replay_find(key, title)
        try:
            kind, found = self._replay_resolve(episode)
        except Exception as error:
            if not _site_says_gone(error):
                raise
            store.clear_page(key)
            kind, found = self._replay_resolve(self._replay_find(key, title))
        return self._stream_files(kind, found, lambda text: self._replay_say(key, text))

    def _stream_files(self, kind, found, say):
        """The files to play from what `_replay_resolve` answered: what it gave, or, when the provider asks for a browser window
        (the owner presses play), the stream that window asked for. `say(text)` is what the row says while the window is up and
        after it. The steps a favourite's replay and a watch now of Find share, with `_play_files`."""
        if kind != 'browser':
            return found
        caught = catch_stream(found, state=lambda stage: say(REPLAY_BROWSER.get(stage, REPLAY_LOOKING)))
        say(REPLAY_LOOKING)
        return self._files_of_caught_stream(caught, found)

    @staticmethod
    def _play_files(files, name, known=None, **watching):
        """Hands the files of `_stream_files` to mpv, under `name`: the version that suits the screen of a master
        playlist, the provider's headers and its subtitles. None when mpv has them, else the sentence that says why not (an
        address that is not http or https is not handed over at all). From the start, unless `watching` says where to start
        from; it is what `play_stream` takes besides: that, and the callbacks and the sleep time of the watcher that follows
        the stream. `known(address)` is told the address that mpv is given, just before it is given it (the watcher is quick)."""
        headers = files['video'].get('headers')
        if not is_web_url(files['video']['url']):
            return _NOT_HTTP
        address = local_copy(variant_to_play(files['video']['url'], headers, media_target_size()), headers)
        if known:
            known(address)
        played = play_stream(address, name, headers=headers, subs=files['subs'], **watching)
        return None if played else _MPV_REFUSED

    def _replay_resolve(self, episode):
        driver = self.media_registry.provider_of(episode)
        if driver.resolve:
            return normalize_resolution(driver.resolve(episode))
        if driver.download:
            raise ValueError('this source saves its films itself: it cannot play one from the site')
        return normalize_resolution(resolve_files(episode))

    def _replay_find(self, key, title):
        """Looks the film up on the providers (its page, then its episodes) as tracking does, keeps what was found and returns
        the episode. It is kept as watched: a film in Seen has been, and tracked again it must not be downloaded again.
        Raises NoProvider when no provider has the film."""
        store = self.library
        self.media_registry.refresh()  # picks up plugins that were added or edited
        found = find_page(self.media_registry.finders(), title)
        if not found:
            raise NoProvider('No source has this film.')
        provider, page = found
        site_title, episodes = self.media_registry.by_name(provider).list_episodes(page)
        now = time.time()
        store.set_page(key, provider, page, site_title, now)
        store.merge_episodes(key, episode_rows(episodes))
        episode = next(iter(store.episodes(key)), None)
        if episode is None:
            raise NoProvider(f'{provider} lists nothing to play for this film.')
        store.mark_watched(key, episode['id'], now, viewed=False)
        return store.episode(key, episode['id'])

    # ---- watch now: a title of Find is played from its site, and nothing is kept --------------

    def watch_now(self, key):
        """A middle click on a row of Find (docs/FAVOURITES-PLAN.md, F3): the title is looked for on the providers and played
        from there as a stream, without being tracked, marked or downloaded; a show plays its first episode, as a preview.
        The work is in a thread (`_watch_now_play`); the row says `Looking\u2026` while it goes on and one sentence if it
        fails. False, and nothing done, when the title is being looked for already."""
        if key in self._library_watching_now:
            return False
        self._library_watching_now.add(key)
        self._watch_now_say(key, REPLAY_LOOKING)
        threading.Thread(target=self._watch_now_thread, args=(key,), daemon=True).start()
        return True

    def _watch_now_say(self, key, text):
        """What the row of the title in Find says now (from any thread)."""
        self.library_watch_now[key] = text
        GLib.idle_add(self._show_watch_now, key)

    def _show_watch_now(self, key):
        """The row of the title in Find says what its watch now says."""
        accordion = getattr(self, '_media_accordion', None)
        if self.popup and accordion is not None and getattr(accordion, 'discover_listbox', None) is not None:
            accordion.refresh_find_row(key)
        return False

    def forget_watch_now_failures(self):
        """A sentence that says why a watch now failed is shown until the popup is built again (it is called then, by
        `LibraryAccordion`); a title that is still being looked for keeps its `Looking\u2026`."""
        for key in [k for k in self.library_watch_now if k not in self._library_watching_now]:
            self.library_watch_now.pop(key, None)

    def _watch_now_thread(self, key):
        try:
            said = self._watch_now_play(key)
        except Exception as error:  # the network, a plugin's bug: one sentence on the row, and no address in the log
            _log(f'library: a title could not be watched now: {type(error).__name__}')
            said = describe_media_error(error)
        GLib.idle_add(self._watch_now_ended, key, said)

    def _watch_now_ended(self, key, said):
        self._library_watching_now.discard(key)
        if said:
            self.library_watch_now[key] = said
        else:
            self.library_watch_now.pop(key, None)
            if self.popup:
                self.popup.hide()  # as a click on a row of Watch does: the film is in mpv's window
        self._show_watch_now(key)
        return False

    def _watch_now_play(self, key):
        """Plays a title of Find from its site: None when it was handed to mpv, else the sentence that says why not. Nothing
        is stored: no page, no episode row, no mark, no play, so the title stays in Find as it was. The way is the one of a
        favourite's replay (`_replay_resolve`, `_stream_files`, `_play_files`): the provider's `resolve` (or the browser window
        it asks for), the version that suits the screen, the provider's headers and subtitles, from the start, and mpv stays
        on its last frame."""
        title = self.library.title(key)
        if title is None:
            return 'This title is not on the list any more.'
        series = title['type'] == 'tv'
        episode = self._watch_now_episode(title, series)
        kind, found = self._replay_resolve(episode)
        files = self._stream_files(kind, found, lambda text: self._watch_now_say(key, text))
        return self._play_files(files, self._watch_now_name(title, episode, series))

    def _watch_now_episode(self, title, series):
        """The episode to play, as its provider gave it: the title is found on the providers as tracking does (`find_page`)
        and its episodes listed, but nothing of it is kept. Raises NoProvider when no provider has the title or lists
        something to play."""
        kind = 'series' if series else 'film'
        self.media_registry.refresh()  # picks up plugins that were added or edited
        found = find_page(self.media_registry.finders(), title)
        if not found:
            raise NoProvider(f'No source has this {kind}.')
        provider, page = found
        _site_title, episodes = self.media_registry.by_name(provider).list_episodes(page)
        row = preview_episode(episode_rows(episodes), series)
        if row is None:
            raise NoProvider(f'{provider} lists nothing to play for this {kind}.')
        return {**row['data'], 'id': row['id'], 'title': row['name'], 'season': row['season'], 'episode': row['episode'],
                'date': row['date']}

    @staticmethod
    def _watch_now_name(title, episode, series):
        """What mpv shows: a film is its name, an episode of a show its name, its number and its own title."""
        name = title['title']
        if not series:
            return name
        shown = clean_title(episode.get('title'), (name,))
        parts = ' '.join(p for p in (episode_label(episode), '' if shown.lower() == name.lower() else shown) if p)
        return f'{name} \u00b7 {parts}' if parts else name

    # ---- a film that was watched goes to Seen ----------------------------------------

    def _library_film_watched(self, key):
        """A film was watched through: it goes to Seen at once. A favourite keeps its page, its episode and its file; of
        any other what was kept to follow it is forgotten (a file it has stays where it is)."""
        if not self.library.is_favourite(key):
            self.library_queue.cancel_group(key)
            self.library.forget(key)
        self.library.mark(key, 'seen', time.time())
        self.library_errors.pop(key, None)
        GLib.idle_add(self._refresh_library_rows, True)

    # ---- the clicks of Track ---------------------------------------------------------

    def library_set_start(self, key, start):
        """Where a tracked show is started from (None: the beginning). The episodes before it are skipped and not downloaded;
        those that an earlier start had skipped are given back."""
        if not self.library.set_start(key, start):
            return False
        threading.Thread(target=self._plan_library_downloads, daemon=True).start()
        self._refresh_library_rows(True)
        return True

    # ---- the menu of a Watch row --------------------------------------------------------

    def _library_menu_stop(self, _button, popover, key):
        popover.popdown()
        self.library_stop(key)
        GLib.idle_add(self._refresh_library_rows, True)

    def _library_menu_unwatch(self, _button, popover, key, episode_id):
        popover.popdown()
        self.mark_library_unwatched(key, episode_id)

    def _library_menu_content(self, key, popover):
        """What the right-click menu of a Watch row holds: taking the last watched episode back as not watched, and stopping
        tracking."""
        store = self.library
        title = store.title(key)
        last = store.last_watched(key)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for margin in ('start', 'end', 'top', 'bottom'):
            getattr(box, f'set_margin_{margin}')(4)
        heading = Gtk.Label()
        heading.set_markup(f'<b>{GLib.markup_escape_text(title["title"])}</b>')
        heading.set_xalign(0)
        heading.set_ellipsize(Pango.EllipsizeMode.END)
        heading.set_max_width_chars(40)
        heading.get_style_context().add_class('menu-text')  # dark text: the menu sits on a white scroller
        box.pack_start(heading, False, False, 0)
        if last:
            undo = Gtk.Button(label='Mark as not watched')
            name, names = self._library_names(key)
            shown = ' '.join(p for p in (episode_label(last), clean_title(last.get('title'), (name, *names))) if p) or last['id']
            undo.set_tooltip_text(f'Puts "{shown}" back as not watched.')
            undo.connect('clicked', self._library_menu_unwatch, popover, key, last['id'])
            box.pack_start(undo, False, False, 0)
        page = self._library_episode_page(key)
        if page:
            browser = Gtk.Button(label='Open in browser')
            browser.set_tooltip_text("Opens the episode's page on its site in your web browser.")
            browser.connect('clicked', self._library_menu_browser, popover, page)
            box.pack_start(browser, False, False, 0)
        stop = Gtk.Button(label='Stop tracking')
        stop.set_tooltip_text('Puts the title in Seen. Downloaded files stay on disk.')
        stop.connect('clicked', self._library_menu_stop, popover, key)
        box.pack_start(stop, False, False, 0)
        return box

    def _library_episode_page(self, key):
        """The web page of the episode the row would play, where its provider plays from pages; else None."""
        episode = self._library_to_play(key) or self.library.last_watched(key)
        try:
            if not episode or not self.media_registry.provider_of(episode).resolve:
                return None
        except Exception:  # its plugin is not there
            return None
        page = episode.get('ref') or episode.get('url')
        return page if isinstance(page, str) and is_web_url(page) else None

    def _library_menu_browser(self, _button, popover, page):
        popover.popdown()
        open_link(page)

    def show_library_menu(self, row, event):
        """Popover on a Watch row (right-click)."""
        self._show_row_menu(row, event, lambda popover: self._library_menu_content(row.library_key, popover))

    # ---- what the Watch tab shows ---------------------------------------------------------

    def library_watch_keys(self, counts=None):
        """The titles the Watch tab lists, in its order: the one tracked last first."""
        counts = self.library.watch_counts() if counts is None else counts
        busy = {k[0] for k, status in self.library_queue.states().items() if status.get('state') in ('queued', 'downloading')}
        return [key for key in self.library.watch_keys() if is_listed_in_watch(counts.get(key, (0, 0, 0)), key in busy)]

    def library_download_words(self, key):
        """(stats, hint) of the download of a favourite film, in a Watch row's words, or None when nothing is to be said."""
        episode = next(iter(self.library.episodes(key)), None)
        if episode is None or not self.library.is_favourite(key):
            return None
        state = self.library_queue.state((key, episode['id']))
        if state and (key, episode['id']) in self._library_by_hand:
            state['by_hand'] = True
        words = download_words(state)
        return (words[0], words[2]) if words else None

    def library_row_view(self, key, counts):
        """(name, text, stats, tooltip, colour) of a title's row in Watch."""
        store = self.library
        title = store.title(key)
        playing = playing_media_episode(key)  # what is playing is what the row says, not the next one nobody has watched
        episode = (store.episode(key, playing) if playing else None) or self._library_to_play(key)
        # (no download is told for a title that is not a favourite: one that was stopped may still be winding down)
        state = self.library_queue.state((key, episode['id'])) if episode and store.is_favourite(key) else None
        if state and state.get('state') == 'failed' and (key, episode['id']) in self._library_by_hand:
            state['by_hand'] = True  # not retried by the next check: the row says a click does it
        return watch_row_view(
            title['title'], episode, counts, state,
            bool(episode) and self._library_file_ready(episode), is_media_playing(key), self.library_errors.get(key),
            store.last_watched(key),
            store.total_episodes(key) if title['type'] == 'tv' else None, self._library_names(key)[1],
            stream=self.library_streams.get(key))
