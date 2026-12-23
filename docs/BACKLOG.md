# Backlog

The owner's bugs and features, and what assistants found and did not change. One line each. A session takes the items of one area
together, deletes what it closed (the commit says what was done) and adds what it found. Marks: **[owner]** asked for by the owner;
**[found]** an assistant found it on the way and left it; **[proposed]** suggested to the owner, not asked for. Details of the older
ones are in [HISTORY.md](HISTORY.md) (grep a word of the line).

## Asked, open

- [owner] Films that only mfw09.org has (2026-12-08): built, S0 to S5 of [BROWSER-STREAM-PLAN.md](BROWSER-STREAM-PLAN.md); open is the desktop check (XFCE-VALIDATION section 3, the film with the window; Playwright installed as the README says). The owner keeps the window that opens by itself (2026-12-23).
- [owner] `[media]` becomes `[movies]` (2026-12-14): built ([STREAM-PLAN.md](STREAM-PLAN.md)); the `mode` setting of `[movies]` was removed again by [FAVOURITE-SAVE-PLAN.md](FAVOURITE-SAVE-PLAN.md). Open: the desktop checks of the rename and of the stream window (XFCE-VALIDATION sections 3 and 4).

## To fix (triaged 2026-12-23)

Playback and saving:

Popup and lists:
- [found] Collapsing the Media accordion after the last news item was read leaves the empty popup open (it closes on the next right-click on an empty part, Escape or tray click, or the next rebuild that finds nothing unread).
- [found] The Seen tab is not made again when a title comes to it while the accordion is open (a film removed after it was watched, *Stop tracking* in a Watch row's menu): `refresh_following` makes Watch and Track again, not Seen, so a row shows only at the next `refresh()` (the popup rebuilt); the tab's count in its label is right at once. Read in the code, not seen on the desktop.
- [found] The popup does not shrink when an accordion is closed again: under Xvfb with openbox (768 px screen) the popup was 359 px closed, 743 px once Media or Music was opened and still 743 px with both closed (Media did the same before the accordions were linked); it is rebuilt at its own size the next time it is opened.
- [proposed] A favourite film in Seen downloads with no sign of it in the popup: its row could say the percent, `queued` or `failed` as a Watch row does (2026-12-22). **Owner, 2026-12-23: yes, the row says it as a Watch row does.**
- [found] The genre menu of Find's filter lists TMDb's names as they are, so a series' `Action & Adventure` and `Sci-Fi & Fantasy` stand next to a film's `Action`, `Adventure` and `Science Fiction`, and a genre lists only titles that have exactly that one (2026-12-12). Folding them needs a table of names, which is the owner's to decide; not changed. **Owner, 2026-12-23: fold: `Action & Adventure` counts as Action and as Adventure, `Sci-Fi & Fantasy` as Science Fiction and as Fantasy; other names stay.**
- [proposed] A saved song's tags are what yt-dlp knows of the page (`--embed-metadata`): the artist and title the popup shows (split from the title, or the channel with ` - Topic` cut) are not written into the file. Writing them (`--parse-metadata`) would make another player show the same names. **Owner, 2026-12-23: yes, new saves only.**
- [proposed] `flux-tray --version` and `flux-tray --report`: print the commit, memory use, the number of live accordions, the counts in `media.db` and the last 50 log lines with URLs masked, so a bug report says what is running. Today the app prints no version. **Owner, 2026-12-23: yes.**

Tests:
- [found] `TestAStreamPlaylistInARealMpv.test_an_entry_before_the_playing_one_is_removed_and_the_playing_one_is_not` timed out once on mpv's socket in a full run (2026-12-23) and passed three times alone.
- [found] `test_dlqueue.TestRunningJobs.test_the_queue_says_when_a_job_is_queued_starts_and_ends` fails in about one full run in four, on the untouched code too (2026-12-11, at 9778b19): the first state it sees is `downloading` at 0%, not `queued`, when the queue's worker is quicker than the test. It also failed once on CI (Python 3.12, at 95c6d43, a change of labels only) and passed on a re-run of the job. The cause is in `DownloadQueue.enqueue` (`dlqueue.py`): it starts the worker inside its lock but calls `_changed()` after leaving it, so the worker can take the lock and announce `downloading` before `queued` is announced. Announcing `queued` before the worker may run (or a test that expects either order) would end it. A second test of the same race, `test_dlqueue.TestCancelling.test_a_key_that_was_cancelled_can_be_asked_for_again_while_the_old_job_winds_down`, failed on CI (Python 3.12, at fea2358, a change of docs only; the commit before it passed both jobs): its first state is `downloading`, not `queued`. On the untouched code (2026-12-13, Python 3.14, one core with four busy loops) it failed 71 times in 400 runs and the test above 45 in 400; not changed, as it is not what was asked.
- [found] `test_ui_music.TestReading.test_a_playlist_that_was_never_read_is_read_and_kept_and_the_popup_is_asked_to_rebuild` failed once on CI under Python 3.12 (2026-12-11, at 310d659) and passed on a rerun of the job: its list of queued idle callbacks held a first extra one, `Gtk.Image.set_from_icon_name`, which `ui/rows.py` queues from a thumbnail thread; which earlier test left that thread running is not known, and it was not reproduced.
- [found] `test_ui_following.TestTheStreamWindow.test_an_entry_is_not_appended_to_an_mpv_that_quit_while_the_site_was_asked_and_that_is_no_error` failed once in CI (2026-12-21, commit 14db877, nothing of that commit touches the library; the second attempt of the same job passed): `self.logs` held `library: TMDb refused the key (HTTP 401)`, which a real request to TMDb answers, so a thread reached `tmdb` without it being faked and logged while this test's log was in place. The runner has a network and an assistant's sandbox has none, which is why it passes there; the cause was not looked for.
- [found] `tests/test_links.py` only tries `file:///...`: with a scheme check that also accepted `file`, the suite still passes, though `file://host/path` has a host name (found 2026-11-27 with `tools/mutate.py`).

Cleanup:
- [found] `_launcher_open` (set by the Launch list, the feed menu and the media menus) had one reader, the popup's focus-out handler, which is gone: nothing reads it now, only tests assert it is set.
- [found] No caller: `_pick_vidmoly` in `fsonline_one.py`, and its `fetch_new_episodes` and `fetch_new_movies` (the sitemap check was never wired in; F48).
- [found] The dim colour of each pair in `ALERT_TEXT_COLORS` (`ui/weather.py`) is not used any more since the weather bar stopped pulsing.
- [found] The hover no longer shows the age rating or the DVD date, but they are still read and kept: OMDb's `rated` and `dvd_released` (`omdb.py`), and TMDb's `rated` with the `content_ratings` it asks for (`tmdb.parse_details`, `tmdb.read_details`). Nothing reads them now; take them out (and the extra request for a show) if the owner does not want them back.
- [found] The quality badge is green for `HD` and red for anything else, so `BLURAY` and `WEBRIP`, which fsonline also reports, are red.
- [found] Six calls read or write text in the locale's encoding, not UTF-8: `ytdlp.py` (three `subprocess` calls with `text=True`), `hls.py`, `state.py`, `config.py` (found with `-X warn_default_encoding`, 2026-12-17). Harmless on a UTF-8 desktop, and 3.15 makes UTF-8 the default; add `encoding='utf-8'` when touching those lines.

## Needs the owner's desktop

- [found] Downloads by `yt-dlp` and `ffmpeg` are not started in their own process group: whether quitting during one leaves a child behind is unchecked on a desktop (XFCE-VALIDATION, section 4).
- [found] About 40 KB of memory per popup rebuild and 2 KB per news item kept in `state.json` still accumulate.
- [found] The popup now counts the Watch tab's rows as "other things" (`library_watch_keys` in `refresh_list`): with `engine=new` it asked the old, empty list, so a popup opened by hand with only Watch rows said "No unread items" above them; now it does not. Seen in the tests and the golden files, not on the desktop.
- [found] A YouTube or `yt-dlp:` podcast that is streamed (F82) was run for real only against mpv 0.37 and a stand-in for YouTube: the mpv of the sandbox that matches the app (conda-forge's 0.42) is built without Lua and so without the yt-dlp hook, and 0.37 takes `loadfile` without the index the app sends (the test drops it). Not tried: mpv 0.42 with the hook (the owner's), in particular that `script-opts-append=ytdl_hook-ytdl_path=` as an option of one file is read by the hook of 0.42 as it is by 0.37's (if not, the hook runs the yt-dlp on mpv's PATH, which is the one the app finds unless it is in a user bin directory), and real YouTube.

## Later (the owner: "maybe later")

- [proposed] Skipping a podcast episode from mpv's own window (2026-12-20): *Skip this episode* is in the popup's menu only; *next* (`>`) in mpv leaves the episode part-way and unwatched, so it comes back at the next click from its place. A key of its own (an input section like the live channels' Left and Right, `_mpv_event_listener`) would mark the playing episode skipped and go on; making `>` itself skip would also drop episodes that were only left for later. Add it if the menu is not enough.
- [proposed] A nightly soak in CI: the app under xvfb with fake feeds and fast timers for about 30 minutes, failing if memory keeps climbing. The 100 MB to 1 GB leak showed only with a full list and hours of use. **Owner, 2026-12-23: not yet; first the desktop memory check.**
