# Plan: `[movies]`, and a `mode` that plays from the site or saves

Written 2026-12-14 against commit `0cf92d9`. Nothing is built. The change is over about 200 lines, so it is a plan first
([AGENTS.md](../AGENTS.md)); a fresh chat builds it one stage at a time, one commit each. The owner answered the forks of section 3 on
2026-12-14: `go` (every default stands) and, to the questions, a changed fork 6 (the whole season, nothing leaves the list), fork 10
(an episode still stops at its end, unless he says otherwise) and his mpv, which is 0.42.

## 1. What the owner asked (2026-12-14)

- Rename the section `[media]` of `config.conf` to `[movies]`.
- A new setting in it, `mode`, that takes `stream` and `save`; the default is `stream`.
- In `stream` mode all movies are played from the site. In `save` mode the app does what it does now.
- In `stream` mode the mpv playlist knows the episodes, and the app remembers what was played last and where it stopped.
- Said in the answers: the whole season is fine in the playlist; he may fall asleep, so *previous* must stay in the playlist for going back.

"Movies" is read as the section of the Movies accordion (the name it has had since 2026-12-12): films and series, in Watch, Track, Find
and Seen. Podcasts and Music are not in it (section 3, fork 2).

## 2. What the code does today (read at `0cf92d9`)

1. **The section.** `config.py` keeps the sections of `_CONFIG_SECTIONS` and every reader takes `_read_config_sections()['media']`
   (`_media_setting`, `load_media_settings`, `tmdb_key`, `queue_list_id`, `leftover_media_settings`, `load_media_sources`). It holds
   `path`, `interval`, `ahead`, `behind`, `grace`, `sleep`, `ytdlp`, `screen`, `tmdb_key`, `omdb_key`, `omdb_daily_limit` and `queue`. The
   podcasts read `interval`, `ahead`, `path` and `ytdlp` from it and Music reads `ytdlp` (`ui/podcasts.py`, `ui/music.py`), so the
   rename moves those too. The name is also in the config template (its own section and the comments of `[podcasts]`), the notices of
   Find and Podcasts, README, FEATURES, XFCE-VALIDATION, `tools/tmdb_probe.py`, `tools/tmdb_samples.py`, `tools/bench_media.py` and
   about 70 lines of tests (`test_config`, `test_ui_library`, `test_ui_podcasts`, `test_ui_popup`).
2. **Who writes the file.** `config._edit_config_section` is the one writer of `config.conf` (atomic, under one lock). The precedent
   for a change at the first start is `state.set_aside_old_media_files` (F71): the old files are renamed `*.v1`, kept, never read.
3. **Playing a file.** A click on a Watch row (`on_library_row_clicked`) plays the next episode to watch from its `resume`, from its
   file, and appends the downloaded ones behind it (`play_media_file`, `mpv_append_playlist`, each loaded with `stop_at_end`). A
   thread (`_watch_local_playback`) follows mpv by its `path` property and reports where it stopped, how much was played and which
   file took its place (`on_stopped`, `went_on_to`); `_on_library_played` marks the episode watched or keeps the place in
   `lib_episodes.resume` (`resume_point`: a few seconds before where it stopped, none for a start of under a minute, dropped when
   watched); `_follow_library_playback` claims the file mpv goes on to by matching `e['video']`; leaving an episode with *next* counts
   as watching it. The row's tooltip says `Last watched:` from `lib_episodes.played`.
4. **Downloading.** `_plan_library_downloads` queues the next `ahead` episodes of each title; `watch_row_view` says ready, a percent,
   queued, failed or not downloaded from the queue; `library_watch_keys` puts the titles that are ready before those downloading.
