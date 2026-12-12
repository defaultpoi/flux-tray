# Backlog

The owner's bugs and features, and what assistants found and did not change. One line each. A session takes the items of one area
together, deletes what it closed (the commit says what was done) and adds what it found. Marks: **[owner]** asked for by the owner;
**[found]** an assistant found it on the way and left it; **[proposed]** suggested to the owner, not asked for. Details of the older
ones are in [HISTORY.md](HISTORY.md) (grep a word of the line).

## Asked, open

- [owner] Films that only mfw09.org has (2026-12-08): built, S0 to S5 of [BROWSER-STREAM-PLAN.md](BROWSER-STREAM-PLAN.md); open is the desktop check (XFCE-VALIDATION section 3, the film with the window; Playwright installed as the README says). To decide: the first window of a film opens by itself when its download comes up (the plan's reading); a window not used is not opened again by the check, only by a click. Say if the first one should wait for a click too.

## Found, not changed

Behaviour:
- [found] `test_dlqueue.TestRunningJobs.test_the_queue_says_when_a_job_is_queued_starts_and_ends` fails in about one full run in four, on the untouched code too (2026-12-11, at 9778b19): the first state it sees is `downloading` at 0%, not `queued`, when the queue's worker is quicker than the test.
- [found] `test_ui_music.TestReading.test_a_playlist_that_was_never_read_is_read_and_kept_and_the_popup_is_asked_to_rebuild` failed once on CI under Python 3.12 (2026-12-11, at 310d659) and passed on a rerun of the job: its list of queued idle callbacks held a first extra one, `Gtk.Image.set_from_icon_name`, which `ui/rows.py` queues from a thumbnail thread; which earlier test left that thread running is not known, and it was not reproduced.
- [found] A title of trending that is not in Romanian or English and not out yet is not in Discover (it has no votes, so not 8.0 from 10,000): that is the rule as asked (2026-12-11); say if upcoming foreign titles should be listed.
- [found] Collapsing the Media accordion after the last news item was read leaves the empty popup open (it closes on the next right-click on an empty part, Escape or tray click, or the next rebuild that finds nothing unread).
- [found] A title only a parked site had, or one that fsonline.one names by its Romanian title, is never found (its address pattern is `<title>-<year>-online-subtitrat`).
- [found] fsonline's feed is read for the last 24 hours only: a check more than a day after the last (the app off or suspended) misses what appeared in between.
- [found] The quality badge is green for `HD` and red for anything else, so `BLURAY` and `WEBRIP`, which fsonline also reports, are red.
- [found] Downloads by `yt-dlp` and `ffmpeg` are not started in their own process group: whether quitting during one leaves a child behind is unchecked on a desktop (XFCE-VALIDATION, section 4).
- [found] A feed is fetched with `feedparser.parse(url)`: 15 seconds per read, but no limit on the size of a response or on the total time. Limits would change how redirects, gzip and encodings are handled, which cannot be tried against real sites from the sandbox.
- [found] About 40 KB of memory per popup rebuild and 2 KB per news item kept in `state.json` still accumulate.
- [found] The Twitch and YouTube checkers differ: only a failed Twitch check notes a request failure for the connectivity logic. Intended?
- [found] `tests/test_links.py` only tries `file:///...`: with a scheme check that also accepted `file`, the suite still passes, though `file://host/path` has a host name (found 2026-11-27 with `tools/mutate.py`).
- [found] One `Gtk-CRITICAL: gtk_widget_unset_state_flags: assertion 'GTK_IS_WIDGET (widget)' failed` was seen on the owner's desktop (2026-11-28) while trying the Timer slide's autohide. It did not come back for the owner, and 12 randomized runs with real mouse input under Xvfb and openbox (GTK 3.24.41, criticals set fatal) never raised it, so its cause is unknown and may not be the autohide. If it returns, run it with a handler that prints the Python stack at each GTK critical (`GLib.log_set_handler('Gtk', GLib.LogLevelFlags.LEVEL_CRITICAL, ...)` with `traceback.print_stack()`), which names the app code that was running.
- [found] The popup now counts the Watch tab's rows as "other things" (`library_watch_keys` in `refresh_list`): with `engine=new` it asked the old, empty list, so a popup opened by hand with only Watch rows said "No unread items" above them; now it does not. Seen in the tests and the golden files, not on the desktop.
- [found] The app's attribute for the providers is still `media_registry` (the class is `Providers`, `providers.py`), and `FollowingMixin` and the podcasts call it that.
- [found] A leftover `engine=`, `discovery=` or `discovery_types=` line, and the source lines left in `[media]`, stay in `config.conf` until the owner deletes them: the app does not rewrite it (the notice in Discover and in Podcasts names them).
- [found] `*.v1` files are never deleted by the app and never read: the owner deletes them when he likes. `omdb_quota.json`, the old OMDb counter, is not renamed (the plan named three files) and is not read.
- [found] The old `tools/bench_media.py` modes (`popup`, `big`, `cancel`) are gone with the code they measured: that a cancelled library download leaves no partial file and does not wedge the queue is tested (`test_ui_following.TestDownloading`) but not measured with a real download any more.
- [found] The popup does not shrink when an accordion is closed again: under Xvfb with openbox (768 px screen) the popup was 359 px closed, 743 px once Media or Music was opened and still 743 px with both closed (Media did the same before the accordions were linked); it is rebuilt at its own size the next time it is opened.
- [found] `--sub-langs` given twice adds to the first (yt-dlp keeps both), so `ytdlp=--sub-langs en,ro` is added to the app's `en.*,-live_chat`, not instead of it: it cannot narrow the English set, and a caption YouTube names `en-orig` or `en-US` would come too unless left out with `ytdlp=--sub-langs -en-orig` (tried on a stand-in, not on YouTube).
- [found] A manual subtitle that YouTube turns away (a 429, say) fails the whole download of the episode: yt-dlp treats it as an error unless `--ignore-errors` (read in 2026.12.06 and seen in the sandbox); the auto-generated captions are fetched in a run of their own for that reason, the manual ones still are not.

Cleanup:
- [found] `_launcher_open` (set by the Launch list, the feed menu and the media menus) had one reader, the popup's focus-out handler, which is gone: nothing reads it now, only tests assert it is set.
- [found] No caller: `_pick_vidmoly` in `fsonline_one.py`, and its `fetch_new_episodes` and `fetch_new_movies` (the sitemap check was never wired in; F48).
- [found] Internal names still say "dismissed" (`get_dismissed_items`, `dismissed_listbox`, `TestTheDismissedTab`) for what the Seen tab lists.
- [found] `schedule.load_schedule_settings` still reads the older single-schedule keys of `[schedule]`.
- [found] Least tested and most tangled (as measured at the baseline): `refresh_list` (113 lines, rank F) and `on_row_activated` in `ui/popup.py`; `ui/timer.py`, `ui/icon.py`, `ui/live.py` and `ui/weather.py` at 66 to 70% coverage; `download_hls`, `download_ytdlp`, `list_ytdlp`, `load_state` (rank D).
- [found] `tools/mutate.py` writes the broken file, runs the tests and writes the original back, with Python free to cache bytecode: a break of the same length (`.0f` to `.1f`) put back within the same second leaves the broken bytecode valid (Python checks the file's modification second and size), and the next run, a golden regeneration say, uses the broken code (found 2026-11-29: the golden came out with "11.0/3°C"). Run the tests with `PYTHONDONTWRITEBYTECODE=1`, or delete `__pycache__` after.
- [found] The dim colour of each pair in `ALERT_TEXT_COLORS` (`ui/weather.py`) is not used any more since the weather bar stopped pulsing.
- [found] The library's, the podcasts' and the music's downloads each run on a download queue of their own (`ui/following.py`, `ui/podcasts.py`, `ui/music.py`; each mixin makes its own `DownloadQueue`), so a series episode, a podcast episode and a saved song can download at the same time: nothing put them on one queue.
- [found] `clean_title` (`mediafiles.py`) cuts the longest name that begins an episode's title, not the first one given: an episode of a site's `Echo (online)` is cut to its own name when the title is `Echo` and the site's name is longer. The library and the podcasts share the rule.
- [found] While a browser window waits for the owner (up to 5 minutes) the library's one download worker is busy, so other films and episodes wait behind it; a second queue for such jobs would not hold them up.
- [found] CI installs no Playwright, so the real-window tests of `tests/test_browsercatch.py` skip there (the ones with a stand-in for a missing Playwright or browser run); WORKFLOW says how to run them in the sandbox.
- [found] A film that was watched through is removed by the pass that follows the library check, so up to one check interval after its grace period is over (the old stack removed it on its own check as well).

## Proposed

- [proposed] The podcast sound (`ui/podcasts.py`) and the timer's two sounds still play over a fullscreen mpv; only the single sound of `on_new_items` (news and package updates) is quiet there. Quiet the podcast sound too?
- [proposed] Ask TMDb first for a title (it has no daily cap; OMDb has 1000): today a title with an IMDb id is asked of OMDb alone while OMDb answers, so TMDb's cast, runtime, tagline, seasons and status reach only the titles OMDb does not know. Find a TMDb id from an IMDb id with `/find/<tt id>?external_source=imdb_id`, then take the details, and keep OMDb for the IMDb rating, Metascore and Rotten Tomatoes that TMDb lacks.
- [proposed] G1line through `https://r.jina.ai/` when the direct read fails (the way the imdb-charts plugin, now gone, asked the proxy for IMDb): add it only if the owner's log shows g1line.ro turning the app's request away.
- [proposed] `flux-tray --version` and `flux-tray --report`: print the commit, memory use, the number of live accordions, the counts in `media.db` and the last 50 log lines with URLs masked, so a bug report says what is running. Today the app prints no version.
- [proposed] A nightly soak in CI: the app under xvfb with fake feeds and fast timers for about 30 minutes, failing if memory keeps climbing. The 100 MB to 1 GB leak showed only with a full list and hours of use.
- [found] The Podcasts list is still as tall as its rows, up to a third of the screen (`set_propagate_natural_height`), and GTK3 grows the popup only to a list's minimum height, which is almost none: with an empty news list and many podcasts the open list may be cut short and scroll. The Music list had the same (about two rows) and was given Media's height (`rows.media_accordion_height`); Podcasts was not asked about and is not run with many rows.
- [proposed] Music has no next, previous, volume or media keys: the mpv for music has no window and no keys, so the only controls are the rows (jump by clicking a song, click the playing song to pause). Media keys through mpv's own input section, the way the live channels' Left and Right are, or MPRIS, would give them.
- [proposed] A saved song's tags are what yt-dlp knows of the page (`--embed-metadata`): the artist and title the popup shows (split from the title, or the channel with ` - Topic` cut) are not written into the file. Writing them (`--parse-metadata`) would make another player show the same names.
- [found] `tools/mutate.py`: a break that keeps the file's size, restored in the same second, leaves a stale `.pyc` that the next run takes for the original (two tests failed against a mutant that was no longer there until `__pycache__` was deleted). `PYTHONDONTWRITEBYTECODE=1` in the environment of its test run would stop it; not changed here.
- [found] The hover no longer shows the age rating or the DVD date, but they are still read and kept: OMDb's `rated` and `dvd_released` (`omdb.py`), and TMDb's `rated` with the `content_ratings` it asks for (`tmdb.parse_details`, `tmdb.read_details`). Nothing reads them now; take them out (and the extra request for a show) if the owner does not want them back.
- [found] The hover's Box Office is TMDb's worldwide revenue (OMDb's `box_office` is the US figure, shown only when TMDb has none), so a film can show a different amount from the one IMDb prints.
- [found] A title shows TMDb's score on its Discover row until it has been hovered (OMDb is asked then, as the plan has it) and the popup built again; the IMDb rating replaces it only after that.
