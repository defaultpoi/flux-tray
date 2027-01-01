# Start here (for an assistant)

Flux Tray: one owner's GTK3 tray app, Python 3.14 or newer, XFCE on Void Linux. A new chat needs no brief from them: read this
page, [CONTRIBUTING.md](CONTRIBUTING.md) (the rules), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (the design),
[docs/STATUS.md](docs/STATUS.md) and [docs/BACKLOG.md](docs/BACKLOG.md), then only what the task needs (the map below).
The history is `git log`; per-change evidence older than 2026-11-27 is in [docs/HISTORY.md](docs/HISTORY.md).

## Open a session

1. **Token.** It is in the Project instructions (the owner may also paste one): a fine-grained token for this repo only, Contents read and write.
   Cloning needs none (the repo is public); only a push and the GitHub API do. If there is none, or a push fails on it, ask the owner for a new one; do not work around it.
   It goes into a command as a header, never into a URL, a file, a commit, a log or a reply (the API takes `Authorization: Bearer`):
   `git clone https://github.com/defaultpoi/flux-tray.git`, and later `H="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$TOKEN" | base64 -w0)"; git -c http.extraheader="$H" push origin HEAD:main`
2. **The clone.** `git config user.name defaultpoi; git config user.email defaultpoi@users.noreply.github.com`
3. **Baseline.** Do not run the whole suite before changing anything: only this assistant commits, and it pushes green (the owner, 2026-12-29).
   `tools/check.sh setup` makes `.venv`; the system libraries are in [docs/WORKFLOW.md](docs/WORKFLOW.md).
4. **Before every push.** `git fetch`, then `git log HEAD..origin/main` must be empty; if not, stop and tell the owner. Never force-push (a GitHub ruleset on `main` refuses that, and deleting the branch).
   After the push, run `tools/ci.py` with the token in `GITHUB_TOKEN` (WORKFLOW.md, "CI, read from outside"); do not report green before it says passed.

## Taking a task

A task is a line from the owner: a bug or a feature. Answer a question before doing anything; if it points at a real defect, fix it with a test and say so.

- **More than one reasonable reading of what the owner will see** (a name, a place, what a click does, what must not change):
  reply first with the reading you will build and the forks, each with a default, and stop. Keep it short, but a fork that costs something
  (memory, CPU, battery, a new dependency, more code to keep) or sits badly where the owner wants it gets its reason and a better or cheaper
  path, with the trade-off in a line or two. "go" settles every fork at its default.
  A bug with one clear reading needs no such step. Anything over about 200 lines: write the plan into `docs/` and ask; a fresh chat implements it.
- **Several tasks in the same area** go in one session, one commit each. Unfinished work goes to a branch, with a line in BACKLOG.md saying what is done and where it stopped.
- **Scope.** Do what was asked. Do not rewrite working code for style (the first modular attempt was rewritten from scratch and lost half its features).
  A problem you find on the way goes into BACKLOG.md as `[found]`, not into the diff. If a feature is already in [docs/FEATURES.md](docs/FEATURES.md), extend it.
- **A change is done** when CONTRIBUTING.md's rules hold and: `tools/check.sh` is green; every fix or feature has a test that fails on the old code, proved with
  `python3 tools/mutate.py FILE --old 'exact text' --new 'broken text' --test test_x.TestY` (it prints CAUGHT or NOT CAUGHT and restores the file; it exits 2 when the test fails with nothing broken, or the break is not valid Python);
  anything that starts a process, opens a socket, draws or touches media was also run for real (WORKFLOW.md); README says what the owner sees, FEATURES.md has the row,
  BACKLOG.md has what you closed and what you found.
- **Where the evidence goes.** What you ran and saw goes in the commit message body, not in a document. `docs/STATUS.md` changes only when what is verified or what is known to be unverified changes.
  One topic per commit; the message says what changed and why and claims only what you ran (no test count you did not see).

## Where to look

