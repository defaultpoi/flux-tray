"""Following the titles that are tracked, in the popup: asking TMDb and the sites for them, keeping the
next episodes downloaded, playing them in mpv and remembering what was watched. What is kept is in ../library.py, the rules
in ../library.py and ../providers.py, the words of the rows in ../watching.py (docs/MEDIA-PLAN.md, sections 3 and 10, R5);
this is the part that runs the checks and the downloads in their threads and answers the clicks.
"""

import os
import threading
import time

from ..browsercatch import catch_stream
from ..config import load_media_settings, tmdb_key
from ..desktop import move_to_trash, primary_monitor_size
from ..dlqueue import DownloadJob, DownloadQueue
from ..fileutil import remove_empty_dirs
from ..gi_env import Gdk, GLib, Gtk, Pango
from ..hls import DownloadCancelled, is_hls, variant_to_play
from ..library import follow_due, is_released, look_due, preview_episode, today
from ..links import is_web_url
from ..log import _log
from ..mediafiles import PLAY_PARTIAL_MIN_BYTES, clean_title, download_episode, episode_basepath, episode_label, episode_paths, partial_files, resolve_files
from ..playback import (
    clear_media_playing, counts_as_watched, is_media_playing, mpv_append_playlist, mpv_append_stream, mpv_playlist, mpv_remove_entry,
    play_media_file, play_stream, playing_media_episode, resume_point, set_media_playing,
)
from ..providers import NoProvider, episode_rows, find_page, normalize_files, normalize_resolution, normalize_saved
from ..screen import media_target_size, remember_screen_size
from ..streamwindow import StreamSession, plan_window
from ..tmdb import TmdbError, read_follow
from ..watching import is_listed_in_watch, watch_row_view
from .rows import describe_media_error, duration_text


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
        self._library_by_hand = set()  # (title key, episode id) whose browser window was not used: only a click tries it again
        self.library_replays = {}  # title key -> what the row of a favourite in Seen says of its replay (see `replay_favourite`)
        self._library_replaying = set()  # the favourites whose replay is going on: a click on one of them is ignored
        self.library_streams = {}  # title key -> (stage, sentence) what the row of a title in Watch says of the click that plays it from its site (mode=stream, see `_stream_title`)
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
        items = self.library.following()
        for key in {k[0] for k in self.library_queue.states()} - {item['key'] for item in items}:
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
        self.remove_due_films()
        GLib.idle_add(self._refresh_library_rows, True)
        self._plan_library_downloads()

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
        if not episodes and item['type'] == 'movie':  # the site has the film but lists no copy: another may have one
            elsewhere = self._film_copy_elsewhere(item, provider)
            if elsewhere:
                provider, page, site_title, episodes = elsewhere
        store.set_page(key, provider, page, site_title, now)
        return len(store.merge_episodes(key, episode_rows(episodes), item['start']))

    def _film_copy_elsewhere(self, item, current):
        """(provider name, page, the site's title for it, its episodes) of the first provider other than `current` that has
        a page for the film and lists a copy on it, or None. One that fails or lists none does not stop the next."""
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
            if episodes:
                return name, page, site_title, episodes
        return None

    # ---- downloads --------------------------------------------------------------

    def _library_queue_changed(self):
        GLib.idle_add(self._refresh_library_rows)  # whichever thread changed the queue

    @staticmethod
    def _library_file_ready(episode):
        return bool(episode['video']) and os.path.exists(episode['video'])

    @staticmethod
    def _library_file_size(path):
        try:
            return os.path.getsize(path)
        except OSError:
            return 0

    def _plan_library_downloads(self):
        """Queues the next `ahead` episodes to watch of every title a site lists that are not on disk, counted from the one
        that is playing when there is one: the episodes before it that were left unwatched (mpv's next skips one) are behind.
        In mode=stream nothing is planned and what waits in the queue is dropped; the download that runs finishes."""
        settings = load_media_settings()
        if settings['mode'] == 'stream':
            self.library_queue.drop_waiting()
            return
        ahead = settings['ahead']
        if ahead <= 0:
            return
        jobs = []
        for key in self.library.watch_keys():
            for episode in self.library.next_unwatched(key, ahead, playing_media_episode(key)):
                if not self._library_file_ready(episode) and (key, episode['id']) not in self._library_by_hand:
                    jobs.append(self._library_job(key, episode['id']))
        if jobs:
            self.library_queue.enqueue(jobs)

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
        if episode is None:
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
                progress = control.progress
                if is_hls(files['video']['url']) and paths['video'].lower().endswith(('.ts', '.mkv')):
                    control.set(part=paths['video'] + '.part')  # the partial file plays while it grows

                    def with_length(done, total):
                        if total:
                            control.set(length=total)  # seconds, for HLS
                        control.progress(done, total)
                    progress = with_length
                saved = normalize_saved(download_episode(paths, files, progress=progress, cancelled=control.cancelled,
                                                         screen=media_target_size()))
        except Exception as error:
            if isinstance(error, DownloadCancelled) or control.cancelled():
                for path in partial_files(base):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
            raise
        self._library_by_hand.discard((key, episode_id))
        store.set_file(key, episode_id, saved['video'], saved['subs'])
        if is_media_playing(key) and load_media_settings()['mode'] != 'stream':  # mpv is on this title: the new episode joins its playlist (not a stream's: the file would be played)
            mpv_append_playlist(saved['video'], self._library_play_title(key, episode), stop_at_end=True)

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
        except ValueError:
            if not control.cancelled():
                self._library_by_hand.add((key, episode_id))
            raise
        finally:
            control.set(browser=None)
        return self._files_of_caught_stream(caught, request)

    @staticmethod
    def _files_of_caught_stream(caught, request):
        """What `normalize_files` makes of the stream a window caught: its headers, the provider's `ext` and its subtitles."""
        video = {'url': caught['url'], 'headers': caught['headers']}
        if 'ext' in request:  # what the provider says its streams are saved as, as for a stream it gives itself
            video['ext'] = request['ext']
        return normalize_files({'video': video, 'subs': request['subs']})

    def _library_forget_by_hand(self, key):
        """A title that is not tracked any more has no episode that waits for a click."""
        self._library_by_hand.difference_update([entry for entry in tuple(self._library_by_hand) if entry[0] == key])  # (in place: a download thread may add)

    def _library_downloading(self, key):
        return any(k[0] == key and status.get('state') in ('queued', 'downloading')
                   for k, status in self.library_queue.states().items())

    # ---- playing and remembering --------------------------------------------------

    def _library_play_title(self, key, episode):
        name, names = self._library_names(key)
        total = self.library.total_episodes(key) if self.library.title(key)['type'] == 'tv' else None
        shown = clean_title(episode.get('title'), (name, *names))
        parts = ' '.join(p for p in (episode_label(episode, total), '' if shown.lower() == name.lower() else shown) if p)
        return f'{name} \u00b7 {parts}'.strip(' \u00b7') if parts else name  # a film is its name only

    def on_library_row_clicked(self, key):
        """Plays a title's next episode to watch (with the downloaded ones behind it as a playlist, for a show), from where
        it stopped; or, when it is not on disk, plays what has been downloaded of it so far if mpv can use that, else starts
        downloading it at the front of the queue. In mode=stream it is played from its site instead (`_stream_title`)."""
        store = self.library
        waiting = store.next_unwatched(key, 1)
        if not waiting:
            if key in self.library_errors and not store.counts(key)[2]:
                self.start_library_follow()  # never read, and failing: this is the retry
            return
        episode = waiting[0]
        if load_media_settings()['mode'] == 'stream':
            self._stream_title(key, episode)
            return
        path, length, ready = episode['video'], None, self._library_file_ready(episode)
        if not ready:
            state = self.library_queue.state((key, episode['id']))
            part = (state or {}).get('part')
            if state and state['state'] == 'downloading' and part and self._library_file_size(part) >= PLAY_PARTIAL_MIN_BYTES:
                path, length = part, state.get('length')
            else:
                if not state or state['state'] == 'failed':
                    self._library_by_hand.discard((key, episode['id']))  # (a click is what a window waits for)
                    self.library_queue.enqueue([self._library_job(key, episode['id'])], front=True)
                return
        playlist = []
        if store.title(key)['type'] == 'tv':
            playlist = [(e['video'], self._library_play_title(key, e)) for e in store.next_unwatched(key, 100)
                        if self._library_file_ready(e)]
        if self.popup:
            self.popup.hide()
        episode_id, stopped, start = episode['id'], {}, episode['resume']
        track = ready or bool(length)
        session = self._library_session = object()  # whatever is started after this one is not followed by it
        if playlist:
            set_media_playing(key, episode_id)
        play_media_file(path, self._library_play_title(key, episode), total_seconds=length, start=start,
                        on_stopped=stopped.update, sleep_seconds=load_media_settings()['sleep'],
                        on_finished=(lambda percent, remaining: GLib.idle_add(self._on_library_played, key, episode_id, percent,
                                                                              remaining, dict(stopped), start)) if track else None,
                        follow=(lambda new_path: self._follow_library_playback(key, session, new_path)) if track and playlist else None,
                        stop_at_end=True)  # an episode that ends is not followed by the next one: that is for next to do
        for later, title in playlist[1:]:  # the first is playing; next goes on to the others
            mpv_append_playlist(later, title, stop_at_end=True)

    def _on_library_played(self, key, episode_id, percent, remaining, info=None, start=None, session=None):
        """Playback of an episode ended. `info` says where it stopped and how much of it was played (seeking over parts is
        not playing); `start` is where it carried on from, all of which counts as seen. Watched through: marked, and a film is
        set to be removed. Otherwise the place is remembered for the next time. `session` is the one of a stream (mode=stream),
        which knows which episode each address that mpv went on to was."""
        info = info or {}
        played, duration = info.get('played'), info.get('duration')
        fraction = (played + (start or 0.0)) / duration if isinstance(played, (int, float)) and duration else None
        if counts_as_watched(percent, remaining, fraction) or self._library_left_for_a_later(key, episode_id, info.get('went_on_to'), session):
            self.mark_library_watched(key, episode_id)
            title = self.library.title(key)
            if title and title['type'] == 'movie':
                self.schedule_film_removal(key)
        elif info.get('position') is not None:  # nothing seen means nothing to change
            self.library.set_resume(key, episode_id, resume_point(info['position'], watched=False))
        clear_media_playing(key, episode_id)  # only if mpv has not gone on to another episode, which keeps its own mark
        GLib.idle_add(self._refresh_library_rows)
        return False

    def _library_left_for_a_later(self, key, episode_id, went_on_to, session=None):
        """True when mpv was taken from this episode to a later one of the same title (next was pressed, whatever of it was
        seen): that counts as watching it. Going back to an earlier one, or to a file of another title, does not. The entry
        mpv went on to is a file of the title, or, for a stream, an address of its `session`."""
        if not went_on_to:
            return False
        episodes = self.library.episodes(key)
        ids = [e['id'] for e in episodes]
        later = session.episode_of(went_on_to) if session is not None else next((e['id'] for e in episodes if e['video'] == went_on_to), None)
        return later is not None and episode_id in ids and ids.index(later) > ids.index(episode_id)

    def _follow_library_playback(self, key, session, new_path):
        """Called by the watcher (a thread) when mpv went on by itself, through its playlist, to `new_path`. If that is a
        downloaded episode of this title that was not watched, and nothing was started after the click that made `session`, it
        is watched like the first. Returns what the watcher needs for that, or None for a file that is not ours."""
        if session is not self._library_session:
            return None
        if isinstance(session, StreamSession):
            return self._follow_stream_playback(session, new_path)
        found = next((e['id'] for e in self.library.next_unwatched(key, 10000) if e['video'] == new_path), None)
        if found is None:
            return None
        set_media_playing(key, found)  # a download that finishes now is appended to this playlist
        GLib.idle_add(self._library_moved_on)
        stopped = {}
        return {'on_stopped': stopped.update,
                'on_finished': lambda percent, remaining: GLib.idle_add(self._on_library_played, key, found, percent, remaining,
                                                                       dict(stopped), None)}

    def _library_moved_on(self, session=None):
        """mpv went on to another episode of a title by itself: the row says that one, and the downloads are counted from it. For
        a stream (`session`, mode=stream) nothing is downloaded, and the window of its playlist is made again."""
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
        """Puts a watched episode back as not watched (it was counted by mistake, say the person fell asleep), and stops a
        film's removal. True when it was watched."""
        if not self.library.mark_unwatched(key, episode_id):
            return False
        self.library.set_remove_at(key, None)
        self._plan_library_downloads()  # its file may have gone to the Trash with `behind`
        self._refresh_library_rows()
        return True

    def _prune_library_files(self, key):
        """With `behind` set, only that many of the most recently watched episodes of a show keep their files: the files of
        older watched ones go to the Trash. They stay watched, so they are not downloaded again. A film is removed another
        way."""
        behind, title = load_media_settings()['behind'], self.library.title(key)
        if behind is None or not title or title['type'] == 'movie':
            return
        watched = self.library.files_watched(key)  # the one watched first first
        doomed = watched[:-behind] if behind else watched
        gone = [episode_id for episode_id, files in doomed if self._trash_episode_files(files)]
        if gone:
            self.library.clear_files(key, gone)
            GLib.idle_add(self._refresh_library_rows)

    # ---- mode=stream: a title of Watch is played from its site -------------------------------

    def _stream_title(self, key, episode):
        """A click on a row of Watch in mode=stream (docs/STREAM-PLAN.md, M2): the episode to watch is looked up on its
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
        try:
            said = self._stream_episode(key, episode_id, session)
        except Exception as error:  # the network, a plugin's bug: one sentence on the row, and no address in the log
            _log(f'library: an episode could not be played from its site: {type(error).__name__}')
            said = describe_media_error(error)
        GLib.idle_add(self._stream_ended, key, said)
        if not said and session is not None:
            self._stream_window_start(session)  # the click is answered: the next episodes are got meanwhile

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
        said = self._play_files(files, self._library_play_title(key, episode), known=lambda address: session.add(address, episode_id),
                                start=start, on_stopped=stopped.update, sleep_seconds=load_media_settings()['sleep'],
                                on_finished=lambda percent, remaining: GLib.idle_add(
                                    self._on_library_played, key, episode_id, percent, remaining, dict(stopped), start, session),
                                follow=lambda new_path: self._follow_library_playback(key, session, new_path))
        if said:
            clear_media_playing(key, episode_id)
        return said

    # ---- mode=stream: the window of the playlist, `ahead` after the playing episode and `behind` before it ----------------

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
        """One look at mpv's playlist (docs/STREAM-PLAN.md, fork 6): the entries before the playing one beyond the `behind`
        nearest to it are removed (none when `behind` is not set), then the next episodes to watch are looked up on their
        provider and appended, one at a time, until `ahead` entries follow the playing one. Nothing is appended after a
        *previous* (there are enough ahead) and nothing ahead is removed. Does nothing when the click that made `session` is
        not the latest, when mpv plays something that is not the session's, or when the mode is not stream any more."""
        settings = load_media_settings()
        ahead, behind = settings['ahead'], settings['behind']
        if session is not self._library_session or settings['mode'] != 'stream' or (ahead <= 0 and behind is None):
            return
        entries = mpv_playlist()
        plan = plan_window(entries, session.addresses, ahead, behind) if entries is not None else None
        if plan is None:
            return
        for address in plan['remove']:
            mpv_remove_entry(address)
        missing = plan['missing']
        while missing > 0 and session is self._library_session:
            taken = session.asked_for()  # (an episode that was left out is taken too, so the next one is asked for in its place)
            episode = next((e for e in self.library.next_unwatched(session.key, len(taken) + 1, plan['last']) if e['id'] not in taken), None)
            if episode is None:
                return  # the title has no more episodes to watch
            appended = self._stream_append(session, episode)
            if appended is None:
                return  # mpv would not take it (it is gone), or another click took over: nothing more is asked of the site
            missing -= bool(appended)

    def _stream_append(self, session, episode):
        """Looks one episode up on its provider and appends it to mpv's playlist, with its title, headers and subtitles. True
        when it was appended; False when it was left out (the provider failed or asks for a browser window, which must not open
        while another episode plays; the next one takes its place in the count; the log has the kind of error and no address),
        None when mpv would not take it, is not on an entry of the session any more, or another click has taken over meanwhile."""
        try:
            kind, found = self._replay_resolve(episode)
            if kind == 'browser' or not is_web_url(found['video']['url']):
                session.skipped.add(episode['id'])
                _log('library: an episode that needs a browser window or has no web address is left out of the stream playlist')
                return False
            headers = found['video'].get('headers')
            address = variant_to_play(found['video']['url'], headers, media_target_size())
        except Exception as error:
            session.skipped.add(episode['id'])
            _log(f'library: an episode could not be put in the stream playlist: {type(error).__name__}')
            return False
        entries = mpv_playlist()  # looked up and asked for again: the site took seconds, and mpv may have changed in them
        if session is not self._library_session or entries is None or plan_window(entries, session.addresses, 0, None) is None:
            return None  # an mpv that is gone, or on something else, or on nothing (its stream failed): appending to one that is idle would start the entry
        session.add(address, episode['id'])  # before mpv has it, as for the first one: the watcher is quick
        if not mpv_append_stream(address, self._library_play_title(session.key, episode), headers=headers, subs=found['subs']):
            session.forget(address)
            return None
        return True

    # ---- a favourite film is played again, from its site ----------------------------

    def replay_favourite(self, key):
        """A click on a favourite film's row in Seen (docs/FAVOURITES-PLAN.md, F2): the film is played from where it comes
        from, as a stream, not from a file. The work is in a thread (`_replay`); the row says `Looking…` while it goes on
        and one sentence if it fails. False, and nothing done, when the film is being looked for already."""
        if key in self._library_replaying:
            return False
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
        if not store.is_favourite(key):  # (only a film can be one, see `set_favourite`)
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
        address = variant_to_play(files['video']['url'], headers, media_target_size())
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
        store.mark_watched(key, episode['id'], now)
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

    # ---- a film that was watched is removed ----------------------------------------

    def _trash_library_files(self, key):
        """Moves every file of a title to the Trash and forgets them. True when all went."""
        everything = self.library.files_of(key)
        gone = [episode_id for episode_id, files in everything if self._trash_episode_files(files)]
        if gone:
            self.library.clear_files(key, gone)
        return len(gone) == len(everything)

    def schedule_film_removal(self, key):
        """A film was watched through: it is to be removed, with its file, after the grace period (right away with none), so
        that a film that was slept through can be put back."""
        grace = load_media_settings()['grace']
        self.library.set_remove_at(key, time.time() + grace)
        if grace <= 0:
            self.remove_due_films()
        else:
            self._refresh_library_rows()

    def remove_due_films(self):
        """Removes the films whose grace period is over: the file to the Trash, what is known of it forgotten, the title to
        Seen. A film that is not watched through any more, or whose file cannot go to the Trash, is left (and tried again in
        an hour). Returns the keys removed."""
        now, removed = time.time(), []
        for item in self.library.following():
            if item['type'] != 'movie' or item['remove_at'] is None or item['remove_at'] > now:
                continue
            counts = self.library.counts(item['key'])
            if not counts[2] or counts[0]:
                continue
            if self._remove_film(item['key']):
                removed.append(item['key'])
            else:
                self.library.set_remove_at(item['key'], now + 3600)
        if removed:
            GLib.idle_add(self._refresh_library_rows, True)
        return removed

    def _remove_film(self, key):
        """The file to the Trash, the downloads of the title stopped, its episodes forgotten, the title to Seen. A favourite
        keeps its page, its provider and its episode (the way to replay it from the site; the file paths went with the
        file), and no removal is pending any more. False (and nothing forgotten) when a file could not go to the Trash."""
        self.library_queue.cancel_group(key, wait=5)
        if not self._trash_library_files(key):
            return False
        if self.library.is_favourite(key):
            self.library.set_remove_at(key, None)
        else:
            self.library.forget(key)
        self.library.mark(key, 'seen', time.time())
        self.library_errors.pop(key, None)
        return True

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

    def _library_menu_remove(self, _button, popover, key):
        popover.popdown()
        threading.Thread(target=self._remove_film_now, args=(key,), daemon=True).start()

    def _remove_film_now(self, key):
        if self._remove_film(key):
            GLib.idle_add(self._refresh_library_rows, True)

    def _library_menu_stop(self, _button, popover, key):
        popover.popdown()
        self.library_stop(key)
        GLib.idle_add(self._refresh_library_rows, True)

    def _library_menu_unwatch(self, _button, popover, key, episode_id):
        popover.popdown()
        self.mark_library_unwatched(key, episode_id)

    def _library_menu_content(self, key, popover):
        """What the right-click menu of a Watch row holds: taking the last watched episode back as not watched (for a film
        waiting to be removed: "I didn't finish it"), for a film its removal with its file, and stopping tracking."""
        store = self.library
        title = store.title(key)
        unwatched, _news, listed = store.counts(key)
        last, pending = store.last_watched(key), store.remove_at(key)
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
            undo = Gtk.Button(label="I didn't finish it" if pending is not None else 'Mark as not watched')
            name, names = self._library_names(key)
            shown = ' '.join(p for p in (episode_label(last), clean_title(last.get('title'), (name, *names))) if p) or last['id']
            undo.set_tooltip_text(f'Puts "{shown}" back as not watched' + ('; the movie is not removed.' if pending is not None else '.'))
            undo.connect('clicked', self._library_menu_unwatch, popover, key, last['id'])
            box.pack_start(undo, False, False, 0)
        if title['type'] == 'movie':
            remove = Gtk.Button(label='Remove movie and its file')
            if listed and not unwatched:
                remove.set_tooltip_text('Moves this movie\'s file to the Trash and puts the movie in Seen.')
                remove.connect('clicked', self._library_menu_remove, popover, key)
            else:
                remove.set_sensitive(False)
                remove.set_tooltip_text('This movie has not been watched yet')
            box.pack_start(remove, False, False, 0)
        stop = Gtk.Button(label='Stop tracking')
        stop.set_tooltip_text('Puts the title in Seen. Downloaded files stay on disk.')
        stop.connect('clicked', self._library_menu_stop, popover, key)
        box.pack_start(stop, False, False, 0)
        return box

    def show_library_menu(self, row, event):
        """Popover on a Watch row (right-click)."""
        self._show_row_menu(row, event, lambda popover: self._library_menu_content(row.library_key, popover))

    # ---- what the Watch tab shows ---------------------------------------------------------

    def library_watch_keys(self, counts=None):
        """The titles the Watch tab lists, in its order: the one tracked last first, those with something that can be
        watched now before those still being downloaded."""
        counts = self.library.watch_counts() if counts is None else counts
        busy = {k[0] for k, status in self.library_queue.states().items() if status.get('state') in ('queued', 'downloading')}
        keys = [key for key in self.library.watch_keys()
                if is_listed_in_watch(counts.get(key, (0, 0, 0)), self.library.remove_at(key) is not None, key in busy)]
        if load_media_settings()['mode'] == 'stream':
            return keys  # nothing is ready first: nothing is downloaded
        ready = {key for key in keys if any(self._library_file_ready(e) for e in self.library.next_unwatched(key, 1))}
        return sorted(keys, key=lambda key: key not in ready)  # stable: the order of `watch_keys` stays within each

    def library_row_view(self, key, counts):
        """(name, text, stats, tooltip, colour) of a title's row in Watch."""
        store, now = self.library, time.time()
        title = store.title(key)
        playing = playing_media_episode(key)  # what is playing is what the row says, not the next one nobody has watched
        episode = (store.episode(key, playing) if playing else None) or next(iter(store.next_unwatched(key, 1)), None)
        pending = store.remove_at(key)
        state = self.library_queue.state((key, episode['id'])) if episode else None
        if state and state.get('state') == 'failed' and (key, episode['id']) in self._library_by_hand:
            state['by_hand'] = True  # not retried by the next check: the row says a click does it
        return watch_row_view(
            title['title'], episode, counts, state,
            bool(episode) and self._library_file_ready(episode), is_media_playing(key), self.library_errors.get(key),
            duration_text(max(0.0, pending - now)) if pending is not None else '', store.last_watched(key),
            store.total_episodes(key) if title['type'] == 'tv' else None, self._library_names(key)[1],
            mode=load_media_settings()['mode'], stream=self.library_streams.get(key))
