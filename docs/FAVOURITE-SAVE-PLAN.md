# Plan: everything streams, favourites are saved

Written 2026-12-22 against commit `9dad4ea`. S1 and S2 built the same day, S3 and S4 on 2026-12-23. Section 2 is settled.
A fresh chat builds it, one stage per commit ([AGENTS.md](../AGENTS.md)).

## 1. What the owner asked (2026-12-22)

- `mode=stream|save` of `[movies]` goes: every title is streamed, and is saved only when it is a favourite.
- Series can be favourites too. A favourite series has its next unwatched episode saved locally.

## 2. Decided

The owner's answer (2026-12-22): favouriting a title downloads it, unfavouriting deletes it, and the grace functionality goes.
The rest are the plan's defaults, which he has not overruled.

1. **Heart on: download. Heart off: the title's saved files go to the Trash and its queued or running download stops.** A watched
   favourite film keeps its file until the heart comes off, and replays from it.
2. **No grace.** A film watched through goes to Seen at once. `grace=`, the pending removal (`schedule_film_removal`,
   `remove_at`), *I didn't finish it* and *Remove movie and its file* go. A `grace=` line left in the file is ignored. A film
   counted as watched by mistake is brought back by a click on its row in Seen (a favourite's row replays, so it takes the heart
   off first).
3. **Series:** exactly one episode is saved, the next unwatched. `ahead=` only sizes the stream playlist.
4. **Watched episodes of a favourite show:** `behind=` as today; unset keeps all.
5. **A show's heart** is on its rows in Watch and in Track, none in Seen. *Stop tracking* takes it off, so the files go (1).
6. **A file on disk** is what plays; the rest of the playlist streams. Old files of non-favourites are not trashed.
7. **A `mode=` line in `[movies]`** is ignored and the file is not rewritten. `mode=` of `[podcasts]` stays.
8. **Favourite films there are now:** each with no file is downloaded at the next check, watched or not (1).

## 3. Stages

**S1. The mode goes.** `media_mode`, `settings['mode']` and the save-only branches of `ui/following.py` and `watching.py`;
the template line and README. Grace goes here too (2). Downloads are planned for favourites only. A click plays the file if it is there, else streams.
The stream window (`_stream_window_pass`) appends a saved episode as its file; `StreamSession` maps its path to the episode
so that the watcher follows both kinds. Tests: the save-mode tests move to a favourite or go (FEATURES.md rows with them);
a mixed playlist (file, then stream) in a real mpv.

**S2. Films.** The heart starts and stops the download (1, 8). The download starts at the click, not at the next check (the
owner, 2026-12-22). The Watch row says what `watch_row_view` said in
save mode for a favourite, `stream` for the rest.

Built. A favourite with nothing queued and no file says `stream` in Watch (a click streams it), not the old `not downloaded`.
*Stop tracking* keeps a favourite film's download.

**S3. Series.** `set_favourite` takes shows; hearts in Watch and Track; the plan keeps one episode (3 to 5);
`favourites()` and Seen's `♥` list stay films only. `lib_favourites` needs no migration: it holds a title key.

Built. A show the queue list stops loses its heart at the next pass, as *Stop tracking* does at once. A queued or running
download of an episode that was passed stops; a file already saved stays (decision 4).

**S4. Seen by last watched** (asked 2026-12-22; the choices below are defaults until the owner says otherwise). A second switch
above Seen, `A–Z | Last watched`, `A–Z` at the start, the choice kept until restart. `Last watched` is newest first: a film
watched through, the last episode of a show, a favourite's replay. It is a new column `lib_marks.watched` (next numbered
migration), because `changed` is also set by a right click in Find and by *Stop tracking*, and a show's episodes are forgotten
when it stops being tracked. Titles with no such time (never watched, or in Seen before this) follow, alphabetically. The `♥`
list keeps its own order (least recently replayed first) and shows no sort switch.

Built with those defaults. A film or episode counted as watched sets the time; *Mark as not watched* goes back to the latest of
the others. The migration gives tracked titles the time their episodes say. What a replay keeps as watched for a film found again
is not a time it was watched.