| The task is in | Read |
|---|---|
| Media (series and films): the Watch, Discover, Track and Seen tabs, following a tracked title, Start from… | `flux_tray/library.py` (the library's tables in `media.db`, what each tab lists; no GTK), `tmdb.py` and `omdb.py` (what they are asked and answer; no GTK), `watching.py` (the Watch tab's rows), `streamwindow.py` (the stream playlist's window: which address is which episode, what mpv's list needs; no GTK, no mpv), `providers.py` (the plugin loader, `find_page`, what a provider returns checked), `mediafiles.py` (titles, episode numbers, file names, partial files, one episode's download), `posters.py` (the hover's poster cache), `ui/library.py` (`LibraryMixin`: the check, the hover, the timers; `LibraryAccordion`: the four tabs), `ui/following.py` (`FollowingMixin`: the pass over the tracked titles, downloads, playing, the files of an episode), `ui/rows.py` (what the media lists share: marker colours, error and duration text, the hover's content). Tests: `test_library`, `test_tmdb`, `test_omdb`, `test_watching`, `test_streamwindow`, `test_providers`, `test_mediafiles`, `test_posters`, `test_ui_library`, `test_ui_following`, `test_ui_rows`. The plan and what each stage did: [docs/MEDIA-PLAN.md](docs/MEDIA-PLAN.md); `tools/bench_media.py` measures the popup with the library, `tools/tmdb_samples.py` records TMDb's answers on the owner's machine, `tools/tmdb_probe.py` tries the sign-in and list writes there |
| Podcasts: `[podcasts]`, the Podcasts accordion, reading feeds with ETag, what `media.db` keeps of them | `flux_tray/podcasts.py` (sources, reading, `PodcastStore`, the text of a row; no GTK), `flux_tray/ui/podcasts.py` (`PodcastsMixin`: checks, downloads, clicks, menu; `PodcastAccordion`), `config.py` (`load_podcast_sources`, `remove_podcast_sources`). Tests: `test_podcasts`, `test_ui_podcasts`, `test_config` (`TestPodcastSources`) |
| Music: `[music]`, the Music accordion, playing a playlist, saving songs, Saved, offline | `flux_tray/music.py` (sources, readers, `MusicStore`, saved files, the text of a row; no GTK), `flux_tray/audio.py` (the second mpv, its socket; no GTK), `flux_tray/ui/music.py` (`MusicMixin`: readings, clicks, downloads of saved songs, polling; `MusicAccordion`), `config.py` (`load_music_sources`, `load_music_settings`), `ytdlp.py` (`list_ytdlp_tracks`, `download_ytdlp_audio`). Tests: `test_music`, `test_audio`, `test_ui_music`, `test_ytdlp` |
| A site provider (what a title or episode resolves to) | `addons/providers/`: `fsonline_one.py` (asked first) and `sitefilme_com.py` (films only, after it; a leading `_` in a name stops a plugin loading). The contract is in README, "Providers" (a `resolve` may also ask for a browser window: `flux_tray/browsercatch.py`, `ui/following.py`'s `_library_files_from_browser`, docs/BROWSER-STREAM-PLAN.md). The sites are out of the sandbox's reach |
| Popup, rows, what keeps it open or closes it | `ui/popup.py` (`refresh_list`, `show_popup`), `tests/test_ui_popup.py`, `tests/golden/` (CONTRIBUTING.md says how to regenerate) |
| News feeds, mute and read-later rules | `ui/feeds.py`, `rules.py`, `state.py` (`state.json`) |
| The window beside the popup for news (hover, middle click, full article) | `ui/reader.py`, `article.py` |
| Weather, alerts, the tray icon | `weather.py`, `ui/weather.py`, `ui/icon.py` |
| Live channels, mpv | `live.py`, `ui/live.py`, `playback.py`, `hls.py` |
| Timer and schedule; package updates | `schedule.py`, `ui/timer.py`; `updates.py`, `ui/updates.py` |
| What the news window says of a void-packages commit (changelog since the installed version, homepage) | `pkgnews.py`, `ui/reader.py`; tests `test_pkgnews`, `test_ui_reader` |
| `config.conf` and what it accepts | `config.py` and README, "Configuration" (its syntax and the files in `~/.config/flux-tray` change only with a migration and a test) |
| How the tests are built | `tests/facade.py` (one namespace `rt` over the package), `tests/helpers.py` (`TmpConfigCase` points config and state at a temp dir), `tests/run_stubbed.py` |
| GTK threads, mpv, ffmpeg, yt-dlp, feedparser, a memory leak | [docs/GOTCHAS.md](docs/GOTCHAS.md): read it before touching them |
| Why something is the way it is | `git log -S<word>`, then `grep -n <word> docs/HISTORY.md` |
| What a user sees, option by option | README (grep its headings; the layout of the code is at "Project layout") |
| A real-desktop check | [docs/XFCE-VALIDATION.md](docs/XFCE-VALIDATION.md): tick an item with the date only after the owner reports it |

## What the owner gets back

Short and direct, in this order:

1. What changed, and what you chose where the request left it open, so they can overrule it.
2. **Try this**: two to four clicks that show the change on the real desktop. They answer ✓ or ✗; a ✓ goes into the next commit message,
   and into XFCE-VALIDATION.md if it is one of its items. Anything they must run is one pasteable terminal command that creates the file
   and makes it executable. Metric units.
3. Questions and suggestions last: as many as are relevant, not just one. Where a request is expensive (memory, CPU, battery, a new
   dependency, complexity) or does not fit where the owner wants it, say why and suggest a better or more efficient way, with the trade-off
   of each.

Not in the reply: how to deploy (the owner pulls and restarts), what you ran and saw, and what you could not check. What you ran and saw is
in the commit message body; what is unverified is in STATUS.md and BACKLOG.md. The repo stays free of personal paths, names and site data;
test data uses `example.com`.
