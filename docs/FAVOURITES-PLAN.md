# Plan: favourite films, replayed from the site and not from a file

Written 2026-12-13 against commit `b5fdcab`. All three stages are built (F1 `e455916`, F2 `b2ce5e0`, F3 the commit "Favourite films, F3: ..."). A fresh chat implemented it one stage at a time, one commit
each ([AGENTS.md](../AGENTS.md): over about 200 lines, plan first); the forks of section 3 and the invocation of section 6 are settled.

## 1. What the owner asked (2026-12-12 and 2026-12-13)

- Save films as favourites and replay them from time to time.
- No file of a favourite stays on disk. A favourite is saved as where it comes from and is played from there in mpv, as a stream.
- The list of favourites is a switch `All | ♥` above Seen, not a tab of its own. Few of the films come through mfw09.org.
- Everything else of the first proposal at its default (section 3).
- Asked as an extra: a *watch now* on Find, invoked by a middle click on a row, that plays a film without downloading it and, for a
  series, serves as a preview (2026-12-13).

## 2. What the code does today (read at `b5fdcab`)

1. A film that is watched through waits `grace` (`FollowingMixin.schedule_film_removal`), then `_remove_film` cancels its downloads,
   sends its files to the Trash (`_trash_library_files`, which clears the file paths), calls `library.forget` (the `lib_follow` row
   and every `lib_episodes` row go) and marks the title `seen`. So today nothing of a watched film is left but the mark.
2. While a film is tracked the library keeps what a replay needs: `lib_follow` has the `provider`, the `page` and the `page_title`;
   `lib_episodes` has the episode as the site gave it (`data`), its `id` and `name`, `played`, and the `video` and `subs` paths.
3. `lib_marks.state` has `CHECK (state IN ('track', 'seen'))`: a third state would mean rebuilding the table, and a favourite is
   not a place a title sits in but a flag on a film that may be in Watch or in Seen.
4. A click on a Seen row tracks the title again (`_brought_back`, `library_choose`). A watched episode is not downloaded again, so
   for a film that was watched and kept its episode row that click would do nothing: a favourite's row must play instead (stage F2).
5. A provider's `resolve(episode)` answers `{'video': {'url', 'headers', 'ext'}, 'subs': [...]}` or a `browser` request
   (`providers.normalize_resolution`); `_library_files_from_browser` runs the window and returns the stream it caught with the
   headers it sent. `find_page` finds a title's page and `list_episodes` its episodes (the follow pass, `ui/following.py`).
6. mpv is loaded through `playback._load_in_mpv` (`start`, `keep-open`), a file's own options go through `loadfile`'s options
   with `_mpv_option_value` as the escape (`mpv_append_playlist`). Nothing passes headers or subtitle addresses to mpv: only
   ffmpeg gets them (`hls._ffmpeg_headers`), and `hls.pick_variant` picks the version of a master playlist that suits the screen.
7. Find's rows: a left click tracks (`_chosen`), a right click marks seen (`_on_discover_button_press`, button 3). Track and Seen
   have switches and bars of their own to copy: `_build_kind_switch`, `_build_track_bar`.

## 3. Decisions of the owner and defaults taken

1. **Not the file, the way to it.** A favourite keeps the provider, the page and the episode as the site gave it (the rows of
   section 2.2 minus the file paths). The direct address is not kept: it is what `resolve` answered at that moment, may carry a
   lifetime (whether the `e` of the browser-caught addresses is one is unverified, STATUS.md) and needs its headers. Each replay
   asks `resolve` again, which is one request.
