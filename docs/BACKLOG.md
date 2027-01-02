# Backlog

The owner's bugs and features, and what assistants found and did not change. One line each. A session takes the items of one area
together, deletes what it closed (the commit says what was done) and adds what it found. Marks: **[owner]** asked for by the owner;
**[found]** an assistant found it on the way and left it; **[proposed]** suggested to the owner, not asked for. Details of the older
ones are in [HISTORY.md](HISTORY.md) (grep a word of the line).

## Asked, open

- [owner] Improvements and optimizations in what the review of 2026-12-27 did not read: podcasts, music, downloads, the library logic and the two site providers. In a new chat.
- [owner] An episode only a "Byse Frontend" player has (S03E07, 2026-12-25): the app now opens the browser window on it; open is the desktop check (the window gets the stream of that player).
- [owner] Films that only mfw09.org has (2026-12-08): built, S0 to S5 of [BROWSER-STREAM-PLAN.md](BROWSER-STREAM-PLAN.md); open is the desktop check (XFCE-VALIDATION section 3, the film with the window; Playwright installed as the README says). The owner keeps the window that opens by itself (2026-12-23).
- [owner] `[media]` becomes `[movies]` (2026-12-14): built ([STREAM-PLAN.md](STREAM-PLAN.md)); the `mode` setting of `[movies]` was removed again by [FAVOURITE-SAVE-PLAN.md](FAVOURITE-SAVE-PLAN.md). Open: the desktop check of the stream window (XFCE-VALIDATION section 3).
- [owner] What a void-packages commit row means here (2027-01-01): built (F92), the rows of *Updates available* included; open is the desktop check. Offered and not taken (2027-01-01): a mark on news rows of installed packages.

- [proposed] Keyboard (2027-01-02): ↓ dismisses what it leaves and nothing brings a row back; a held ↓ dismisses one per key repeat. Offered: an undo key (Backspace), or dismissing once per press.

## To fix (triaged 2026-12-23)

Streams:
- [found] A stream with several subtitles, or with several headers besides Referer and User-Agent, gets only the last of each: `mpv_stream_options` gives one `sub-files-append` (`http-header-fields-append`) each and mpv keeps the last of two options with one name (seen with two subtitles on 0.42, 2026-12-24).

Popup:
- [found] Right Shift + / takes the key that types `/` on the layout the app started with. On a layout where `/` is itself a shifted key (German: Shift+7) Left Shift would type `/` there and the right one would open the popup; a layout changed later is not followed. US and Romanian layouts have `/` unshifted.
- [found] A right click on a news row's save button opens the first feed's menu instead of marking that row read: `on_listbox_button_press` takes the position in the button's window for the list's (seen under Xvfb, 2026-12-29; `ReaderMixin._news_row_at` translates it).
- [found] A rebuild of the list (a new item, a finished library check) takes away the news hover window until the pointer moves again.

Tests:
- [found] `TestStreamingInARealMpv`, the first episode mpv plays not marked watched (three CI runs, 2026-12-29 and 30): the watcher's `played` began at its first look, not at the start of the file (changed 2026-12-31). Reproduced here only by adding 15 ms to each look, not seen on CI's runner. A look about 0.25 s late at the end of a 1.5 s clip would still fail it: the failure's message now lists every look, so a wide gap there is the runner stalling and anything else is another cause.
- [found] A real mpv in `TestAStreamPlaylistInARealMpv` gave no reply to `get_property` for over 3 s in one full run of seven (2026-12-24) and none of 100 runs of the test alone, half on a loaded CPU. The cause is not known; the test's read now waits 10 s. If it times out again, start that mpv with `--log-file` and keep the log.
- [found] `test_the_watcher_follows_mpv_to_the_next_entry_and_mpv_is_quit_when_that_one_ends` (real mpv) reported nothing within 25 s in one full run (2026-12-24); the next full run and 31 runs of the test alone passed. The cause is not known.

Movies:
- [found] Two favourite films of one name, from a source that gives a plain file (not a stream): a failed download's `.part` of the first would be carried on by the second (`download_file`).

## Needs the owner's desktop

- [found] The popup given its height back when an open list is collapsed (2026-12-24) was run under Xvfb with no window manager, not on XFCE.
- [found] Downloads by `yt-dlp` and `ffmpeg` are not started in their own process group: whether quitting during one leaves a child behind is unchecked on a desktop (XFCE-VALIDATION, section 4).
- [found] Memory over hours: popup rebuilds level off (Xvfb, 2026-12-27, with news, weather, live rows and a library, Movies closed: 131 MB after 150 rebuilds, 132 MB after 1,500). Not measured with Movies open or posters hovered. About 2 KB per news item kept in `state.json` still accumulates.
- [found] The popup now counts the Watch tab's rows as "other things" (`library_watch_keys` in `refresh_list`): with `engine=new` it asked the old, empty list, so a popup opened by hand with only Watch rows said "No unread items" above them; now it does not. Seen in the tests and the golden files, not on the desktop.
- [found] A YouTube or `yt-dlp:` podcast that is streamed (F82) was run for real only against mpv 0.37 and a stand-in for YouTube: the mpv of the sandbox that matches the app (conda-forge's 0.42) is built without Lua and so without the yt-dlp hook, and 0.37 takes `loadfile` without the index the app sends (the test drops it). Not tried: mpv 0.42 with the hook (the owner's), in particular that `script-opts-append=ytdl_hook-ytdl_path=` as an option of one file is read by the hook of 0.42 as it is by 0.37's (if not, the hook runs the yt-dlp on mpv's PATH, which is the one the app finds unless it is in a user bin directory), and real YouTube.

## Later (the owner: "maybe later")

- [proposed] Skipping a podcast episode from mpv's own window (2026-12-20): *Skip this episode* is in the popup's menu only; *next* (`>`) in mpv leaves the episode part-way and unwatched, so it comes back at the next click from its place. A key of its own (an input section like the live channels' Left and Right, `_mpv_event_listener`) would mark the playing episode skipped and go on; making `>` itself skip would also drop episodes that were only left for later. Add it if the menu is not enough.
- [proposed] A nightly soak in CI: the app under xvfb with fake feeds and fast timers for about 30 minutes, failing if memory keeps climbing. The 100 MB to 1 GB leak showed only with a full list and hours of use. **Owner, 2026-12-23: not yet; first the desktop memory check.**
