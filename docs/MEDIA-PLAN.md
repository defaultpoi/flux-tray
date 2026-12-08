# Plan: rewriting the media module, with podcasts and music beside it

Written 2026-11-30 against commit `89377fd`. It replaces this file's first version (commit `89377fd`, a refactor in place),
whose findings stay true and are the evidence in section 9. Updated 2026-12-01 with the owner's TMDb samples
([docs/samples/tmdb-2026-12-01.txt](samples/tmdb-2026-12-01.txt)); R0 to R5 are done (section 10), the switch and R6 are **not built**. A fresh chat
implements it one stage at a time ([AGENTS.md](../AGENTS.md): over about 200 lines, plan first).

## 1. Decisions of the owner (2026-11-30)

1. A complete rewrite is allowed. The existing media JSON files may be deleted and the movies sorted again: "I want it done right".
2. Discovery is TMDb's `trending/all/day` (movies and shows in one list). IMDb's charts are dropped for now.
3. A title's IMDb id comes from TMDb when the title is asked for by its id. OMDb adds the fields TMDb lacks.
4. fsonline has TMDb ids as well; the key of a title is `movie:603` or `tv:1399`.
5. archive.org support is dropped.
6. Podcasts are decoupled completely from media.
7. Music: stream public playlists, save a song locally when it is liked, and build from those a small local playlist for
   when there is no connection.
8. Nothing appends to `config.conf` any more (the owner no longer uses the browser extension).
9. The owner may fill the library from TMDb itself, with "add to list" and "add to watchlist"; the comment of a list item
   can carry keywords such as `track` or `seen`, which would help the app (2026-12-01).
10. TMDb's own watchlist has no comments, so the owner prefers a custom list with `watchlist` or `track` as a keyword in
    the comments (2026-12-01).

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
a day), with the `person` entries dropped (the docs say people are in `trending/all`; none were among the twenty of the
owner's sample, so it is unseen). Trending holds titles that are not out yet (the sample has a film dated 2026-12-16 with
no votes): Discover shows them with their date, a provider is not asked about them before it, and Track accepts them. More catalogs are lines of the same kind (section 4). A catalog is read when
its last read is older than 6 hours (fork 2), at a request of its own, and it fills the Discover tab: rank, and the green
▲n or red ▼n of the places a title moved since the previous read (F57).

**Key.** `movie:603` or `tv:1399`, fixed when the title first appears and never changed. The IMDb id, and any later id, are
columns with an index; a title found by a site page is mapped through TMDb's `find` and takes the key it gives. A title
TMDb does not know is not added (the row says so). This ends re-keying, and with it the way a `watch` record was left
behind (D2 of the first version of this plan: `sync_metadata_ids` re-keyed the cache entry and not the `watch` record).

**Details, once per title and only when needed** (a hover, a click, tracking): `/movie/{id}` or `/tv/{id}` with
`append_to_response=external_ids,credits` (the app already makes this call). Seen: a film's details have `imdb_id` at the top and in
`external_ids`; a show's only in `external_ids`, next to `tvdb_id`. A show's age rating is in `content_ratings` (US `TV-MA`
in the sample), a film's is OMDb's `rated`. **OMDb** is then asked by that IMDb id for the fields TMDb does not have: `imdb_rating`,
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
ended show (seen: `status` is "Ended" and `next_episode_to_air` null for Game of Thrones). A *Start from…* is checked
against `seasons[]` of the show's details; season 0 is the specials (300 "episodes" there) and does not count. The season
endpoint is not needed for that: its answer carries `crew` and `guest_stars` for every episode, which is a large answer.

**Files.** Same folders and names as today (`<Title>/<Title> - S01E05 - <name>.<ext>`, under `path=`). The rewrite finds
what is already on disk by that name, so the downloaded episodes of a title that is tracked again are not fetched again.

## 4. Lists and the sign-in

