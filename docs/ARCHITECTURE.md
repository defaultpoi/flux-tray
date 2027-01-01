# Architecture

flux-tray is one process on the GTK main loop. Timers run on it; anything that
waits (the network, a subprocess, a download) runs on a short-lived thread and
hands its result back with `GLib.idle_add`. Shared state is guarded by a small
number of named locks, each next to the data it guards (see `FluxTray.__init__`).

## Layers

- **Mostly pure logic** (top-level modules): `config`, `state`, `db`, `dlqueue`, `podcasts`, `music`, `audio`, `tmdb`, `omdb`, `library`, `rules`, `windows`, `schedule`, `network`, `updates`, `live`, `weather`, `mediafiles`, `streamwindow`, `providers`, `browsercatch`, `posters`, `watching`, `ytdlp`, `hls`, `pkgnews`, `links`, `fileutil`, `proc`, `playback`, `desktop`, `hotkey` (the global key: libX11 on a thread of its own). They take values and return values and the tests call them directly; `app.py` and everything under `ui/` is where GTK lives.
- **Widgets** (`ui/`): `popup` builds the window and the list; `feeds`, `live`, `library`, `following`, `podcasts`, `music`, `updates`, `weather`, `timer`, `icon`, `keys` and `connectivity` are mixins that `app.FluxTray` is assembled from. Each owns the widgets and the state of its part of the popup. `keygrab` is not a mixin: the hold on the keyboard that a text box in the popup takes while it is typed in, and that a popup opened by Right Shift + / takes for its rows (the popup is a window no window manager gives the keyboard).
- **Entry**: `flux-tray` (launcher), `flux_tray/app.py` (`FluxTray`, signals, `main`).

## Rules the structure keeps

1. A file is replaced whole or not at all: `fileutil.write_atomic` writes through a temp file of its own and renames it (`state.json`, `config.conf`). `config.conf` has one writer (`config._edit_config_section`); edits take turns under one lock. The one exception is `media.db` (`db.py`, from R1 of [MEDIA-PLAN.md](MEDIA-PLAN.md)): a SQLite file in WAL mode, one connection behind one lock, short transactions, so a change writes the rows it touches and not a whole file. Its tables are made by numbered migrations (`db.MIGRATIONS`, counted in `user_version`), never edited once released. Nothing else writes to it, and a file the app cannot use is set aside as `media.db.corrupt`, as `state.json` is.
2. Anything from outside is checked before use: links from feeds go through `links.open_link`, playlist addresses through `hls._fetch_text`.
3. Package scans and installs (xbps, topgrade, sudo) run in their own process group with a timeout and are ended as a group (`proc._kill_process_group`). Downloads (`yt-dlp`, `ffmpeg`) are not yet: see STATUS.md.
4. The `config.conf` syntax and the provider contract (`providers.py`) do not change without a migration and a test, because the plugins in `addons/providers` depend on them. The files in `~/.config/flux-tray` do not change either, with one exception, the media rewrite: `media.db` is added, and `media.json`, `media_cache.json` and `metadata_cache.json` were renamed `*.v1` and are never read again, at the first start without the old media code (MEDIA-PLAN.md section 7; the code that did it was removed on 2026-12-27, once it had run); `state.json` and the lines of `config.conf` stay as they are. This rule used to give another reason, that whatever appends lines to `config.conf` (a browser extension, say) depends on them; the owner no longer uses that extension (2026-12-01), so nothing but the app writes to `config.conf`, and the owner allowed the rewrite and the loss of the media JSON files in these words: "I want it done right" (2026-11-30). (An earlier change to this rule: the app stopped reading plugins from `~/.config/flux-tray/media-plugins`, at the owner's request, see STATUS.md.)

## Where this came from

The code began as a single-file tray reader, was split into modules, and is
now Flux Tray. The version it was renamed from had 1233 tests green (commit
`eb73c7d`) and its code was kept as it was: that is why the popup looks and
behaves the same. What was added on top is what fixed something real (links,
playlists, the config writer, the install scripts, the real-desktop checklist,
the parity matrix) and what nothing had: golden files for the popup. An
earlier rewrite from a written description is not part of it; what was and was
not taken from it, and why, is in [HISTORY.md](HISTORY.md) ("Taken from the earlier rewrite attempt"). What the app already does, and what could be done inside it, is in
[DESIGN.md](DESIGN.md).

## Tests

`tests/facade.py` gives the suite one namespace over the package (see the
README). `test_golden_popup` pins the popup's look, `test_parity` keeps
[FEATURES.md](FEATURES.md) honest. Both modes (real GTK under a display, GTK stubbed)
must pass.