2. **The switch `All | ♥` above Seen** (the owner's choice over a fifth tab, which would have crowded the tab strip). It is the
   switch of Track made again, with `1 of 3` while it narrows, the count of the tab unchanged, kept by the app until it restarts.
   `All` stays alphabetical as Seen is; `♥` lists the film replayed least recently first (one never replayed by when it was
   favourited), so the order does the work of "from time to time". Its rows say when it was last played and how many times.
3. **The heart** is a `♡`/`♥` button on the rows of films in Watch and in Seen, as Music's songs have one; series have none
   (films only). It is not on Find or Track: a title not watched is not a favourite yet.
4. **A film favourited after it was removed** (from Seen, its page and episode forgotten): the heart is saved; the first replay
   looks the film up on the providers as tracking does (`find_page`, `list_episodes`), keeps what it found, and plays.
5. **Quality:** the version that suits the screen, `pick_variant`, as the downloads do (mpv's own choice would be the highest).
6. **What counts as a play:** the start of a replay. How far one got is not followed (that code is written for files).
7. **No reminder.** A rule that puts a favourite not played for N days into Watch is a later commit if the owner asks.
8. **Films from mfw09.org** still need the window: a replay opens it and the owner presses play, and the caught address is played
   in mpv instead of downloaded. Streaming saves them disk and no clicks. Not many favourites are expected to be of this kind.

## 4. Stages

**F1. The data, the heart, the switch, the removal.** Migration `lib_favourites (key TEXT PRIMARY KEY REFERENCES lib_titles (key)
ON DELETE CASCADE, added REAL NOT NULL, last_played REAL, plays INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID` (the next numbered one,
never an edit of a released one) and `library.py` methods: set and clear a favourite, ask whether a title is one, list the
favourites in the order of 3.2, note a play. `_remove_film` for a favourite sends the file to the Trash as it does and does not
call `forget`: the page, the provider and the episode row stay, the `video` and `subs` are cleared, the title is marked `seen`.
The heart on the rows of Watch and Seen, the switch above Seen and its `♥` list with its rows' text. Clearing the heart of a
film that is not on disk drops the favourite and nothing else. A click on a favourite's row does nothing yet (F2).
Tests: `test_library` (the table, the order, the migration on a file of the old version), `test_ui_following`
(`TestFilms`: the removal keeps the page and the episode and trashes the file), `test_ui_library` (heart, switch, order, the counts
unchanged), `test_golden_popup` (regenerated as CONTRIBUTING.md says). A row in FEATURES.md, README, BACKLOG.

**F2. Replay from the site.** *Built; FEATURES.md row F75. What the mpv try showed is in GOTCHAS.md: the Referer and the User-Agent go as mpv's own options, the rest with `http-header-fields-append`, a subtitle with `sub-files-append`, all escaped by length, and `ytdl=no`.* A click on a favourite's row (in Seen, either list): in a thread, `resolve` the kept episode (or find
it again, 3.4, or, when `resolve` says the site no longer has it, drop the kept page and find again), take the `browser` way when
that is what it answers, pick the variant, and hand mpv the address with the provider's headers and the one subtitle language the
provider gave. The row says `looking` while it works and one sentence when it fails; a second click while it works is ignored. The
film plays from the start under its name, with `stop_at_end` as a film's file does, and the play is noted. In `playback.py` a
function that plays an address with headers, subtitles and a title, built on `_load_in_mpv`. **To try first with the real mpv 0.41
(and 0.37, which `_mpv_loadfile_has_index` still allows for):** how a header and a subtitle address reach mpv. `http-header-fields`
is a list separated by `,`, `sub-files` a list separated by `:` on Linux, and an address has both characters; `_mpv_option_value`
(`%n%`) is the escape per item, and `sub-add` after the file has loaded is the other way. Tests: `test_playback` and
`test_ui_following` against a local HLS server that serves only to a client sending the Referer and User-Agent (the existing ffmpeg
test of the browser way has one), a real mpv under Xvfb asked through its socket what it loaded, the failing cases (a site that
answers 404, a provider that raises, no mpv).

**F3. Watch now on Find.** *Built; FEATURES.md row F76. Chosen where the plan was silent: the words on the row (`Looking…`, one sentence) are kept until the popup is built again, not until the app restarts (the owner's answer); the popup closes when mpv has the stream; mpv shows `Name · S01E02 Episode title` for a preview and the name alone for a film; a show that has only specials says it lists nothing to play; numbered episodes come before any that is not. The resolve, window and play steps are F2's, shared as `_replay_resolve`, `_stream_files` and `_play_files` (the commit after F3).* A middle click on a row of Find (`_on_discover_button_press`, button 2 beside the right click's
button 3; a left click still tracks). The path of F2 for a title not yet tracked: `find_page`, `list_episodes`, `resolve`, mpv.
A film plays. A series is a preview: the first episode the provider lists (the lowest season, then the lowest episode, whatever
the order of the site; a season 0, if a provider lists one, is skipped), played alone, no playlist, no download. It sets no mark and
keeps nothing: the title stays in Find, not tracked, not seen, with no episode row. The row says `looking` while it works (a few
requests) and one sentence when no provider has the title; a second middle click while it works is ignored. Tests: `test_ui_library`
(button 2 calls the handler and neither the left's nor the right's; the title stays in Find), `test_ui_following` (a film; the
first episode of a series chosen whatever order the site gives; nothing marked or stored), and a real middle click under Xvfb that
does not also track the title. A row in FEATURES.md.

## 5. Not verified, and cannot be here

- Any real site: the sandbox cannot reach them. Whether a provider's `resolve` answers a fresh address each time, and whether the
  address plays in mpv with the headers (the probe of S0 proved ffmpeg, not mpv), is the owner's to try on a real film.
- A caught browser address played in mpv instead of downloaded (3.8), for the same reason.
- A real click on the heart, the switch and a favourite's row, and a real middle click on a row of Find (XFCE-VALIDATION gets items
  with F1, F2 and F3). The owner's pointer gives a middle click (2026-12-14); three-finger tap does on many touchpads.

## 6. Decided: how a Find row is told "watch now"

A middle click. A left click still tracks and a right click still marks seen. Ctrl+left click, for a pointer with no middle
button, was offered with it and the owner chose the middle click alone; it would be one more condition in the same handler. A ▶ on
the row and a left click that opens a menu were the other ways offered and not taken. The middle click cannot be seen on the row,
and Find has no buttons on its rows by the owner's choice; the hover has no room to say it.