**Seen**, in the owner's samples ([tmdb-2026-12-01.txt](samples/tmdb-2026-12-01.txt), [tmdb-probe-2026-12-01.txt](samples/tmdb-probe-2026-12-01.txt),
run with the owner's own token and account on 2026-12-01):

- `GET /4/list/{id}?sort_by=…&page=n` with the **Read Access Token** answers with the list (`name`, `public`, `item_count`,
  `page`, `total_pages`, `sort_by`, `created_by` with the account's object id) and `results`: items with `media_type`, `id`,
  `name` or `title`, `first_air_date` or `release_date`, `poster_path`, `genre_ids`, `overview`, `vote_average`; and a
  `comments` object keyed `movie:550` or `tv:42009`, the plan's own key form, whose value is the comment or null.
- **A comment is set with `PUT /4/list/{id}/items`, not with the add.** `POST .../items` with a `comment` per item added the
  items and left every comment null; the `PUT` with `{items:[{media_type, media_id, comment}]}` (several items in one call)
  set them, and the Read Access Token then read them back. So a tray that writes does two calls: add, then put.
- **The Read Access Token reads the owner's private data too**: `GET /4/account/{id}/tv/watchlist` and `/movie/watchlist`
  answered 200 with the same results as with the user token, and a **private list** (checked to say `public: false` after
  an update) was read with it, items and `comments` and all
  ([tmdb-probe-private-2026-12-01.txt](samples/tmdb-probe-private-2026-12-01.txt)). The likely reason is that the key belongs
  to the same account (the token acts as its owner); not tried with anyone else's token, so it is *not* shown that a
  watchlist or a private list can be read by others (this plan said so once, from less evidence, and was wrong to). The
  account's object id is in every list it made (`created_by.id`, `account_object_id`).
- **The sign-in works**: `POST /4/auth/request_token`, approval at themoviedb.org, `POST /4/auth/access_token` gave a user token
  and an account id (HTTP 200 each); creating a list (201), adding, editing, `item_status`, removing items, deleting a list
  and revoking the token (`DELETE /4/auth/access_token`) all answered 200.
- **A new list is public whatever the create asks**: `public: false` at `POST /4/list` was ignored; `PUT /4/list/{id}` with
  `public: false` (HTTP 201) made it private.
- **The user token lasts until it is revoked** (third-party client documentation: "permanent", "valid indefinitely until
  explicitly revoked"; TMDb's own page only says that a request token expires after 15 minutes, and a long-term test has not
  been made). The probe revokes its token at the end on purpose, which is why it asked for approval each run. The app would
  ask once.
- **The Read Access Token cannot write**: `POST /4/list` with it alone answered HTTP 401, `status_code` 36, "This token
  hasn't been granted write permission by the user"
  ([tmdb-probe-direct-2026-12-01.txt](samples/tmdb-probe-direct-2026-12-01.txt)). Any write from the tray needs the sign-in
  (item 4); reading, as above, needs none.

What the app does with it, in this order:

1. **A public list as a catalog.** The items fill Discover without more calls. A catalog line: `list:8721821 | Name | sort`.
   A list has its own order and no trend, so no ▲▼ for it.
2. **The queue list is Track and Seen** (fork 9). One list, named in `queue=` of `[media]`, public or private (both read with the
   Read Access Token), read with the catalogs. The comment is free text in which the app looks for words, in any case:
   `track` (or `watchlist`), `seen`, `from S02E05`; every other word is the owner's note. An item with no keyword counts as
   `track`, so adding a title to the list is enough. `seen` is a dismissal: the title leaves Discover, is in the Seen tab,
   and stays dismissed when the app's data is wiped. The owner edits comments on TMDb's website (confirmed by the owner).
   TMDb's own watchlist has no comments, so it cannot say `seen` or where to start; it is **not read** (fork 11), though it
   could be, with the same token and no sign-in.
3. **How the two sides meet** (without a sign-in the app only reads): the app keeps the set it saw at the last read, and only
   a *change* since then is an event: a title that appears on the list is "track", one that goes is "stop tracking", a `seen`
   that appears is "dismiss", a `from` that changes moves the start. The tray's own clicks are events too, and the last event
   wins. So Stop tracking in the tray holds while the title stays on the list, and the first read after a wipe takes
   everything that is there as new. `seen` beats `track` when both arrive at once.
4. **Writing back (later, optional), approved once.** The tray adding a title to the queue list, removing it, setting a
   comment (the add, then the `PUT`), with the sign-in above: the owner approves in the browser **once**, the user token is
   kept in a file of its own that only the owner can read (not in `config.conf`), every later write uses it, and `Sign out`
   revokes it. The token can write to the account, so it is its own decision. The owner creates the list on TMDb's website and
   sets it private there if he likes (the list's settings); the app never creates a list or changes its privacy, so the
   `PUT /4/list/{id}` of the probe is not something the app does.
5. `discover` queries (a genre, a language, a vote floor) would be a catalog kind too, if the owner wants tastes saved as queries.

Worth doing before R5's switch: put the titles tracked now on the queue list, and the Track list is not lost. (The owner's
answer of 2026-12-05: start from scratch, so R5 has no tool that prints the old Track list and no matching of files on disk.)

## 5. Podcasts

A subscription in `[podcasts]` (`url | name | options`): audio or video feeds, a YouTube channel (yt-dlp), `yt-dlp:<url>`.
Nothing appends to `config.conf` any more, so the new engine does not read source lines from `[media]`: a notice row names
what is left there once, and they are moved by hand. Newest first, a notice and a sound on a new episode, played and resume (F35, F36), `keep=<n>`, download-ahead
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
kept as it is (no re-encoding), tags written (`--embed-metadata`), under `path=` of `[music]` (default `~/Music/`; the owner's word of 2026-12-03, not `music_path=` as first drafted) in a folder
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
replaced whole") and rule 4 (the files in `~/.config/flux-tray` do not change; its reason, a browser extension appending lines, is gone) are amended, in the commit that starts R1,
with the owner's words; `state.json` (news) and `config.conf` stay as they are. The other road is a JSON file per title in
a folder, written 1 second after the last change: no new dependency, and the queries become loops.

**Data.** On first start of the new engine, `media.json`, `media_cache.json` and `metadata_cache.json` are renamed `*.v1`
(kept, never read again, deleted by hand when the owner likes) and `media_discovery_seen` of `state.json` is ignored.
What is lost: the Track list, the watched marks, the resume points, the dismissals. What is not: the files on disk.

## 8. What is known and what is not about TMDb

The sandbox this is written in cannot reach TMDb. The owner ran `tools/tmdb_samples.py` on 2026-12-01; its output is
[docs/samples/tmdb-2026-12-01.txt](samples/tmdb-2026-12-01.txt) (strings cut to 60 characters, lists to two items, one
gravatar hash taken out), and R4 turns it into test fixtures. **Seen** below means it is in that file; **docs** means read
on developer.themoviedb.org; **memory** is what I know, the least reliable.

| Call | For | Status |
|---|---|---|
| `/3/trending/all/day?page=n` | the catalog | **seen**: 20 results a page, `total_pages` 500 (10000 results), each with `media_type`. A film has `title` and `release_date`; `poster_path`, `genre_ids`, `overview`, `vote_average`, `vote_count`, `popularity` and a `softcore` flag on all. Unseen: a person entry, a show in this call (it has `name` and `first_air_date` in a list) |
| `/3/movie/{id}?append_to_response=credits,external_ids` | details | **seen** without `credits` (the app already asks for it): `imdb_id` top level and in `external_ids`, `runtime`, `genres`, `tagline`, `status`, `budget`, `revenue`, `production_companies`, `homepage` |
| `/3/tv/{id}?append_to_response=external_ids,content_ratings` | details | **seen**: no top-level `imdb_id`; `external_ids.imdb_id`, `tvdb_id`; `status`, `in_production`, `next_episode_to_air`, `last_episode_to_air`, `number_of_seasons`, `number_of_episodes`, `seasons[]`, `content_ratings.results[]` (`iso_3166_1`, `rating`); `episode_run_time` is empty for that show |
| `/3/find/{imdb_id}?external_source=imdb_id` | a site's title to a key | **seen**: `movie_results`, `tv_results` (and person, episode, season results), each item with `media_type` |
| `/3/tv/{id}/season/{n}` | episode names and air dates | **seen**: `episodes[]` with `episode_number`, `name`, `air_date`, `runtime`, plus `crew` and `guest_stars` for each (large) |
| `/4/list/{id}?sort_by=&page=` | list catalogs | **seen**, section 4 |
| `/4/auth/request_token`, `/4/auth/access_token`, `DELETE /4/auth/access_token` | the sign-in (optional) | **seen** (the probe): 200 for each; the read token is the bearer; a request token lasts 15 minutes and is approved at `https://www.themoviedb.org/auth/access?request_token=…` |
| `POST /4/list`, `POST`, `PUT`, `DELETE /4/list/{id}/items`, `GET /4/list/{id}/item_status`, `DELETE /4/list/{id}` | the queue list written from the tray (optional) | **seen**: 201, 200 for the rest. The add ignores `comment`; the `PUT` sets it. A new list is public whatever `public` the create asks for |
| `GET /4/account/{id}/{movie,tv}/watchlist` | (not used: no comments) | **seen** with the Read Access Token alone (and with the user token): `results` as in a list, with `media_type` |
| `PUT /4/list/{id}` | making a list private | **seen**: HTTP 201, then `public: false`; a private list was read with the Read Access Token (200, `comments` included) |
| `GET /4/account/{id}/lists` | finding the owner's lists | **seen** with the user token (`id`, `name`, `number_of_items`, `public` as 1, `account_object_id`); with the read token: asked by the revised probe, unseen |

**`tools/tmdb_probe.py`** (2026-12-01) is what produced those rows: the full run in
[docs/samples/tmdb-probe-2026-12-01.txt](samples/tmdb-probe-2026-12-01.txt), the private-list run in
[docs/samples/tmdb-probe-private-2026-12-01.txt](samples/tmdb-probe-private-2026-12-01.txt) (its approval address taken out: the
token in it carries the API key), and the answer to `--only direct` (the Read Access Token writing with no sign-in: refused) in
[docs/samples/tmdb-probe-direct-2026-12-01.txt](samples/tmdb-probe-direct-2026-12-01.txt).

Terms (docs): free for non-commercial use with attribution ("This product uses the TMDB API but is not endorsed or
certified by TMDB", with their logo, where their data is shown: the hover's footer), about 40 requests a second, no
monthly cap, cached copies allowed up to 6 months.

## 9. Evidence (from v1, run with `tools/bench_media.py` unless it says read)

- **D1 defect:** cancelling a running download kills the worker thread (`KeyError 'video'` out of `_cleanup_partial_files`,
  inside the `except` branch); every later download stays queued until a restart. Run: `queue wedged: yes`. **Fixed in R0**
  (2026-12-01, commit `c61e0a7`): `queue wedged: no`, `partial file left: no`.
- A popup rebuild with the Media accordion collapsed builds 230 Discover and 100 Seen rows: 261 to 313 ms. `config.conf`
  is parsed 31 times per rebuild (**fixed in R1**, `ac2446f`: still read 31 times, each an `os.stat`, and parsed 0 times; the
  rebuild's time did not change measurably, 178 ms before and 169 ms after, one run each: the parse was never the larger
  cost). With 1000 episodes a source, `media.json` is 1.8 MB, a save 77 ms, a download tick 7 ms.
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

**R0. Done** (`c61e0a7`). The defect of section 9, in a commit of its own, with a test through the real worker thread and
`mutate.py`.
**R1. Done** (`ac2446f` the config snapshot, `2dc9b10` `db.py` and the amended rules, `7db1ace` `dlqueue.py`). `db.py` and
`dlqueue.py` with their tests, the config snapshot (one parse per change of the file), the amended rules in ARCHITECTURE.md.
Owner sees nothing: the app does not use the db or the queue yet.
**R2. Done** (`ec2ac39`). Podcasts: `podcasts.py`, `ui/podcasts.py`, `[podcasts]`, ETag
reads, F52 rewritten and F62 added; the old podcast code leaves `ui/media.py`. The smallest piece, to prove the shared parts
and the way of working. The owner sees: podcasts are read from `[podcasts]` and live at once (no `engine=new`); the
podcast lines still in `[media]` are not read and are named in a notice at the top of the Podcasts accordion, to be moved by
hand (each podcast starts again at its latest episode); a podcast row has no hover preview. Its downloads use a queue
of their own (`dlqueue.py`), so a podcast and a series can download at the same time (R5 did not make the queues one: BACKLOG).
**R3. Done** (`813275d` the parts without a screen, `3b09fef` the accordion). Music: `music.py`, `audio.py`, `ui/music.py`,
saving songs, Saved, offline. New, so nothing to keep; golden files added (and the hidden Music accordion in the others).
The owner sees: a **Music** accordion above Podcasts for the lines of `[music]` (`url|name|shuffle|loop`, `path=` for the
saved songs, default `~/Music/`), a playlist's songs on a click, **▶**/**■**, the **♥** that saves a song, Saved and
`Saved.m3u`, the greyed playlists offline. It plays in a second mpv; a film or a live stream pauses it. Not in this stage:
the mpv of the music has no next, previous or media keys (BACKLOG).
**R4. Done** (`b28a617` the parts without a screen, `efe2c84` the tabs). `tmdb.py`, `omdb.py`, `library.py`, `ui/library.py`: the
Discover, Track and Seen tabs on the db (trending, list catalogs, the queue list as Track and Seen with its keywords and the
way the two sides meet, ▲▼, hover, attribution), with the owner's samples as fixtures. Behind `engine=new`. The owner sees,
with `engine=new` and `tmdb_key=` in `[media]`: Discover from `[catalogs]` (default trending), a click to track and a
right-click for seen, `queue=<list id>` for the list he edits on TMDb, the hover as it was (his word of 2026-12-04) with
TMDb's notice under it and a *Rated* row, and a popup that costs 3 ms to build with the accordion closed. Not in this stage:
nothing is looked for or downloaded for a tracked title and a tracked row has no *Start from…* (R5); the TMDb logo is not
shown, only the notice; `/genre/{kind}/list` and `credits` are written from TMDb's documentation, not from the samples.
Decided where the plan was silent: the queue list is read at every check and the catalogs when older than six hours; a
title that leaves the queue list goes to Seen; `watchlist` needs no handling, a comment without a word is `track`.
**R5. Done** (`d3d4178` the parts without a screen, `34a419d` the screens, then `9d444ca`, `311fafc` and `a0d540e`, from
what the owner found trying it; accepted by him on 2026-12-06). Library: tracking, providers, episodes, downloads,
watch and resume, movies and their grace, Start from, Seen; the Watch, Track and Seen tabs. `providers.py`, `watching.py`,
`ui/following.py`, the tables `lib_follow` and `lib_episodes`, `tmdb.read_follow`, behind `engine=new`. The owner sees, with
`engine=new`: a tracked title looked for at once and at every check by TMDb's word of how the show goes on, the Watch tab with
what can be watched or is downloading (the row says the episode that is playing, and the downloads are counted from it), the
Track rows saying where a show is followed with *Start from…* checked against TMDb's seasons, downloads by `ahead` and `behind`,
playing from where it stopped, a watched film removed after `grace`. What he found and decided while trying it: each episode
of a playlist keeps its own title in mpv; an episode that ends does not roll into the next (mpv stays on its last frame and is
quit there; next goes on); an episode left with next for a later one counts as watched. Answered by the owner (2026-12-05):
nothing is matched against files on disk and no tool prints the old Track list (start from scratch); a film or series typed by
hand into `[media]` is not read; the provider contract is the plugins' own (`find`, `list_episodes`, `resolve`, `download`),
with the TMDb id given to a `find` that takes it; the plugins stay in `addons/providers/` until the switch. Not in this
stage: the switch itself (`.v1`, the flag, the old modules, the plugins' move to `addons/providers/`) and one queue for series,
podcasts and music (BACKLOG); what the owner has not tried on the real sites is not verified (the sandbox cannot reach them).
**The switch** (done 2026-12-08, `c588965`, `dd371e8`, `bf9e235`, `5a07fbd`, `38a85b6`; CI green on `38a85b6`; the owner said \"go\" to the order and
the defaults asked for first). One commit each: (1) what the library, podcasts and music borrowed from the old modules moved to
`mediafiles.py`, `posters.py` and `ui/rows.py`; (2) `engine=` is not read, `ui/media.py` is deleted (the accordion is
`LibraryAccordion`'s own), the popup asks the library, a leftover `engine=`, `discovery=` or `discovery_types=` is named in a notice at the
top of Discover and every source line left in `[media]` in the Podcasts notice; (3) `media.json`, `media_cache.json` and
`metadata_cache.json` become `*.v1` at the first start, `media_discovery_seen` is left in `state.json` and not read; (4) `mediasources.py`
(its loader is `Providers` in `providers.py`, without the built-in archive.org, yt-dlp and RSS drivers), `media_cache.py`, `metadata.py`,
`watch.py`, the chart plugins and what of the old state and config code nothing reached are deleted, found by a reference count repeated
until nothing new came up; (5) the plugins are in `addons/providers/` and lost `ORDER` and `matches`. Three things the switch changed that the
plan did not say: the popup counts the Watch rows as other things (BACKLOG); archive.org is no longer a source anywhere; the real tests of yt-dlp
call `list_ytdlp` and `download_ytdlp`, as the podcasts do. Verified with `tools/check.sh` at each commit and, for the first start, the real app
under Xvfb on a made-up home; not on the owner's desktop.
**R6** (done 2026-12-08, `ce26ad3`): README, FEATURES (the media rows say what they became; F34, F41, F46, F56, F57 and F59 dropped, F71 added),
ARCHITECTURE, STATUS, BACKLOG, HISTORY, AGENTS.md, DESIGN and the XFCE-VALIDATION steps for the library and the first start. Nothing in
MEDIA-PLAN is open: what the owner has not tried on his desktop is in STATUS, and what was found and left is in BACKLOG.

## 11. Forks, each with its default

1. **SQLite** for `media.db` (section 7), not JSON per title. **Default: SQLite.**
2. Catalogs are read when older than 6 hours, with no new key. **Default: 6 hours.**
3. `[podcasts]` is a new section; the new engine does not read source lines from `[media]` (a notice names leftovers once).
   **Default: yes.**
4. Providers move to `addons/providers/` with the smaller contract. **Default: yes. Done in the switch.**
5. `engine=new` while it is built, then removed. **Default: yes. Removed in the switch.**
6. A title TMDb does not know is not added. **Default: not added.**
7. Lists: public lists as catalogs and the queue list read with the Read Access Token; writing back waits for
   the sign-in, which works but is not planned until asked. **Default: read only.**
8. One thing the owner has not said: a series that is not on any site's catalog but is a YouTube playlist or an RSS feed
   (a video source read oldest first) used to work from `[media]`; here it is a podcast, newest first. **Default: podcast.**
9. The queue list, with keywords in its comments, as Track and Seen (section 4, item 2), read only for now; public or
   private. **Default: yes, in R4; without `queue=` there is no such list.**
10. Titles in trending that are not out yet are shown with their date and not looked for before it. **Default: shown.**
11. TMDb's watchlist is not read, because it has no comments; the queue list does its job. **Default: not read.**
12. Writing back, if ever: one approval, the token in its own file (section 4, item 4); the Read Access Token cannot write.
    **Default: not built until asked.**
