# Plan: `[movies]`, and a `mode` that plays from the site or saves

Written 2026-12-14 against commit `0cf92d9`. M1, M2 and M3 are built (`git log` has them). The change is over about 200 lines, so it is a plan first
([AGENTS.md](../AGENTS.md)); a fresh chat builds it one stage at a time, one commit each. The owner answered the forks of section 3 on
2026-12-14: `go` (every default stands), and then changed his mind about one of them: stream mode keeps the `ahead` and `behind` of
`[movies]`, as save mode does, both leaving out the playing episode (fork 6, a window of the playlist, not the whole season). No
autoplay: he skips the ending credits by hand (fork 10). His mpv is 0.42, and he has not seen a dead stream address.

## 1. What the owner asked (2026-12-14)

- Rename the section `[media]` of `config.conf` to `[movies]`.
- A new setting in it, `mode`, that takes `stream` and `save`; the default is `stream`.
- In `stream` mode all movies are played from the site. In `save` mode the app does what it does now.
- In `stream` mode the mpv playlist knows the episodes, and the app remembers what was played last and where it stopped.
- Said in the answers: stream mode keeps the `ahead` and `behind` already in the settings, the same as save mode, both leaving out the
  playing episode, and the playlist is appended to as he goes on: with `ahead=2` and `behind=1`, once he goes on from episode 3 the list
  has 3 to 5 and 6 is appended. No autoplay: he usually skips the ending credits by hand. He may fall asleep, and wants to be able to
  go back in the list.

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

`go` took every default; his later answers changed fork 6 (the first answer, a whole season in the list, was dropped for the window
of `ahead` and `behind`) and settled fork 10 as the files' stop at the end. Where an answer left something open, the choice made is
said in the fork, so that he can overrule it.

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
6. **The playlist is a window: `ahead` after the playing episode, `behind` before it.** *Replaced on 2026-12-25 at the owner's ask: the list is the playing season, with one episode of each neighbouring season (FEATURES F79). What follows is history.* *Changed by the owner's later answers: stream mode
   keeps the `ahead` and `behind` of `[movies]`, as save mode does, both counts leaving out the playing episode, and the window slides
   as he goes on.* The click plays the next episode to watch as soon as its address is known, from its place. Then, in a thread, one
   request at a time, the next `ahead` episodes after it (the next unwatched ones in watching order, as `next_unwatched` gives them,
   across the end of a season) are resolved and appended to mpv's playlist, each under its own title with its headers, its subtitles and
   the version that suits the screen. Nothing is put before it at the start: as in save mode, nothing that was watched is fetched
   again. Each time mpv goes on to another entry (*next*, which he presses at the ending credits, or *previous*) the window is made
   again: entries are appended until `ahead` follow the playing one, and the entries before the playing one beyond the `behind` nearest
   to it are removed (`behind` unset: none is removed, as no file of a watched episode is in save mode). Nothing is appended after a
   *previous* and nothing ahead is removed. His example, `ahead=2` and `behind=1`: while ep 3 plays the list is 2, 3, 4, 5; when he goes
   on from ep 3 to ep 4, ep 2 is removed, ep 6 is appended and the list is 3, 4, 5, 6. `ahead=0` is the playing episode alone (and what
   `behind` keeps); a film is one entry. An episode whose provider asks for a browser window (mfw09.org) is not put in and the next one
   takes its place in the count (a window opening while another episode plays is worse than a gap); a click on its row plays it with
   the window.
   *Counting.* Both counts leave the playing episode out, as he said. Save mode is not changed: its `behind` counts watched episodes,
   which the playing one is not, but its `ahead` counts the playing episode among the unwatched ones it keeps (`next_unwatched` starts
   at it), so with `ahead=2` while ep 4 plays save mode has 4 and 5 and stream mode has 5 and 6: one more for the same number.
   *Cost.* A `resolve` (fsonline.one tries every server its page lists, so several requests) and a read of the master playlist for each
   episode: `ahead` + 1 at the start and one more at each move, one at a time, in the background. An address may carry a lifetime
   (unverified, STATUS.md; he has not seen a dead one), so no refresh is built (BACKLOG, [proposed]).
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
10. **An episode stops at its end, as a file's does (F27).** Answered: no autoplay, he skips the ending credits by hand. A stream entry is
    loaded to stay on its last frame and mpv is quit there, so nothing rolls on through a night, and *next* does the going on (and
    makes the window again, fork 6). `sleep=` is not touched.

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

