# Plan: rewriting the media module, with podcasts and music beside it

Written 2026-11-30 against commit `89377fd`. It replaces this file's first version (commit `89377fd`, a refactor in place),
whose findings stay true and are the evidence in section 9. **Nothing here is built.** A fresh chat implements it one stage at
a time ([AGENTS.md](../AGENTS.md): over about 200 lines, plan first).

## 1. Decisions of the owner (2026-11-30)

1. A complete rewrite is allowed. The existing media JSON files may be deleted and the movies sorted again: "I want it done right".
2. Discovery is TMDb's `trending/all/day` (movies and shows in one list). IMDb's charts are dropped for now.
3. A title's IMDb id comes from TMDb when the title is asked for by its id. OMDb adds the fields TMDb lacks.
4. fsonline has TMDb ids as well; the key of a title is `movie:603` or `tv:1399`.
5. archive.org support is dropped.
6. Podcasts are decoupled completely from media.
7. Music: stream public playlists, save a song locally when it is liked, and build from those a small local playlist for
   when there is no connection.

Taken as agreed because the owner did not object when it was proposed (section 11 lists them as forks): the plugin
folder shrinks to site providers; `media.json` and its kin are set aside as `.v1`; the old stack keeps running until the
new one is accepted.

## 2. Shape: shared parts and three domains

```
shared:    db (one writer, one file), download queue, players (a video mpv, an audio mpv), readers (feed, yt-dlp), config snapshot
library:   catalogs (TMDb) -> titles -> site providers -> episodes -> watching          movies and shows
podcasts:  subscriptions  -> episodes -> played, resume, keep N                         audio and video feeds, YouTube channels
music:     playlists      -> tracks -> play, save a song -> the offline playlist
```

Flat modules (no `flux_tray/media/` package: `tests/facade.py` gives the tests one namespace and no name may mean two
things). Nothing GTK outside `ui/`. New: `db.py`, `dlqueue.py`, `tmdb.py`, `omdb.py`, `library.py` (pure model),
`providers.py`, `podcasts.py`, `music.py`, `audio.py`, and `ui/library.py`, `ui/podcasts.py`, `ui/music.py`. Reused
as they are: `playback.py` (mpv, resume, what counts as watched), `hls.py`, `ytdlp.py`, `fileutil.py`, `desktop.py`
(Trash). Deleted at the end: `media.py`, `mediasources.py`, `media_cache.py`, `metadata.py`, `watch.py`, `ui/media.py`, and
the `imdb_charts` and `tmdb_charts` plugins.

## 3. Library

**Catalog.** A catalog is a list of titles in an order. The default is `trending/all/day`, pages 1 to 3 (about 60 entries
a day), with the `person` entries dropped. More catalogs are lines of the same kind (section 4). A catalog is read when
its last read is older than 6 hours (fork 2), at a request of its own, and it fills the Discover tab: rank, and the green
▲n or red ▼n of the places a title moved since the previous read (F57).

**Key.** `movie:603` or `tv:1399`, fixed when the title first appears and never changed. The IMDb id, and any later id, are
columns with an index; a title found by a site page is mapped through TMDb's `find` and takes the key it gives. A title
TMDb does not know is not added (the row says so). This ends re-keying, and with it the way a `watch` record was left
behind (D2 of the first version of this plan: `sync_metadata_ids` re-keyed the cache entry and not the `watch` record).

**Details, once per title and only when needed** (a hover, a click, tracking): `/movie/{id}` or `/tv/{id}` with
`append_to_response=external_ids,credits` (the app already makes this call; `imdb_id` is in a film's details, a show's
comes with `external_ids`). **OMDb** is then asked by that IMDb id for the fields TMDb does not have: `imdb_rating`,
`imdb_votes`, `metascore`, `ratings` (Rotten Tomatoes), `awards`, `box_office`, `dvd_released`, `production`, `website`
(`OMDB_ENRICH_FIELDS` today). Whatever TMDb has wins. The daily limit, kept across restarts, stays (F45). Ratings are
refreshed weekly for titles that are tracked or shown, never for all of them.

