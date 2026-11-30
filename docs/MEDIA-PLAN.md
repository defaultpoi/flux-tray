# Plan: a leaner media module

Written 2026-11-30 against commit `6e9eefd`. **Nothing here is built yet**, and the owner has not approved it; the forks at
the end are the points to settle. A fresh chat implements it one commit at a time ([AGENTS.md](../AGENTS.md): over about
200 lines, plan first). This is the "split `ui/media.py`" item of [BACKLOG.md](BACKLOG.md), widened after reading the
whole module and running it.

## 1. What was read, what was run

Read: `ui/media.py` (all of it), `media.py`, `watch.py`, `media_cache.py`, `mediasources.py`, the media half of `state.py`
and `config.py`, `metadata.py` (cache and lookup), `ui/popup.py` (`refresh_list`, `show_popup`), `app.py`, the plugins'
contract and the size of the tests. Each finding below says whether it was **run** or only **read**.

Run: `tools/bench_media.py` (added with this plan) builds the real popup under Xvfb in a temporary HOME with made-up data:
230 Discover titles, 100 Seen, 20 Track, 8 sources (40 episodes each, or 1000 for `big`). Python 3.12.3, PyGObject 3.48.2,
GTK 3.24, in the sandbox, not on the owner's laptop: use the numbers against each other, not as the laptop's.

## 2. Findings

### Defect (run)

**D1. Cancelling a download that is running stops every later download until the app is restarted.**
`_download_media_episode` answers a cancellation by calling `_cleanup_partial_files`, which calls
`episode_paths(..., files={})`; that reads `files['video']` and raises `KeyError`. It is raised inside the `except` branch, so
it ends the worker thread with `_media_worker_running` still True and `_media_current` still set. Nothing starts a new worker,
every later episode stays "queued". Reached by anything that calls `_cancel_source_downloads`: Stop tracking on a series
that is downloading, "Remove from list…", removing fully watched sources, a title whose plugin is gone, moving a series'
start point. `python3 tools/bench_media.py cancel` prints `queue wedged: yes`. No test names `_cleanup_partial_files`.

### Waste, measured (run)

| What | Measured | Why |
|---|---|---|
| `refresh_list` with the Media accordion **collapsed** | 261 to 313 ms | `_refresh_media_accordions` rebuilds all four tabs every time: Discover 176 to 184 ms (230 rows), Seen 42 to 55 ms (100 rows), Track 11 ms, Watch 2 ms. It runs after every news item read, every dismissal, every check that finds something |
| `config.conf` parsed per `refresh_list` | 31 times (18 in the accordions, 9 of them for the Watch tab alone) | `load_media_sources`, `load_media_settings` and `load_media_movies` each read and parse the whole file; `ui/media.py` calls them 29 times, the package 34 |
| One download tick (every 1% step) | 1 ms with 5 rows, 7 to 8 ms when each source has 1000 episodes | every tick updates every row, and each row sorts its source's episodes several times (`upcoming`, `unwatched_count`, `new_unwatched`). One download is about 100 ticks on the main loop |
| `save_media` | 77 to 82 ms for a 1.8 MB `media.json` (8 sources of 1000 episodes) | the whole file, every time; `mark_media_watched` (from an idle callback), `_stop_tracking`, `_watch_title`, `_add_discovered_source` and `_set_series_start` call it on the main loop |
| Memory of 20 rebuilds | 48 to 65 KB each; rows stay at 358 | the old leak is gone. One extra `MediaAccordion` stays alive (2 after 20 rebuilds, 1 before); what holds it was not looked for |

### Waste, read only (not run)

