# Backlog

The owner's bugs and features, and what assistants found and did not change. One line each. A session takes the items of one area
together, deletes what it closed (the commit says what was done) and adds what it found. Marks: **[owner]** asked for by the owner;
**[found]** an assistant found it on the way and left it; **[proposed]** suggested to the owner, not asked for. Details of the older
ones are in [HISTORY.md](HISTORY.md) (grep a word of the line).

## Asked, open

- [owner] Films that only mfw09.org has (2026-12-08): built, S0 to S5 of [BROWSER-STREAM-PLAN.md](BROWSER-STREAM-PLAN.md); open is the desktop check (XFCE-VALIDATION section 3, the film with the window; Playwright installed as the README says). The owner keeps the window that opens by itself (2026-12-23).
- [owner] `[media]` becomes `[movies]` (2026-12-14): built ([STREAM-PLAN.md](STREAM-PLAN.md)); the `mode` setting of `[movies]` was removed again by [FAVOURITE-SAVE-PLAN.md](FAVOURITE-SAVE-PLAN.md). Open: the desktop checks of the rename and of the stream window (XFCE-VALIDATION sections 3 and 4).

## To fix (triaged 2026-12-23)

Tests:
- [found] A real mpv in `TestAStreamPlaylistInARealMpv` gave no reply to `get_property` for over 3 s in one full run of seven (2026-12-24) and none of 100 runs of the test alone, half on a loaded CPU. The cause is not known; the test's read now waits 10 s. If it times out again, start that mpv with `--log-file` and keep the log.
- [found] A full run prints a traceback from `_refresh_library_rows` (`sqlite3.ProgrammingError: Cannot operate on a closed database`): an idle callback or thread of one test runs after its database is closed. No test fails on it (2026-12-24).

Cleanup:
- [found] `_launcher_open` (set by the Launch list, the feed menu and the media menus) had one reader, the popup's focus-out handler, which is gone: nothing reads it now, only tests assert it is set.
- [found] No caller: `_pick_vidmoly` in `fsonline_one.py`, and its `fetch_new_episodes` and `fetch_new_movies` (the sitemap check was never wired in; F48).
- [found] The dim colour of each pair in `ALERT_TEXT_COLORS` (`ui/weather.py`) is not used any more since the weather bar stopped pulsing.
- [found] The hover no longer shows the age rating or the DVD date, but they are still read and kept: OMDb's `rated` and `dvd_released` (`omdb.py`), and TMDb's `rated` with the `content_ratings` it asks for (`tmdb.parse_details`, `tmdb.read_details`). Nothing reads them now; take them out (and the extra request for a show) if the owner does not want them back.
- [found] The quality badge is green for `HD` and red for anything else, so `BLURAY` and `WEBRIP`, which fsonline also reports, are red.
- [found] Six calls read or write text in the locale's encoding, not UTF-8: `ytdlp.py` (three `subprocess` calls with `text=True`), `hls.py`, `state.py`, `config.py` (found with `-X warn_default_encoding`, 2026-12-17). Harmless on a UTF-8 desktop, and 3.15 makes UTF-8 the default; add `encoding='utf-8'` when touching those lines.

## Needs the owner's desktop

- [found] The popup given its height back when an open list is collapsed (2026-12-24) was run under Xvfb with no window manager, not on XFCE.
- [found] Downloads by `yt-dlp` and `ffmpeg` are not started in their own process group: whether quitting during one leaves a child behind is unchecked on a desktop (XFCE-VALIDATION, section 4).
- [found] About 40 KB of memory per popup rebuild and 2 KB per news item kept in `state.json` still accumulate.
- [found] The popup now counts the Watch tab's rows as "other things" (`library_watch_keys` in `refresh_list`): with `engine=new` it asked the old, empty list, so a popup opened by hand with only Watch rows said "No unread items" above them; now it does not. Seen in the tests and the golden files, not on the desktop.
- [found] A YouTube or `yt-dlp:` podcast that is streamed (F82) was run for real only against mpv 0.37 and a stand-in for YouTube: the mpv of the sandbox that matches the app (conda-forge's 0.42) is built without Lua and so without the yt-dlp hook, and 0.37 takes `loadfile` without the index the app sends (the test drops it). Not tried: mpv 0.42 with the hook (the owner's), in particular that `script-opts-append=ytdl_hook-ytdl_path=` as an option of one file is read by the hook of 0.42 as it is by 0.37's (if not, the hook runs the yt-dlp on mpv's PATH, which is the one the app finds unless it is in a user bin directory), and real YouTube.

## Later (the owner: "maybe later")

- [proposed] Skipping a podcast episode from mpv's own window (2026-12-20): *Skip this episode* is in the popup's menu only; *next* (`>`) in mpv leaves the episode part-way and unwatched, so it comes back at the next click from its place. A key of its own (an input section like the live channels' Left and Right, `_mpv_event_listener`) would mark the playing episode skipped and go on; making `>` itself skip would also drop episodes that were only left for later. Add it if the menu is not enough.
- [proposed] A nightly soak in CI: the app under xvfb with fake feeds and fast timers for about 30 minutes, failing if memory keeps climbing. The 100 MB to 1 GB leak showed only with a full list and hours of use. **Owner, 2026-12-23: not yet; first the desktop memory check.**