**Providers** (the plugins that stay, `addons/providers/`; the app still names no site, F51). Contract:
`find(title) -> page or None` where `title` carries `type`, `tmdb_id`, `imdb_id`, `year`; a page whose ids match wins over
one that only matches the name; `episodes(page)`; `resolve` or `download`. Gone from the contract: `fetch_discovery`,
`matches` for charts, `ORDER` (what a podcast is no longer a provider's business). `fsonline_one` is the only one loaded
(F54: `sitefilme_com` stays parked).

**Tracking.** The four tabs and what a title does in them stay as they are for the owner (F47, F49, F53): a click on
Discover puts a title on Track; a film leaves Track once a site has it, a show stays. New: TMDb's `status` and
`next_episode_to_air` decide when to ask the provider again: near and after an air date, daily otherwise, weekly for an
ended show. A *Start from…* is checked against TMDb's seasons.

**Files.** Same folders and names as today (`<Title>/<Title> - S01E05 - <name>.<ext>`, under `path=`). The rewrite finds
what is already on disk by that name, so the downloaded episodes of a title that is tracked again are not fetched again.

## 4. Lists (what the owner found in the TMDb docs)

Worth using, in this order. All of it is documented; none of it has been seen answering (section 8).

1. **A public list as a catalog**, now. `GET /4/list/{id}?sort_by=…&page=n` with the same Read Access Token; the items carry
   `media_type`, `id` and the usual title fields, so a list fills Discover without more calls. A catalog line:
   `list:8700 | Name | sort`. A list has its own order and no trend, so no ▲▼ for it. Private lists need a user token.
2. **Your own list as the queue, read only.** A list the owner keeps on themoviedb.org, made public, is read like any other:
   titles added from the website or the phone appear on Track. No sign-in in the app.
3. **Writing back (later, optional).** Adding a title to a list from the tray, and removing it, needs the v4 user token:
   `POST /4/auth/request_token`, the owner approves in the browser, `POST /4/auth/access_token`. It would keep the queue on
   TMDb, so wiping the app's data would cost nothing. The token can write to the account, so it is its own decision.
4. `discover` queries (a genre, a language, a vote floor) would be a catalog kind too, if the owner wants tastes saved as queries.

## 5. Podcasts

A subscription in `[podcasts]` (`url | name | options`): audio or video feeds, a YouTube channel (yt-dlp), `yt-dlp:<url>`.
Lines already in `[media]` that are not options keep being read, as podcasts, so nothing that appends to `config.conf`
breaks. Newest first, a notice and a sound on a new episode, played and resume (F35, F36), `keep=<n>`, download-ahead
as today. Its own tables and its own accordion (F52). Feeds are read with ETag and Last-Modified. No TMDb or OMDb lookup
ever happens for a podcast (today the media check asks for their titles as if they were series).

## 6. Music

**Playlists.** `[music]` lines: `url | name | shuffle | loop`. What yt-dlp reads and mpv plays: YouTube and YouTube Music
playlists, SoundCloud sets, Bandcamp, Mixcloud, radio streams (`.m3u`, `.pls`, Icecast), a local folder or `.m3u`. Not
Spotify, Apple Music or Tidal (DRM; the README says DRM-free only).

**Streaming.** A second mpv, `audio.py`, with its own IPC socket: `--no-video --force-window=no --idle=yes`, started when a
playlist is played and ended after it has been idle for a while. The video mpv is not touched, so a playlist never takes the
maximized window. Starting a film or a live stream pauses the music (it is not resumed by itself). Track names and
durations come from `yt-dlp --flat-playlist`, once on adding and again when opened and older than a day, and are kept in
the db. "Now playing" (`media-title`, position) is asked of mpv every 2 seconds while a row is playing, never otherwise.

**Saving a song.** A button on the track row (and the playing row) puts the song on the download queue: best audio,
kept as it is (no re-encoding), tags written (`--embed-metadata`), under `music_path=` (default `~/music/flux`) in a folder
per playlist, named `Artist - Title`. One song once: a song is the pair (site, id). Saved songs are the playlist
**Saved**, shown first, and `Saved.m3u` in the folder is rewritten on every change so another player can use it.
Removing a saved song sends the file to the Trash. Playing a song that is saved plays the file.

**Offline.** With the connection down (F21's state) the accordion lists only Saved, plays it shuffled when asked, and greys
the rest; it is the same list, so nothing is configured for it.

Not planned: media keys, MPRIS, a sleep timer for music (the video's `sleep=` does not reach the audio mpv).

## 7. Storage

**Fork 1 (default: SQLite).** One `media.db` (stdlib `sqlite3`: WAL, one connection behind a lock, short transactions,
reads on the main loop are indexed lookups) holds titles, episodes, podcast episodes, tracks, caches and counters.
Why not JSON again: v1 found whole-file rewrites (1.8 MB, 77 ms, some on the main loop), three files joined by string keys
and a lock around everything. A table with a unique `(type, tmdb_id)`, an index on `imdb_id` and a row per episode
removes all three; tests run on `:memory:` with no tmp files and no stubs. The cost: ARCHITECTURE.md's rule 1 ("a file is
replaced whole") and rule 4 (the files in `~/.config/flux-tray` do not change) are amended, in the commit that starts R1,
with the owner's words; `state.json` (news) and `config.conf` stay as they are. The other road is a JSON file per title in
a folder, written 1 second after the last change: no new dependency, and the queries become loops.

**Data.** On first start of the new engine, `media.json`, `media_cache.json` and `metadata_cache.json` are renamed `*.v1`
(kept, never read again, deleted by hand when the owner likes) and `media_discovery_seen` of `state.json` is ignored.
What is lost: the Track list, the watched marks, the resume points, the dismissals. What is not: the files on disk.

## 8. What is known and what is not about TMDb

The sandbox this is written in cannot reach TMDb. The paths, arguments and answers below come from three places: **in use
today** (the app makes the call; whether a test holds a real answer to it was not checked), **docs** (read on
developer.themoviedb.org this session; the interactive examples there did not load, so the shape is described but not seen),
and **memory** (what I know, the least reliable). Rule of the rewrite, as STATUS.md has it for sites: unverified until the
owner has run `tools/tmdb_samples.py` and its output is a fixture.

| Call | For | Known from |
|---|---|---|
| `/3/trending/all/day?page=n` | the catalog | docs: movies, shows and people in one list. Unseen: `media_type` on each, the fields of a show (`name`, `first_air_date`) |
| `/3/{movie,tv}/{id}?append_to_response=credits,external_ids` | details, IMDb id | in use today |
| `/3/{movie,tv}/{id}/external_ids` | IMDb id alone | in use today |
| `/3/find/{imdb_id}?external_source=imdb_id` | a site's title to a key | docs: `movie_results`, `tv_results`. Unseen |
| `/3/tv/{id}/season/{n}` | episode names and air dates | memory. Unseen |
| `/4/list/{id}?sort_by=&page=` | list catalogs | docs: public with the read token, private needs a user token. Unseen |
| `/4/auth/request_token`, `/4/auth/access_token` | writing to lists (optional) | docs and memory. Unseen |

**`tools/tmdb_samples.py`** (added with this plan) records trimmed answers of these on the owner's machine without
printing the key; its output is what R4's tests are built on. Needed before R4: one run, and the number of one public
list the owner likes (`--list <number>`), which is also the first list catalog.
Terms (docs): free for non-commercial use with attribution ("This product uses the TMDB API but is not endorsed or
certified by TMDB", with their logo, where their data is shown: the hover's footer), about 40 requests a second, no
monthly cap, cached copies allowed up to 6 months.

## 9. Evidence (from v1, run with `tools/bench_media.py` unless it says read)

- **D1 defect:** cancelling a running download kills the worker thread (`KeyError 'video'` out of `_cleanup_partial_files`,
  inside the `except` branch); every later download stays queued until a restart. Run: `queue wedged: yes`. Not in the
  rewrite's way: it is fixed first (R0), because it hurts today.
- A popup rebuild with the Media accordion collapsed builds 230 Discover and 100 Seen rows: 261 to 313 ms. `config.conf`
  is parsed 31 times per rebuild. With 1000 episodes a source, `media.json` is 1.8 MB, a save 77 ms, a download tick 7 ms.
- Read: charts every hour (2.4 MB a page through a proxy, about 115 MB a day), feeds read whole, every source read at every
  check, `_podcast_set` and four more places deciding what a source is, a title in three stores, 113 lines of dead code.
- Targets for the rewrite, to be measured with the same tool: a rebuild with the accordion collapsed 40 ms or less;
  `config.conf` parsed twice or less per rebuild; no write of more than the rows that changed.

## 10. Stages

The old stack runs, with D1 fixed, until R5 is accepted; the new engine is chosen by `engine=new` in `[media]` while it is
being built, so the owner can try it beside the old one on the same desktop. Each commit: `tools/check.sh` green, golden and
parity green, bench numbers in the message. Every F-row that names media (F23 to F28, F34 to F36, F38 to F41, F45 to F47,
F49 to F54, F57, F59 and any other that says media, podcast, discovery or watch list) gets in its commit a line saying
what became of it: **kept, rewritten** (new test names in the row) or **dropped** (the owner's decision above). A row
nobody has dealt with blocks R6. The first draft of that table, from the row titles only:

| Rows | Becomes |
|---|---|
| F27, F35, F36, F38, F39, F45, F53, F54 | kept; wired to the db |
| F26, F34, F47, F49, F50, F57 | rewritten, same look and behaviour |
| F40, F41, F59 | rewritten as `tmdb.py`, `omdb.py` and catalogs |
| F23, F24, F28, F51 | rewritten (feeds and yt-dlp to podcasts; archive dropped; providers; `media.json` replaced; F51 kept) |
| F52 | rewritten as the podcasts domain |
| F46 | dropped (IMDb charts), parked in HISTORY.md |

**R0.** The defect of section 9, in a commit of its own, with a test through the real worker thread and `mutate.py`.
**R1.** `db.py` and `dlqueue.py` with their tests, the config snapshot (one parse per change of the file), the amended
rules in ARCHITECTURE.md. Owner sees nothing.
**R2.** Podcasts: `podcasts.py`, `ui/podcasts.py`, `[podcasts]`, ETag reads, F52 rewritten; the old podcast code leaves
`ui/media.py`. The smallest piece, to prove the shared parts and the way of working.
**R3.** Music: `music.py`, `audio.py`, `ui/music.py`, saving songs, Saved, offline. New, so nothing to keep; golden files added.
**R4.** `tmdb.py`, `omdb.py`, the Discover tab on the db (trending, list catalogs, ▲▼, hover, attribution), with the
owner's samples as fixtures. Behind `engine=new`.
**R5.** Library: tracking, providers, episodes, downloads, watch and resume, movies and their grace, Start from, Seen;
the Watch, Track and Seen tabs. Then the switch: `.v1`, the flag and the old modules go in separate commits.
**R6.** README, FEATURES, ARCHITECTURE, STATUS, HISTORY; the XFCE-VALIDATION steps for each stage are written with it.

## 11. Forks, each with its default

1. **SQLite** for `media.db` (section 7), not JSON per title. **Default: SQLite.**
2. Catalogs are read when older than 6 hours, with no new key. **Default: 6 hours.**
3. `[podcasts]` is a new section and `[media]` lines are still read, as podcasts. **Default: yes.**
4. Providers move to `addons/providers/` with the smaller contract. **Default: yes.**
5. `engine=new` while it is built, then removed. **Default: yes.**
6. A title TMDb does not know is not added. **Default: not added.**
7. Lists: catalogs and your own list read only now; writing back not planned until asked. **Default: read only.**
8. One thing the owner has not said: a series that is not on any site's catalog but is a YouTube playlist or an RSS feed
   (a video source read oldest first) used to work from `[media]`; here it is a podcast, newest first. **Default: podcast.**