- **Charts every hour.** `periodic_discovery_check` re-arms with the media interval (60 min). The IMDb plugin gets a 2.4 MB
  page per chart through the proxy (STATUS.md, owner's output of 2026-11-28); two charts every hour is about 115 MB a day
  for lists that change about once a day.
- **Feeds are read whole.** `list_feed` calls `feedparser.parse(url)` with no ETag or Last-Modified, which feedparser supports.
- **Every source is read at every full check**, one after another, at the same rate whether it changed last week or failed
  last week. No per-source due time.
- **A title that no site has** is asked for at every full check for as long as it is on the list (cheap today, fsonline's
  sitemap is cached for an hour in the plugin, but nothing bounds it).
- **`metadata_cache.json` is copied and rewritten whole for each lookup**, up to 50 per cycle.
- **The hover** builds a new top-level window each time and decodes the cached poster on the main loop.

### Structure (read)

- `ui/media.py` is 2,878 lines, 23% of the app; `MediaMixin` is 94 methods (1,781 lines) that do ten jobs: timers, reading
  sources, discovery, the watch list and `find`, the download queue, playing and marking watched, trashing files, editing
  `config.conf`, menus, rows and hover. Nineteen fields of its state are set in `FluxTray.__init__` and shared through two
  locks.
- **"What kind of source is this" is decided in five places**: `_is_movie`, `_podcast_set`, `_effective_order`, `is_dynamic`
  in the menu, and the `plugin_names` prefix test in `_plan_media_downloads`, which has `hasattr` branches written for the
  tests' `FakeRegistry`. "Configured sources, then the ones added by a click" is walked three times
  (`_check_media`, `_plan_media_downloads`, `_shown_media_urls`).
- **One title lives in three stores**: `media_cache.json` (the chart entry, keyed `imdb:`/`tmdb:`/`fallback:`), `state.json`
  (`media_discovery_seen`, the dismissals) and `media.json` (`watch`, and `sources` keyed `plugin:url`). Joined by string
  keys in `get_dismissed_items`, `_stop_tracking`, `_remove_dynamic_source`, `sync_metadata_ids` and the Track tab.
  **D2 (read, not run):** `sync_metadata_ids` re-keys the cache entry and the dismissal but not the `watch` record, so a
  title chosen before its ids arrived could be in Track and Seen at once. Chart titles come with IMDb ids, so it is rare.
- **Dead or doubled**: `_build_discovery_media_row` (113 lines; reachable only with a `discovery:` row id that
  `media_source_urls` no longer returns), the mixin's hover handlers (`popup.py:299` still hooks them to the news list, which
  has no media rows), `_refresh_media_rows` looping over the news list, the `discovery:` virtual URLs as row ids, eight
  `DEBUG` log lines, `import os` and `import time` inside functions.
- **Tests**: `test_ui_media.py` is 4,057 lines for 2,878 lines of code, built on `Stub` classes that borrow methods
  (GOTCHAS.md names that as where failures come from). A pure model needs none of that.

## 3. Target shape

Flat modules, no `flux_tray/media/` package: `media.py` exists, and `tests/facade.py` gives the tests one namespace in which
no name may mean two things.

```
config.py            _read_config_sections remembered by the file's stamp (inode, mtime_ns, size): same API, one parse
media_model.py  NEW  pure: one answer to "what is this source" (origin config|watch, kind podcast|series|movie, order,
                     name, paused) and the lists built from it: what is shown, what is wanted downloaded, what is due
media_queue.py  NEW  the download queue and its worker, no GTK: enqueue (front or back), cancel one source, state of a key,
                     progress passed on at most 4 times a second; the worker resets its state in a `finally`
media_store.py  NEW  owns media.json and its lock: `edit()` for changes, a save a second after the last one on a thread,
                     one at exit; the same file, written whole by write_atomic
ui/media.py          what stays: timers, signals, wiring (about 600 lines)
ui/media_tabs.py NEW MediaAccordion, PodcastAccordion; a tab builds its rows when it is shown and has changed
ui/media_rows.py NEW media_row_view, row builders, the move badge
ui/media_hover.py NEW create_metadata_tooltip and the popover window
ui/media_menus.py NEW the right-click menu and the Start from… popover
```

`media.py`, `watch.py`, `media_cache.py`, `mediasources.py`, `metadata.py` and the plugins keep their contracts.

## 4. Stages

One commit each unless it says otherwise. After each: `tools/check.sh` green, golden and parity green, the bench numbers of
what the commit touches in the message. A test that moves takes its FEATURES.md row with it, in the same commit.

