# Backlog

The owner's bugs and features, and what assistants found and did not change. One line each. A session takes the items of one area
together, deletes what it closed (the commit says what was done) and adds what it found. Marks: **[owner]** asked for by the owner;
**[found]** an assistant found it on the way and left it; **[proposed]** suggested to the owner, not asked for. Details of the older
ones are in [HISTORY.md](HISTORY.md) (grep a word of the line).

## Asked, open

- [owner] Start a series from a season and episode when it is configured by hand in `[media]`: it has no `start` (the Track row's "Start from…" covers series added by a click). A right-click entry in the Watch tab, or a fourth field in the config line with a migration.

## Found, not changed

Behaviour:
- [found] `sync_metadata_ids` re-keys a discovery entry and its dismissal but not the `watch` record, so a title chosen before its ids arrived could be in Track and in Seen at once (read, not run; chart titles come with IMDb ids, so rare). The rewrite ends it: a title's key is never changed ([MEDIA-PLAN.md](MEDIA-PLAN.md) section 3).
- [found] Collapsing the Media accordion after the last news item was read leaves the empty popup open (it closes on the next right-click on an empty part, Escape or tray click, or the next rebuild that finds nothing unread).
- [found] A film leaves Track as soon as a site is found for it, not when its first read or download works: until then it is in neither tab, and a source whose first read fails is shown nowhere.
- [found] A series added by a click leaves Watch only through its right-click menu, "Remove from list, mark seen, delete files", which also trashes its files.
- [found] A source typed by hand into `[media]` whose plugin is gone (a `sitefilme_com:` line, say) is not on the watch list, so nothing looks for it again: its row shows the "no source handler" error until the line is removed. The app does not rewrite `config.conf`.
- [found] A title only a parked site had, or one that fsonline.one names by its Romanian title, is never found (its address pattern is `<title>-<year>-online-subtitrat`).
- [found] fsonline's feed is read for the last 24 hours only: a check more than a day after the last (the app off or suspended) misses what appeared in between.
- [found] The quality badge is green for `HD` and red for anything else, so `BLURAY` and `WEBRIP`, which fsonline also reports, are red.
- [found] Downloads by `yt-dlp` and `ffmpeg` are not started in their own process group: whether quitting during one leaves a child behind is unchecked on a desktop (XFCE-VALIDATION, section 4).
- [found] A feed is fetched with `feedparser.parse(url)`: 15 seconds per read, but no limit on the size of a response or on the total time. Limits would change how redirects, gzip and encodings are handled, which cannot be tried against real sites from the sandbox.
- [found] About 40 KB of memory per popup rebuild and 2 KB per news item kept in `state.json` still accumulate.
- [found] The Twitch and YouTube checkers differ: only a failed Twitch check notes a request failure for the connectivity logic. Intended?
- [found] fsonline.one: whether mfw09.org's embed page is read by `_extract_vidmoly_m3u8` is not known; the next failure's message says what it answered (needs the owner's output).
- [found] `tests/test_links.py` only tries `file:///...`: with a scheme check that also accepted `file`, the suite still passes, though `file://host/path` has a host name (found 2026-11-27 with `tools/mutate.py`).
- [found] Running `test_fsonline` alone from `tests/` makes `TestNormTitleWatchModule` fail to import `flux_tray`; it passes in the whole suite.
- [found] One `Gtk-CRITICAL: gtk_widget_unset_state_flags: assertion 'GTK_IS_WIDGET (widget)' failed` was seen on the owner's desktop (2026-11-28) while trying the Timer slide's autohide. It did not come back for the owner, and 12 randomized runs with real mouse input under Xvfb and openbox (GTK 3.24.41, criticals set fatal) never raised it, so its cause is unknown and may not be the autohide. If it returns, run it with a handler that prints the Python stack at each GTK critical (`GLib.log_set_handler('Gtk', GLib.LogLevelFlags.LEVEL_CRITICAL, ...)` with `traceback.print_stack()`), which names the app code that was running.

Cleanup:
- [found] `_launcher_open` (set by the Launch list, the feed menu and the media menus) had one reader, the popup's focus-out handler, which is gone: nothing reads it now, only tests assert it is set.
- [found] No caller: `format_metadata_for_tooltip` in `metadata.py` (and `test_metadata.TestTheHoverText`), `_pick_vidmoly` in `fsonline_one.py`, and its `fetch_new_episodes` and `fetch_new_movies` (the sitemap check was never wired in).
- [found] Internal names still say "dismissed" (`get_dismissed_items`, `dismissed_listbox`, `TestTheDismissedTab`) for what the Seen tab lists.
- [found] `schedule.load_schedule_settings` still reads the older single-schedule keys of `[schedule]`.
- [found] Least tested and most tangled (as measured at the baseline): `refresh_list` (113 lines, rank F) and `on_row_activated` in `ui/popup.py`; `ui/timer.py`, `ui/icon.py`, `ui/live.py` and `ui/weather.py` at 66 to 70% coverage; `download_hls`, `download_ytdlp`, `list_ytdlp`, `load_state` (rank D).
- [found] `tools/mutate.py` writes the broken file, runs the tests and writes the original back, with Python free to cache bytecode: a break of the same length (`.0f` to `.1f`) put back within the same second leaves the broken bytecode valid (Python checks the file's modification second and size), and the next run, a golden regeneration say, uses the broken code (found 2026-11-29: the golden came out with "11.0/3°C"). Run the tests with `PYTHONDONTWRITEBYTECODE=1`, or delete `__pycache__` after.
- [found] The dim colour of each pair in `ALERT_TEXT_COLORS` (`ui/weather.py`) is not used any more since the weather bar stopped pulsing.

## Proposed

- [proposed] The podcast sound (`ui/podcasts.py`) and the timer's two sounds still play over a fullscreen mpv; only the single sound of `on_new_items` (news and package updates) is quiet there. Quiet the podcast sound too?
- [proposed] Ask TMDb first for a title (it has no daily cap; OMDb has 1000): today a title with an IMDb id is asked of OMDb alone while OMDb answers, so TMDb's cast, runtime, tagline, seasons and status reach only the titles OMDb does not know. Find a TMDb id from an IMDb id with `/find/<tt id>?external_source=imdb_id`, then take the details, and keep OMDb for the IMDb rating, Metascore and Rotten Tomatoes that TMDb lacks.
- [proposed] G1line through `https://r.jina.ai/` when the direct read fails (the way the imdb-charts plugin asks the proxy for IMDb): add it only if the owner's log shows g1line.ro turning the app's request away.
- [proposed] `flux-tray --version` and `flux-tray --report`: print the commit, memory use, the number of live accordions, the counts in `media.json` and the last 50 log lines with URLs masked, so a bug report says what is running. Today the app prints no version.
- [proposed] A nightly soak in CI: the app under xvfb with fake feeds and fast timers for about 30 minutes, failing if memory keeps climbing. The 100 MB to 1 GB leak showed only with a full list and hours of use.
- [proposed] Rewrite the media module (library on TMDb, podcasts and music beside it, one db): the plan is [MEDIA-PLAN.md](MEDIA-PLAN.md), forks in its section 11, R0 to R4 are done (R4: the Discover, Track and Seen tabs on `engine=new`); R5, tracking, providers, downloads and Watch, is next.
- [found] `ui/music.py` borrows from `ui/media.py` until R5 removes it: `describe_media_error`, `MEDIA_MARKER_COLORS`, `_destroy_rows`, and `music.py` takes `safe_name` and `AUDIO_EXTENSIONS` from `media.py`; `_refresh_media_accordions` (in `ui/media.py`) rebuilds the Music accordion too. R5 moves them where the library's code and the podcasts' and music's all find them.
- [found] The popup keeps the size it opened at when an accordion opens (GTK3 grows a window only to its minimum height, and the lists' scrollers have almost none): with an empty news list the open Music list is about two rows tall and scrolls (seen in a real run under Xvfb; the Podcasts and Media lists are built the same way and I did not run them). Giving an accordion a minimum height, or resizing the popup to its natural height when one opens, would fix it for all three: not done, it changes the popup's size rules (F02, F03).
- [found] Music downloads of saved songs use a queue of their own (`ui/music.py`), beside the podcasts' and the old worker of `ui/media.py`, so a saved song, a podcast episode and a series episode can download at the same time until R5 puts them on one queue.
- [proposed] Music has no next, previous, volume or media keys: the mpv for music has no window and no keys, so the only controls are the rows (jump by clicking a song, click the playing song to pause). Media keys through mpv's own input section, the way the live channels' Left and Right are, or MPRIS, would give them.
- [proposed] A saved song's tags are what yt-dlp knows of the page (`--embed-metadata`): the artist and title the popup shows (split from the title, or the channel with ` - Topic` cut) are not written into the file. Writing them (`--parse-metadata`) would make another player show the same names.
- [found] `tools/mutate.py`: a break that keeps the file's size, restored in the same second, leaves a stale `.pyc` that the next run takes for the original (two tests failed against a mutant that was no longer there until `__pycache__` was deleted). `PYTHONDONTWRITEBYTECODE=1` in the environment of its test run would stop it; not changed here.
- [found] `ui/podcasts.py` still borrows from `ui/media.py` until R5 removes it: `describe_media_error`, `MEDIA_MARKER_COLORS`, `MEDIA_CONFIG_DEBOUNCE_MS`, `_destroy_rows`, and, through `self`, `_trash_episode_files`, `_media_rows_removed`, `_show_row_menu` and `_leftover_podcast_lines`. R5 moves them where the library's code and the podcasts' both find them.
- [found] A podcast's downloads run on a download queue of their own (`ui/podcasts.py`), beside the old worker of `ui/media.py`, so a podcast and a series can download at the same time until R5 puts both on one queue.
- [found] `ui/library.py` borrows from `ui/media.py` until R5 removes it: `MediaAccordion` (its Watch tab, header and hover wiring; `LibraryAccordion` subclasses it), `_discover_row`, `_destroy_rows`, `create_metadata_tooltip` (given a `footer`), the poster cache of `metadata.py` that the tooltip fills, and `ui/media.py` hands over to the library in four places where `media_engine() == 'new'` (`discovery_source_urls`, `track_item_count`, `start_discovery_fetch`, `_on_media_row_enter`; `ui/popup.py` picks the accordion). R5 takes the hand-overs out with the old code.
- [found] The hover reads `DVD` and `BoxOffice` (OMDb's own names) but the records hold `dvd_released` and `box_office`, so a Box Office or DVD row has never been shown, in the old hover or in the library's (which is kept the same). Likewise `Rated` was read and never given, until the library gave it.
- [found] The old hover shows TMDb's data (`tmdb_key` fills it) without TMDb's notice: only the library's hover has it, under TMDb's terms.
- [found] On `engine=new` a title shows TMDb's score on its Discover row until it has been hovered (OMDb is asked then, as the plan has it) and the popup built again; the IMDb rating replaces it only after that.
- [found] On `engine=new` a tracked title is looked for nowhere until R5 (the plan's order): the owner can try the tabs, not the downloads.
- [found] `tools/bench_media.py` has a `library` mode now; the plan's popup target (a rebuild with the accordion closed in 40 ms or less) is met in it (3 ms), and opening the accordion costs about what the old Discover, Seen and Track tabs did (about 170 ms for 350 titles).