**M3. The window.** `playback.mpv_append_stream(url, title, headers, subs)` (`loadfile … append-play` with the options of `mpv_stream_options`
and the title as an option of that entry), `mpv_playlist()` (mpv's `playlist` property: its entries and which one plays) and
`mpv_remove_entry(address)` (`playlist-remove` of the entry that has that address). After the first episode plays, a thread resolves and
appends the next `ahead` episodes one at a time (fork 6: those `next_unwatched` gives after the playing one; an episode that asks for a
window, or whose resolve fails, is left out and logged without its address, and the next one takes its place). The session keeps
`{address: episode id}` so that `_follow_library_playback` claims the entry mpv goes on to when its episode is still to watch (a watched
one is played untracked), `_library_left_for_a_later` knows a later one, and each move calls `_library_moved_on`, which makes the window
again: appends until `ahead` follow the playing entry and removes what is before it beyond `behind` (nothing when `behind` is unset);
the watcher's claim of the entry mpv went on to is what tells it that a move happened. Tests: `test_playback` (the three functions build their commands; against a real mpv the entries are in order with their titles, the
headers reach the server, an entry before the playing one is removed, *next* goes on from one entry to the next and an entry that ends quits mpv),
`test_ui_following` (the example of fork 6, `ahead=2` and `behind=1`: 2 to 5 becomes 3 to 6 when he goes on from ep 3; `behind` unset removes
nothing; `ahead=0`; a *previous* appends and removes nothing ahead; no double entry; one resolve at a time; a window episode and a
failing one skipped and the next taking its place; the claim of an entry; a watched one played untracked while the one it was left from
keeps its place; a film is one entry; the end of a season is crossed), FEATURES rows (a row for the stream mode; F27, F35, F69 and F70
get their `Switch:` words), README, BACKLOG.

**M3 as built (2026-12-17).** As planned, with these differences: the session and the window's arithmetic are a module of their own, `streamwindow.py` (`StreamSession`, `plan_window`: no GTK, no mpv), not part of `ui/following.py`; an entry that the watcher is handed and that was watched is *followed* without marking or remembering anything, rather than not followed, so that going back with *previous* and on again keeps what comes after it tracked and the window sliding (the plan's reading would have ended the watch at the first watched entry); the pass takes its candidates one at a time (`next_unwatched` after the last entry, those already asked for or left out excluded), because a batch fetched up front ran dry when two of its episodes were left out; and before each append mpv's list is read again, because the site takes seconds and an `append-play` to an mpv that has gone idle starts the entry by itself. `mpv_playlist()` gives each entry's `filename` and `current` only: mpv's own `title` of an entry appended with a title option is empty (the title shows as `media-title` once it plays). `playlist` and `playlist-remove` were run on a real mpv 0.37.0 and 0.42.0 (STATUS.md). What is left: a first stream that fails after later entries are in the list (BACKLOG).

Each stage ends with `tools/check.sh` green and a real run (WORKFLOW.md), and with the owner's items in XFCE-VALIDATION.

## 5. Not verified, and cannot be here

- Any real site: what `resolve` answers for each episode of a series, how many requests it costs, whether two episodes' addresses are
  asked in a row without the site turning them away.
- How long an address lives (the `e` of a caught address is unverified, STATUS.md): a playlist entry left waiting for an hour may be dead
  when mpv goes on to it.
- The headers on the owner's mpv, 0.42 since 2026-12-14: F2's run covers 0.37.0 and 0.42.0 (STATUS.md), against a local server. The
  `playlist` property and `playlist-remove` are to be run on a real mpv in the sandbox, and are not known on 0.42 until then.
- A real desktop: the click, the popup closing, the row's words, *next* in mpv's window, closing mpv part-way and carrying on later.
