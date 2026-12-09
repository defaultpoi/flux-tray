# Status: what is verified, and what is known not to be

Read this before a task. It changes only when one of these facts changes. What a change was checked with goes in its commit
message (`git log`); older per-change evidence is in [HISTORY.md](HISTORY.md); what is open to do is in [BACKLOG.md](BACKLOG.md).

## Verified, and how

| What | How |
|---|---|
| Logic and widgets | The suite in two modes, real GTK under Xvfb and GTK stubbed: `tools/check.sh`. On 2026-12-08, after the media switch: 2177 tests in each mode (92 skipped when GTK is stubbed), Python 3.14.6, GTK 3.24, in a sandbox with Xvfb; CI ran green on the same commits (`38a85b6`). Python 3.12 (the oldest the app accepts) was last run on 2026-11-27, before the media rewrite (1921 tests); CI runs both modes on every push, on Python 3.12 and 3.14 |
| The popup's look | `test_golden_popup` compares the widget tree of the real popup with the scenarios in `tests/golden/` |
| That a feature keeps its tests | `test_parity` against the rows of `docs/FEATURES.md` |
| That a fix is tested | its test fails on the old code (`tools/mutate.py` breaks the code on purpose); each commit says what was broken |
| Real tools | the tests that use yt-dlp, ffmpeg and mpv run the real binaries; the live-channel keys were run on mpv 0.37.0 and 0.41.0, `loadfile` with a start on 0.41.0, resume and a series played as a playlist on 0.37 (HISTORY) |
| That the address a real browser window got for a film can be downloaded outside the browser (S0 of [BROWSER-STREAM-PLAN.md](BROWSER-STREAM-PLAN.md)) | The owner ran a probe on their machine on 2026-12-09 and pasted its output (one film, one window, one day): the playlist and three segments answered `200` with the headers the window sent, were MPEG-TS, and `ffmpeg -t 10 -c copy` wrote 10.083 s; the playlist also answered `200` with no header. Nothing of this was run in the sandbox, which cannot reach the sites |
| Install scripts, Python 3.12 or newer | tests with a temporary `HOME`; an older Python is refused at import |

## Known not to be verified

- **The real desktop.** One item of [XFCE-VALIDATION.md](XFCE-VALIDATION.md) is ticked, the G1line feed (1 of 49 on 2026-11-28); the rest are not: the panel's tray host, focus and click-away of the popup, real clicks, the Start from… popover, the hover previews, a real suspend, the XFCE Trash on another disk.
- **Real sites and services.** The sandbox cannot reach fsonline.one, IMDb, Plex, OMDb, TMDb, MeteoAlarm. g1line.ro is out of reach too, but the owner ran the G1line feed on their desktop on 2026-11-28 and it read 30 items, so `per_page=30` is honoured and the app's request is not turned away; the tests use a local server and the shape of the API's 12-item answer. HISTORY records runs against some of them (2026-11-10, and output the owner pasted on 2026-11-25); treat site behaviour as unverified unless the owner pasted output for it. IMDb's chart page: the plugin's reading of its `ld+json` list is tested on the first title of moviemeter as the owner pasted it on 2026-11-27 and on made-up titles for the rest; on 2026-11-28 the owner's output showed IMDb's WAF answering a direct request with an empty 202 (the app's and a browser's User-Agent) and r.jina.ai asked for HTML returning a 2.4 MB page that has the list, so the plugin asks the proxy for HTML, and the owner ran the plugin on it the same day: 100 titles of moviemeter, the first with its rating (7.5) and its poster, and likewise 100 of tvmeter (the first with 7.3 and its poster).
- **The media library as the owner's desktop runs it.** The library (TMDb and OMDb, tracking, providers, downloads, Watch, Start from…) has run against the owner's samples (`docs/samples/`), a TMDb and an OMDb on this computer and the real tray under Xvfb, never the real services. The owner accepted R5 on 2026-12-06 with `engine=new`; the switch (the flag and the old code gone, the old media files renamed `*.v1` at the first start, the plugins in `addons/providers/`) he has not run. The shape of `credits` in a title's details and of the genre lists is TMDb's documentation, not in the samples. What a first start does to his own `~/.config/flux-tray` is tested with temporary folders only.
- **Films that only mfw09.org has.** Only the probe above has run: whether `e` in the address is a lifetime, whether a second film within 30 minutes asks for the check again, and whether another browser, profile or network gets through the way that window did are unknown. The feature itself is built stage by stage from [BROWSER-STREAM-PLAN.md](BROWSER-STREAM-PLAN.md); the stages that are in the repo are marked there.
- **The app on a real desktop under Python 3.12.** Only the suite has run there (see above), not the app itself.
- **mpv other than 0.37 and 0.41**; a stream surviving the app's exit with streamlink.
- **Hours of use.** Memory over a day on the real desktop. The leak behind 100 MB growing to 1 GB was found and fixed under Xvfb (20 popup rebuilds, 8156 KB each before, 42 KB after); other growth was seen and not fixed (BACKLOG).

## Code health, measured on 2026-12-08

Counted with `ast` and `wc`; the baseline's vulture, radon and coverage numbers are in HISTORY.

- `flux_tray/`: 14.2k lines of Python; `tests/`: 21.0k.
- The old `ui/media.py` (2,862 lines, `MediaMixin` with 94 methods) is gone. The largest files are `ui/popup.py` (1,054 lines), `ui/library.py` (934; `LibraryMixin` 24 methods, `LibraryAccordion` 46), `ui/timer.py` (705), `library.py` (694) and `ui/podcasts.py` (623); `ui/following.py` has `FollowingMixin` with 37 methods.
- Longest function: `create_metadata_tooltip` in `ui/rows.py`, 234 lines (moved, not changed); then `ensure_config` (the config template) and `refresh_list`. `app.py` sets about 69 attributes in `__init__`.