**Stage 0. The defect (one commit, first).** `_cleanup_partial_files` removes `<base>*.part` for the video and the
subtitles instead of asking `episode_paths` for names it cannot give; `_media_worker` runs each download under
`try/finally`, so whatever one download raises ends that download, never the queue. Test: a cancel through the real worker
thread, then a second download that completes; `mutate.py` on both halves. Real run: `tools/bench_media.py cancel` must
print `queue wedged: no`. Owner sees: Stop tracking during a download no longer stops the others.

**Stage 1. The popup stops paying for what it does not show.**
1a. Remember the parse of `config.conf` by stamp. Target: parses per `refresh_list` from 31 to 2 or fewer. Test: an edit
that keeps the size and lands in the same second is still seen (the stamp has the inode: `write_atomic` renames).
1b. Tabs build lazily: a hidden tab only notes that it changed; its rows are built the first time it is shown after that.
Counts come from the lists, not from `get_children()`. Target: `refresh_list` with the accordion collapsed from about 280 ms
to 40 ms or less. The rows are the same ones as now, so the golden files do not change.
1c. Download ticks reach the rows at most four times a second; the dead code of section 2 goes (one commit, deletions
only, with the `hasattr` branches of the registry).

**Stage 2. One answer to "what is this source" (3 commits).** `media_model.py` with its pure tests, then
`_check_media`, `_plan_media_downloads` and `_shown_media_urls` one at a time on top of it, then `_is_movie`,
`_podcast_set`, `_effective_order` and the menu's `is_dynamic` become calls into it. Behaviour does not change.
Also here: the `watch` record is re-keyed with the cache entry (D2), with a test.

**Stage 3. Shared state gets owners (3 commits).** `media_store.py` (the main loop stops waiting 80 ms on a save), then
`media_queue.py` taken out of the mixin with its own tests, then the `_media_*` fields of `FluxTray.__init__` go from
19 to the two objects.

**Stage 4. Split `ui/media.py` (4 commits, the BACKLOG item).** Hover, menus, rows, tabs, in that order (least entangled
first); each moves code and tests together, with no change to either.

**Stage 5. Less network (each commit alone; 5a and 5c change what the owner sees, so they are forks).**
5a Discover refreshes when its last read is older than 6 hours, not at every media interval. 5b `list_feed` sends the ETag
and Last-Modified it was given (kept in memory, so no file changes). 5c A source that has had nothing new for a week is read
every 6 hours instead of every hour, until something new or a click; a failing one backs off the same way. 5d The metadata
cache is written once per cycle. 5e A title no site has is asked for less often the longer it has gone unfound.

## 5. What does not change

`config.conf` syntax, the media plugin contract, `media.json`, `media_cache.json`, `metadata_cache.json` and `state.json`
formats, the popup's look (the golden files), every row of FEATURES.md (rows are edited only when a test moves). No SQLite:
at this size the cost is in how often the files are written and rebuilt, not in what they are.

## 6. Not in the plan

The flow itself: Track and Watch overlap (a followed series is in both), and a title passes through three tabs. Changing
that is a decision about what the owner sees, not a refactor; it is a question for after Stage 4, when one model answers
"where is this title".

## 7. Forks, each with its default

1. Stage 0 goes first, as a commit of its own, before anything else is approved. **Default: yes.**
2. Discover refreshed every 6 hours (5a), with no new key in `[media]`. The ▲/▼ arrows then move up to four times a day
   instead of 24. **Default: 6 hours.**
3. Lazy tabs build a tab when it is first shown (1b), not in the background in chunks. **Default: when shown.**
4. The JSON files stay and get fewer, later writes (Stage 3). **Default: keep JSON.**
5. Stage 5c (idle sources read less often). **Default: yes, with the click that reads at once.**

## 8. Taking it up

Start with `python3 tools/bench_media.py all` under `xvfb-run` for the baseline numbers of your own sandbox (its header says
how), do Stage 0, and put each stage's before and after in the commit messages. What the sandbox cannot show stays unverified
until the owner runs it: the numbers on the owner's laptop, and anything on the real desktop (XFCE-VALIDATION.md).
