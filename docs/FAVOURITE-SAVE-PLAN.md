# Plan: everything streams, favourites are saved

Written 2026-12-22 against commit `9dad4ea`. Not built. The forks of section 2 are open; `go` takes every default.
A fresh chat builds it, one stage per commit ([AGENTS.md](../AGENTS.md)).

## 1. What the owner asked (2026-12-22)

- `mode=stream|save` of `[movies]` goes: every title is streamed, and is saved only when it is a favourite.
- Series can be favourites too. A favourite series has its next unwatched episode saved locally.

## 2. Forks, each with its default

1. **A favourite film.** The heart downloads it. After it is watched and `grace` has passed, the file goes to the Trash; it
   stays a favourite and replays from the site, as now. Other way: the file stays until the heart is taken off (offline
   replays, at the cost of disk: every favourite kept).
2. **How much of a series.** Exactly one episode, the next unwatched. Watched: the one after it is saved. `ahead=` then only
   sizes the stream playlist. Other way: save `ahead` episodes (more offline, more disk and data).
3. **The watched file of a series.** `behind=` as today: that many watched files stay (with `behind=1`, two files per show);
   unset keeps all.
4. **Where a show's heart is.** Its rows in Watch and in Track (a show that is caught up is only in Track). None in Seen:
   *Stop tracking* takes the heart off, and the saved file stays on disk, as *Stop tracking* leaves files today.
5. **Taking a heart off.** The title's saved files go to the Trash and its queued or running download stops.
6. **A file that is on disk** (a favourite's, or left from `mode=save`) is what plays; the rest of the playlist is streamed.
   Old files of non-favourites are never trashed by the switch.
7. **A `mode=` line left in `[movies]`** is ignored without a word; the file is not rewritten. `mode=` of `[podcasts]` stays.
8. **Favourite films there are now** (no file): each is downloaded at the first check only if it is unwatched. A watched one
   waits for its next replay, which streams.

## 3. Stages

**S1. The mode goes.** `media_mode`, `settings['mode']` and the save-only branches of `ui/following.py` and `watching.py`;
the template line and README. Downloads are planned for favourites only. A click plays the file if it is there, else streams.
The stream window (`_stream_window_pass`) appends a saved episode as its file; `StreamSession` maps its path to the episode
so that the watcher follows both kinds. Tests: the save-mode tests move to a favourite or go (FEATURES.md rows with them);
a mixed playlist (file, then stream) in a real mpv.

**S2. Films.** The heart starts and stops the download (forks 1, 5, 8). The Watch row says what `watch_row_view` said in
save mode for a favourite, `stream` for the rest.

**S3. Series.** `set_favourite` takes shows; hearts in Watch and Track; the plan keeps one episode (forks 2 to 5);
`favourites()` and Seen's `♥` list stay films only. `lib_favourites` needs no migration: it holds a title key.