5. **Playing from the site** exists for a single file of a favourite and for Find's watch now (F2, F3, and the shared steps of
   `0cf92d9`): `_replay_resolve` (the provider's `resolve`), `_stream_files` (the browser window when the provider asks for one),
   `_play_files` (`variant_to_play`, then `play_stream`: the Referer and User-Agent as mpv's options, the other headers with
   `http-header-fields-append`, the subtitles with `sub-files-append`, `ytdl=no`). These options are those of `loadfile`, so they
   hold for `append-play` too.
6. **What a stream lacks today.** A start position (`play_stream` has none), a watcher (only `play_media_file` starts one), an append
   with headers and subtitles, and a place to remember which address is which episode: the address is not kept in the library (F2: it
   may carry a lifetime and needs its headers), so a playlist's entries are known to the app only for the run.
7. **A watched film** waits `grace`, then its files go to the Trash, its episodes are forgotten and the title goes to Seen
   (`schedule_film_removal`, `_remove_film`); a favourite keeps its page and episode. Nothing in that needs a file to exist.

## 3. Forks, and the owner's answers (2026-12-14)

`go` took every default; fork 6 is what his answers changed and fork 10 is new. Where an answer left something open, the choice made is said
in the fork, so that he can overrule it.

1. **The rename on the owner's own file.** Default: at the start the app renames the `[media]` header line to `[movies]` once, when the
   file has the first and not the second; everything else in the file stays as it is, byte for byte (the comments that still say
   `[media]` too); the file as it was is kept as `config.conf.v1` unless that exists (as F71 keeps `*.v1`); the new file is written
   whole by the config's one writer. `[media]` is not read after that. A file with both sections is left alone, `[movies]` is read and the
   log names `[media]` once. If the write fails the log says so and Find says what it says without a key, naming `[movies]`.
   Other ways: read `[media]` when there is no `[movies]` and write nothing (the old name then stays in the code for good), or leave it
   to the owner with one `sed` line and a notice row, as R2 did for the podcasts' lines.
2. **What `mode` covers.** The films and series of Watch (and a title of Track once a site has it). Podcasts keep downloading (`keep=`)
   and Music is not touched. `path=`, `ahead=`, `ytdlp=` and `interval=` stay what podcasts and Music read, now from `[movies]`;
   giving them settings of their own is a later change if the owner wants it.
3. **The default is `stream`, so after the update nothing is downloaded** until `mode=save` is in `[movies]`. A value that is neither
   word is `stream`, and the log says so once. The mode is read when it is used, so an edit of the file needs no restart. The
   migration does not write `mode=save` for the owner; say if it should.
4. **Files already on disk in stream mode.** Default: the literal reading, every title plays from the site and the files stay where they
   are, neither played nor trashed (`behind` and a watched film's removal still send watched ones to the Trash, as today). The other
   way: an episode that has its file plays from it, the rest from the site (free and works offline, but then "all from the site" is
   not what the mode says).
5. **Downloads at the switch.** In stream mode no download is planned, the queued ones are dropped at the next plan and the one that
   runs finishes (cancelling it would throw away what it has).
6. **The playlist: the whole season, and nothing leaves it.** *Changed by the answers: the whole season is fine, and as he may fall asleep
   he wants* previous *to stay in the playlist so that he can go back.* The click plays the next episode to watch as soon as its
   address is known, from its place. Then, in a thread, one request at a time, the rest of that season is resolved and put into mpv's
   playlist in the season's order: the later episodes appended, then the earlier ones inserted before the playing one (the index form
   of `loadfile`, or `playlist-move` on an mpv without it), each under its own title with its headers, its subtitles and the version that
   suits the screen. An entry is never removed because it was played. A title whose episodes have no season number lists them all, a
   film is one entry, and at the end of a season the next click starts the next season's list. An episode whose provider asks for a
   browser window (mfw09.org) is not put in (a window opening while another episode plays is worse than a gap): *next* and *previous*
   pass over the gap and a click on the row plays it with the window. `ahead=` has no part in stream mode (it stays what it is for
   downloads and podcasts), so `ahead=0` does not shorten the list.
   *The cost he accepted:* a `resolve` (fsonline.one tries every server its page lists, so several requests) and a read of the master
   playlist for each episode, so a season of 24 is some dozens of requests, made one after the other in the background while the first
   episode plays; and an address may carry a lifetime (unverified, STATUS.md), which matters to a list that may be left alone for a
   night. *Chosen where the answers were silent:* when mpv goes on to an episode, the entry before it and the entry after it, if their
   address is older than 30 minutes, are resolved again and put back in their places (the session keeps when each was resolved), so
   *next* and *previous* find fresh addresses wherever he stopped: at most two resolves per move, none when the neighbours are fresh.
   There is no setting for a shorter list; say if one is wanted.
7. **Last played, and the position.** The position is kept where it already is (`lib_episodes.resume`, rules as in 2.3), now also for a
   stream: the watcher follows it by its address, which the session keeps in memory (episode id by address; nothing new in the db).
   The next click plays the first episode to watch, which is the one left unfinished at its place if there is one, else the next
   one. An episode left with *next* counts as watched, as for a file; *previous* to an episode that was watched plays it from the start and
   changes nothing (no mark, no place, as for a file today) while the one it was left from keeps its place and stays to watch. The
   tooltip's `Last watched:` stays what it is. Nothing new shows
   the position on the row (a `resumes at 23:10` line in the tooltip would change save mode's tooltip too, so it is not by default).
8. **What the Watch row says in stream mode.** `stream` (the colour of `ready`) with the hint `Click to play from the site` instead of
   ready, a percent, queued or not downloaded; `Looking…` while the site is asked and one sentence when it fails, as F2 and F3 do (kept
   until the popup is built again); `playing` as now. The popup closes when mpv has the stream. Watch lists a title that has something
   to watch, in the order of `watch_keys` (nothing is "ready" first, as nothing downloads).
9. **Quality and headers** are F2's: the version that suits the screen (`pick_variant`), the provider's headers and its one subtitle
   language, `ytdl=no`.
10. **An episode still stops at its end.** As for files (F27) each entry is loaded to stay on its last frame and mpv is quit there, so a
    list does not roll on through the night while he sleeps; *next* goes on. With `sleep=` set, mpv also pauses after that long without
    input. Say if stream mode should roll from one episode into the next by itself.

## 4. Stages

**M1. The rename.** `_CONFIG_SECTIONS`, the readers, the template, the notices (Find's missing-key sentence, the leftover and the
podcast notices) and the migration of fork 1, called at the start before anything reads the config (beside `set_aside_old_media_files`
in `app.py`). README, FEATURES (F45, F47, F52, F62, F67 and the rest that name it), XFCE-VALIDATION, the three tools (they accept
`[movies]` first and then `[media]`, since they run on the file as it is), MEDIA-PLAN and HISTORY stay as the history they are. The
internal names (`load_media_settings`, `_media_setting`, `leftover_media_*`) stay: renaming them would be style. Tests: the header is
renamed whatever its case and spacing (`[Media]`, `[ media ]`), the rest of the file is the same bytes, `config.conf.v1` is the
file as it was and an existing one is not overwritten, a file with `[movies]` only, with both, with neither, a failed write, and every
reader reading `[movies]`; the ~70 lines of tests move to the new name. Behaviour: none, but the file's header.

**M2. The setting, and one episode from the site.** `DEFAULT_MEDIA_MODE`, the two words, `load_media_settings()['mode']`, the template
line, README. In stream mode: no downloads planned and the queued ones dropped (fork 5); a click on a Watch row looks the next
episode to watch up on its provider (`_replay_resolve`, `_stream_files`, `_play_files`'s steps, in a thread, the words of fork 8)
and plays it from its place with a watcher that follows the stream's address (`playback.play_stream` takes `start` and, with
`on_finished` and `on_stopped`, starts the watcher `play_media_file` starts; the watched mark, the film's removal and the place
as `_on_library_played` does them); `watch_row_view` takes the mode. Tests: `test_config` (the word, the default, a bad value, an edit
without a restart), `test_playback` (a stream with a start; the watcher on a stream's address) against a local HLS server that serves
only to a client that sends the Referer and User-Agent, as F2's does, and a real mpv under Xvfb asked through its socket for its
`time-pos` and `path`; `test_ui_following` (stream mode plans nothing, drops what is queued; a click resolves, plays from the place,
marks watched, keeps the place when stopped part-way, and a film is removed after its grace; the failing cases: no provider, a
resolve that raises, no mpv, a second click while it works), `test_watching` (the row's words), `test_golden_popup` only if a golden
changes. Save mode runs the same tests it has now.

**M3. The playlist.** `playback.mpv_append_stream(url, title, headers, subs, index=None)` (`loadfile … append-play`, or at an index, with the
options of `mpv_stream_options`, the title as an option of that entry and `keep-open=always`); after the first episode plays a thread
resolves the rest of the season one episode at a time (fork 6): the later ones first, appended, then the earlier ones, inserted
before the playing one, once each. The session keeps `{address: episode id}` and when each entry was resolved, so that
`_follow_library_playback` claims an entry mpv goes on to that is still to watch (a watched one is played untracked),
`_library_left_for_a_later` knows a later one, and an entry next to the one that plays and older than 30 minutes is resolved again and
replaced (`playlist-remove`, then an insert at its index); an episode that asks for a window, or whose resolve fails, is left out and
logged without its address. Tests: `test_playback` (`mpv_append_stream` builds the command, with and without an index; against a real
mpv the entries are in the season's order with their titles, the earlier ones before the playing one, the headers reach the server,
*previous* goes back, a played entry is still there), `test_ui_following` (the order, no double entry, one resolve at a time, the
refresh of a stale neighbour and not of a fresh one, the claim of an entry, a watched one untracked while the one it was left from keeps
its place, an episode left with *next* counted as watched, a window episode and a failing one skipped, a film one entry, a title with no
season numbers, the end of a season), FEATURES rows (a row for the stream mode; F27, F35, F69 and F70 get their `Switch:` words),
README, BACKLOG.

Each stage ends with `tools/check.sh` green and a real run (WORKFLOW.md), and with the owner's items in XFCE-VALIDATION.

## 5. Not verified, and cannot be here

- Any real site: what `resolve` answers for each episode of a series, how many requests it costs, whether two episodes' addresses are
  asked in a row without the site turning them away.
- How long an address lives (the `e` of a caught address is unverified, STATUS.md): a playlist entry left waiting for an hour may be dead
  when *next* is pressed.
- The headers on the owner's mpv, 0.42 since 2026-12-14: F2's run covers 0.37.0 and 0.42.0 (STATUS.md), against a local server. The
  index form of `loadfile`, `playlist-remove` and `playlist-move` are to be run on a real mpv in the sandbox, and are not known on 0.42
  until then.
- A real desktop: the click, the popup closing, the row's words, *next* in mpv's window, closing mpv part-way and carrying on later.
